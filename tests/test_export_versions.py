"""Export versions are reserved in the database first, so concurrent or crashed exports never collide (D12.2)."""
from __future__ import annotations

import csv
import threading
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select


@pytest.fixture(autouse=True)
def _schema():
    from workbench.db import init_db
    init_db()


def _batch(value: str = "Lewis") -> int:
    from workbench.db import Batch, ExtractionRun, FieldCandidate, Page, SessionLocal
    with SessionLocal() as session:
        batch = Batch(name="Export", county="Bastrop", state="Texas", census_year=1950, enumeration_district="e")
        session.add(batch); session.flush()
        page = Page(batch_id=batch.id, original_filename="p.jpg", stored_path="/tmp/p.jpg",
                    sha256=uuid.uuid4().hex, page_number=1)
        run = ExtractionRun(batch_id=batch.id, model="m", status="completed")
        session.add_all([page, run]); session.flush()
        session.add(FieldCandidate(run_id=run.id, page_id=page.id, line_number=1, field_name="Surname",
                                   raw_value=value, normalized_value=value, model_confidence="high",
                                   source_pass="t", row_legibility="clear", status="auto_accepted"))
        session.commit()
        return batch.id


def _export(batch_id: int):
    from workbench.db import Batch, SessionLocal
    from workbench.services import create_export
    with SessionLocal() as session:
        return create_export(session, session.get(Batch, batch_id))


def _rows(batch_id: int):
    from workbench.db import Export, SessionLocal
    with SessionLocal() as session:
        return session.scalars(select(Export).where(Export.batch_id == batch_id).order_by(Export.version)).all()


def test_two_exports_at_once_get_distinct_versions():
    batch_id = _batch()
    barrier = threading.Barrier(2)
    results, errors = [], []

    def run():
        barrier.wait()
        try:
            results.append(_export(batch_id))
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == []
    assert sorted(export.version for export in results) == [1, 2]
    for export in _rows(batch_id):
        directory = Path(export.directory)
        assert directory.name == f"v{export.version:03d}" and (directory / "reviewed_records.csv").is_file()
        assert export.summary["version"] == export.version
        assert not directory.with_name(directory.name + ".tmp").exists()


def test_a_failed_export_cleans_up_and_the_next_one_works(monkeypatch):
    from workbench import services
    batch_id = _batch()

    def crash(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(services, "_write_literal_xlsx", crash)
    with pytest.raises(RuntimeError, match="disk full"):
        _export(batch_id)
    root = services.EXPORTS_DIR / f"batch_{batch_id}"
    assert _rows(batch_id) == []
    assert not (root / "v001.tmp").exists() and not (root / "v001").exists()

    monkeypatch.undo()
    export = _export(batch_id)
    assert export.version == 1 and (Path(export.directory) / "reviewed_records.xlsx").is_file()


def test_a_folder_left_by_an_older_crash_does_not_block_the_version():
    from workbench import services
    batch_id = _batch()
    stale = services.EXPORTS_DIR / f"batch_{batch_id}" / "v001"
    stale.mkdir(parents=True)
    export = _export(batch_id)
    assert export.version == 1 and (stale / "reviewed_records.csv").is_file()
    assert any(p.name.startswith("v001.orphan-") for p in stale.parent.iterdir())


def test_export_reads_the_pinned_run_and_the_highest_version_decision():
    from workbench.db import Batch, ExtractionRun, FieldCandidate, Page, ReviewDecision, SessionLocal
    batch_id = _batch(value="Lewis")
    with SessionLocal() as session:
        batch = session.get(Batch, batch_id)
        page = session.scalar(select(Page).where(Page.batch_id == batch_id))
        pinned = session.scalar(select(ExtractionRun).where(ExtractionRun.batch_id == batch_id))
        candidate = session.scalar(select(FieldCandidate).where(FieldCandidate.run_id == pinned.id))
        batch.review_run_id = pinned.id
        # Decisions whose clock order disagrees with their version order (C5).
        session.add_all([
            ReviewDecision(candidate_id=candidate.id, reviewer="a", action="corrected", value="Louis",
                           based_on_version=0, created_at=datetime(2026, 12, 3, 12, 0, 9)),
            ReviewDecision(candidate_id=candidate.id, reviewer="b", action="corrected", value="Lewes",
                           based_on_version=1, created_at=datetime(2026, 12, 3, 12, 0, 1)),
        ])
        candidate.status, candidate.version = "corrected", 2
        newer = ExtractionRun(batch_id=batch_id, model="newer", status="completed")
        session.add(newer); session.flush()
        session.add(FieldCandidate(run_id=newer.id, page_id=page.id, line_number=1, field_name="Surname",
                                   normalized_value="Newer", model_confidence="high", source_pass="t",
                                   row_legibility="clear", status="auto_accepted"))
        session.commit()
        pinned_id = pinned.id
    export = _export(batch_id)
    assert export.summary["extraction_run_id"] == pinned_id
    with open(Path(export.directory) / "reviewed_records.csv", newline="", encoding="utf-8") as handle:
        assert [row["Surname"] for row in csv.DictReader(handle)] == ["Lewes"]
