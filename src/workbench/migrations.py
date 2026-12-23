"""Ordered, idempotent schema migrations recorded in ``schema_migrations``.

``create_all`` creates missing tables but never adds columns to existing ones, so
columns, indexes and backfills for databases created by older builds live here.

The web app applies them at startup (``init_db``) inside one ``BEGIN IMMEDIATE``
transaction, so two processes starting together cannot both run a step. The worker
does not migrate: it waits until the head step is recorded (``wait_for_head``).

Every step must be safe to run on a database that already has its effect (for
example a fresh database whose tables ``create_all`` just built with every column).
"""
from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from .db import WRITE_TX_OPTION, Base, install_sqlite_hooks


def _columns(conn: Connection, table: str) -> set[str]:
    return {column["name"] for column in inspect(conn).get_columns(table)}


def _add_column(conn: Connection, table: str, column: str, ddl: str) -> None:
    if column not in _columns(conn, table):
        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _step_feature_columns(conn: Connection) -> None:
    _add_column(conn, "field_candidates", "version", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "review_decisions", "based_on_version", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "review_decisions", "submission_id", "VARCHAR(64)")
    _add_column(conn, "batches", "uploaded_by", "INTEGER REFERENCES users (id)")
    _add_column(conn, "batches", "review_run_id", "INTEGER REFERENCES extraction_runs (id)")
    _add_column(conn, "batches", "manifest_unlocked", "BOOLEAN NOT NULL DEFAULT 0")
    _add_column(conn, "users", "role", "VARCHAR(20) NOT NULL DEFAULT 'reviewer'")
    _add_column(conn, "users", "must_change_password", "BOOLEAN NOT NULL DEFAULT 0")


def _step_unique_indexes(conn: Connection) -> None:
    conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_review_decisions_candidate_submission "
        "ON review_decisions (candidate_id, submission_id)")
    conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_exports_batch_version ON exports (batch_id, version)")


def _step_audit_append_only(conn: Connection) -> None:
    if conn.dialect.name != "sqlite":
        return
    for verb in ("UPDATE", "DELETE"):
        conn.exec_driver_sql(
            f"CREATE TRIGGER IF NOT EXISTS audit_events_no_{verb.lower()} BEFORE {verb} ON audit_events "
            "BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END")


def _step_decision_versions(conn: Connection) -> None:
    """Number existing decisions per candidate in id order (O2).

    Decision k (0-based) of a candidate was made on version k; the candidate ends at
    version = its decision count. Ordering by version then keeps today's final values,
    which were ordered by created_at (equal to id order for one app process).
    """
    rows = conn.execute(text(
        "SELECT id, candidate_id FROM review_decisions ORDER BY candidate_id, id")).all()
    counts: dict[int, int] = {}
    for decision_id, candidate_id in rows:
        version = counts.get(candidate_id, 0)
        conn.execute(text("UPDATE review_decisions SET based_on_version = :v WHERE id = :id"),
                     {"v": version, "id": decision_id})
        counts[candidate_id] = version + 1
    for candidate_id, count in counts.items():
        conn.execute(text("UPDATE field_candidates SET version = :v WHERE id = :id AND version < :v"),
                     {"v": count, "id": candidate_id})


def _step_review_run_backfill(conn: Connection) -> None:
    """Pin every existing batch to the run it reviews today (D10; NULL if no candidates)."""
    from sqlalchemy import select

    from .services import latest_candidate_run_id_query
    batch_ids = conn.execute(text("SELECT id FROM batches WHERE review_run_id IS NULL")).scalars().all()
    for batch_id in batch_ids:
        run_id = conn.scalar(select(latest_candidate_run_id_query(batch_id)))
        if run_id is not None:
            conn.execute(text("UPDATE batches SET review_run_id = :r WHERE id = :b"),
                         {"r": run_id, "b": batch_id})


def _step_batch_members_backfill(conn: Connection) -> None:
    """Members from saved decisions: reviewer email -> user (O11). Uploaders are unknown."""
    rows = conn.execute(text("""
        SELECT p.batch_id, u.id, fc.run_id, fc.page_id, fc.line_number, d.created_at, d.id
        FROM review_decisions d
        JOIN field_candidates fc ON fc.id = d.candidate_id
        JOIN pages p ON p.id = fc.page_id
        JOIN users u ON lower(u.email) = lower(d.reviewer)
        ORDER BY d.created_at, d.id
    """)).all()
    members: dict[tuple[int, int], dict] = {}
    for batch_id, user_id, run_id, page_id, line, created_at, _ in rows:
        member = members.setdefault((batch_id, user_id), {"rows": set()})
        member["rows"].add((run_id, page_id, line))
        member["last"] = (page_id, line, created_at)
    for (batch_id, user_id), member in members.items():
        exists = conn.execute(text("SELECT 1 FROM batch_members WHERE batch_id = :b AND user_id = :u"),
                              {"b": batch_id, "u": user_id}).first()
        if exists:
            continue
        page_id, line, created_at = member["last"]
        conn.execute(text("""
            INSERT INTO batch_members (batch_id, user_id, uploaded, rows_reviewed, last_page_id,
                                       last_line, last_active_at)
            VALUES (:b, :u, 0, :n, :p, :l, :at)
        """), {"b": batch_id, "u": user_id, "n": len(member["rows"]), "p": page_id, "l": line,
               "at": created_at})


def _step_identities(conn: Connection) -> None:
    # Leave the old small-number namespace behind, including URLs for deleted rows.
    tables = ("batches", "pages", "extraction_runs", "exports", "field_candidates")
    floor = max([1_000_000_000] + [
        conn.scalar(text(f"SELECT max(id) FROM {table}")) or 0 for table in tables])
    conn.execute(text("INSERT INTO identity_counter (key, last_id) VALUES ('workbench', :floor) "
                      "ON CONFLICT(key) DO UPDATE SET last_id=max(last_id, excluded.last_id)"),
                 {"floor": floor})


def _step_batch_constraints(conn: Connection) -> None:
    # A foreign key on each column alone cannot enforce a shared parent.
    page = "(SELECT batch_id FROM pages WHERE id=NEW.page_id)"
    run = "(SELECT batch_id FROM extraction_runs WHERE id=NEW.run_id)"
    checks = {
        "field_candidates": ("page_id, run_id", f"{page} != {run}"),
        "review_leases": ("batch_id, page_id, run_id", f"{page} != NEW.batch_id OR {run} != NEW.batch_id"),
        "batches": ("review_run_id", "(SELECT batch_id FROM extraction_runs WHERE id=NEW.review_run_id) != NEW.id"),
        "batch_members": ("batch_id, last_page_id", "(SELECT batch_id FROM pages WHERE id=NEW.last_page_id) != NEW.batch_id"),
    }
    if conn.dialect.name == "postgresql":
        from .postgres import reject
        for table, (columns, mismatch) in checks.items():
            reject(conn, table, f"INSERT OR UPDATE OF {columns}", mismatch, "cross-batch reference")
        for table in ("pages", "extraction_runs"):
            reject(conn, table, "UPDATE OF batch_id", "NEW.batch_id != OLD.batch_id", "immutable batch owner")
        return
    for table, (columns, mismatch) in checks.items():
        for action, verb in (("insert", "INSERT"), ("update", f"UPDATE OF {columns}")):
            conn.exec_driver_sql(
                f"CREATE TRIGGER IF NOT EXISTS {table}_scope_{action} BEFORE {verb} ON {table} "
                f"WHEN {mismatch} BEGIN SELECT RAISE(ABORT, 'cross-batch reference'); END")
    for table in ("pages", "extraction_runs"):
        conn.exec_driver_sql(
            f"CREATE TRIGGER IF NOT EXISTS {table}_owner BEFORE UPDATE OF batch_id ON {table} "
            "WHEN NEW.batch_id != OLD.batch_id BEGIN SELECT RAISE(ABORT, 'immutable batch owner'); END")


def _step_record_types(conn: Connection) -> None:
    """Every batch before this step is a U.S. census batch, which is what the default says."""
    _add_column(conn, "batches", "record_type", "VARCHAR(80) NOT NULL DEFAULT 'U.S. census'")
    _add_column(conn, "batches", "period", "VARCHAR(40)")
    _add_column(conn, "batches", "columns", "JSON")


STEPS: list[tuple[str, Callable[[Connection], None]]] = [
    ("0001_shared_workspace_columns", _step_feature_columns),
    ("0002_unique_indexes", _step_unique_indexes),
    ("0003_audit_events_append_only", _step_audit_append_only),
    ("0004_decision_versions", _step_decision_versions),
    ("0005_review_run_backfill", _step_review_run_backfill),
    ("0006_batch_members_backfill", _step_batch_members_backfill),
    ("0007_persistent_identities", _step_identities),
    ("0008_batch_constraints", _step_batch_constraints),
    ("0009_record_types", _step_record_types),
]
HEAD = STEPS[-1][0]

_CREATE_LEDGER = ("CREATE TABLE IF NOT EXISTS schema_migrations "
                  "(id VARCHAR(80) PRIMARY KEY, applied_at TIMESTAMP NOT NULL)")


def migrate(engine: Engine) -> list[str]:
    """Create missing tables and apply pending steps in order; return the step ids applied.

    Runs as one transaction holding the write lock, so a concurrent starter waits and
    then finds nothing left to do.
    """
    install_sqlite_hooks(engine)
    applied_now: list[str] = []
    with engine.connect() as conn:
        conn = conn.execution_options(**{WRITE_TX_OPTION: True})
        with conn.begin():
            conn.exec_driver_sql(_CREATE_LEDGER)
            Base.metadata.create_all(conn)
            done = set(conn.execute(text("SELECT id FROM schema_migrations")).scalars())
            for step_id, step in STEPS:
                if step_id in done:
                    continue
                step(conn)
                conn.execute(text("INSERT INTO schema_migrations (id, applied_at) VALUES (:id, :at)"),
                             {"id": step_id, "at": datetime.now(timezone.utc).isoformat()})
                applied_now.append(step_id)
    return applied_now


def is_at_head(engine: Engine) -> bool:
    with engine.connect() as conn:
        if conn.dialect.name == "postgresql":
            from .postgres import revision
            from alembic.runtime.migration import MigrationContext
            return MigrationContext.configure(conn).get_current_revision() == revision
        if "schema_migrations" not in inspect(conn).get_table_names():
            return False
        return conn.execute(text("SELECT 1 FROM schema_migrations WHERE id = :id"), {"id": HEAD}).first() is not None


def wait_for_head(engine: Engine, *, poll_seconds: float = 2.0, timeout: float | None = None,
                  log: Callable[[str], None] = print) -> None:
    """Block until the web app has applied every migration step (the worker never migrates)."""
    started = time.monotonic()
    announced = False
    while not is_at_head(engine):
        if timeout is not None and time.monotonic() - started > timeout:
            raise TimeoutError(f"Schema migration {HEAD} was not applied within {timeout} s")
        if not announced:
            log(f"Waiting for the web app to apply schema migrations (head {HEAD})...")
            announced = True
        time.sleep(poll_seconds)
