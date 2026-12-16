"""Email + password sign-in for the workbench.

Passwords are hashed with scrypt (standard library). A signed, HttpOnly,
SameSite=Strict cookie carries ``user_id.session_version.expiry.signature``;
SameSite=Strict keeps other sites from submitting forms with it. Changing a
password or disabling a user bumps ``session_version``, which ends that
user's existing sessions.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
from collections import deque
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import User

COOKIE_NAME = "census_session"
SESSION_SECONDS = 12 * 60 * 60
MIN_PASSWORD_LENGTH = 12
PUBLIC_PATHS = {"/login", "/healthz", "/favicon.ico"}
PUBLIC_PREFIXES = ("/static/",)

_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
_SECRET = (os.environ.get("WORKBENCH_SECRET_KEY") or "").encode() or secrets.token_bytes(32)
COOKIE_SECURE = os.environ.get("WORKBENCH_COOKIE_SECURE", "").lower() in {"1", "true", "yes"}

# Count failures against the current credential. An admin or the CLI may reset
# the password in a different process. The committed session version identifies
# the change to every worker without sharing password material.
_FAILURES: dict[str, tuple[tuple[int, int] | None, deque[float]]] = {}
MAX_FAILURES, FAILURE_WINDOW = 5, 15 * 60


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_b64, digest_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), dklen=32, **_SCRYPT)
        return hmac.compare_digest(digest, base64.b64decode(digest_b64))
    except (ValueError, TypeError):
        return False


def validate_new_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")


def _sign(payload: str) -> str:
    return hmac.new(_SECRET, payload.encode(), hashlib.sha256).hexdigest()


def issue_session(user: User, now: float | None = None) -> str:
    expires = int((now or time.time()) + SESSION_SECONDS)
    payload = f"{user.id}.{user.session_version}.{expires}"
    return f"{payload}.{_sign(payload)}"


def user_from_session(session: Session, token: str | None, now: float | None = None) -> User | None:
    if not token:
        return None
    try:
        user_id, version, expires, signature = token.split(".")
        payload = f"{user_id}.{version}.{expires}"
        if not hmac.compare_digest(signature, _sign(payload)) or int(expires) < (now or time.time()):
            return None
        user = session.get(User, int(user_id))
    except (ValueError, TypeError):
        return None
    if not user or not user.active or user.session_version != int(version):
        return None
    return user


def session_still_valid(token: str | None) -> bool:
    """Re-check a session cookie (long-lived streams call this; it opens its own DB session)."""
    from .db import SessionLocal
    with SessionLocal() as session:
        return user_from_session(session, token) is not None


def throttled(email: str, now: float | None = None) -> bool:
    now = now or time.time()
    entry = _FAILURES.get(normalize_email(email))
    if entry is None:
        return False
    _, attempts = entry
    while attempts and attempts[0] < now - FAILURE_WINDOW:
        attempts.popleft()
    return len(attempts) >= MAX_FAILURES


def authenticate(session: Session, email: str, password: str) -> User | None:
    email = normalize_email(email)
    user = session.scalar(select(User).where(User.email == email))
    credential = (user.id, user.session_version) if user else None
    entry = _FAILURES.get(email)
    if entry is None or entry[0] != credential:
        entry = (credential, deque())
        _FAILURES[email] = entry
    if throttled(email):
        return None
    # Hash even for unknown emails so response time doesn't reveal which accounts exist.
    ok = verify_password(password, user.password_hash if user else hash_password("timing-equalizer"))
    if user and user.active and ok:
        if _FAILURES.get(email) is entry:
            _FAILURES.pop(email, None)
        return user
    entry[1].append(time.time())
    return None


def safe_next(target: str | None) -> str:
    """Only allow same-site relative redirects after sign-in.

    Browsers strip tab, CR and LF from URLs, so "/\\t/host" would become the
    protocol-relative "//host"; any whitespace or control character is refused.
    """
    if (not target or not target.startswith("/") or target.startswith("//") or "\\" in target
            or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7f for ch in target)):
        return "/"
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return "/"
    return target


def is_public(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)
