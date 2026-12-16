"""A missing person is an outstanding question, even when the review queue looks empty."""
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from conftest import sign_in_new_user
from test_scan_identity import upload
from workbench import coverage, workspace
from workbench.db import (Batch, Export, ExtractionRun, FieldCandidate, SessionLocal)
from workbench.schema import get_schema
from workbench.web import app


def setup_run(client, lines=(1, 3)):
    bid, pid, _, path, raw = upload(client, "red")
    with SessionLocal() as s:
        batch = s.get(Batch, bid)
        page, = batch.pages
        page.metadata_confirmed, page.page_number = True, 1
        run = ExtractionRun(batch_id=bid, model="sample", status="completed",
                            config={"manifest": coverage.manifest(batch)})
        s.add(run)
        s.flush()
        for line in lines:
            for field in get_schema(1850).fields:
                s.add(FieldCandidate(run_id=run.id, page_id=pid, line_number=line, field_name=field,
                                     raw_value="A", normalized_value="A", model_confidence="high",
                                     source_pass="sample", row_legibility="clear", status="auto_accepted"))
        s.commit()
    return bid, pid, path, raw


def state(bid):
    with SessionLocal() as s:
        return coverage.report(s, s.get(Batch, bid))


def body(bid):
    report = state(bid)
    page, = report["pages"]
    return dict(run_id=report["run_id"], check_id=page["check_id"], scope=page["scope"],
                lines="1-3", checked="true", reason="Only three printed positions")


def test_line_ranges():
    assert coverage.parse_lines("51-53, 55", 100) == {51, 52, 53, 55}
    for invalid in ("1,1", "2-3,3", "0", "31", "-1", "3-1", "1.5", "1,,2"):
        with pytest.raises(ValueError):
            coverage.parse_lines(invalid, 30)


def test_approval_uses_same_snapshot_and_verified_files():
    with TestClient(app) as c:
        sign_in_new_user(c, role="admin")
        bid, pid, path, raw = setup_run(c)
        url = f"/batches/{bid}"
        checks = f"{url}/coverage/{pid}"
        assert state(bid)["pages"][0]["missing_lines"][0] == 2
        def approve(signature):
            return c.post(url+"/exports", data={"mode": "approved", "signature": signature},
                          follow_redirects=False)
        assert approve(state(bid)["signature"]).status_code == 409
        with SessionLocal() as s:
            assert not s.scalar(select(Export).where(Export.batch_id == bid))
        draft = c.post(url+"/exports", follow_redirects=False).headers["location"]
        assert c.get(draft+"/approved_records.csv").status_code == 404
        assert ",2,Surname,missing," in c.get(draft+"/draft_status.csv").text
        first = body(bid)
        assert c.post(checks, data={**first, "excluded":"1"}).status_code == 422
        assert c.post(checks, data={**first, "excluded":"2", "reason":""}).status_code == 422
        first.update(excluded="2", reason="Unused line on three-line schedule")
        assert c.post(checks, data=first, follow_redirects=False).status_code == 303
        assert c.post(checks, data=first).status_code == 409
        checked = state(bid)
        assert not checked["blockers"]
        assert c.post(checks, data={**body(bid), "excluded":"2"}, follow_redirects=False).status_code == 303
        assert approve(checked["signature"]).status_code == 409
        signature = state(bid)["signature"]
        path.write_bytes(b"changed")
        assert approve(signature).status_code == 409
        path.write_bytes(raw)
        response = approve(signature)
        assert response.status_code == 303, response.text
        location = response.headers["location"]
        assert ",2,Surname,excluded," in c.get(location+"/approved_status.csv").text
        assert c.get(location+"/draft_records.json").status_code == 404
        assert c.get(location+"/audit.json").json()["coverage"]["pages"][0]["checked_by"]
        with SessionLocal() as s:
            directory = Path(s.get(Export, int(location.split("/")[-1])).directory)
        (directory / "approved_records.csv").write_bytes(b"changed")
        assert c.get(location+"/approved_records.csv").status_code == 409


def test_reviewer_restores_missing_row_once_and_must_explicitly_resolve():
    with TestClient(app) as c:
        sign_in_new_user(c)
        bid, pid, *_ = setup_run(c)
        url = f"/batches/{bid}"
        assert c.post(url+"/exports", data={"mode":"approved"}).status_code == 403
        check = f"{url}/coverage/{pid}"
        for _ in range(2):
            assert c.post(check, data=body(bid), follow_redirects=False).status_code == 303
        report = state(bid)
        page, = report["pages"]
        assert not page["missing_lines"] and page["pending"] == len(get_schema(1850).fields)
        assert report["blockers"]
        with SessionLocal() as s:
            candidate = s.scalar(select(FieldCandidate).where(
                FieldCandidate.page_id == pid, FieldCandidate.line_number == 2))
            assert candidate.source_pass == "missing"
            with pytest.raises(ValueError):
                workspace._resolve(candidate, workspace.FieldSubmission(candidate.id, 0, value=""))
            assert workspace._resolve(candidate, workspace.FieldSubmission(candidate.id, 0, resolution="blank")) == ("corrected", "")
            s.get(Batch, bid).pages[0].page_number = 4
            s.commit()
        assert not state(bid)["editable"]
        assert c.post(check, data=body(bid)).status_code == 409


def test_duplicate_and_partial_fields_block_approval():
    with TestClient(app) as c:
        sign_in_new_user(c, role="admin")
        bid, pid, *_ = setup_run(c, (1, 2, 3))
        with SessionLocal() as s:
            candidate = s.scalar(select(FieldCandidate).where(FieldCandidate.page_id == pid,
                                                               FieldCandidate.field_name == "Age"))
            candidate.field_name = "Surname"
            s.commit()
        page, = state(bid)["pages"]
        assert page["partial"] == [candidate.line_number]
        assert any("duplicate" in issue for issue in page["issues"])


def test_form_proposal_uses_frozen_revision_and_preserves_history():
    from test_layouts import _body
    with TestClient(app) as c:
        sign_in_new_user(c, role="admin")
        bid, pid, *_ = setup_run(c, (1,))
        url = f"/batches/{bid}/coverage/{pid}"
        data = _body()
        data["layout"]["columns"][0]["field"] = "Surname"
        result = c.post(f"/batches/{bid}/pages/{pid}/layout", json=data)
        ref = {"source_id": result.json()["document"]["id"], "version": 1}
        with SessionLocal() as s:
            run = s.scalar(select(ExtractionRun).where(ExtractionRun.batch_id == bid))
            run.config = {**run.config, "review_layouts": {str(pid): ref}}
            s.commit()
        page, = state(bid)["pages"]
        proposal, = page["proposals"]
        assert proposal["value"] == "A-7" and proposal["current"] == "A"
        assert page["unmatched"] == 1
        request = {"token": proposal["token"], "choice": "use"}
        assert c.post(url + "/reading", data=request, follow_redirects=False).status_code == 303
        assert c.post(url + "/reading", data=request).status_code == 409
        assert not state(bid)["pages"][0]["proposals"]
        with SessionLocal() as s:
            cell = s.get(FieldCandidate, proposal["id"])
            assert cell.raw_value == "A" and cell.decisions[0].value == "A-7"
            assert "Layout" in cell.decisions[0].rationale


def test_paired_coverage_does_not_borrow_a_newer_comparison():
    with TestClient(app) as c:
        sign_in_new_user(c, role="admin")
        bid, pid, *_ = setup_run(c, (1,))
        with SessionLocal() as s:
            run = s.scalar(select(ExtractionRun).where(ExtractionRun.batch_id == bid))
            run.config = {**run.config, "comparison_group":"first", "expects_comparison":True}
            s.get(Batch, bid).review_run_id = run.id
            peer = ExtractionRun(batch_id=bid, status="failed", model="second", config=run.config)
            later = ExtractionRun(batch_id=bid, status="completed", model="second",
                                  config={**run.config, "comparison_group":"unrelated"})
            s.add_all([peer, later])
            s.commit()
            assert coverage.companion(s, run).id == peer.id
            assert not state(bid)["editable"]
            peer.status = "completed"
            for n in (1, 2):
                s.add(FieldCandidate(run_id=peer.id, page_id=pid, line_number=n, field_name="Surname",
                                     normalized_value="B", source_pass="sample",
                                     model_confidence="low", row_legibility="clear"))
            s.commit()
        info = state(bid)
        assert info["editable"]
        assert info["pages"][0]["comparison"] == {"only_first":[1], "only_second":[2], "disagreements":[1]}
