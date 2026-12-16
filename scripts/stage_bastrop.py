"""Copy only the verified Bastrop sample and rehearse a provider-free restore."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory

from sqlalchemy import DateTime, create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
SOURCE = ROOT / "outputs/row-preview/workbench"
BATCH, PAGE, PIN, PEER = 1000006889, 1000006890, 1000006891, 1000007162
SCAN = "e0db4985596c33d4a72f33d893774aa2a3521b9cc504131d4561c944f5b54fab"
EVIDENCE = {
    PIN: "db11e2afbda51891e4b565394675e177f0dc7de6a92b38971a0f1820aa2b7f5b",
    PEER: "15a52d4a68b4b0d9e376e2c069c0a15be1d90f655c4e136fd3de239823e8d795",
}
PREFIX = f"bastrop-1950/{BATCH}"
STAGE, RESTORE = f"staging_{BATCH}", f"restore_{BATCH}"
IDENTITY = ("Lewis", "Jasper H")
NAMES = ("Surname", "Given Name")


class Refused(Exception):
    pass


def require(ok, message):
    if not ok:
        raise Refused(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      default=datetime.isoformat).encode()


def rows(conn, table, *filters):
    query = select(table).where(*filters).order_by(*table.primary_key.columns)
    return [dict(row) for row in conn.execute(query).mappings()]


def preflight(source):
    from compare import load_ground_truth, reference_page
    from workbench.db import (Batch, BatchMember, Export, ExtractionRun, FieldCandidate,
                              LayoutSource, Page, ReviewDecision, User)

    path = source / "workbench.db"
    require(path.is_file() and not path.is_symlink(), "Invalid source database")
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))
    with engine.connect() as c:
        c.exec_driver_sql("BEGIN")
        batch, = rows(c, Batch.__table__, Batch.id == BATCH)
        page, = rows(c, Page.__table__, Page.batch_id == BATCH)
        runs = rows(c, ExtractionRun.__table__, ExtractionRun.batch_id == BATCH)
        member, = rows(c, BatchMember.__table__, BatchMember.batch_id == BATCH)
        require((batch["county"], batch["state"], batch["census_year"], batch["enumeration_district"],
                 batch["review_run_id"], page["id"], page["page_number"]) ==
                ("Bastrop", "Texas", 1950, "11-2A", PIN, PAGE, 1), "Unexpected batch or page")
        require(member["user_id"] == batch["uploaded_by"] == 1 and member["uploaded"]
                and c.scalar(select(User.id).where(User.id == 1)) == 1, "Invalid uploader")
        require([r["id"] for r in runs] == [PIN, PEER] and all(r["status"] == "completed" for r in runs),
                "Unexpected runs")
        fields = rows(c, FieldCandidate.__table__, (FieldCandidate.page_id == PAGE) |
                      FieldCandidate.run_id.in_(EVIDENCE))
        require(len(fields) == 540 and all(f["page_id"] == PAGE and f["run_id"] in EVIDENCE
                                           for f in fields), "Cross-batch or missing candidates")
        for model, condition in (
            (ReviewDecision, ReviewDecision.candidate_id.in_([f["id"] for f in fields])),
            (Export, Export.batch_id == BATCH), (LayoutSource, LayoutSource.page_id == PAGE),
        ):
            require(not rows(c, model.__table__, condition), "Unexpected " + model.__tablename__)
    engine.dispose()
    scan = source / "storage" / f"batch_{BATCH}" / "0001_page-02.png"
    require(Path(page["stored_path"]) == scan and scan.resolve() == scan and not scan.is_symlink(),
            "Scan ownership mismatch")
    objects = {"scan.png": scan.read_bytes()}
    require(page["sha256"] == sha(objects["scan.png"]) == SCAN, "Scan hash mismatch")
    page["stored_path"] = f"{PREFIX}/{SCAN}/scan.png"
    user = dict(id=1, email="disabled@example.invalid", password_hash="!", active=False,
                session_version=0, role="reviewer", must_change_password=False, created_at=batch["created_at"])
    data = dict(users=[user], batches=[batch], pages=[page], batch_members=[member],
                extraction_runs=runs, field_candidates=fields, review_decisions=[], exports=[])
    require(sha(encode(data)) == "2e2403efb2d2bd215933b2e90f36b4522eca94e9510fe60c1ee25630e227f454", "Source rows differ from verified sample")
    frame = load_ground_truth(ROOT / "data/ground_truth/Bastrop County 1950 Clean.xlsx", "Bastrop 11-2A")
    first = reference_page(frame, 1, 1950, fields=NAMES)[0][0]
    require(first["Line Number"] == 1 and tuple(first[k] for k in NAMES) == IDENTITY, "Clean identity mismatch")
    for run in runs:
        rid = run["id"]
        directory = source / "runs" / f"run_{rid}"
        require(not directory.exists(), "Unexpected worker output")
        candidates = [f for f in fields if f["run_id"] == rid]
        require(len(candidates) == 270, "Field count mismatch")
        if rid == PIN:
            line = {f["field_name"]: f for f in candidates if f["line_number"] == 1}
            for key in ("raw_value", "normalized_value"):
                require(tuple(line[k][key] for k in NAMES) == IDENTITY, "Stored identity mismatch")
        raw, = [p.read_bytes() for p in (ROOT / "results/portkey_1950_confidence").glob("?" * 64 + ".json")
                if sha(p.read_bytes()) == EVIDENCE[rid]]
        evidence = json.loads(raw)
        require(evidence["image_sha256"] == SCAN and evidence["model"] == run["model"]
                and sha(raw) == EVIDENCE[rid], "Historical model evidence mismatch")
        records = {r["Line Number"]: r for r in evidence["raw_records"]}
        require(all(records[f["line_number"]][f["field_name"]] == f["raw_value"] for f in candidates),
                "Historical readings differ")
        objects[f"historical-{rid}.json"] = raw
    return data, objects


def snapshot(c):
    from workbench.db import Base
    return {name: rows(c, Base.metadata.tables[name]) for name in (
        "users", "batches", "pages", "batch_members", "extraction_runs", "field_candidates",
        "review_decisions", "exports")}


def populate(c, data):
    from workbench.db import Base, Batch
    for table in Base.metadata.sorted_tables:
        values = data.get(table.name)
        if values:
            if table.name == "batches":
                values = [dict(values[0], review_run_id=None)]
            c.execute(table.insert(), values)
    c.execute(Batch.__table__.update().where(Batch.id == BATCH).values(review_run_id=PIN))
    require(encode(snapshot(c)) == encode(data), "Database round-trip mismatch")


def decode_backup(raw):
    from workbench.db import Base
    data = json.loads(raw)
    for name, records in data.items():
        for col in Base.metadata.tables[name].columns:
            if isinstance(col.type, DateTime):
                for record in records:
                    if record[col.name] is not None:
                        record[col.name] = datetime.fromisoformat(record[col.name])
    return data


def make_checkpoints(session, objects, tmp):
    from workbench import checkpoint
    from workbench.db import ExtractionRun, FieldCandidate, Page
    page = session.get(Page, PAGE)
    for rid in EVIDENCE:
        run = session.get(ExtractionRun, rid)
        records, cells = {}, []
        for f in session.scalars(select(FieldCandidate).where(FieldCandidate.run_id == rid)
                                 .order_by(FieldCandidate.id)):
            records.setdefault(f.line_number, {"Line Number": f.line_number})[f.field_name] = f.normalized_value
            cell = {k: getattr(f, k) for k in ("line_number", "raw_value", "normalized_value",
                    "model_confidence", "source_pass", "row_legibility", "has_conflict", "reasons",
                    "validation_warnings", "evidence", "priority")}
            cells.append(dict(cell, field=f.field_name, conflict=f.has_conflict))
        path = tmp / f"reconstructed-{rid}.json"
        checkpoint.save(path, {**checkpoint.identity(run, page), "records": list(records.values()),
                        "diagnostics": {"image_sha256": SCAN, "reconstructed": True,
                                        "historical_sha256": EVIDENCE[rid]}, "field_candidates": cells},
                        run, page, None)
        objects[path.name] = path.read_bytes()


def exercise(c, objects, tmp):
    from workbench import coverage, services, workspace
    from workbench.db import Batch, Export, User
    with Session(c, expire_on_commit=False, join_transaction_mode="create_savepoint") as s:
        make_checkpoints(s, objects, tmp)
        user = s.get(User, 1)
        row = workspace.read_row(s, batch_id=BATCH, page_id=PAGE, line=1)
        form = workspace.RowSubmission(PIN, PAGE, 1, "staging", workspace.new_submission_id(),
                                       [workspace.FieldSubmission(f.candidate_id, 0) for f in row.fields],
                                       rationale="Staging rehearsal only")
        s.commit()
        require(isinstance(workspace.save_row(s, form=form, user=user), workspace.Saved), "Save failed")
        batch = s.get(Batch, BATCH)
        target = tmp / "draft"
        target.mkdir()
        summary = services._write_export_files(s, batch, 1, target, workspace._canonical_value,
                                               coverage.report(s, batch), None)
        summary["files"] = {}
        for path in target.iterdir():
            objects["draft/" + path.name] = path.read_bytes()
            summary["files"][path.name] = sha(objects["draft/" + path.name])
        s.add(Export(id=1, batch_id=BATCH, version=1, directory=PREFIX + "/draft", summary=summary))
        s.commit()
    objects["backup.json"] = encode(snapshot(c))


def verify(c, objects, tmp):
    from PIL import Image
    from workbench import checkpoint, workspace
    from workbench.db import Export, ExtractionRun, Page
    require(encode(snapshot(c)) == objects["backup.json"], "Restored database drift")
    with Session(c, join_transaction_mode="create_savepoint") as s:
        row = workspace.read_row(s, batch_id=BATCH, page_id=PAGE, line=1)
        require(len(row.fields) == 9 and all(f.status == "confirmed" and len(f.history) == 1
                                            for f in row.fields), "Review history mismatch")
        page = s.get(Page, PAGE)
        require(page.stored_path == f"{PREFIX}/{SCAN}/scan.png" and
                sha(objects["scan.png"]) == page.sha256 == SCAN, "Restored scan mismatch")
        with Image.open(BytesIO(objects["scan.png"])) as image:
            image.load()
            require(image.format == "PNG", "Unexpected scan format")
        for rid in EVIDENCE:
            path = tmp / f"reconstructed-{rid}.json"
            path.write_bytes(objects[path.name])
            payload = checkpoint.load(path, s.get(ExtractionRun, rid), page, None)
            require(payload["diagnostics"]["reconstructed"] and len(payload["field_candidates"]) == 270
                    and sha(objects[f"historical-{rid}.json"]) == EVIDENCE[rid], "Checkpoint mismatch")
        summary = s.get(Export, 1).summary
        require(summary["status"] == "draft" and all(sha(objects["draft/" + name]) == digest
                for name, digest in summary["files"].items()), "Draft file mismatch")
        draft = json.loads(objects["draft/draft_records.json"])
        require(len(draft) == 30 and tuple(draft[0][k] for k in NAMES) == IDENTITY, "Draft identity mismatch")


def offline(data, objects, tmp):
    from workbench.db import Base
    for restoring in (False, True):
        with create_engine("sqlite://").begin() as c:
            c.exec_driver_sql("PRAGMA foreign_keys=ON")
            c.exec_driver_sql("BEGIN")
            Base.metadata.create_all(c)
            if restoring:
                populate(c, decode_backup(objects["backup.json"]))
                verify(c, objects, tmp)
            else:
                populate(c, data)
                exercise(c, objects, tmp)


def staging_name(name):
    parts = re.split(r"[-_.]", name or "")
    return "staging" in parts and not {"prod", "production"}.intersection(parts)


class VersionedStore:
    def __init__(self, bucket):
        import boto3
        self.bucket = bucket
        self.client = boto3.Session(region_name=os.getenv("AWS_REGION")).client(
            "s3", endpoint_url=os.getenv("AWS_ENDPOINT_URL_S3"))
        require(self.client.get_bucket_versioning(Bucket=bucket).get("Status") == "Enabled",
                "S3 versioning required")

    def read(self, ref):
        key, version = ref["key"], ref["version"]
        require(key.startswith(PREFIX + "/") and version and version != "null", "Invalid object reference")
        result = self.client.get_object(Bucket=self.bucket, Key=key, VersionId=version)
        data = result["Body"].read()
        require(result.get("VersionId") == version and sha(data) == ref["sha256"], "Object drift")
        return data

    def put(self, name, data):
        from botocore.exceptions import ClientError
        digest = sha(data)
        key = f"{PREFIX}/{digest}/{name}"
        try:
            result = self.client.put_object(Bucket=self.bucket, Key=key, Body=data, IfNoneMatch="*")
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
            result = self.client.head_object(Bucket=self.bucket, Key=key)
        ref = dict(key=key, version=result.get("VersionId"), sha256=digest)
        require(self.read(ref) == data, "Upload verification failed")
        return ref


def activate(c, schema):
    from workbench.db import Base
    exists = c.exec_driver_sql(f"SELECT to_regnamespace('{schema}') IS NOT NULL").scalar_one()
    if not exists:
        c.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    c.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
    require(c.exec_driver_sql("SELECT current_schema()").scalar_one() == schema, "Schema isolation failed")
    if not exists:
        Base.metadata.create_all(c, checkfirst=False)
    return exists


def stage(url, bucket, data, objects, tmp):
    engine = create_engine(url, hide_parameters=True)
    with engine.begin() as c:
        require(c.exec_driver_sql("SELECT current_database()").scalar_one() == url.database,
                "Connected database differs")
        c.exec_driver_sql(f"SELECT pg_advisory_xact_lock({BATCH})")
        store = VersionedStore(bucket)
        source_hash = sha(encode(data))
        objects["source.json"] = encode(data)
        existing = activate(c, STAGE)
        if existing:
            require(encode(snapshot(c)) == encode(data), "Staging rows drifted")
            ref = json.loads(c.exec_driver_sql("SELECT ref FROM rehearsal_manifest").scalar_one())
        else:
            populate(c, data)
            scratch = c.begin_nested()
            exercise(c, objects, tmp)
            scratch.rollback()
            require(encode(snapshot(c)) == encode(data), "Scratch changes leaked")
            manifest = dict(bucket=bucket, batch=BATCH, source_sha256=source_hash,
                            objects={name: store.put(name, raw) for name, raw in objects.items()})
            ref = store.put("manifest.json", encode(manifest))
            c.exec_driver_sql("CREATE TABLE rehearsal_manifest (ref text NOT NULL)")
            c.exec_driver_sql("INSERT INTO rehearsal_manifest VALUES (%s)", (encode(ref).decode(),))
        manifest = json.loads(store.read(ref))
        require(manifest["bucket"] == bucket and manifest["source_sha256"] == source_hash and
                manifest["batch"] == BATCH, "Manifest does not belong to this source")
        restored = {name: store.read(item) for name, item in manifest["objects"].items()}
        require(all(restored[k] == v for k, v in objects.items()), "Source object drift")
        if not activate(c, RESTORE):
            populate(c, decode_backup(restored["backup.json"]))
        verify(c, restored, tmp)
    return dict(manifest=ref, bucket=bucket, schemas=[STAGE, RESTORE], reused=existing,
                versioned_objects=len(restored) + 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "Online mode requires STAGING_DATABASE_URL (postgresql+psycopg), boto3, psycopg, "
        "and a versioned S3 bucket. Both names must contain a separate staging token. "
        "Uses AWS_PROFILE, AWS_REGION and optional AWS_ENDPOINT_URL_S3."))
    parser.add_argument("--source", type=Path, default=SOURCE, help="Workbench directory (default %(default)s)")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="Use only disposable in-memory SQLite databases")
    mode.add_argument("--bucket", help="Run in staging and verify the independent restore")
    args = parser.parse_args()
    if not args.dry_run:
        require(staging_name(args.bucket), "Expected a staging bucket")
        url = make_url(os.environ.get("STAGING_DATABASE_URL", ""))
        require(url.drivername == "postgresql+psycopg" and staging_name(url.database)
                and not ({"dbname", "database", "service", "options"} & set(url.query)),
                "Expected a staging PostgreSQL database")
    with TemporaryDirectory() as directory:
        os.environ["WORKBENCH_DATA_DIR"] = directory
        os.environ["WORKBENCH_DATABASE_URL"] = "sqlite://"
        os.environ.pop("WORKBENCH_S3_BUCKET", None)
        os.environ.pop("WORKBENCH_S3_PREFIX", None)
        data, objects = preflight(args.source.resolve())
        if args.dry_run:
            offline(data, objects, Path(directory))
            receipt = dict(mode="offline")
        else:
            receipt = stage(url, args.bucket, data, objects, Path(directory))
            receipt["mode"] = "staging"
        print(json.dumps(dict(receipt, batch=BATCH, page=PAGE, runs=len(data["extraction_runs"]),
                              fields=len(data["field_candidates"]), scan_sha256=SCAN, identity_match=True,
                              historical_files=2, reconstructed_checkpoints=2, restored_decisions=9,
                              draft_rows=30, restore_verified=True)))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        import traceback
        where = traceback.extract_tb(exc.__traceback__)
        line = next((frame.lineno for frame in reversed(where) if frame.filename == __file__), None)
        print(json.dumps({"error": str(exc) if isinstance(exc, Refused) else type(exc).__name__,
                          "line": line}), file=sys.stderr)
        sys.exit(1)
