"""Identical census metadata must never make two uploads interchangeable."""
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from conftest import sign_in_new_user


def upload(client, color):
    from workbench.db import Batch, SessionLocal
    data = BytesIO()
    Image.new("RGB", (24, 24), color).save(data, "PNG")
    result = client.post("/batches", data=dict(name="Same", county="Bastrop", state="Texas",
                         census_year=1850, enumeration_district="00-0"),
                         files={"files": ("same.png", data.getvalue())}, follow_redirects=False)
    assert result.status_code == 303
    with SessionLocal() as s:
        batch = s.get(Batch, int(result.headers["location"].split("/")[-1]))
        page, = batch.pages
        return batch.id, page.id, batch.created_at.isoformat(), Path(page.stored_path), data.getvalue()


def test_scans_never_alias_after_delete_and_reupload(monkeypatch):
    from workbench import services
    from workbench.db import PendingRemoval, SessionLocal
    from workbench.web import app
    with TestClient(app) as client:
        sign_in_new_user(client)
        a, p, _, first, red = upload(client, "red")
        b, q, token, second, blue = upload(client, "blue")
        assert first.parent != second.parent
        old = f"/batches/{b}/pages/{q}"
        correct = f"/batches/{a}/pages/{p}"
        wrong = f"/batches/{a}/pages/{q}"
        assert client.get(correct + "/image").content == red
        assert client.get(old + "/image").content == blue
        assert client.get(old + "/crop?line=1").headers["cache-control"] == "no-store"
        assert client.get(f"/pages/{q}/image").status_code == 404
        assert client.get(wrong + "/image").status_code == 404
        assert client.get(wrong + "/crop?line=1").status_code == 404
        assert client.post(wrong + "/manifest", data={"kind": "cover"}).status_code == 404
        with monkeypatch.context() as m:
            def interrupted(*args):
                raise OSError("interrupted")
            m.setattr(services.shutil, "rmtree", interrupted)
            assert client.post(f"/batches/{b}/delete", data={"created_at": token},
                               follow_redirects=False).status_code == 303
        assert second.exists() and client.get(old + "/image").status_code == 404
        with SessionLocal() as s:
            services.recover_storage(s)
            assert s.get(PendingRemoval, ("batch", b)) is None
        assert not second.exists() and first.read_bytes() == red
        c, r, _, third, _ = upload(client, "red")
        assert c not in (a, b) and r not in (p, q)
        assert third.parent not in (first.parent, second.parent)
        assert client.get(old + "/image").status_code == 404
        assert client.get(f"/batches/{b}").status_code == 404
        third.write_bytes(blue)
        assert client.get(f"/batches/{c}/pages/{r}/image").status_code == 409
        assert client.get(correct + "/image").content == red


def test_aborted_upload_is_not_published(monkeypatch):
    from workbench import services
    from workbench.db import Batch, SessionLocal
    from workbench.web import app
    with TestClient(app) as client:
        sign_in_new_user(client)
        before = set(services.STORAGE_DIR.iterdir())
        with SessionLocal() as s:
            ids = set(s.scalars(select(Batch.id)))
        def fail_copy(src, dest):
            dest.write(b"incomplete")
            raise OSError("disk full")
        with monkeypatch.context() as m:
            m.setattr(services.shutil, "copyfileobj", fail_copy)
            with pytest.raises(OSError, match="disk full"):
                upload(client, "red")
        assert set(services.STORAGE_DIR.iterdir()) == before
        with SessionLocal() as s:
            assert set(s.scalars(select(Batch.id))) == ids
        upload(client, "blue")


def test_database_rejects_cross_batch_review_source():
    from sqlalchemy.exc import IntegrityError
    from workbench.db import Batch, ExtractionRun, SessionLocal
    from workbench.web import app
    with TestClient(app) as client:
        sign_in_new_user(client)
        a, *_ = upload(client, "red")
        b, *_ = upload(client, "red")
        with SessionLocal() as s:
            run = ExtractionRun(batch_id=a, model="test", status="completed")
            s.add(run)
            s.flush()
            s.get(Batch, b).review_run_id = run.id
            with pytest.raises(IntegrityError, match="cross-batch reference"):
                s.flush()
            s.rollback()
