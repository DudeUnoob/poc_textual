from collections import Counter
from copy import deepcopy
import csv
from io import StringIO
import json

import pytest
from fastapi.testclient import TestClient

import form_vision as vision
from conftest import sign_in_new_user
from test_layouts import _body, _new
from workbench.web import app


MODELS = ["@a/gpt-6.3-astra", "@b/claude-opus-5-6"]


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setenv("PORTKEY_MODEL", MODELS[0])
    monkeypatch.setenv("PORTKEY_COMPARISON_MODEL", MODELS[1])
    monkeypatch.setenv("PORTKEY_API_KEY", "test-only")
    calls = []
    def reply(path, payload, **kwargs):
        assert path == "/chat/completions"
        calls.append(deepcopy(payload))
        values = [[2, "", "blank"], [1, "B-2" if payload["model"] == MODELS[0] else "8-2", "clear"]]
        return {"model": payload["model"], "choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"cells": values})}}]}, {}
    monkeypatch.setattr(vision, "request_json", reply)
    with TestClient(app) as client:
        sign_in_new_user(client)
        form = _new(client)
        doc = client.post(form, json=_body()).json()["document"]
        yield client, form, f"/transcriptions/{doc['id']}/1", calls


def test_independent_inputs_review_and_versioned_exports(offline):
    client, form, path, calls = offline
    assert client.get(path + "/status").json()["run"] is None
    assert client.post(path+"/start", json={"models": MODELS[::-1]}).status_code == 409
    assert not calls
    for _ in range(2):
        assert client.post(path+"/start", json={"models": MODELS}).status_code == 200
    assert sorted(r["model"] for r in calls) == MODELS
    assert calls[0]["messages"] == calls[1]["messages"]
    for payload in calls:
        assert ("max_completion_tokens" in payload) == (payload["model"] == MODELS[0])
        prompt = payload["messages"][1]["content"][0]["text"]
        assert "Guild Mark" in prompt and "Unknown" in prompt
        assert all(v not in prompt for v in ["unmapped text", "A-7", "B-2", "8-2"])
    state = client.get(path+"/status").json()
    assert state["run"]["status"] == "complete"
    first, second = state["cells"]
    assert first["reason"] == "Disagreement" and first["primary"]["text"] == "B-2"
    assert first["manual"] == "A-7" and second["reason"] == "Manual text differs"
    body = dict(version=0, choice="second", cell=first["key"])
    assert client.post(path+"/review", json={**body,"cell":"no:such"}).status_code == 422
    assert client.post(path+"/review", json=body).json()["value"] == "8-2"
    assert client.post(path+"/review", json=body).status_code == 409
    assert client.post(path+"/review", json=dict(cell=first["key"], version=1, choice="custom", value="=X")).status_code == 200
    change = _body()
    change.pop("saveTemplate")
    change["version"] = 1
    change["layout"]["rows"][0]["label"] = "Changed"
    assert client.post(form, json=change).status_code == 200
    export = client.get(path+"/export").json()
    assert export["rows"][0]["label"] == "1"
    assert export["cells"][0]["value"] == "=X" and len(export["cells"][0]["history"]) == 2
    assert export["cells"][1]["value"] == "unmapped text"
    assert client.get(form+"/export").json()["layout"]["cells"]["r:c"] == "A-7"
    csv_data = list(csv.DictReader(StringIO(client.get(path+"/csv").text)))
    assert csv_data[0]["Text"] == "'=X" and csv_data[0]["Primary"] == "B-2"
    assert client.get(path[:-1]+"2/status").json()["run"] is None


def test_resume_keeps_successful_panels(offline, monkeypatch):
    client, form, path, calls = offline
    real = vision.request_json
    def failed(path, payload, **kwargs):
        if payload["model"] == MODELS[1]:
            raise RuntimeError("Portkey HTTP 401: secret body")
        return real(path, payload, **kwargs)
    monkeypatch.setattr(vision, "request_json", failed)
    client.post(path+"/start", json={"models": MODELS})
    response = client.get(path+"/status")
    assert "secret body" not in response.text
    assert response.json()["run"]["done"] == [1,0]
    assert response.json()["cells"][0]["reason"] == "Missing reading"
    assert client.post(path+"/review", json=dict(cell="r:c", version=0, choice="primary")).status_code == 409
    assert client.post(path+"/start", json={"models":MODELS}).status_code == 409
    monkeypatch.setattr(vision, "request_json", real)
    client.post(path+"/start", json={"models":MODELS,"resume":True})
    assert client.get(path+"/status").json()["run"]["status"] == "complete"
    assert Counter(r["model"] for r in calls) == Counter(MODELS)


@pytest.mark.parametrize("entries", [
    [], [[1, "", "clear"]], [[2, "John","clear"]], [[True,"A","clear"]],
    [[1,"A","clear"],[1,"A","clear"]], [[1,"A","blank"]], [[1,123,"clear"]],
])
def test_panel_is_fail_closed(entries):
    with pytest.raises(ValueError):
        vision._parse(json.dumps({"cells":entries}), {1:"r:c"})


def test_all_rectangles_once_even_with_repeated_names():
    rows = [{"id":str(i), "label":"same"} for i in range(21)]
    columns = [{"id":str(i), "label":"same"} for i in range(13)]
    panels = list(vision.tiles({"rows":rows,"columns":columns}))
    seen = [vision.cell_key(r,c) for rr,cc in panels for r in rr for c in cc]
    assert len(panels) == 9 and len(set(seen)) == len(seen) == 21*13


def test_flags_and_literal_differences():
    from workbench.transcriptions import _reason
    a = dict(text="006", status="clear")
    assert _reason(a, dict(a, text="6"), None, False) == "Disagreement"
    assert _reason(a, dict(a, status="uncertain"), None, False) == "Uncertain"
    assert _reason(a, a, None, True) == "Same resolved model"
    assert _reason(a, a, None, False) is None
    assert _reason(dict(text="",status="blank"), dict(text="",status="illegible"), None, False) == "Illegible"
