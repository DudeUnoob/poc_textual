"""Import a stopped Workbench snapshot. Default mode only reads local files.

Run with WORKBENCH_DATABASE_URL, WORKBENCH_S3_BUCKET and WORKBENCH_S3_PREFIX
for --apply SCHEMA or --verify SCHEMA. Bootstrap the dedicated schema first
with python -m workbench.postgres. Keep all writers stopped until verified.
Retrying an interrupted upload needs s3:GetObject for HeadObject on this prefix.
"""
from __future__ import annotations

import argparse
from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
if __package__:
    from scripts.local_snapshot import TREES, check, files, regular
else:
    from local_snapshot import TREES, check, files, regular

ORIGINAL = PurePosixPath("/app/data/workbench")
UNSUPPORTED = {"pending_removals", "layout_sources", "layout_revisions", "form_templates",
               "template_revisions", "form_runs", "form_readings", "form_decisions"}


@dataclass(frozen=True)
class File:
    source: Path | bytes
    digest: str

    def read(self):
        data = self.source if isinstance(self.source, bytes) else self.source.read_bytes()
        check(sha256(data).hexdigest() == self.digest, "Source artifact changed")
        return data


@dataclass
class Snapshot:
    rows: dict[str, list[dict]]
    artifacts: dict[tuple[str, int, str], File]

    def report(self):
        return {"tables": {name: {"count": len(rows), "sha256": fingerprint(rows)}
                           for name, rows in self.rows.items()},
                "artifacts": {f"{kind}/{owner}/{name}": file.digest
                              for (kind, owner, name), file in self.artifacts.items()}}


def fingerprint(rows):
    return sha256(json.dumps(rows, sort_keys=True, default=str, allow_nan=False,
                             separators=(",", ":")).encode()).hexdigest()


def read_rows(conn, table):
    return [dict(row) for row in conn.execute(
        select(table).order_by(*table.primary_key.columns)).mappings()]


def source_rows(root):
    from workbench.db import Base
    from workbench.migrations import STEPS

    database = root / "workbench.db"
    regular(database)
    for suffix in ("-wal", "-journal"):
        sidecar = root / (database.name + suffix)
        regular(sidecar)
        check(not sidecar.exists() or not sidecar.stat().st_size, "Use a consolidated SQLite backup")
    uri = database.as_uri() + "?mode=ro&immutable=1"
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True), poolclass=NullPool)
    with engine.connect() as conn:
        check(conn.exec_driver_sql("PRAGMA integrity_check").all() == [("ok",)], "SQLite integrity failure")
        check(not conn.exec_driver_sql("PRAGMA foreign_key_check").first(), "Broken SQLite references")
        tables = set(inspect(conn).get_table_names())
        expected = set(Base.metadata.tables) - {"artifacts"}
        check(tables - {"artifacts", "schema_migrations"} == expected, "Unsupported SQLite tables")
        check(set(conn.exec_driver_sql("SELECT id FROM schema_migrations").scalars()) ==
              {step for step, _ in STEPS}, "Unsupported SQLite revision")
        rows = {}
        for table in Base.metadata.sorted_tables:
            if table.name not in tables:
                continue
            check({c["name"] for c in inspect(conn).get_columns(table.name)} == set(table.c.keys()),
                  f"Unexpected columns in {table.name}")
            if table.name in UNSUPPORTED | {"artifacts"}:
                check(not conn.execute(select(table).limit(1)).first(), f"Unsupported {table.name}")
            if table.name != "artifacts":
                rows[table.name] = read_rows(conn, table)
        check(rows["batches"] and rows["pages"], "Empty source")
        counter = rows["identity_counter"]
        check(len(counter) == 1 and counter[0]["key"] == "workbench" and
              counter[0]["last_id"] >= 1_000_000_000, "Invalid identity counter")
        return rows


def upgraded(data, run, page, name):
    from workbench import checkpoint

    schema = run.config.get("page_schemas", {}).get(str(page.id))
    payload = json.loads(data)
    if "checkpoint_sha256" in payload:
        payload = checkpoint.decode(data, run, page, schema)
    else:
        identity = checkpoint.identity(run, page)
        legacy = {"batch_id", "page_id", "run_id", "sha256", "source_image", "census_year", "model"}
        check(set(payload) == legacy | {"records", "diagnostics", "field_candidates"} and
              all(payload[k] == identity[k] for k in legacy), "Invalid legacy checkpoint identity")
        payload.update(identity)
    payload["source_image"] = name
    payload["checkpoint_sha256"] = checkpoint._digest(payload)
    result = json.dumps(payload, allow_nan=False).encode()
    checkpoint.decode(result, run, SimpleNamespace(**{**vars(page), "stored_path": name}), schema)
    return result


def preflight(root):
    from workbench import storage

    root = Path(root).resolve(strict=True)
    rows = source_rows(root)
    remaining = set()
    for tree in TREES:
        regular(root / tree)
        remaining.update(files(root / tree))
    artifacts = {}

    def add(kind, owner, name, source, expected=None):
        storage.scope(kind, owner, name)
        key = kind, owner, name
        check(key not in artifacts, "Duplicate artifact")
        if isinstance(source, Path):
            check(source in remaining, f"Missing or reused artifact {key}")
            remaining.remove(source)
            data = source.read_bytes()
        else:
            data = source
        digest = sha256(data).hexdigest()
        check(expected is None or digest == expected, f"Checksum mismatch for {key}")
        artifacts[key] = File(source, digest)
        return data

    batches = {b["id"]: SimpleNamespace(**b) for b in rows["batches"]}
    runs = {r["id"]: SimpleNamespace(**r) for r in rows["extraction_runs"]}
    check(all(r.status == "completed" for r in runs.values()), "Only completed runs supported")
    pages = {}
    for row in rows["pages"]:
        page = SimpleNamespace(**row, batch=batches[row["batch_id"]])
        pages[page.id] = page
        relative = PurePosixPath("storage", f"batch_{page.batch_id}", PurePosixPath(page.stored_path).name)
        check(not page.import_error and page.sha256 and "\\" not in page.stored_path and
              page.stored_path == str(ORIGINAL / relative), "Invalid scan reference")
        row["stored_path"] = f"page_{page.id}.bin"
        add("batch", page.batch_id, row["stored_path"], root / relative, page.sha256)

    pairs = {(c["run_id"], c["page_id"]) for c in rows["field_candidates"]}
    check(pairs == {(r.id, p.id) for r in runs.values() for p in pages.values()
                    if p.batch_id == r.batch_id and p.kind == "census"}, "Incomplete run coverage")
    for rid, pid in sorted(pairs):
        name = f"page_{pid}.json"
        path = root / "runs" / f"run_{rid}" / name
        raw = add("run", rid, f"original_{pid}.json", path)
        add("run", rid, name, upgraded(raw, runs[rid], pages[pid], f"page_{pid}.bin"))

    for export in rows["exports"]:
        relative = PurePosixPath("exports", f"batch_{export['batch_id']}", f"v{export['version']:03d}")
        summary = export["summary"]
        check(export["directory"] == str(ORIGINAL / relative) and summary.get("status") != "writing"
              and "audit.json" in summary.get("files", {}), "Invalid export")
        for name, digest in summary["files"].items():
            check(bool(digest), "Missing export checksum")
            add("export", export["id"], name, root / relative / name, digest)
        export["directory"] = ""
    check(not remaining, f"{len(remaining)} unaccounted source files")
    return Snapshot(rows, artifacts)


def publish(key, file):
    from botocore.exceptions import ClientError
    from workbench import storage
    from workbench.db import Artifact

    kind, owner, name = key
    address = storage.scope(*key) + file.digest[:32]
    args = dict(Bucket=storage.S3_BUCKET, Key=address)
    try:
        response = storage.client().put_object(**args, Body=file.read(), IfNoneMatch="*",
            ChecksumSHA256=b64encode(bytes.fromhex(file.digest)).decode())
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
            raise
        response = storage.client().head_object(**args)
    obj = Artifact(kind=kind, owner=owner, name=name, key=address,
                   version=response.get("VersionId"), sha256=file.digest)
    storage.address(obj)
    return obj


def populate(conn, snapshot):
    from workbench.db import Base, Batch, IdentityCounter
    from workbench.postgres import reseed

    for table in Base.metadata.sorted_tables:
        rows = snapshot.rows.get(table.name)
        if not rows:
            continue
        if table.name == "identity_counter":
            conn.execute(table.update().where(IdentityCounter.key == "workbench").values(**rows[0]))
            continue
        if table.name == "batches":
            rows = [dict(row, review_run_id=None) for row in rows]
        for i in range(0, len(rows), 500):
            conn.execute(table.insert(), rows[i:i+500])
    for row in snapshot.rows["batches"]:
        if row["review_run_id"] is not None:
            conn.execute(Batch.__table__.update().where(Batch.id == row["id"])
                         .values(review_run_id=row["review_run_id"]))
    reseed(conn)


def migrate(snapshot, engine, schema, *, verify=False):
    from workbench import storage
    from workbench.db import Artifact, Base, IdentityCounter
    from workbench.postgres import revision

    check(engine.dialect.name == "postgresql" and storage.CLOUD, "Cloud configuration required")
    check(schema and schema != "public" and not schema.startswith("pg_"), "Dedicated schema required")
    with engine.begin() as conn:
        check(conn.exec_driver_sql("SELECT current_schema()").scalar() == schema, "Wrong target schema")
        conn.exec_driver_sql("SELECT set_config('search_path', quote_ident(%s), true)", (schema,))
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(643859)")
        tables = Base.metadata.tables
        inspector = inspect(conn)
        check(set(inspector.get_table_names(schema=schema)) == set(tables) | {"alembic_version"},
              "Unexpected target tables")
        conn.exec_driver_sql("LOCK TABLE " + ", ".join(tables) + " IN SHARE ROW EXCLUSIVE MODE")
        for name, table in tables.items():
            check({c["name"] for c in inspector.get_columns(name, schema=schema)} == set(table.c.keys()),
                  f"Unexpected target columns in {name}")
        check(conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalars().all() == [revision],
              "Wrong target revision")
        empty = all(conn.execute(select(table).limit(1)).first() is None
                    for name, table in tables.items() if name != "identity_counter")
        if empty and not verify:
            check(read_rows(conn, IdentityCounter.__table__) == [{"key": "workbench", "last_id": 1_000_000_000}],
                  "Target counter already used")
            populate(conn, snapshot)
        for name, rows in snapshot.rows.items():
            check(fingerprint(read_rows(conn, tables[name])) == fingerprint(rows), f"Row mismatch in {name}")
        storage.check()
        with Session(conn) as session:
            if empty and not verify:
                for key, file in snapshot.artifacts.items():
                    session.add(publish(key, file))
                session.flush()
            refs = {(a.kind, a.owner, a.name): a for a in session.scalars(select(Artifact))}
            check(refs.keys() == snapshot.artifacts.keys(), "Artifact set mismatch")
            for key, file in snapshot.artifacts.items():
                check(refs[key].key == storage.scope(*key) + file.digest[:32], "Unexpected object key")
                storage.read(session, *key, digest=file.digest)
            session.commit()
    return "imported" if empty else "verified"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--apply", metavar="SCHEMA")
    modes.add_argument("--verify", metavar="SCHEMA")
    args = parser.parse_args()
    with TemporaryDirectory() as scratch:
        # The runtime creates its data directory on import. Never point it at the snapshot.
        os.environ["WORKBENCH_DATA_DIR"] = scratch
        if not (args.apply or args.verify):
            for key in ("WORKBENCH_DATABASE_URL", "WORKBENCH_S3_BUCKET", "WORKBENCH_S3_PREFIX"):
                os.environ.pop(key, None)
        snapshot = preflight(args.root)
        report = snapshot.report()
        status = "preflight"
        if args.apply or args.verify:
            from workbench.db import engine
            status = migrate(snapshot, engine, args.apply or args.verify, verify=bool(args.verify))
        print(json.dumps({"status": status, **report}, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Database driver errors can embed entire rows, including password hashes.
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        sys.exit(f"Migration failed: {reason}")
