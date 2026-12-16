"""Backup and restore drill using two synthetic batches with the same image name."""
from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
import sys

from PIL import Image
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from workbench.db import (Base, Batch, Export, ExtractionRun, FieldCandidate, LayoutRevision,
                          LayoutSource, Page, ReviewDecision, User, install_sqlite_hooks)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import local_snapshot as snapshot


@pytest.fixture()
def sample(tmp_path):
    source = tmp_path / "original"
    source.mkdir()
    for name in snapshot.TREES:
        (source / name).mkdir()
    engine = create_engine("sqlite:///" + (source / snapshot.DATABASE).as_posix())
    install_sqlite_hooks(engine)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        reviewer = User(email="demo@example.test", password_hash="disabled", active=False)
        s.add(reviewer)
        s.flush()
        for color in ("red", "blue"):
            batch = Batch(name="Example", county="Example", state="TX", census_year=1950,
                          enumeration_district="1")
            s.add(batch)
            s.flush()
            scan = source / "storage" / f"batch_{batch.id}" / "same-name.png"
            scan.parent.mkdir()
            Image.new("RGB", (5, 8), color).save(scan)
            page = Page(batch_id=batch.id, page_number=1, original_filename=scan.name,
                        stored_path=str(scan), sha256=snapshot.digest(scan))
            run = ExtractionRun(batch_id=batch.id, model="fixture", status="completed")
            s.add_all([page, run])
            s.flush()
            layout = LayoutSource(page_id=page.id, filename=scan.name, sha256=page.sha256,
                                  detection={}, created_by=reviewer.id)
            draft = FieldCandidate(run_id=run.id, page_id=page.id, line_number=1, field_name="Color",
                                   model_confidence="low", row_legibility="partial", source_pass="fixture")
            s.add_all([layout, draft])
            s.flush()
            s.add(LayoutRevision(source_id=layout.id, version=1, layout={"rows": []}, created_by=reviewer.id))
            s.add(ReviewDecision(candidate_id=draft.id, reviewer=reviewer.email, action="corrected", value=color))
            directory = source / "exports" / f"batch_{batch.id}" / "v001"
            directory.mkdir(parents=True)
            (directory / "audit.json").write_text("{}")
            (directory / "draft_records.csv").write_text("Color\n" + color)
            s.add(Export(batch_id=batch.id, directory=str(directory), version=1, summary={
                "status": "draft", "files": {p.name: snapshot.digest(p) for p in directory.iterdir()}}))
        blob = b"standalone original"
        s.add(LayoutSource(original=blob, filename="form", sha256=hashlib.sha256(blob).hexdigest(),
                           detection={}, created_by=reviewer.id))
        s.commit()
    try:
        yield source, tmp_path / "backup", tmp_path / "restore"
    finally:
        engine.dispose()


def test_wal_snapshot_restores_decisions_revisions_and_separate_scans(sample):
    source, backup, restored = sample
    assert (source / "workbench.db-wal").exists()
    checksum = snapshot.create(source, backup)
    snapshot.restore(backup, restored, checksum)
    snapshot.verify(backup, checksum)
    with closing(sqlite3.connect(restored / snapshot.DATABASE)) as db:
        rows = db.execute("""SELECT p.stored_path, p.sha256, d.value, e.directory, r.version
          FROM pages p JOIN field_candidates c ON c.page_id=p.id
          JOIN review_decisions d ON d.candidate_id=c.id JOIN exports e ON e.batch_id=p.batch_id
          JOIN layout_sources l ON l.page_id=p.id JOIN layout_revisions r ON r.source_id=l.id
          ORDER BY p.id""").fetchall()
    assert [r[2] for r in rows] == ["red", "blue"]
    assert rows[0][1] != rows[1][1]
    for scan, sha, value, directory, revision in rows:
        assert Path(scan).is_relative_to(restored) and snapshot.digest(Path(scan)) == sha
        assert Path(directory).is_relative_to(restored) and revision == 1
        assert (Path(directory) / "draft_records.csv").read_text().splitlines()[-1] == value
    with pytest.raises(ValueError, match="Destination must be new"):
        snapshot.restore(backup, source, checksum)


@pytest.mark.parametrize("damage", ["missing", "corrupt", "receipt", "during_copy"])
def test_incomplete_restore_leaves_existing_data_untouched(sample, damage, monkeypatch):
    source, backup, restored = sample
    checksum = snapshot.create(source, backup)
    original = snapshot.inventory(source / "storage")
    artifact = next(backup.rglob("same-name.png"))
    if damage == "missing":
        artifact.unlink()
    elif damage == "corrupt":
        artifact.write_bytes(b"changed")
    elif damage == "receipt":
        (backup / snapshot.RECEIPT).write_text("{}")
    else:
        copy = snapshot.copy_trees
        def interrupt(src, dest):
            copy(src, dest)
            next(dest.rglob("same-name.png")).write_bytes(b"incomplete")
        monkeypatch.setattr(snapshot, "copy_trees", interrupt)
    with pytest.raises(ValueError):
        snapshot.restore(backup, restored, checksum)
    assert not restored.exists()
    assert not list(restored.parent.glob(".snapshot-*"))
    assert snapshot.inventory(source / "storage") == original


@pytest.mark.parametrize("artifact", ["same-name.png", "draft_records.csv"])
def test_bad_original_is_not_published_as_a_good_backup(sample, artifact):
    source, backup, _ = sample
    next(source.rglob(artifact)).write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum|changed artifacts"):
        snapshot.create(source, backup)
    assert not backup.exists()
