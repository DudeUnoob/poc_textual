"""Golden end-to-end review (D8): one fixture batch, two reviewers, one 409 + keep mine,
one reopen, then the exported CSV must equal tests/fixtures/workspace_golden.csv.

If export columns change on purpose, regenerate the fixture with
``UPDATE_GOLDEN=1 pytest tests/test_workspace_golden.py`` and check every changed cell by
hand before committing it.
"""
from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import hidden_inputs, row_form, row_post_data, sign_in_new_user

GOLDEN = Path(__file__).parent / "fixtures" / "workspace_golden.csv"


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 3, 9, 0, 0)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def _fixture_batch() -> int:
    """One census page, three people; Age is auto-accepted, names wait for review."""
    from workbench.db import Batch, ExtractionRun, FieldCandidate, Page, SessionLocal
    people = [("Lewis", "Jaspar", "34"), ("Brown", "Mary", "29"), ("Smyth", "John", "51")]
    with SessionLocal() as session:
        batch = Batch(name=f"Golden {uuid.uuid4().hex[:6]}", county="Bastrop", state="Texas", census_year=1950,
                      enumeration_district="11-2A")
        session.add(batch)
        session.flush()
        cover = Page(batch_id=batch.id, original_filename="cover.jpg", stored_path="/tmp/c.jpg",
                     sha256=uuid.uuid4().hex, page_number=None, kind="cover", metadata_confirmed=True)
        page = Page(batch_id=batch.id, original_filename="sheet_01.jpg", stored_path="/tmp/1.jpg",
                    sha256=uuid.uuid4().hex, page_number=1, metadata_confirmed=True)
        run = ExtractionRun(batch_id=batch.id, model="golden", status="completed", config={})
        session.add_all([cover, page, run])
        session.flush()
        for line, (surname, given, age) in enumerate(people, start=1):
            for field, value in (("Surname", surname), ("Given Name", given)):
                session.add(FieldCandidate(run_id=run.id, page_id=page.id, line_number=line, field_name=field,
                                           raw_value=value, normalized_value=value, model_confidence="low",
                                           source_pass="t", row_legibility="partial", priority=1))
            session.add(FieldCandidate(run_id=run.id, page_id=page.id, line_number=line, field_name="Age",
                                       raw_value=age, normalized_value=age, model_confidence="high",
                                       source_pass="t", row_legibility="clear", status="auto_accepted",
                                       auto_accepted=True))
        session.commit()
        return batch.id, page.id


def _claim(client, batch_id, tab, **extra):
    return row_form(client.post("/review/claim", data={"batch_id": batch_id, "tab_id": tab, **extra}).text)


def _save(client, form, **values):
    response = client.post(form["action"], data=row_post_data(form, values=values), follow_redirects=False)
    assert response.status_code == 303, response.text
    return response


def test_two_reviewers_with_a_conflict_and_a_reopen_export_the_golden_csv(monkeypatch):
    from workbench import workspace
    from workbench.web import app
    clock = FakeClock()
    monkeypatch.setattr(workspace, "clock", clock)
    with TestClient(app):
        alice, bob = TestClient(app), TestClient(app)
        sign_in_new_user(alice)
        sign_in_new_user(bob)
        batch_id, page_id = _fixture_batch()

        # Two reviewers are handed different rows.
        line1, line2 = _claim(alice, batch_id, "a1"), _claim(bob, batch_id, "b1")
        assert (line1["action"].split("/")[-1], line2["action"].split("/")[-1]) == ("1", "2")
        _save(alice, line1, Surname="Louis")                       # line 1: correct the surname
        _save(bob, line2, **{"Given Name": "Mary Ann"})            # line 2: correct the given name

        # Line 3: Alice opens it and goes idle; Bob saves it; Alice's save is a 409, she keeps hers.
        mine = _claim(alice, batch_id, "a2")
        assert mine["action"].endswith("/3")
        clock.advance(150)
        theirs = _claim(bob, batch_id, "b2", page_id=page_id, line=3)
        _save(bob, theirs, Surname="Smythe")
        conflict = alice.post(mine["action"], data=row_post_data(mine, values={"Surname": "Smith"}))
        assert conflict.status_code == 409 and "Smythe" in conflict.text
        keep_mine = re.search(r'<form method="post" action="([^"]+)" data-review-form>(.*?)</form>', conflict.text, re.S)
        data = hidden_inputs(keep_mine.group(2))
        assert data["conflict_choice"] == "keep_mine"
        assert alice.post(keep_mine.group(1), data=data, follow_redirects=False).status_code == 303

        # Bob reopens line 1: Alice's "Louis" is prefilled and survives; he fixes the given name.
        reopened = _claim(bob, batch_id, "b3", page_id=page_id, line=1)
        surname_id = next(cid for cid, name in reopened["names"].items() if name == "Surname")
        assert reopened["values"][surname_id] == "Louis"
        _save(bob, reopened, **{"Given Name": "Jasper H"})

        # Nothing is left to review.
        assert "Review queue is clear" in alice.post("/review/claim", data={"batch_id": batch_id, "tab_id": "a3"}).text

        export = alice.post(f"/batches/{batch_id}/exports", follow_redirects=False)
        assert export.status_code == 303
        export_id = export.headers["location"].rsplit("/", 1)[1]
        csv_text = alice.get(f"/exports/{export_id}/reviewed_records.csv").text
    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text("".join(line + "\n" for line in csv_text.splitlines()), encoding="utf-8", newline="")
    assert csv_text.splitlines() == GOLDEN.read_text(encoding="utf-8").splitlines()
