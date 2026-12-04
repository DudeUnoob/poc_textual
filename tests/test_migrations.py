"""Schema migrations upgrade a pre-feature database once, in order, without changing review data."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import MetaData, Table, create_engine, insert, inspect, select, text
from sqlalchemy.orm import Session, selectinload

NEW_TABLES = {"review_leases", "batch_members", "audit_events"}
NEW_COLUMNS = {
    ("field_candidates", "version"), ("review_decisions", "based_on_version"),
    ("review_decisions", "submission_id"), ("batches", "uploaded_by"), ("batches", "review_run_id"),
    ("batches", "manifest_unlocked"), ("users", "role"), ("users", "must_change_password"),
}


def _pre_feature_database(path):
    """A SQLite file with the schema as it was before the shared workspace (no new tables/columns)."""
    from workbench.db import Base
    engine = create_engine(f"sqlite:///{path}")
    old = MetaData()
    for table in Base.metadata.sorted_tables:
        if table.name in NEW_TABLES:
            continue
        Table(table.name, old, *[column._copy() for column in table.columns
                                 if (table.name, column.name) not in NEW_COLUMNS])
    old.create_all(engine)
    t = old.tables
    with engine.begin() as conn:
        conn.execute(insert(t["users"]), [
            {"id": 1, "email": "alice@utexas.edu", "password_hash": "x", "active": True, "session_version": 0},
            {"id": 2, "email": "bob@utexas.edu", "password_hash": "x", "active": True, "session_version": 0},
        ])
        conn.execute(insert(t["batches"]), [
            {"id": 1, "name": "Reviewed", "county": "Bastrop", "state": "Texas", "census_year": 1950,
             "enumeration_district": "11-2A"},
            {"id": 2, "name": "Empty", "county": "Bastrop", "state": "Texas", "census_year": 1950,
             "enumeration_district": "11-2B"},
        ])
        conn.execute(insert(t["pages"]), [{"id": 1, "batch_id": 1, "original_filename": "p.jpg",
                                           "stored_path": "/tmp/p.jpg", "sha256": "a", "page_number": 1,
                                           "kind": "census", "metadata_confirmed": True}])
        conn.execute(insert(t["extraction_runs"]), [
            {"id": 1, "batch_id": 1, "status": "completed", "model": "m", "prompt_version": "v",
             "config": {"comparison_only": False}},
            {"id": 2, "batch_id": 1, "status": "completed", "model": "m2", "prompt_version": "v",
             "config": {"comparison_only": True}},
        ])
        common = {"page_id": 1, "line_number": 1, "model_confidence": "low", "source_pass": "t",
                  "row_legibility": "partial", "has_conflict": False, "reasons": [], "validation_warnings": [],
                  "evidence": {}, "priority": 4, "auto_accepted": False, "qc_sampled": False}
        conn.execute(insert(t["field_candidates"]), [
            {**common, "id": 1, "run_id": 1, "field_name": "Surname", "normalized_value": "Lewis", "status": "corrected"},
            {**common, "id": 2, "run_id": 1, "field_name": "Given Name", "normalized_value": "Jasper", "status": "confirmed"},
            {**common, "id": 3, "run_id": 2, "field_name": "Surname", "normalized_value": "Lewes", "status": "review_required"},
        ])
        conn.execute(insert(t["review_decisions"]), [
            {"id": 1, "candidate_id": 1, "reviewer": "alice@utexas.edu", "action": "corrected",
             "previous_value": "Lewis", "value": "Louis", "created_at": datetime(2026, 11, 1, 10)},
            {"id": 2, "candidate_id": 2, "reviewer": "alice@utexas.edu", "action": "confirmed",
             "previous_value": "Jasper", "value": "Jasper", "created_at": datetime(2026, 11, 1, 10)},
            {"id": 3, "candidate_id": 1, "reviewer": "bob@utexas.edu", "action": "corrected",
             "previous_value": "Lewis", "value": "Lewes", "created_at": datetime(2026, 11, 2, 9)},
        ])
    return engine


def test_pre_feature_database_upgrades_once_and_keeps_review_data(tmp_path):
    from workbench.db import BatchMember, FieldCandidate
    from workbench.migrations import HEAD, STEPS, is_at_head, migrate
    from workbench.workspace import _canonical_value
    engine = _pre_feature_database(tmp_path / "old.db")
    assert not is_at_head(engine)

    assert migrate(engine) == [step_id for step_id, _ in STEPS]
    assert is_at_head(engine) and STEPS[-1][0] == HEAD
    assert migrate(engine) == []  # second run is a no-op

    inspector = inspect(engine)
    for table, column in NEW_COLUMNS:
        assert column in {c["name"] for c in inspector.get_columns(table)}, (table, column)
    assert NEW_TABLES <= set(inspector.get_table_names())
    assert "uq_exports_batch_version" in {i["name"] for i in inspector.get_indexes("exports")}

    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM schema_migrations")).scalar() == len(STEPS)
        versions = dict(conn.execute(text("SELECT id, based_on_version FROM review_decisions")).all())
        assert versions == {1: 0, 2: 0, 3: 1}  # id order per candidate (O2)
        assert dict(conn.execute(text("SELECT id, version FROM field_candidates")).all()) == {1: 2, 2: 1, 3: 0}
        # The review-source run, not the newer comparison-only run (D10); no candidates -> NULL.
        assert dict(conn.execute(text("SELECT id, review_run_id FROM batches")).all()) == {1: 1, 2: None}
        assert dict(conn.execute(text("SELECT email, role FROM users")).all()) == {
            "alice@utexas.edu": "reviewer", "bob@utexas.edu": "reviewer"}

    with Session(engine) as session:
        candidates = {c.id: c for c in session.scalars(
            select(FieldCandidate).options(selectinload(FieldCandidate.decisions)))}
        # Canonical values are what created_at order gave before the upgrade.
        assert _canonical_value(candidates[1]) == "Lewes"
        assert _canonical_value(candidates[2]) == "Jasper"
        members = {(m.batch_id, m.user_id): m for m in session.scalars(select(BatchMember))}
        assert set(members) == {(1, 1), (1, 2)}
        assert members[(1, 1)].rows_reviewed == 1 and not members[(1, 1)].uploaded
        assert (members[(1, 2)].last_page_id, members[(1, 2)].last_line) == (1, 1)


def test_app_database_is_at_head_and_init_db_is_repeatable():
    from workbench.db import engine, init_db
    from workbench.migrations import is_at_head, migrate, wait_for_head
    init_db()
    init_db()
    assert is_at_head(engine) and migrate(engine) == []
    wait_for_head(engine, timeout=1)  # returns at once when the head step is recorded


def test_worker_waits_until_the_head_step_is_applied(tmp_path):
    import pytest

    from workbench.migrations import wait_for_head
    engine = _pre_feature_database(tmp_path / "pending.db")
    messages = []
    with pytest.raises(TimeoutError):
        wait_for_head(engine, poll_seconds=0.05, timeout=0.2, log=messages.append)
    assert messages and "Waiting for the web app" in messages[0]
