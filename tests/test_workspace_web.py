"""Shared workspace through the web app: two TestClient sessions on one database.

Covers claims (GET pages never reserve), busy and "continue here?" screens, stale saves
(409 with both values, keep mine), replays, reopen, CSRF, admin pages, the last-admin
guard (CLI and web), forced password change, the removed per-field flow, and the
snapshot streams (snapshot, keepalive-free close after the session is revoked).
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timedelta
from html import unescape
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select, update

from conftest import csrf_token, keep_mine_form, row_form, row_post_data, sign_in, sign_in_new_user


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 3, 12, 0, 0)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture()
def app():
    from workbench.web import app as web_app
    with TestClient(web_app):  # runs the lifespan (migrations) once
        yield web_app


@pytest.fixture()
def clock(monkeypatch):
    from workbench import workspace
    fake = FakeClock()
    monkeypatch.setattr(workspace, "clock", fake)
    return fake


def _client(app, role="reviewer"):
    client = TestClient(app)
    email = sign_in_new_user(client, role=role)
    return client, email


def _batch(rows=3, fields=("Surname", "Given Name")):
    from workbench.db import Batch, ExtractionRun, FieldCandidate, Page, SessionLocal
    with SessionLocal() as session:
        batch = Batch(name=f"Web {uuid.uuid4().hex[:6]}", county="Bastrop", state="Texas", census_year=1950,
                      enumeration_district="11-2A")
        session.add(batch)
        session.flush()
        page = Page(batch_id=batch.id, original_filename="p.jpg", stored_path="/tmp/p.jpg",
                    sha256=uuid.uuid4().hex, page_number=1, metadata_confirmed=True)
        run = ExtractionRun(batch_id=batch.id, model="test", status="completed", config={})
        session.add_all([page, run])
        session.flush()
        for line in range(1, rows + 1):
            for name in fields:
                session.add(FieldCandidate(run_id=run.id, page_id=page.id, line_number=line, field_name=name,
                                           raw_value=f"{name}-{line}", normalized_value=f"{name}-{line}",
                                           model_confidence="low", source_pass="t", row_legibility="partial"))
        session.commit()
        return batch.id, page.id, run.id


def _claim(client, batch_id, tab="tab-a", **extra):
    return client.post("/review/claim", data={"batch_id": batch_id, "tab_id": tab, **extra})


def _line(html):
    return int(re.search(r"Page \d+ · Line (\d+)", html).group(1))


def _leases(batch_id):
    from workbench.db import ReviewLease, SessionLocal
    with SessionLocal() as session:
        return session.scalars(select(ReviewLease).where(ReviewLease.batch_id == batch_id)).all()


def _decisions(page_id, line):
    from workbench.db import FieldCandidate, ReviewDecision, SessionLocal
    with SessionLocal() as session:
        return session.execute(
            select(FieldCandidate.field_name, ReviewDecision.reviewer, ReviewDecision.action, ReviewDecision.value)
            .join(ReviewDecision, ReviewDecision.candidate_id == FieldCandidate.id)
            .where(FieldCandidate.page_id == page_id, FieldCandidate.line_number == line)
            .order_by(ReviewDecision.id)).all()


def _audit(action, target):
    from workbench.db import AuditEvent, SessionLocal
    with SessionLocal() as session:
        return session.scalars(select(AuditEvent).where(AuditEvent.action == action,
                                                        AuditEvent.target == target)).all()


def _make_sole_admin(email):
    """The suite shares one database: demote every other admin so the guard applies to ``email``."""
    from workbench.db import SessionLocal, User
    with SessionLocal() as session:
        session.execute(update(User).where(User.email != email, User.role == "admin").values(role="reviewer"))
        session.execute(update(User).where(User.email == email).values(role="admin", active=True))
        session.commit()


# --------------------------------------------------------------------------- claims

def test_get_pages_only_read_and_two_reviewers_get_different_rows(app, clock):
    batch_id, page_id, _ = _batch()
    alice, _ = _client(app)
    bob, _ = _client(app)
    for url in (f"/review/rows/next?batch_id={batch_id}", f"/batches/{batch_id}/rows/1/1",
                f"/batches/{batch_id}/rows/1/1?view=1", f"/batches/{batch_id}"):
        response = alice.get(url)
        assert response.status_code == 200, url
    shell = alice.get(f"/review/rows/next?batch_id={batch_id}")
    assert shell.headers["cache-control"] == "no-store" and "Start reviewing" in shell.text
    assert _leases(batch_id) == []

    first, second = _claim(alice, batch_id, "t-alice"), _claim(bob, batch_id, "t-bob")
    assert first.headers["cache-control"] == "no-store"
    assert (_line(first.text), _line(second.text)) == (1, 2)
    assert {lease.line_number for lease in _leases(batch_id)} == {1, 2}


def test_a_reserved_row_shows_the_busy_page_and_read_only_view(app, clock):
    batch_id, page_id, _ = _batch()
    alice, alice_email = _client(app)
    bob, _ = _client(app)
    _claim(alice, batch_id, "t-alice", page_id=page_id, line=1)
    busy = _claim(bob, batch_id, "t-bob", page_id=page_id, line=1)
    assert f"{alice_email} is reviewing this row." in busy.text
    assert "View read-only" in busy.text and "Go to next row" in busy.text and "Retry" in busy.text
    view = bob.get(f"/batches/{batch_id}/rows/1/1?view=1")
    assert f"{alice_email} is reviewing this row now." in view.text and "Surname-1" in view.text
    assert len(_leases(batch_id)) == 1  # viewing read-only reserves nothing


def test_all_remaining_rows_reserved_by_others(app, clock):
    batch_id, _, _ = _batch(rows=1)
    alice, alice_email = _client(app)
    bob, _ = _client(app)
    _claim(alice, batch_id, "t-alice")
    reserved = _claim(bob, batch_id, "t-bob")
    assert "All remaining rows are reserved by others." in reserved.text and alice_email in reserved.text


def test_my_other_tab_asks_continue_here_and_the_old_tab_save_is_refused(app, clock):
    batch_id, page_id, _ = _batch()
    alice, alice_email = _client(app)
    old_tab = row_form(_claim(alice, batch_id, "tab-1", page_id=page_id, line=1).text)
    ask = _claim(alice, batch_id, "tab-2", page_id=page_id, line=1)
    assert "You have this row open in another tab. Continue here?" in ask.text
    taken = _claim(alice, batch_id, "tab-2", page_id=page_id, line=1, takeover="1")
    assert row_form(taken.text)["fields"]["tab_id"] == "tab-2"
    refused = alice.post(old_tab["action"], data=row_post_data(old_tab, values={"Surname": "Typed in old tab"}))
    assert refused.status_code == 409
    assert f"{alice_email} is reviewing this row." in refused.text and "Typed in old tab" in refused.text
    assert _decisions(page_id, 1) == []


def test_renew_keeps_my_lease_and_reports_when_it_is_lost(app, clock):
    batch_id, page_id, _ = _batch()
    alice, _ = _client(app)
    bob, bob_email = _client(app)
    form = row_form(_claim(alice, batch_id, "t-alice", page_id=page_id, line=1).text)
    lease = {"run_id": form["action"].split("/")[3], "page_id": page_id, "line": 1, "tab_id": "t-alice",
             "token": form["fields"]["lease_token"]}
    assert alice.post("/review/leases/renew", data=lease).json()["ok"] is True
    clock.advance(200)
    _claim(bob, batch_id, "t-bob", page_id=page_id, line=1)
    lost = alice.post("/review/leases/renew", data=lease).json()
    assert lost == {"ok": False, "reason": "taken", "holder": bob_email}


# --------------------------------------------------------------------------- saves

def test_stale_save_shows_mine_vs_theirs_and_keep_mine_saves(app, clock):
    batch_id, page_id, _ = _batch()
    alice, alice_email = _client(app)
    bob, bob_email = _client(app)
    mine = row_form(_claim(alice, batch_id, "t-alice", page_id=page_id, line=1).text)
    clock.advance(130)  # Alice's reservation lapses while she is idle
    theirs = row_form(_claim(bob, batch_id, "t-bob", page_id=page_id, line=1).text)
    assert bob.post(theirs["action"], data=row_post_data(theirs, values={"Surname": "Lewes"}),
                    follow_redirects=False).status_code == 303

    conflict = alice.post(mine["action"], data=row_post_data(mine, values={"Surname": "Louis"}))
    assert conflict.status_code == 409
    assert "This row changed after you opened it." in conflict.text
    assert "Louis" in conflict.text and "Lewes" in conflict.text and bob_email in conflict.text
    assert [d.value for d in _decisions(page_id, 1) if d.reviewer == alice_email] == []

    action, data = keep_mine_form(conflict.text)
    assert data["conflict_choice"] == "keep_mine"
    saved = alice.post(action, data=data, follow_redirects=False)
    assert saved.status_code == 303
    rows = _decisions(page_id, 1)
    assert ("Surname", alice_email, "corrected", "Louis") in rows and ("Surname", bob_email, "corrected", "Lewes") in rows
    target = f"row:{mine['action'].split('/')[3]}/{page_id}/1"
    assert len(_audit("conflict_shown", target)) == 1 and len(_audit("conflict_keep_mine", target)) == 1


def test_a_replayed_save_returns_the_same_redirect_and_writes_once(app, clock):
    batch_id, page_id, _ = _batch()
    alice, _ = _client(app)
    form = row_form(_claim(alice, batch_id, "t-alice").text)
    data = row_post_data(form, values={"Surname": "Louis"})
    first = alice.post(form["action"], data=data, follow_redirects=False)
    again = alice.post(form["action"], data=data, follow_redirects=False)
    assert first.status_code == again.status_code == 303
    assert first.headers["location"] == again.headers["location"] == f"/review/rows/next?batch_id={batch_id}"
    assert len(_decisions(page_id, 1)) == 2  # one per field, not four


def test_reopening_a_corrected_row_shows_and_keeps_the_correction(app, clock):
    batch_id, page_id, _ = _batch()
    alice, alice_email = _client(app)
    bob, bob_email = _client(app)
    form = row_form(_claim(alice, batch_id, "t-alice", page_id=page_id, line=1).text)
    alice.post(form["action"], data=row_post_data(form, values={"Surname": "Louis"}))

    assert bob.get(f"/batches/{batch_id}/open-row?page=1&line=1", follow_redirects=False).headers["location"] \
        == f"/batches/{batch_id}/rows/1/1"
    reopened = _claim(bob, batch_id, "t-bob", page_id=page_id, line=1)
    assert "Reopen this finished row." in reopened.text and 'value="deferred"' not in reopened.text
    form = row_form(reopened.text)
    assert form["values"][next(c for c, n in form["names"].items() if n == "Surname")] == "Louis"
    assert bob.post(form["action"], data=row_post_data(form), follow_redirects=False).status_code == 303
    rows = _decisions(page_id, 1)
    assert ("Surname", bob_email, "confirmed", "Louis") in rows
    view = bob.get(f"/batches/{batch_id}/rows/1/1?view=1").text
    assert "Louis" in view and alice_email in view


def test_the_original_reviewer_sees_changed_by_on_the_card_and_the_row(app, clock):
    batch_id, page_id, _ = _batch(rows=1)
    alice, alice_email = _client(app)
    bob, bob_email = _client(app)
    form = row_form(_claim(alice, batch_id, "t-alice", page_id=page_id, line=1).text)
    alice.post(form["action"], data=row_post_data(form, values={"Surname": "Louis"}))
    assert "Changed by" not in alice.get("/").text

    form = row_form(_claim(bob, batch_id, "t-bob", page_id=page_id, line=1).text)
    bob.post(form["action"], data=row_post_data(form, values={"Surname": "Lewis"}))

    dashboard = alice.get("/").text
    assert f"Changed by {bob_email} · 1 field" in dashboard
    assert "Changed by" not in bob.get("/").text
    view = alice.get(f"/batches/{batch_id}/rows/1/1?view=1").text
    assert f"Changed by {bob_email}" in view
    reopened = _claim(alice, batch_id, "t-alice2", page_id=page_id, line=1).text
    assert f"Changed by {bob_email}" in reopened


def test_a_save_after_the_review_moved_runs_is_refused_with_values_kept(app, clock):
    from workbench.db import ExtractionRun, FieldCandidate, SessionLocal
    batch_id, page_id, run_id = _batch(rows=2)
    alice, _ = _client(app)
    bob, _ = _client(app)
    first = row_form(_claim(alice, batch_id, "t-alice").text)
    alice.post(first["action"], data=row_post_data(first, values={"Surname": "Kept"}))
    pending = row_form(_claim(alice, batch_id, "t-alice2").text)
    with SessionLocal() as session:
        newer = ExtractionRun(batch_id=batch_id, model="newer", status="completed", config={})
        session.add(newer)
        session.flush()
        session.add(FieldCandidate(run_id=newer.id, page_id=page_id, line_number=1, field_name="Surname",
                                   raw_value="N", normalized_value="N", model_confidence="low", source_pass="t",
                                   row_legibility="partial"))
        session.commit()
        newer_id = newer.id
    page = bob.get(f"/batches/{batch_id}").text
    assert f"Switch review to run #{newer_id}" in page
    assert f"2 reviewed fields stay on run {run_id} and won't carry over." in unescape(page)
    switched = bob.post(f"/batches/{batch_id}/review-run", data={"run_id": newer_id}, follow_redirects=False)
    assert switched.status_code == 303 and switched.headers["location"] == f"/batches/{batch_id}?switched=2"
    assert len(_audit("review_run_switched", f"batch:{batch_id}")) == 1

    moved = alice.post(pending["action"], data=row_post_data(pending, values={"Surname": "Typed late"}))
    assert moved.status_code == 409
    assert f"Review moved to run #{newer_id}." in moved.text and "Typed late" in moved.text


# --------------------------------------------------------------------------- CSRF, admin, accounts

def test_posts_without_the_csrf_token_are_refused(app, clock):
    batch_id, _, _ = _batch()
    client, _ = _client(app)
    token = csrf_token(client)
    del client.headers["X-CSRF-Token"]
    assert client.post("/review/claim", data={"batch_id": batch_id, "tab_id": "t"}).status_code == 403
    assert client.post("/review/claim", data={"batch_id": batch_id, "tab_id": "t", "csrf_token": "x" * 40}).status_code == 403
    assert client.post("/review/claim", headers={"X-CSRF-Token": "y" * 40},
                       data={"batch_id": batch_id, "tab_id": "t"}).status_code == 403
    assert client.post("/logout", follow_redirects=False).status_code == 403
    assert client.post("/review/claim", data={"batch_id": batch_id, "tab_id": "t", "csrf_token": token}).status_code == 200
    # Multipart uploads carry the token as a form field; the route parses the body once.
    body = BytesIO()
    Image.new("RGB", (20, 20), "white").save(body, "JPEG")
    upload = {"name": "Upload", "county": "Bastrop", "state": "Texas", "census_year": "1950",
              "enumeration_district": "11-9"}
    files = [("files", ("sheet_01.jpg", body.getvalue(), "image/jpeg"))]
    assert client.post("/batches", data=upload, files=files, follow_redirects=False).status_code == 403
    created = client.post("/batches", data={**upload, "csrf_token": token}, files=files, follow_redirects=False)
    assert created.status_code == 303
    # The uploader's batch is in "My batches".
    dashboard = client.get("/").text
    assert "Upload" in dashboard and "Uploaded by you" in dashboard


def test_admin_pages_refuse_reviewers_and_admins_manage_accounts(app, clock):
    reviewer, _ = _client(app)
    assert reviewer.get("/admin/users").status_code == 403
    assert reviewer.post("/admin/users", data={"email": "nope@example.edu"}).status_code == 403
    admin, admin_email = _client(app, role="admin")
    assert "Accounts" in admin.get("/").text
    email = f"new-{uuid.uuid4().hex[:6]}@example.edu"
    added = admin.post("/admin/users", data={"email": email, "role": "reviewer"})
    assert added.status_code == 200 and f"Temporary password for {email}" in added.text
    password = re.search(r"<code>([^<]+)</code>", added.text).group(1)
    events = _audit("user_added", f"user:{email}")
    assert len(events) == 1 and events[0].after["must_change_password"] is True

    # The new account must change its temporary password before anything else.
    newcomer = TestClient(app)
    login = newcomer.post("/login", data={"email": email, "password": password, "next": "/"}, follow_redirects=False)
    assert login.headers["location"] == "/account/password"
    assert newcomer.get("/", headers={"accept": "text/html"}, follow_redirects=False).headers["location"] == "/account/password"
    assert newcomer.post("/review/claim", data={"batch_id": 1, "tab_id": "t", "csrf_token": csrf_token(newcomer)}).status_code == 403
    page = newcomer.get("/account/password")
    assert "temporary password" in page.text
    changed = newcomer.post("/account/password", data={"current": password, "new": "my-own-password-1",
                                                       "confirm": "my-own-password-1", "csrf_token": csrf_token(newcomer)})
    assert changed.status_code == 200
    assert newcomer.get("/", headers={"accept": "text/html"}, follow_redirects=False).status_code == 200


def test_the_last_admin_cannot_be_demoted_or_disabled_from_the_cli_or_the_web(app, clock):
    from workbench import users
    from workbench.accounts import LAST_ADMIN_MESSAGE
    from workbench.db import SessionLocal, User
    admin, admin_email = _client(app, role="admin")
    _make_sole_admin(admin_email)
    for command in ("demote", "disable"):
        with pytest.raises(SystemExit) as refused:
            users.main([command, admin_email])
        assert str(refused.value) == LAST_ADMIN_MESSAGE
    with SessionLocal() as session:
        me = session.scalar(select(User).where(User.email == admin_email))
        assert (me.role, me.active) == ("admin", True)
        my_id = me.id
    refused = admin.post(f"/admin/users/{my_id}/demote")
    assert refused.status_code == 409 and "At least one active admin is required." in refused.text
    assert admin.post(f"/admin/users/{my_id}/disable").status_code == 409

    # With a second admin (promoted from the CLI), demoting the first works and is audited.
    other_client, other = _client(app)
    users.main(["promote", other])
    assert admin.post(f"/admin/users/{my_id}/demote", follow_redirects=False).status_code == 303
    assert _audit("user_promoted", f"user:{other}")[0].actor_id is None  # command line
    assert _audit("user_demoted", f"user:{admin_email}")[0].actor_id == my_id
    assert admin.get("/admin/users").status_code == 403  # no longer an admin


def test_manifest_unlock_is_admin_only_and_audited(app, clock):
    batch_id, page_id, _ = _batch()
    reviewer, _ = _client(app)
    _claim(reviewer, batch_id, "t")  # the first claim pins the run and locks the manifest
    page = reviewer.get(f"/batches/{batch_id}").text
    assert "Locked: review has started" in page and "Unlock the pages" not in page
    assert reviewer.post(f"/batches/{batch_id}/pages/{page_id}/manifest", data={"page_number": "2", "kind": "census"}).status_code == 409
    assert reviewer.post(f"/batches/{batch_id}/manifest/unlock").status_code == 403
    admin, _ = _client(app, role="admin")
    assert "Unlock the pages" in admin.get(f"/batches/{batch_id}").text
    assert admin.post(f"/batches/{batch_id}/manifest/unlock", follow_redirects=False).status_code == 303
    assert len(_audit("manifest_unlocked", f"batch:{batch_id}")) == 1
    assert reviewer.post(f"/batches/{batch_id}/pages/{page_id}/manifest", data={"page_number": "2", "kind": "census"},
                         follow_redirects=False).status_code == 303


def _page_state(page_id):
    from workbench.db import Page, SessionLocal
    with SessionLocal() as session:
        page = session.get(Page, page_id)
        return page.page_number, page.kind, page.metadata_confirmed


def _pending_page(batch_id):
    """A second scan in the batch, imported but not yet confirmed."""
    from workbench.db import Page, SessionLocal
    with SessionLocal() as session:
        page = Page(batch_id=batch_id, original_filename="p2.jpg", stored_path="/tmp/p2.jpg",
                    sha256=uuid.uuid4().hex, page_number=None, kind="census", metadata_confirmed=False)
        session.add(page)
        session.commit()
        return page.id


def test_manifest_confirm_answers_scripts_with_json_and_forms_with_a_redirect(app, clock):
    """Scripts that ask for JSON save a row in place; a plain form post keeps the redirect (no JavaScript)."""
    batch_id, _, _ = _batch()
    page_id = _pending_page(batch_id)
    reviewer, _ = _client(app)
    as_script = {"Accept": "application/json"}
    confirm = f"/batches/{batch_id}/pages/{page_id}/manifest"

    refusals = {"": "Every page to read needs a page number.",
                "0": "Every page to read needs a page number.",
                "1.5": "Physical page must be a whole number when provided."}
    for value, message in refusals.items():
        response = reviewer.post(confirm, data={"page_number": value, "kind": "census"}, headers=as_script)
        assert (response.status_code, response.json()) == (400, {"error": message})
        assert _page_state(page_id) == (None, "census", False)  # a refused page stays pending

    # Confirming the batch's last pending page reports the batch ready, read after the save.
    saved = reviewer.post(confirm, data={"page_number": "2", "kind": "census"}, headers=as_script)
    assert saved.status_code == 200
    assert saved.json() == {"id": page_id, "page_number": 2, "kind": "census", "metadata_confirmed": True,
                            "batch": {"ready": True, "reason": None}}

    again = reviewer.post(confirm, data={"page_number": "2", "kind": "census"}, headers=as_script)
    assert (again.status_code, again.json()) == (200, saved.json())  # a retry of the same value

    plain = reviewer.post(confirm, data={"page_number": "3", "kind": "census"}, follow_redirects=False)
    assert plain.status_code == 303 and plain.headers["location"] == f"/batches/{batch_id}"
    assert _page_state(page_id) == (3, "census", True)
    assert reviewer.post(confirm, data={"page_number": "0", "kind": "census"}).status_code == 400

    _claim(reviewer, batch_id, "lock")  # the first claim pins the run and locks the manifest
    locked = reviewer.post(confirm, data={"page_number": "5", "kind": "census"}, headers=as_script)
    assert locked.status_code == 409 and "Locked" in locked.json()["error"]
    retry = reviewer.post(confirm, data={"page_number": "3", "kind": "census"}, headers=as_script)
    assert retry.status_code == 200  # re-confirming the saved value stays safe while locked
    assert _page_state(page_id) == (3, "census", True)


def test_the_per_field_flow_is_gone_and_old_links_redirect(app, clock):
    client, _ = _client(app)
    response = client.get("/review/next?batch_id=5", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/review/rows/next?batch_id=5"
    assert client.post("/candidates/1/decision", data={"action": "confirmed"}).status_code in {404, 405}


def test_dashboard_continue_card_after_a_save(app, clock):
    batch_id, page_id, _ = _batch()
    alice, _ = _client(app)
    form = row_form(_claim(alice, batch_id, "t").text)
    alice.post(form["action"], data=row_post_data(form))
    page = alice.get("/").text
    assert "Pick up where you left off." in page and "Continue reviewing" in page
    assert f"prefer_page_id={page_id}&amp;prefer_line=1" in page
    assert "you reviewed 1 row" in page
    everything = alice.get("/?tab=all")
    assert everything.status_code == 200 and 'aria-current="page">All batches' in everything.text


def test_the_command_menu_lists_batches_by_name_and_place_only(app, clock):
    first, _, _ = _batch()
    second, _, _ = _batch()
    client, _ = _client(app)
    batches = client.get("/jump").json()["batches"]
    assert [b["id"] for b in batches[:2]] == [second, first]
    assert set(batches[0]) == {"id", "name", "record_type", "when", "county", "state", "enumeration_district"}
    client.cookies.clear()
    assert client.get("/jump", follow_redirects=False).status_code in {303, 401}


# --------------------------------------------------------------------------- streams

def _read_events(response, limit=200):
    events, event = [], {}
    for line in response.iter_lines():
        if line == "":
            if event:
                events.append(event)
                event = {}
            limit -= 1
            if limit <= 0:
                break
            continue
        field, _, value = line.partition(":")
        event[field or "comment"] = value.strip()
    if event:
        events.append(event)
    return events


def test_streams_send_a_snapshot_and_close_once_the_session_is_revoked(app, clock, monkeypatch):
    from workbench import accounts, web
    from workbench.db import SessionLocal
    monkeypatch.setattr(web, "STREAM_POLL_SECONDS", 0.05)
    monkeypatch.setattr(web, "STREAM_RECHECK_SECONDS", 0.3)
    batch_id, _, _ = _batch()
    alice, alice_email = _client(app)
    _claim(alice, batch_id, "t-alice")

    # TestClient buffers the response until the stream closes. Observe the first
    # batch snapshot before revocation and bound the dashboard probe to one event.
    batch_ready = threading.Event()
    snapshot_events = web._snapshot_events

    async def observe_stream(request, build):
        async for event in snapshot_events(request, build):
            yield event
            if request.url.path == "/stream":
                break
            batch_ready.set()

    monkeypatch.setattr(web, "_snapshot_events", observe_stream)
    dashboard = TestClient(app)
    sign_in(dashboard, alice_email)

    result = {}

    def read():
        with alice.stream("GET", f"/batches/{batch_id}/stream") as response:
            result["status"] = response.status_code
            result["events"] = _read_events(response)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    assert batch_ready.wait(timeout=10)
    # A normal request completes while the stream is open (polls run off the event loop).
    assert TestClient(app).get("/healthz").json() == {"status": "ok"}
    with dashboard.stream("GET", "/stream") as response:
        line_iter = response.iter_lines()
        first = [next(line_iter) for _ in range(3)]
    assert any(line.startswith("event: snapshot") for line in first)
    with SessionLocal() as session:
        accounts.disable_user(session, alice_email)
    reader.join(timeout=10)
    assert not reader.is_alive(), "stream did not close after the session was revoked"
    assert result["status"] == 200
    snapshots = [json.loads(e["data"]) for e in result["events"] if e.get("event") == "snapshot"]
    assert snapshots and snapshots[0]["batch_id"] == batch_id and snapshots[0]["rows_left"] == 3
    assert snapshots[0]["present"] == [alice_email]
    assert result["events"][-1].get("event") == "signed_out"


def test_next_pages_and_claim_data_only_expose_display_fields(app, clock):
    from bs4 import BeautifulSoup

    batch_id, page_id, _ = _batch()
    reviewer, _ = _client(app)
    page = reviewer.get(f"/batches/{batch_id}")
    assert page.headers["cache-control"] == "no-store"
    document = BeautifulSoup(page.text, "html.parser")
    assert document.select_one("#__NEXT_DATA__")
    assert "stored_path" not in page.text and "password_hash" not in page.text
    asset = document.select_one('script[src^="/_next/static/"]')["src"]
    public = TestClient(app).get(asset)
    assert public.status_code == 200 and "immutable" in public.headers["cache-control"]

    response = reviewer.post("/review/claim", headers={"accept": "application/json"},
                             data={"batch_id": batch_id, "tab_id": "example", "page_id": page_id, "line": 1})
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["mode"] == "form" and data["claim"]["lease_key"]["line_number"] == 1
    assert "stored_path" not in data["page"] and "password_hash" not in data["user"]
    assert "/tmp/p.jpg" not in response.text

    missing = reviewer.get("/batches/999999999", headers={"accept": "text/html"})
    assert missing.status_code == 404 and "Batch not found" in missing.text
    assert reviewer.get("/batches/999999999").json() == {"detail": "Batch not found"}

def test_census_import_scope_and_validation(app):
    client, _ = _client(app)
    body = BytesIO()
    Image.new("RGB", (20, 20), "white").save(body, "JPEG")
    files = [("files", ("sheet_01.jpg", body.getvalue(), "image/jpeg"))]
    scope = {"name": "Township 1920", "county": "Bastrop", "state": "Texas",
             "census_year": "1920", "enumeration_district": "0018"}
    for invalid in ({"census_year": "192"}, {"state": " "}, {"county": "a" * 121}):
        assert client.post("/batches", data={**scope, **invalid}, files=files).status_code == 400
    result = client.post("/batches", data=scope, files=files)
    assert result.status_code == 200 and "1920" in result.text and "0018" in result.text
    dashboard = client.get("/").text
    assert "Township 1920" in dashboard and "Texas" in dashboard and "0018" in dashboard
