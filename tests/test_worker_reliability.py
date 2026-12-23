"""The fixture has a private queue and a fake model. Never call a provider."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from workbench import checkpoint, services, worker, worker_health
from workbench.db import Base, Batch, ExtractionRun, FieldCandidate, Page, install_sqlite_hooks
from workbench.progress import run_snapshot
from workbench.sheet import page_fields


class Crash(BaseException):
    pass


@pytest.fixture()
def queue(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + (tmp_path / "jobs.db").as_posix())
    install_sqlite_hooks(engine)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(worker_health, "engine", engine)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(worker, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(services, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(worker, "require_credentials", lambda model: None)
    calls = []

    def fake(path, year, **kwargs):
        calls.append(path)
        return ([{"Line Number": 1, "Surname": "Example"}],
                {"image_sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest()},
                [{"line_number": 1, "field": "Surname", "normalized_value": "Example"}])

    monkeypatch.setattr(worker, "extract_with_review_data", fake)
    with sessions() as session:
        batch = Batch(name="Fixture", county="Bastrop", state="TX", census_year=1950, enumeration_district="demo")
        session.add(batch)
        session.flush()
        image = tmp_path / f"batch_{batch.id}" / "page.jpg"
        image.parent.mkdir()
        image.write_bytes(b"fictional page")
        page = Page(batch_id=batch.id, stored_path=str(image), original_filename=image.name,
                    sha256=hashlib.sha256(image.read_bytes()).hexdigest(), page_number=4, kind="census")
        session.add(page)
        session.flush()
        run = ExtractionRun(batch_id=batch.id, model="@test/fixture", config={
            "manifest": {str(page.id): {"number": 4, "kind": "census", "sha256": page.sha256}}})
        session.add(run)
        session.commit()
    try:
        yield sessions, run.id, page.id, calls
    finally:
        engine.dispose()


def test_worker_lock_and_stale_heartbeat_are_distinct(queue):
    assert not worker_health.worker_health()["online"]
    with worker_health.worker_owner():
        assert worker_health.worker_health()["online"]
        _, pulse = worker_health._paths()
        stamp = time.time() - worker_health.STALE_SECONDS - 1
        os.utime(pulse, (stamp, stamp))
        assert worker_health.worker_health()["status"] == "stale"
        with pytest.raises(worker_health.WorkerBusy):
            worker.recover_interrupted_runs()
        with pytest.raises(worker_health.WorkerBusy):
            worker.process_next_run()
    assert worker_health.worker_health()["status"] == "offline"


def test_lock_is_process_wide_and_abrupt_exit_releases_it(queue, tmp_path):
    script = """
import os
from workbench.worker_health import worker_owner, WorkerBusy
try:
    with worker_owner():
        os._exit(0)
except WorkerBusy:
    raise SystemExit(7)
"""
    env = {**os.environ, "WORKBENCH_DATA_DIR": str(tmp_path),
           "WORKBENCH_DATABASE_URL": str(worker_health.engine.url),
           "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    with worker_health.worker_owner():
        assert subprocess.run([sys.executable, "-c", script], env=env, timeout=15).returncode == 7
    assert subprocess.run([sys.executable, "-c", script], env=env, timeout=15).returncode == 0
    assert worker_health.worker_health()["status"] == "offline"
    with worker_health.worker_owner():
        assert worker_health.worker_health()["online"]


@pytest.mark.parametrize("stage", ["before_rename", "before_commit"])
def test_valid_checkpoint_restores_without_a_second_model_call(queue, monkeypatch, stage):
    sessions, run_id, page_id, calls = queue
    path = worker._output(run_id, page_id)
    original = worker.persist_extraction

    def stop(*args):
        if stage == "before_commit":
            original(*args)
        raise Crash()

    with monkeypatch.context() as patch:
        if stage == "before_rename":
            patch.setattr(checkpoint, "_publish", stop)
        else:
            patch.setattr(worker, "persist_extraction", stop)
        with pytest.raises(Crash):
            worker.process_next_run()
    with sessions() as session:
        assert session.scalar(select(FieldCandidate)) is None
    monkeypatch.setattr(worker, "require_credentials", lambda model: pytest.fail("Unexpected provider dependency"))
    assert worker.recover_interrupted_runs() == 1
    assert worker.process_next_run()
    assert path.is_file() and not path.with_suffix(".tmp").exists()
    with sessions() as session:
        run = session.get(ExtractionRun, run_id)
        assert run.status == "completed", run.error
        snapshot = run_snapshot(session, run)
        assert snapshot["last_saved_page"] == 4 and snapshot["last_saved_at"]
        assert snapshot["review_items"] == 1 and snapshot["events"][-2]["type"] == "page_recovered"
        run.status = "running"
        session.commit()
    assert worker.recover_interrupted_runs() == 1 and worker.process_next_run()
    with sessions() as session:
        assert len(session.scalars(select(FieldCandidate)).all()) == 1
    assert len(calls) == 1


@pytest.mark.parametrize("damage", ["truncated", "modified", "different_run"])
def test_invalid_checkpoint_is_preserved_and_blocks_paid_reads(queue, monkeypatch, damage):
    sessions, run_id, page_id, calls = queue
    path = worker._output(run_id, page_id)
    with monkeypatch.context() as patch:
        def crash(*args):
            raise Crash()
        patch.setattr(worker, "persist_extraction", crash)
        with pytest.raises(Crash):
            worker.process_next_run()
    body = json.loads(path.read_bytes())
    if damage == "truncated":
        path = path.rename(path.with_suffix(".tmp"))
        path.write_bytes(b'{"incomplete"')
    elif damage == "modified":
        body["records"][0]["Surname"] = "Changed"
        path.write_text(json.dumps(body))
    else:
        body.pop("checkpoint_sha256")
        body["run_id"] += 1
        body["checkpoint_sha256"] = checkpoint._digest(body)
        path.write_text(json.dumps(body))
    damaged = path.read_bytes()
    assert worker.recover_interrupted_runs() == 1
    assert worker.process_next_run()
    with sessions() as session:
        run = session.get(ExtractionRun, run_id)
        assert run.status == "failed" and run_snapshot(session, run)["failure_kind"] == "checkpoint"
        assert session.scalar(select(FieldCandidate)) is None
    assert path.read_bytes() == damaged and len(calls) == 1


def test_interrupted_provider_call_pauses_before_replay(queue, monkeypatch):
    sessions, run_id, _, calls = queue
    def interrupted(*args, **kwargs):
        calls.append("sent")
        raise Crash()
    with monkeypatch.context() as patch:
        patch.setattr(worker, "extract_with_review_data", interrupted)
        with pytest.raises(Crash):
            worker.process_next_run()
    assert worker.recover_interrupted_runs() == 1
    assert not worker.process_next_run()
    with sessions() as session:
        run = session.get(ExtractionRun, run_id)
        assert run.status == "failed" and run_snapshot(session, run)["uncertain_billing"]
        assert len(calls) == 1
        run.status, run.error = "queued", None  # Reviewer explicitly resumed.
        session.commit()
    assert worker.process_next_run()
    with sessions() as session:
        run = session.get(ExtractionRun, run_id)
        assert run.status == "completed" and not run_snapshot(session, run)["uncertain_billing"]
    assert len(calls) == 2


def test_changed_manifest_stops_before_model_use(queue):
    sessions, run_id, page_id, calls = queue
    with sessions() as session:
        session.get(Page, page_id).page_number = 6
        session.commit()
    assert worker.process_next_run()
    with sessions() as session:
        run = session.get(ExtractionRun, run_id)
        assert run.status == "failed" and run_snapshot(session, run)["failure_kind"] == "manifest"
    assert not calls


@pytest.mark.parametrize("year, recorded, own, asked", [
    (1880, None, None, "Street Name"),                                # queued before runs recorded their columns
    (1950, ["Surname", "Parish"], None, "Parish"),                    # the batch's own list was cleared afterwards
    (1950, ["Surname", "Age"], ["Surname", "Parish"], "Age"),         # or changed
])
def test_a_waiting_run_reads_the_columns_it_was_queued_with(queue, monkeypatch, year, recorded, own, asked):
    sessions, run_id, page_id, _ = queue
    seen, answer = [], worker.extract_with_review_data
    monkeypatch.setattr(worker, "extract_with_review_data",
                        lambda path, year, **kwargs: seen.append(kwargs.get("mapped_fields")) or answer(path, year))
    with sessions() as session:
        run, page = session.get(ExtractionRun, run_id), session.get(Page, page_id)
        page.batch.census_year, page.batch.columns = year, own
        if recorded:
            run.config = {**run.config, "fields": recorded}
        session.commit()
        expected = page_fields(run, page)
    assert worker.process_next_run()
    assert seen == [expected] and asked in expected


def test_a_census_run_with_the_usual_columns_is_read_as_before(queue, monkeypatch):
    seen, answer = [], worker.extract_with_review_data
    monkeypatch.setattr(worker, "extract_with_review_data",
                        lambda path, year, **kwargs: seen.append(kwargs) or answer(path, year))
    assert worker.process_next_run()
    assert "mapped_fields" not in seen[0] and "record" not in seen[0]
