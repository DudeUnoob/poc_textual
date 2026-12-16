import base64
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import migrate_workbench as migration
from workbench import checkpoint, storage
from workbench.db import (AuditEvent, Batch, Export, ExtractionRun, FieldCandidate,
                          Page, ReviewDecision, User)
from workbench.migrations import migrate


@pytest.fixture
def snapshot(tmp_path):
    engine = create_engine("sqlite:///" + (tmp_path / "workbench.db").as_posix())
    migrate(engine)
    scan = tmp_path / "storage/batch_2/scan.jpg"
    saved = tmp_path / "runs/run_4/page_3.json"
    export = tmp_path / "exports/batch_2/v001"
    for folder in (scan.parent, saved.parent, export):
        folder.mkdir(parents=True)
    scan.write_bytes(b"scan")
    (export / "audit.json").write_bytes(b"{}")
    with Session(engine) as s, s.begin():
        s.add(User(id=1, email="example@example.com", password_hash="hash", role="admin"))
        s.flush()
        batch = Batch(id=2, name="Example", county="Bastrop", state="TX", census_year=1950,
                      enumeration_district="demo", uploaded_by=1)
        s.add(batch)
        s.flush()
        page = Page(id=3, batch_id=2, original_filename="scan.jpg", page_number=1,
                    stored_path="/app/data/workbench/storage/batch_2/scan.jpg",
                    sha256=sha256(b"scan").hexdigest())
        run = ExtractionRun(id=4, batch_id=2, model="fixture", status="completed")
        s.add_all([page, run])
        s.flush()
        batch.review_run_id = 4
        cell = dict(line_number=1, field="Surname", normalized_value="Lewis")
        saved.write_text(json.dumps(dict(batch_id=2, page_id=3, run_id=4, model="fixture",
            sha256=page.sha256, source_image=page.stored_path, census_year=1950,
            records=[{"Line Number": 1, "Surname": "Lewis"}], diagnostics={}, field_candidates=[cell])))
        s.add(FieldCandidate(id=5, page_id=3, run_id=4, line_number=1, field_name="Surname",
            normalized_value="Lewis", model_confidence="high", source_pass="test",
            row_legibility="clear", version=1, status="confirmed"))
        s.flush()
        s.add(ReviewDecision(id=6, candidate_id=5, reviewer="example", action="confirmed", value="Lewis"))
        s.add(AuditEvent(id=8, actor_id=1, action="fixture", target="batch:2", after={"id": 2}))
        s.add(Export(id=7, batch_id=2, version=1, directory="/app/data/workbench/exports/batch_2/v001",
                     summary={"status": "draft", "files": {"audit.json": sha256(b"{}").hexdigest()}}))
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE artifacts")
        conn.exec_driver_sql("UPDATE identity_counter SET last_id=1000000200")
    engine.dispose()
    return tmp_path


def test_cli_read_only(snapshot):
    before = migration.files(snapshot)
    original = {p: p.read_bytes() for p in before}
    result = subprocess.run([sys.executable, migration.__file__, "--root", snapshot],
        env={**os.environ, "WORKBENCH_DATABASE_URL": "invalid", "WORKBENCH_DATA_DIR": str(snapshot)},
        capture_output=True, check=True)
    report = json.loads(result.stdout)
    assert report["status"] == "preflight"
    assert report["tables"]["review_decisions"]["count"] == 1
    assert len(report["artifacts"]) == 4
    assert {p: p.read_bytes() for p in migration.files(snapshot)} == original


@pytest.mark.parametrize("problem", ["identity", "scan", "extra", "wal", "pending", "running", "path"])
def test_refuse_unsupported(snapshot, problem):
    if problem == "identity":
        path = snapshot / "runs/run_4/page_3.json"
        path.write_text(json.dumps(dict(json.loads(path.read_bytes()), page_id=99)))
    elif problem == "scan":
        (snapshot / "storage/batch_2/scan.jpg").write_bytes(b"changed")
    elif problem == "extra":
        (snapshot / "exports/extra").touch()
    elif problem == "wal":
        (snapshot / "workbench.db-wal").write_bytes(b"unmerged")
    else:
        engine = create_engine("sqlite:///" + (snapshot / "workbench.db").as_posix())
        with engine.begin() as conn:
            conn.exec_driver_sql({
                "running": "UPDATE extraction_runs SET status='running'",
                "pending": "INSERT INTO pending_removals(kind, object_id) VALUES ('batch', 10)",
                "path": "UPDATE pages SET stored_path='/elsewhere/scan.jpg'",
            }[problem])
        engine.dispose()
    with pytest.raises(ValueError):
        migration.preflight(snapshot)


class Bucket:
    def __init__(self):
        self.objects = {}
        self.interrupt = True

    def get_bucket_versioning(self, **kwargs):
        return {"Status": "Enabled"}

    def put_object(self, *, Key, Body, IfNoneMatch, ChecksumSHA256, Bucket):
        from botocore.exceptions import ClientError
        assert IfNoneMatch == "*" and Key.startswith("trial/")
        assert base64.b64decode(ChecksumSHA256) == sha256(Body).digest()
        if Key in self.objects:
            raise ClientError({"ResponseMetadata": {"HTTPStatusCode": 412}}, "PutObject")
        self.objects[Key] = Body
        if self.interrupt:
            self.interrupt = False
            raise OSError("lost reply")
        return {"VersionId": "v1"}

    def head_object(self, *, Key, Bucket):
        assert Key in self.objects
        return {"VersionId": "v1"}

    def get_object(self, *, Key, Bucket, VersionId):
        assert VersionId == "v1"
        return {"VersionId": "v1", "Body": BytesIO(self.objects[Key])}


@pytest.fixture
def destination(monkeypatch):
    url = os.getenv("WORKBENCH_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Set WORKBENCH_TEST_POSTGRES_URL to a disposable PostgreSQL database")
    from workbench.postgres import upgrade
    schema = "migration_" + uuid4().hex
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    with engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
    try:
        upgrade(engine)
        bucket = Bucket()
        monkeypatch.setattr(storage, "CLOUD", True)
        monkeypatch.setattr(storage, "S3_PREFIX", "trial")
        monkeypatch.setattr(storage, "client", lambda: bucket)
        yield engine, schema, bucket
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        engine.dispose()


def test_rehearsal(snapshot, destination):
    engine, schema, bucket = destination
    plan = migration.preflight(snapshot)
    with pytest.raises(ValueError):
        migration.migrate(plan, engine, "public")
    with pytest.raises(ValueError):
        migration.migrate(plan, engine, schema, verify=True)
    with pytest.raises(OSError):
        migration.migrate(plan, engine, schema)
    with Session(engine) as s:
        assert s.scalar(select(User)) is None
    assert migration.migrate(plan, engine, schema) == "imported"
    assert migration.migrate(plan, engine, schema) == "verified"
    assert migration.migrate(plan, engine, schema, verify=True) == "verified"
    assert len(bucket.objects) == 4
    with Session(engine) as s:
        assert s.get(Batch, 2).review_run_id == 4
        assert s.get(ReviewDecision, 6).value == "Lewis"
        assert s.get(AuditEvent, 8).after == {"id": 2}
        assert storage.read(s, "run", 4, "original_3.json") == (snapshot / "runs/run_4/page_3.json").read_bytes()
        payload = checkpoint.load(None, s.get(ExtractionRun, 4), s.get(Page, 3), None)
        assert payload["source_image"] == "page_3.bin"
        assert storage.read(s, "export", 7, "audit.json") == b"{}"
        user = User(email="new@example.com", password_hash="example")
        batch = Batch(name="New", state="TX", county="Bastrop", census_year=1950, enumeration_district="B")
        s.add_all([user, batch])
        s.flush()
        assert user.id > 1 and batch.id == 1000000201
    bucket.objects[next(iter(bucket.objects))] = b"changed"
    with pytest.raises(ValueError, match="Artifact verification"):
        migration.migrate(plan, engine, schema)
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE review_decisions SET value='changed'")
    with pytest.raises(ValueError, match="review_decisions"):
        migration.migrate(plan, engine, schema)
    with Session(engine) as s:
        assert s.get(ReviewDecision, 6).value == "changed"


def test_production_shape(snapshot, destination):
    """Rehearse the known counts with synthetic scans and a second unprocessed batch."""
    engine, schema, bucket = destination
    bucket.interrupt = False
    source = create_engine("sqlite:///" + (snapshot / "workbench.db").as_posix())
    with source.begin() as conn:
        created = conn.scalar(select(FieldCandidate.created_at))
        conn.execute(Batch.__table__.insert(), dict(id=9, name="Second", county="Bastrop",
            state="TX", census_year=1950, enumeration_district="demo"))
        conn.exec_driver_sql("DELETE FROM review_decisions")
        conn.exec_driver_sql("DELETE FROM field_candidates")
        conn.exec_driver_sql("DELETE FROM pages")
        (snapshot / "storage/batch_2/scan.jpg").unlink()
        (snapshot / "runs/run_4/page_3.json").unlink()
        (snapshot / "storage/batch_9").mkdir()
        cells = []
        for i in range(104):
            pid = 100 + i
            batch = 2 if i < 52 else 9
            path = f"storage/batch_{batch}/page_{pid}.jpg"
            scan = str(pid).encode()
            (snapshot / path).write_bytes(scan)
            stored = "/app/data/workbench/" + path
            digest = sha256(scan).hexdigest()
            conn.execute(Page.__table__.insert(), dict(id=pid, batch_id=batch, page_number=i+1,
                original_filename=f"{pid}.jpg", stored_path=stored, sha256=digest, created_at=created))
            if batch == 9:
                continue
            records, fields = {}, []
            for j in range(420 if i < 51 else 380):
                line, field = j // 20 + 1, f"field{j % 20}"
                records.setdefault(line, {"Line Number": line})[field] = "example"
                fields.append(dict(line_number=line, field=field, normalized_value="example"))
                cells.append(dict(id=1000+len(cells), page_id=pid, run_id=4, line_number=line,
                    field_name=field, normalized_value="example", model_confidence="high",
                    version=int(len(cells) < 20), source_pass="fixture", row_legibility="clear",
                    created_at=created))
            payload = dict(batch_id=batch, page_id=pid, run_id=4, model="fixture",
                sha256=digest, source_image=stored, census_year=1950, records=list(records.values()),
                diagnostics={}, field_candidates=fields)
            (snapshot / f"runs/run_4/page_{pid}.json").write_text(json.dumps(payload))
        conn.execute(FieldCandidate.__table__.insert(), cells)
        conn.execute(ReviewDecision.__table__.insert(), [
            dict(id=i+1, candidate_id=i+1000, reviewer="example", action="confirmed",
                 value="example") for i in range(20)])
        files = {"audit.json": sha256(b"{}").hexdigest()}
        for suffix in ("records.csv", "records.json", "records.xlsx", "status.csv"):
            name = "draft_" + suffix
            (snapshot / "exports/batch_2/v001" / name).write_bytes(name.encode())
            files[name] = sha256(name.encode()).hexdigest()
        conn.execute(Export.__table__.update().values(summary={"status": "draft", "files": files}))
    source.dispose()
    plan = migration.preflight(snapshot)
    assert migration.migrate(plan, engine, schema) == "imported"
    assert len(bucket.objects) == 213
    with engine.connect() as conn:
        for name, count in {"users": 1, "batches": 2, "pages": 104, "extraction_runs": 1,
                            "field_candidates": 21800, "review_decisions": 20, "exports": 1}.items():
            assert conn.exec_driver_sql(f"SELECT count(*) FROM {name}").scalar_one() == count
