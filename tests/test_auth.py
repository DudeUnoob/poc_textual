from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from conftest import add_ready_user, row_form, row_post_data, use_csrf


@pytest.fixture()
def client():
    from workbench.web import app
    with TestClient(app) as test_client:
        yield test_client


def _sign_in(client, email: str, password: str):
    return client.post("/login", data={"email": email, "password": password, "next": "/"}, follow_redirects=False)


def test_anonymous_pages_redirect_and_writes_are_refused(client):
    page = client.get("/", headers={"accept": "text/html"}, follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"].startswith("/login?next=")
    for path in ("/batches", "/review/claim", "/review/rows/1/1/1"):
        assert client.post(path, data={}).status_code == 401
    assert client.get("/pages/1/image").status_code == 401
    assert client.get("/runs/1/events").status_code == 401


def test_health_login_and_static_stay_public(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/login").status_code == 200
    assert client.get("/static/app.css").status_code == 200


def test_sign_in_sets_strict_httponly_cookie_and_wrong_password_fails(client):
    password = add_ready_user("Reviewer.One@Example.edu")
    assert _sign_in(client, "reviewer.one@example.edu", "not-the-password").status_code == 401
    response = _sign_in(client, " REVIEWER.ONE@example.edu ", password)
    assert response.status_code == 303
    cookie = next(c for c in response.headers.get_list("set-cookie") if c.startswith("census_session=")).lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/", headers={"accept": "text/html"}, follow_redirects=False).status_code == 200


def test_decisions_are_attributed_to_the_signed_in_user(client):
    from workbench.db import Batch, ExtractionRun, FieldCandidate, Page, ReviewDecision, SessionLocal
    password = add_ready_user("attributed@example.edu")
    _sign_in(client, "attributed@example.edu", password)
    use_csrf(client)
    with SessionLocal() as session:
        batch = Batch(name="Auth", county="Bastrop", state="Texas", census_year=1950, enumeration_district="t")
        session.add(batch); session.flush()
        page = Page(batch_id=batch.id, original_filename="p.jpg", stored_path="/tmp/p.jpg", sha256="x", page_number=1)
        run = ExtractionRun(batch_id=batch.id, model="@test/model", status="completed")
        session.add_all([page, run]); session.flush()
        candidate = FieldCandidate(run_id=run.id, page_id=page.id, line_number=1, field_name="Surname",
                                   raw_value="Lewis", normalized_value="Lewis", model_confidence="high",
                                   source_pass="t", row_legibility="clear")
        session.add(candidate); session.commit(); candidate_id, batch_id = candidate.id, batch.id
    claimed = client.post("/review/claim", data={"batch_id": batch_id, "tab_id": "tab-attr"})
    form = row_form(claimed.text)
    # A forged "reviewer" form field is ignored; identity comes from the session.
    response = client.post(form["action"], data=row_post_data(form, reviewer="someone-else"), follow_redirects=False)
    assert response.status_code == 303
    with SessionLocal() as session:
        decision = session.scalar(select(ReviewDecision).where(ReviewDecision.candidate_id == candidate_id))
        assert decision.reviewer == "attributed@example.edu"


def test_password_change_and_disable_end_existing_sessions(client):
    from workbench.users import disable_user
    password = add_ready_user("rotate@example.edu")
    _sign_in(client, "rotate@example.edu", password)
    use_csrf(client)
    other = TestClient(client.app)
    _sign_in(other, "rotate@example.edu", password)
    short = client.post("/account/password", data={"current": password, "new": "short", "confirm": "short"})
    assert short.status_code == 400
    changed = client.post("/account/password", data={"current": password, "new": "a-much-longer-password", "confirm": "a-much-longer-password"})
    assert changed.status_code == 200
    assert other.get("/", headers={"accept": "text/html"}, follow_redirects=False).status_code == 303
    assert client.get("/", headers={"accept": "text/html"}, follow_redirects=False).status_code == 200
    disable_user("rotate@example.edu")
    assert client.get("/", headers={"accept": "text/html"}, follow_redirects=False).status_code == 303
    assert _sign_in(client, "rotate@example.edu", "a-much-longer-password").status_code == 401


def test_session_tokens_cannot_be_forged_or_reused_after_expiry():
    from workbench import auth
    from workbench.db import SessionLocal, User
    from workbench.users import add_user
    add_user("token@example.edu")
    with SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == "token@example.edu"))
        token = auth.issue_session(user)
        assert auth.user_from_session(session, token).id == user.id
        user_id, version, expires, signature = token.split(".")
        assert auth.user_from_session(session, f"{int(user_id) + 1}.{version}.{expires}.{signature}") is None
        assert auth.user_from_session(session, token, now=time.time() + auth.SESSION_SECONDS + 1) is None
        assert auth.user_from_session(session, "garbage") is None


def test_repeated_failures_are_throttled(client):
    from workbench import auth
    from workbench.users import add_user
    password = add_user("throttle@example.edu")
    for _ in range(auth.MAX_FAILURES):
        _sign_in(client, "throttle@example.edu", "wrong-password-here")
    blocked = _sign_in(client, "throttle@example.edu", password)
    assert blocked.status_code == 401 and "Too many failed attempts" in blocked.text


@pytest.mark.parametrize("existing", [False, True])
def test_fresh_temporary_password_works_immediately_after_lockout(client, existing):
    from workbench import auth, users
    from workbench.db import SessionLocal

    email = f"blocked-{existing}@example.edu".lower()
    if existing:
        add_ready_user(email)
    with SessionLocal() as session:
        for _ in range(auth.MAX_FAILURES):
            assert auth.authenticate(session, email, "wrong-password-here") is None
        assert auth.throttled(email)

    temporary = users.reset_user(email) if existing else users.add_user(email)
    response = _sign_in(client, email.upper(), temporary)
    assert response.status_code == 303
    assert response.headers["location"] == "/account/password"
    assert not auth.throttled(email)
    use_csrf(client)
    new = "my-replacement-password"
    changed = client.post("/account/password", data={"current": temporary, "new": new, "confirm": new})
    assert changed.status_code == 200
    fresh = TestClient(client.app)
    assert _sign_in(fresh, email, temporary).status_code == 401
    assert _sign_in(fresh, email, new).headers["location"] == "/"


def test_throttle_window_expires_and_success_resets_the_count():
    from workbench import auth
    from workbench.db import SessionLocal
    from workbench.users import add_user
    password = add_user("window@example.edu")
    with SessionLocal() as session:
        for _ in range(auth.MAX_FAILURES - 1):
            assert auth.authenticate(session, "window@example.edu", "wrong-password-here") is None
        # A success below the limit clears the failures, so the next miss starts a fresh count.
        assert auth.authenticate(session, "window@example.edu", password) is not None
        assert auth.authenticate(session, "window@example.edu", "wrong-password-here") is None
        assert not auth.throttled("window@example.edu")
        for _ in range(auth.MAX_FAILURES):
            auth.authenticate(session, "window@example.edu", "wrong-password-here")
    assert auth.throttled("window@example.edu")
    assert not auth.throttled("window@example.edu", now=time.time() + auth.FAILURE_WINDOW + 1)


def test_session_cookie_is_secure_when_configured(client, monkeypatch):
    from workbench import auth
    from workbench.users import add_user
    monkeypatch.setattr(auth, "COOKIE_SECURE", True)
    password = add_user("secure-cookie@example.edu")
    response = _sign_in(client, "secure-cookie@example.edu", password)
    assert response.status_code == 303
    for cookie in response.headers.get_list("set-cookie"):
        assert "secure" in [part.strip() for part in cookie.lower().split(";")], cookie


def test_wrong_current_password_is_refused_and_keeps_the_old_one(client):
    password = add_ready_user("wrongcur@example.edu")
    _sign_in(client, "wrongcur@example.edu", password)
    use_csrf(client)
    refused = client.post("/account/password", data={"current": "not-my-password", "new": "a-much-longer-password",
                                                     "confirm": "a-much-longer-password"})
    assert refused.status_code == 400 and "Current password is incorrect" in refused.text
    assert client.get("/", headers={"accept": "text/html"}, follow_redirects=False).status_code == 200
    fresh = TestClient(client.app)
    assert _sign_in(fresh, "wrongcur@example.edu", password).status_code == 303


def test_logout_clears_the_cookie_and_signs_the_browser_out(client):
    password = add_ready_user("logout@example.edu")
    _sign_in(client, "logout@example.edu", password)
    assert client.post("/logout", follow_redirects=False).status_code == 403  # no CSRF token
    use_csrf(client)
    response = client.post("/logout", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/login"
    cleared = next(c for c in response.headers.get_list("set-cookie") if c.startswith("census_session=")).lower()
    assert cleared.startswith("census_session=") and ("max-age=0" in cleared or "expires=" in cleared)
    assert client.get("/", headers={"accept": "text/html"}, follow_redirects=False).status_code == 303


@pytest.mark.parametrize("target,expected", [
    ("/batches/3", "/batches/3"), ("/batches/3?page=2", "/batches/3?page=2"),
    ("//evil.example", "/"), ("https://evil.example", "/"), ("/\\evil", "/"), (None, "/"),
    # Browsers strip tab, CR and LF from URLs, so "/\t/host" becomes protocol-relative "//host".
    ("/\t/evil.example", "/"), ("/\n/evil.example", "/"), ("/\r/evil.example", "/"), ("/ /evil.example", "/"),
    ("/%09/evil.example", "/%09/evil.example"),  # percent-encoded stays a same-site path
])
def test_post_login_redirect_stays_on_site(target, expected):
    from workbench.auth import safe_next
    assert safe_next(target) == expected


def test_an_open_page_can_ask_for_the_next_one_as_data(client):
    view = {"x-workbench-view": "1"}
    assert client.get("/layouts", headers=view).status_code == 401
    password = add_ready_user("mover@example.edu", role="admin")
    _sign_in(client, "mover@example.edu", password)
    answer = client.get("/layouts", headers=view)
    build, name = answer.headers["x-workbench-view"].split("/")
    assert f'"buildId":"{build}"' in client.get("/layouts").text
    assert name == "layout" and answer.headers["cache-control"] == "no-store"
    props = answer.json()
    assert props["read"] and props["user"]["email"] == "mover@example.edu" and "password_hash" not in answer.text
    assert client.get("/batches/999999", headers=view).status_code == 404

    # The page that shows a temporary password answers a form, so the browser must not keep it.
    use_csrf(client)
    added = client.post("/admin/users", data={"email": "new.person@example.edu"}, headers=view)
    assert added.json()["temporary"] and added.json()["read"] is False
    assert not client.get("/admin/users", headers=view).json()["temporary"]
