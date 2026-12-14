from __future__ import annotations

import re
import sys
import types
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from conftest import add_ready_user, csrf_token


@pytest.fixture()
def client(monkeypatch):
    from workbench import signup
    from workbench.web import app
    for name in ("WORKBENCH_SIGNUP", "WORKBENCH_SIGNUP_DOMAINS", "WORKBENCH_MAIL_BACKEND",
                 "WORKBENCH_SMTP_HOST", "WORKBENCH_PUBLIC_URL", "WORKBENCH_MAIL_FROM"):
        monkeypatch.delenv(name, raising=False)
    signup.reset_throttle()
    sent = []
    monkeypatch.setattr(signup, "send_link", lambda link, url: sent.append((link, url)))
    with TestClient(app) as test_client:
        test_client.sent = sent
        yield test_client


def _email(domain="utexas.edu"):
    return f"analyst{uuid.uuid4().hex[:8]}@{domain}"


def _request(client, email, reset=0):
    return client.post("/signup", data={"email": email, "reset": reset, "csrf_token": csrf_token(client)})


def _token(url):
    return re.search(r"token=([^&\s]+)", url).group(1)


def _complete(client, token, password="a-long-pilot-password", confirm=None):
    return client.post("/signup/complete", follow_redirects=False,
                       data={"token": token, "new": password, "confirm": confirm or password,
                             "csrf_token": csrf_token(client)})


def _user(email):
    from workbench.db import SessionLocal, User
    with SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == email))
        if user:
            session.expunge(user)
        return user


@pytest.mark.parametrize("domain", ["utexas.edu", "eid.utexas.edu", "my.utexas.edu"])
def test_ut_addresses_get_a_link_and_become_reviewers(client, domain):
    email = _email(domain)
    page = _request(client, email.upper())
    assert page.status_code == 200 and "a link is on its way" in page.text
    assert _user(email) is None  # nothing exists until the mailbox owner follows the link
    (link, url), = client.sent
    assert link.email == email and not link.existing
    form = client.get(f"/signup/complete?token={_token(url)}")
    assert form.status_code == 200 and email in form.text
    assert form.headers["referrer-policy"] == "no-referrer"
    done = _complete(client, _token(url))
    assert done.status_code == 303 and done.headers["location"] == "/"
    user = _user(email)
    assert user.role == "reviewer" and user.active and not user.must_change_password
    assert client.get("/", headers={"accept": "text/html"}, follow_redirects=False).status_code == 200


@pytest.mark.parametrize("email", [
    "someone@gmail.com", "someone@austin.utexas.edu", "someone@utexas.edu.evil.com",
    "someone@evilutexas.edu", "a@utexas.edu@gmail.com", "еve@utexas.edu", "bad\nCc: x@y.z@utexas.edu",
    "@utexas.edu", "a..b@utexas.edu"])
def test_other_addresses_are_refused(client, email):
    page = _request(client, email)
    assert page.status_code == 400
    assert not client.sent


def test_a_link_works_once_and_a_tampered_one_not_at_all(client):
    email = _email()
    _request(client, email)
    _request(client, email)  # a second, older-state link
    token = _token(client.sent[0][1])
    forged = token[:-1] + ("0" if token[-1] != "0" else "1")
    assert _complete(client, forged).status_code == 400
    assert _complete(client, token).status_code == 303
    assert _complete(client, token).status_code == 400
    assert _complete(client, _token(client.sent[1][1])).status_code == 400
    assert "no longer valid" in client.get(f"/signup/complete?token={token}").text


def test_expired_link_is_refused():
    from workbench import signup
    from workbench.db import SessionLocal
    email = _email()
    token = signup.make_token(email, None, now=1_000)
    with SessionLocal() as session, pytest.raises(signup.SignupError):
        signup.read_token(session, token, now=1_000 + signup.LINK_SECONDS + 1)


def test_short_or_mismatched_password_keeps_the_link(client):
    email = _email()
    _request(client, email)
    token = _token(client.sent[0][1])
    assert _complete(client, token, "short").status_code == 400
    assert _complete(client, token, "a-long-pilot-password", "a-different-password").status_code == 400
    assert _user(email) is None
    assert _complete(client, token).status_code == 303


def test_existing_account_gets_a_reset_link_that_ends_old_sessions(client):
    email = _email()
    add_ready_user(email)
    old = TestClient(client.app)
    assert old.post("/login", data={"email": email, "password": "a-long-test-password"},
                    follow_redirects=False).status_code == 303
    page = _request(client, email, reset=1)
    assert "a link is on its way" in page.text
    (link, url), = client.sent
    assert link.existing
    assert _complete(client, _token(url), "a-brand-new-password").status_code == 303
    assert old.get("/", headers={"accept": "text/html"}, follow_redirects=False).status_code == 303
    from workbench import auth
    assert auth.verify_password("a-brand-new-password", _user(email).password_hash)


def test_disabled_account_gets_no_link_and_the_same_answer(client):
    from workbench.db import SessionLocal
    from workbench.accounts import disable_user
    email = _email()
    add_ready_user(email)
    add_ready_user(_email(), role="admin")  # so disabling isn't blocked as the last admin
    with SessionLocal() as session:
        disable_user(session, email)
    page = _request(client, email)
    assert page.status_code == 200 and "a link is on its way" in page.text
    assert not client.sent


def test_link_issued_before_disable_stops_working(client):
    from workbench.db import SessionLocal
    from workbench.accounts import disable_user
    email = _email()
    add_ready_user(email)
    add_ready_user(_email(), role="admin")
    _request(client, email, reset=1)
    with SessionLocal() as session:
        disable_user(session, email)
    assert _complete(client, _token(client.sent[0][1])).status_code == 400
    assert not _user(email).active


def test_requests_are_throttled_per_address(client):
    email = _email()
    for _ in range(3):
        assert _request(client, email).status_code == 200
    assert _request(client, email).status_code == 429
    assert len(client.sent) == 3


def test_signup_needs_the_csrf_token(client):
    response = client.post("/signup", data={"email": _email()})
    assert response.status_code == 403 and not client.sent


def test_sign_up_can_be_turned_off(client, monkeypatch):
    monkeypatch.setenv("WORKBENCH_SIGNUP", "off")
    assert "Create an account" not in client.get("/login").text
    assert _request(client, _email()).status_code == 503
    assert not client.sent


def test_real_mail_needs_a_public_url(client, monkeypatch):
    """Emailed links must never be built from the request's Host header."""
    monkeypatch.setenv("WORKBENCH_MAIL_BACKEND", "ses")
    monkeypatch.setenv("WORKBENCH_MAIL_FROM", "census-workbench@utexas.edu")
    assert _request(client, _email()).status_code == 503
    monkeypatch.setenv("WORKBENCH_PUBLIC_URL", "https://example.cloudfront.net/")
    assert _request(client, _email()).status_code == 200
    assert client.sent[0][1].startswith("https://example.cloudfront.net/signup/complete?token=")


def test_ses_backend_sends_from_the_configured_sender(monkeypatch):
    from workbench import signup
    calls = {}

    class FakeSes:
        def send_email(self, **kwargs):
            calls.update(kwargs)

    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(
        client=lambda service, region_name=None: calls.update(service=service, region=region_name) or FakeSes()))
    monkeypatch.setenv("WORKBENCH_MAIL_BACKEND", "ses")
    monkeypatch.setenv("WORKBENCH_MAIL_FROM", "census-workbench@utexas.edu")
    monkeypatch.setenv("AWS_REGION", "us-east-2")
    link = signup.Link("analyst@utexas.edu", "tok", existing=False)
    signup.send_link(link, "https://x.cloudfront.net/signup/complete?token=tok")
    assert calls["service"] == "sesv2" and calls["region"] == "us-east-2"
    assert calls["FromEmailAddress"] == "census-workbench@utexas.edu"
    assert calls["Destination"] == {"ToAddresses": ["analyst@utexas.edu"]}
    assert "token=tok" in calls["Content"]["Simple"]["Body"]["Text"]["Data"]


def test_mail_failure_is_logged_not_raised(monkeypatch, caplog):
    from workbench import signup

    def boom(*_args, **_kwargs):
        raise RuntimeError("SES says no")

    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=boom))
    monkeypatch.setenv("WORKBENCH_MAIL_BACKEND", "ses")
    monkeypatch.setenv("WORKBENCH_MAIL_FROM", "census-workbench@utexas.edu")
    signup.send_link(signup.Link("analyst@utexas.edu", "tok", False), "https://x/signup/complete?token=tok")
    assert "Could not email" in caplog.text


def test_signup_is_audited(client):
    from workbench.db import AuditEvent, SessionLocal
    email = _email()
    _request(client, email)
    _complete(client, _token(client.sent[0][1]))
    with SessionLocal() as session:
        event = session.scalar(select(AuditEvent).where(AuditEvent.target == f"user:{email}"))
        assert event.action == "user_signed_up" and event.actor_id == _user(email).id
