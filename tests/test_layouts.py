"""Integration checks for immutable scans and independent layout revisions."""
from io import BytesIO
import json
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import select

from conftest import sign_in_new_user
from test_scan_identity import upload
from workbench.db import Batch, ExtractionRun, FieldCandidate, SessionLocal
from workbench.web import app


@pytest.fixture
def client():
    with TestClient(app) as c:
        assert c.get("/layouts", follow_redirects=False).status_code == 401
        sign_in_new_user(c)
        yield c


def _body():
    return {"version": 0, "layout": {
        "rows": [{"id": "r", "top": .20, "bottom": .27, "label": "1"}],
        "columns": [{"id": "c", "left": .05, "right": .4, "label": "Guild Mark", "field": "Mark"},
                    {"id": "d", "left": .5, "right": .8, "label": "Unknown", "field": ""}],
        "cells": {"r:c": "A-7", "r:d": "unmapped text"}},
        "saveTemplate": {"name": "Example", "version": 0, "id": None}}


def _new(client):
    data = BytesIO()
    Image.new("RGB", (320, 200), "white").save(data, "PNG")
    url = client.post("/layouts/upload", files={"file": ("Form.png", data.getvalue())}).json()["url"]
    assert client.get(url + "/image").content == data.getvalue()
    return url


def test_revisions_are_isolated_and_conflicts_roll_back(client):
    a, b = _new(client), _new(client)
    assert a != b
    result = client.post(a, json=_body()).json()
    doc = result["document"]
    assert doc["version"] == 1
    tid = doc["templateId"]
    template = next(t for t in result["templates"] if t["id"] == tid)
    assert template["version"] == 1 and template["layout"]["cells"] == {}
    assert client.post(a, json=_body()).status_code == 409
    reuse = dict(version=0, templateId=tid, templateVersion=1, layout=template["layout"])
    assert client.post(b, json=reuse).json()["document"]["templateVersion"] == 1
    rev = _body()
    rev["version"] = 1
    rev["layout"]["columns"][0]["field"] = "New field"
    rev["saveTemplate"].update(id=tid, version=1)
    assert client.post(a, json=rev).json()["document"]["templateVersion"] == 2
    assert client.post(b, json=rev).status_code == 409
    saved = client.get(b + "/export").json()
    assert saved["version"] == saved["templateVersion"] == 1
    assert saved["cells"][0]["field"] == "Mark" and saved["cells"][0]["value"] is None
    assert client.get(a + "/export?version=1").json()["cells"][1]["value"] == "unmapped text"
    assert client.get(a + "/export").json()["cells"][0]["field"] == "New field"


def test_upload_and_edit_validation(client):
    assert client.post("/layouts/upload", files={"file": ("Form.png", b"invalid")}).status_code == 422
    url = _new(client)
    body = _body()
    body["layout"]["cells"]["orphan:c"] = "lost"
    assert client.post(url, json=body).status_code == 422
    body = _body()
    body["layout"]["columns"][1]["left"] = .1
    assert client.post(url, json=body).status_code == 422
    assert client.get(url + "/export").status_code == 404
    assert client.post(url, json=_body(), headers={"X-CSRF-Token": "bad"}).status_code == 403


def test_batch_layout_drives_crop_without_crossing_batches(client):
    batch, page, token, path, original = upload(client, "red")
    other, other_page, *_ = upload(client, "red")
    base = f"/batches/{batch}/pages/{page}"
    wrong = f"/batches/{other}/pages/{page}/layout"
    assert client.post(wrong, json=_body()).status_code == 404
    result = client.post(base + "/layout", json=_body()).json()
    assert client.get("/layouts/" + str(result["document"]["id"]) + "/image").status_code == 404
    assert client.get(base + "/crop?line=1").headers["X-Row-Alignment"] == "layout"
    assert client.get(base + "/crop?line=2").status_code == 422
    assert client.get(base + "/crop?line=2&center=0.5").status_code == 200
    assert client.get(f"/batches/{other}/pages/{other_page}/crop?line=1").headers["X-Row-Alignment"] != "layout"
    assert path.read_bytes() == original
    assert client.post(f"/batches/{batch}/delete", data={"created_at": token}, follow_redirects=False).status_code == 303
    assert client.get(base + "/layout/export").status_code == 404


def test_mapped_fields_pinned_for_worker_and_export(client, monkeypatch):
    from workbench import worker
    from workbench.services import create_export
    import portkey_extract
    import hashlib
    monkeypatch.setenv("PORTKEY_API_KEY", "test-only")
    monkeypatch.setenv("PORTKEY_MODEL", "@test/offline")
    bid, pid, _, _, data = upload(client, "red")
    base = f"/batches/{bid}/pages/{pid}"
    client.post(base + "/manifest", data={"page_number": 1, "kind": "census"}, follow_redirects=False)
    assert client.post(base + "/layout", json=_body()).status_code == 200
    response = client.post(f"/batches/{bid}/runs", data={"mapped_fields": "true", "pipeline": "default"},
                           follow_redirects=False)
    assert response.status_code == 303, response.text
    rev = _body()
    rev.pop("saveTemplate")
    rev["version"] = 1
    rev["layout"]["columns"][0]["field"] = "Newer mapping"
    assert client.post(base + "/layout", json=rev).status_code == 200
    def fake(path, year, fields, model, event_callback=None):
        assert fields == ["Mark"]
        row = {"Line Number": 1, "Mark": "B-2"}
        return {"records": [row], "raw_records": [row], "image_sha256": hashlib.sha256(data).hexdigest(),
                "confidence": [{"line_number": 1, "fields": {"Mark": "low"}}],
                "usage": {}, "resolved_model": model, "elapsed_seconds": 1, "prompt_sha256": "xyz", "request_id": "r"}
    monkeypatch.setattr(portkey_extract, "extract", fake)
    with SessionLocal() as s:
        run = s.scalar(select(ExtractionRun).where(ExtractionRun.batch_id == bid))
        assert "A-7" not in json.dumps(run.config)
        # Isolate the claim from unrelated fixtures sharing the test database.
        from datetime import datetime
        run.created_at = datetime(1901, 1, 1)
        s.commit()
        assert worker.process_next_run()
        s.refresh(run)
        assert run.status == "completed", run.error
        assert client.get(base + f"/crop?line=1&run_id={run.id}").headers["X-Layout-Version"] == "1"
        assert client.get(base + "/crop?line=1").headers["X-Layout-Version"] == "2"
        assert s.scalar(select(FieldCandidate).where(FieldCandidate.run_id == run.id)).field_name == "Mark"
        export = create_export(s, s.get(Batch, bid))
        assert export.summary["page_schemas"][str(pid)]["version"] == 1
        rows = json.loads((Path(export.directory) / "draft_records.json").read_text())
        assert "Mark" in rows[0] and "Newer mapping" not in rows[0]


@pytest.mark.parametrize("chosen", [None, 1880])
def test_upload_names_columns_for_the_census_the_reviewer_picks(client, monkeypatch, chosen):
    asked = []
    from workbench import layouts
    found = layouts._detect
    monkeypatch.setattr(layouts, "_detect", lambda data, year=None: asked.append(year) or found(data, year))
    data = BytesIO()
    Image.new("RGB", (320, 200), "white").save(data, "PNG")
    response = client.post("/layouts/upload", files={"file": ("Form.png", data.getvalue())},
                           data={} if chosen is None else {"census_year": str(chosen)})
    assert response.status_code == 200 and asked == [chosen]
