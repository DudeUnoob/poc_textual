"""Run with WORKBENCH_TEST_POSTGRES_URL for a private schema on a disposable database."""
import hashlib
from io import BytesIO
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from workbench import services, storage, web, worker, worker_health
from workbench.db import (Artifact, AuditEvent, Batch, ExtractionRun, Page, User, write_tx)
from workbench.migrations import is_at_head, migrate


class Bucket:
    def __init__(self):
        self.versions = {}

    def put_object(self, *, Bucket, Key, Body, IfNoneMatch, ChecksumSHA256):
        assert Key.startswith("staging/a/") and IfNoneMatch == "*"
        version = uuid4().hex
        self.versions[Key, version] = Body
        return {"VersionId": version}

    def get_object(self, *, Bucket, Key, VersionId):
        return {"Body": BytesIO(self.versions[Key, VersionId]), "VersionId": VersionId}

    def delete_object(self, *, Bucket, Key, VersionId):
        del self.versions[Key, VersionId]


@pytest.fixture
def staging(tmp_path, monkeypatch):
    url = os.getenv("WORKBENCH_TEST_POSTGRES_URL")
    if url:
        from workbench.postgres import upgrade
        schema = "test_" + uuid4().hex
        engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
        with engine.begin() as conn:
            conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
        upgrade(engine)
        upgrade(engine)
    else:
        engine = create_engine("sqlite:///" + (tmp_path / "test.db").as_posix())
        migrate(engine)
    assert is_at_head(engine)
    sessions = sessionmaker(engine, autoflush=False, expire_on_commit=False)
    bucket = Bucket()
    monkeypatch.setattr(storage, "CLOUD", True)
    monkeypatch.setattr(storage, "S3_PREFIX", "staging/a")
    monkeypatch.setattr(storage, "client", lambda: bucket)
    monkeypatch.setattr(worker_health, "engine", engine)
    monkeypatch.setattr(worker_health, "DATA_DIR", tmp_path)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(web, "SessionLocal", sessions)
    try:
        yield sessions, bucket
    finally:
        if url:
            with engine.begin() as conn:
                conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        engine.dispose()


def upload(sessions):
    with sessions() as s, write_tx(s):
        batch = Batch(name="Example", county="Bastrop", state="TX", census_year=1950,
                      enumeration_district="demo")
        s.add(batch)
        s.flush()
        page, = services.import_files(s, batch, [SimpleNamespace(filename="page_1.png", file=BytesIO(b"scan"))])
        page.metadata_confirmed = True
        run = ExtractionRun(batch_id=batch.id, model="@test/fixture", config={})
        s.add(run)
    return batch, page, run


def test_restart_and_publication(staging, monkeypatch):
    sessions, bucket = staging
    batch, page, run = upload(sessions)
    calls = []

    def extract(path, year, **kwargs):
        assert Path(path).read_bytes() == b"scan"
        calls.append(path)
        return ([{"Line Number": 1, "Surname": "Example"}], {"image_sha256": page.sha256},
                [{"line_number": 1, "field": "Surname", "normalized_value": "Example"}])

    monkeypatch.setattr(worker, "require_credentials", lambda model: None)
    monkeypatch.setattr(worker, "extract_with_review_data", extract)
    with monkeypatch.context() as patch:
        def crash(*args):
            raise SystemExit()
        patch.setattr(worker, "persist_extraction", crash)
        with pytest.raises(SystemExit):
            worker.process_next_run()
    assert worker.recover_interrupted_runs() == 1
    assert worker.process_next_run()
    assert len(calls) == 1 and not Path(calls[0]).exists()
    with sessions() as s:
        saved = s.get(ExtractionRun, run.id)
        assert saved.status == "completed", saved.error
        export = services.create_export(s, s.get(Batch, batch.id))
    assert web.list_exports(batch.id)[0]["status"] == "draft"
    name = "draft_records.json"
    data = web.download_export(export.id, name).body
    assert hashlib.sha256(data).hexdigest() == export.summary["files"][name]
    with sessions() as s:
        obj = s.get(Artifact, ("batch", batch.id, page.stored_path))
        bucket.versions[obj.key, obj.version] = b"corrupt"
        with pytest.raises(ValueError):
            services.verified_scan(s.get(Page, page.id))


def test_ownership_and_cleanup(staging):
    sessions, bucket = staging
    batch, page, run = upload(sessions)
    other, _, peer = upload(sessions)
    with sessions() as s, write_tx(s):
        actor = User(email="test@example.org", role="admin", password_hash="unused")
        s.add(actor)
        s.get(ExtractionRun, run.id).status = "failed"
    with pytest.raises(IntegrityError), sessions() as s, write_tx(s):
        s.get(Batch, batch.id).review_run_id = peer.id
    with pytest.raises(IntegrityError), sessions() as s, write_tx(s):
        s.get(Page, page.id).batch_id = other.id
    with sessions() as s:
        services.delete_draft(s, batch.id, actor, batch.created_at.isoformat())
    assert len(bucket.versions) == 1
    with pytest.raises(IntegrityError), sessions() as s, write_tx(s):
        s.delete(s.scalar(select(AuditEvent)))


def test_approved_release_and_authenticated_download(staging, monkeypatch):
    from fastapi.testclient import TestClient
    from workbench import auth, coverage
    from workbench.db import FieldCandidate
    from workbench.schema import get_schema

    sessions, bucket = staging
    monkeypatch.setattr(coverage, "SessionLocal", sessions)
    batch, page, run = upload(sessions)
    with sessions() as s, write_tx(s):
        actor = User(email="admin@example.org", role="admin", password_hash="unused")
        s.add(actor)
        s.get(ExtractionRun, run.id).status = "completed"
        for field in get_schema(1950).fields:
            s.add(FieldCandidate(run_id=run.id, page_id=page.id, line_number=1, field_name=field,
                                 normalized_value="A", model_confidence="high", source_pass="sample",
                                 row_legibility="clear", status="auto_accepted"))
    with sessions() as s:
        state = coverage.report(s, s.get(Batch, batch.id))
        web._dashboard_payload(s, actor)
        web._batch_payload(s, batch.id, None, [run.id])
    coverage.check(SimpleNamespace(state=SimpleNamespace(user=actor)), batch.id, page.id, run.id,
                   state["pages"][0]["scope"], 0, "1", "", "One position", True)
    with sessions() as s:
        current = s.get(Batch, batch.id)
        state = coverage.report(s, current)
        release = services.create_export(s, current, approve_by=actor, signature=state["signature"])
    client = TestClient(web.app)
    url = f"/exports/{release.id}/approved_records.csv"
    assert client.get(url).status_code == 401
    client.cookies.set(auth.COOKIE_NAME, auth.issue_session(actor))
    assert client.get(f"/batches/{batch.id}/exports").json()[0]["status"] == "approved"
    assert client.get(url).status_code == 200
    with sessions() as s:
        obj = s.get(Artifact, ("export", release.id, "approved_records.csv"))
        bucket.versions[obj.key, obj.version] = b"modified"
    assert client.get(url).status_code == 409


def test_batch_and_standalone_layout_images(staging, monkeypatch):
    from PIL import Image
    from workbench import layouts
    sessions, _ = staging
    monkeypatch.setattr(layouts, "SessionLocal", sessions)
    buf = BytesIO()
    Image.new("RGB", (900, 1200), "white").save(buf, "PNG")
    raw = buf.getvalue()
    with sessions() as s, write_tx(s):
        actor = User(email="review@example.org", role="admin", password_hash="unused")
        s.add(actor)
    req = SimpleNamespace(state=SimpleNamespace(user=actor))
    scan = SimpleNamespace(filename="page_1.png", file=BytesIO(raw))
    response = web.create_batch(req, name="Demo", record_type="U.S. census", census_year="1950", county="Bastrop",
                                state="TX", enumeration_district="demo", period="", columns="", source_reference=None,
                                ground_truth_path=None, ground_truth_sheet=None, ground_truth_page=None, files=[scan])
    bid = int(response.headers["location"].split("/")[-1])
    with sessions() as s:
        pid = s.scalar(select(Page.id).where(Page.batch_id == bid))
    assert web.full_image(bid, pid).body == layouts.batch_image(bid, pid).body == raw
    assert web.row_crop(bid, pid, 1).media_type == "image/jpeg"
    scan.file.seek(0)
    source_id = int(layouts.upload(req, scan)["url"].split("/")[-1])
    assert layouts.image(source_id).body == raw


def test_versioning_required(monkeypatch):
    monkeypatch.setattr(storage, "CLOUD", True)
    bucket = SimpleNamespace(get_bucket_versioning=lambda **kw: {"Status": "Suspended"},
                             put_object=lambda **kw: {"VersionId": "null"})
    monkeypatch.setattr(storage, "client", lambda: bucket)
    with pytest.raises(OSError):
        storage.check()
    with pytest.raises(OSError):
        storage.put("batch", 1, "page_2.bin", b"scan")


@pytest.mark.skipif(not os.getenv("WORKBENCH_TEST_POSTGRES_URL"), reason="PostgreSQL only")
def test_explicit_fixture_ids(staging):
    from workbench.postgres import upgrade
    sessions, _ = staging
    with sessions() as s, write_tx(s):
        s.add(User(id=301, email="fixture@example.org", password_hash="unused"))
        s.add(Batch(id=1_000_000_040, name="Fixture", county="Bastrop", state="TX",
                    census_year=1950, enumeration_district="demo"))
    upgrade(sessions.kw["bind"])
    batch, _, _ = upload(sessions)
    assert batch.id > 1_000_000_040
    with sessions() as s, write_tx(s):
        user = User(email="new@example.org", password_hash="unused")
        s.add(user)
    assert user.id > 301
