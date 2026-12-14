"""Self sign-up and password reset by emailed link, for UT Austin addresses only.

Flow: someone enters their email on /signup. If the address is in an allowed domain
(``WORKBENCH_SIGNUP_DOMAINS``, default utexas.edu, eid.utexas.edu, my.utexas.edu) we
email a link; following it lets them choose a password. Nobody gets an account
without proving they read that mailbox, so typing a colleague's address gets you
nothing. The same link resets the password of an existing active account, and the
page answers the same way either way, so it doesn't reveal who has an account.
Disabled accounts get no link: an admin disabled them, and only an admin re-enables.

Links are stateless HMAC tokens that carry the account's current state ("new", or the
user's id and session_version). Using a link creates the account or changes the
password, which changes that state, so each link works once. They expire after an hour.

Mail goes out through Amazon SES on AWS (``WORKBENCH_MAIL_BACKEND=ses``, using the
instance's IAM role) or any SMTP server. With neither, the link is written to the
server log, which is enough for local testing and lets an admin hand a link over.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import smtplib
import ssl
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import auth
from .db import User, write_tx
from .services import record_audit

log = logging.getLogger(__name__)

DEFAULT_DOMAINS = "utexas.edu,eid.utexas.edu,my.utexas.edu"
LINK_SECONDS = 60 * 60
# Mail-bombing guard: links per address and links overall, per hour.
MAX_LINKS_PER_EMAIL, MAX_LINKS_TOTAL, LINK_WINDOW = 3, 200, 60 * 60
_LOCAL_PART = re.compile(r"^[a-z0-9](?:[a-z0-9._%+-]{0,62}[a-z0-9_%+-])?$")

_SENT: dict[str, deque] = defaultdict(deque)
_SENT_TOTAL: deque = deque()


class SignupError(ValueError):
    """Shown to the person as is."""


class SignupThrottled(SignupError):
    """Too many links for one address, or overall, in the last hour."""


def _env_flag(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


def enabled() -> bool:
    return _env_flag("WORKBENCH_SIGNUP", True)


def allowed_domains() -> tuple[str, ...]:
    raw = os.environ.get("WORKBENCH_SIGNUP_DOMAINS", DEFAULT_DOMAINS)
    return tuple(d.strip().lower() for d in raw.split(",") if d.strip())


def domains_text() -> str:
    names = [f"@{d}" for d in allowed_domains()]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def check_email(email: str) -> str:
    """The normalized address, or SignupError if it may not sign up.

    The domain must equal an allowed one exactly (no subdomains, no look-alikes), and
    the local part is kept to plain ASCII so the address is safe in a mail header.
    """
    email = auth.normalize_email(email)
    local, at, domain = email.rpartition("@")
    if not at or len(email) > 254 or not _LOCAL_PART.match(local) or ".." in local:
        raise SignupError("Enter a valid email address.")
    if domain not in allowed_domains():
        raise SignupError(f"Sign-up is limited to UT Austin addresses ({domains_text()}).")
    return email


# --- links -----------------------------------------------------------------

def _state(user: User | None) -> str:
    return "new" if user is None else f"{user.id}-{user.session_version}"


def _sign(payload: str) -> str:
    return hmac.new(auth._SECRET, b"signup|" + payload.encode(), hashlib.sha256).hexdigest()


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _unb64(text: str) -> str:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)).decode()


def _user(s: Session, email: str) -> User | None:
    return s.scalar(select(User).where(User.email == email))


def make_token(email: str, user: User | None, now: float | None = None) -> str:
    expires = int((now or time.time()) + LINK_SECONDS)
    payload = f"{_b64(email)}.{expires}.{_state(user)}"
    return f"{payload}.{_sign(payload)}"


@dataclass(frozen=True)
class LinkTarget:
    email: str
    existing: bool  # True: choosing a new password for an account that exists


def read_token(s: Session, token: str | None, now: float | None = None) -> LinkTarget:
    """What a link is for, or SignupError if it is forged, expired, used or superseded."""
    invalid = SignupError("This link has expired or was already used. Request a new one below.")
    try:
        email_b64, expires, state, signature = (token or "").split(".")
        payload = f"{email_b64}.{expires}.{state}"
        if not hmac.compare_digest(signature, _sign(payload)) or int(expires) < (now or time.time()):
            raise invalid
        email = check_email(_unb64(email_b64))
    except (ValueError, UnicodeDecodeError) as exc:
        raise invalid from exc
    user = _user(s, email)
    if (user is not None and not user.active) or _state(user) != state:
        raise invalid
    return LinkTarget(email, existing=user is not None)


def _throttled(email: str, now: float) -> bool:
    for queue in (_SENT[email], _SENT_TOTAL):
        while queue and queue[0] < now - LINK_WINDOW:
            queue.popleft()
    return len(_SENT[email]) >= MAX_LINKS_PER_EMAIL or len(_SENT_TOTAL) >= MAX_LINKS_TOTAL


@dataclass(frozen=True)
class Link:
    email: str
    token: str
    existing: bool


def request_link(s: Session, email: str, now: float | None = None) -> Link | None:
    """Check the address and make a link for it; None when nothing should be sent.

    Raises SignupError for an address outside the allowed domains or when too many
    links were sent recently. Returns None for a disabled account; callers show the
    same "check your email" page as for a link that was sent.
    """
    email = check_email(email)
    now = now or time.time()
    if _throttled(email, now):
        raise SignupThrottled("Too many links were requested for this address. Wait an hour and try again.")
    user = _user(s, email)
    s.rollback()  # end the read so a later write_tx starts clean
    if user is not None and not user.active:
        return None
    _SENT[email].append(now)
    _SENT_TOTAL.append(now)
    return Link(email, make_token(email, user, now), existing=user is not None)


def complete(s: Session, token: str, password: str, now: float | None = None) -> User:
    """Create the account (reviewer) or set the new password; the link stops working."""
    auth.validate_new_password(password)
    with write_tx(s):
        target = read_token(s, token, now)  # re-read inside the write lock: one use only
        user = _user(s, target.email)
        if user is None:
            user = User(email=target.email, password_hash=auth.hash_password(password),
                        role="reviewer", must_change_password=False)
            s.add(user)
            s.flush()
            action, before = "user_signed_up", None
        else:
            before = {"role": user.role, "active": bool(user.active),
                      "must_change_password": bool(user.must_change_password)}
            user.password_hash = auth.hash_password(password)
            user.must_change_password = False
            user.session_version += 1  # ends other sessions and spends this link
            action = "password_reset_by_email"
        record_audit(s, actor=user, action=action, target=f"user:{user.email}", before=before,
                     after={"role": user.role, "active": bool(user.active),
                            "must_change_password": False})
    auth._FAILURES.pop(target.email, None)
    s.refresh(user)
    s.expunge(user)
    return user


# --- mail --------------------------------------------------------------------
# WORKBENCH_MAIL_BACKEND: "ses" (Amazon SES API with the host's IAM role; the AWS
# deployment), "smtp" (WORKBENCH_SMTP_*), or "log" (write the link to the server log).
# Unset: smtp when WORKBENCH_SMTP_HOST is set, otherwise log.

def public_url() -> str:
    return (os.environ.get("WORKBENCH_PUBLIC_URL") or "").rstrip("/")


def smtp_host() -> str:
    return os.environ.get("WORKBENCH_SMTP_HOST", "").strip()


def mail_from() -> str:
    return (os.environ.get("WORKBENCH_MAIL_FROM") or os.environ.get("WORKBENCH_SMTP_USER", "")).strip()


def mail_backend() -> str:
    backend = os.environ.get("WORKBENCH_MAIL_BACKEND", "").strip().lower()
    return backend or ("smtp" if smtp_host() else "log")


def configuration_problem() -> str | None:
    """Why sign-up can't run as configured, or None."""
    if not enabled():
        return "Sign-up is turned off. Ask a project admin for an account."
    backend = mail_backend()
    missing = []
    if backend not in {"ses", "smtp", "log"}:
        missing.append(f"WORKBENCH_MAIL_BACKEND={backend!r} (use ses, smtp or log)")
    if backend in {"ses", "smtp"}:
        # Never build emailed links from the request's Host header: an attacker could
        # point the link at their own site and collect the token.
        if not public_url():
            missing.append("WORKBENCH_PUBLIC_URL")
        if not mail_from():
            missing.append("WORKBENCH_MAIL_FROM")
        if backend == "smtp" and not smtp_host():
            missing.append("WORKBENCH_SMTP_HOST")
    if missing:
        log.error("Sign-up is unavailable; missing or invalid settings: %s", ", ".join(missing))
        return "Sign-up isn't set up on this server yet. Ask a project admin for an account."
    return None


def link_url(link: Link, request_base: str) -> str:
    base = public_url() or request_base.rstrip("/")
    return f"{base}/signup/complete?token={link.token}"


def _subject_and_body(link: Link, url: str) -> tuple[str, str]:
    if link.existing:
        subject = "Reset your Census Review Workbench password"
        intro = "Someone (hopefully you) asked to reset the password for this address."
        action = "choose a new password"
    else:
        subject = "Finish creating your Census Review Workbench account"
        intro = "Someone (hopefully you) asked to create a Census Review Workbench account for this address."
        action = "choose a password and finish signing up"
    body = (f"{intro}\n\nOpen this link within an hour to {action}:\n\n{url}\n\n"
            "The link works once. If you didn't ask for this, ignore this email; nothing changes.\n")
    return subject, body


def _send_smtp(link: Link, subject: str, body: str) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = mail_from(), link.email, subject
    message.set_content(body)
    host, port = smtp_host(), int(os.environ.get("WORKBENCH_SMTP_PORT", "587"))
    user, password = os.environ.get("WORKBENCH_SMTP_USER", ""), os.environ.get("WORKBENCH_SMTP_PASSWORD", "")
    context = ssl.create_default_context()
    server = (smtplib.SMTP_SSL(host, port, timeout=15, context=context) if port == 465
              else smtplib.SMTP(host, port, timeout=15))
    with server:
        if port != 465 and _env_flag("WORKBENCH_SMTP_STARTTLS", True):
            server.starttls(context=context)
        if user:
            server.login(user, password)
        server.send_message(message)


def _send_ses(link: Link, subject: str, body: str) -> None:
    import boto3  # only the AWS deployment needs it
    region = os.environ.get("WORKBENCH_SES_REGION") or os.environ.get("AWS_REGION") or None
    boto3.client("sesv2", region_name=region).send_email(
        FromEmailAddress=mail_from(),
        Destination={"ToAddresses": [link.email]},
        Content={"Simple": {"Subject": {"Data": subject, "Charset": "UTF-8"},
                            "Body": {"Text": {"Data": body, "Charset": "UTF-8"}}}},
    )


def send_link(link: Link, url: str) -> None:
    """Email the link (or log it with the log backend). Never raises."""
    backend = mail_backend()
    if backend == "log":
        log.warning("Mail backend is 'log': sign-up link for %s (not emailed): %s", link.email, url)
        return
    subject, body = _subject_and_body(link, url)
    try:
        (_send_ses if backend == "ses" else _send_smtp)(link, subject, body)
        log.info("Sent a %s link to %s via %s", "reset" if link.existing else "sign-up", link.email, backend)
    except Exception:  # noqa: BLE001 - the page already answered; log for the admin
        log.exception("Could not email the sign-up link to %s via %s", link.email, backend)


def reset_throttle() -> None:
    """Tests only."""
    _SENT.clear()
    _SENT_TOTAL.clear()
