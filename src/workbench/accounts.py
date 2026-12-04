"""Account management shared by the CLI (``python -m workbench.users``) and /admin/users.

Every change runs in one write transaction (``write_tx``), so the last-admin guard
can't be raced, and appends an ``audit_events`` row naming who did it (``actor``;
None means the server command line). New and reset accounts get a temporary
password that must be changed at the next sign-in.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import hash_password, normalize_email
from .db import User, write_tx
from .services import record_audit

ROLES = ("reviewer", "admin")
LAST_ADMIN_MESSAGE = "At least one active admin is required."


class AccountError(ValueError):
    """An account change that isn't allowed (unknown user, bad email, last admin...)."""


class LastAdminError(AccountError):
    def __init__(self) -> None:
        super().__init__(LAST_ADMIN_MESSAGE)


@dataclass(frozen=True)
class AccountView:
    id: int
    email: str
    role: str
    active: bool
    must_change_password: bool


def temporary_password() -> str:
    return secrets.token_urlsafe(12)  # 16 characters


def _actor_id(actor: User | None) -> int | None:
    return actor.id if actor is not None else None


def _find(s: Session, email: str) -> User:
    user = s.scalar(select(User).where(User.email == normalize_email(email)))
    if user is None:
        raise AccountError(f"No user {normalize_email(email)}")
    return user


def _state(user: User) -> dict:
    return {"role": user.role, "active": bool(user.active),
            "must_change_password": bool(user.must_change_password)}


def _guard_last_admin(s: Session, user: User) -> None:
    """Refuse a change that would leave no active admin (only when the target is one)."""
    if user.role != "admin" or not user.active:
        return
    others = s.scalar(select(func.count(User.id)).where(
        User.role == "admin", User.active.is_(True), User.id != user.id)) or 0
    if others == 0:
        raise LastAdminError()


def _audit(s: Session, actor: User | None, action: str, user: User, before: dict | None) -> None:
    actor_row = s.get(User, actor.id) if actor is not None else None
    record_audit(s, actor=actor_row, action=action, target=f"user:{user.email}",
                 before=before, after=_state(user))


def list_accounts(s: Session) -> list[AccountView]:
    return [AccountView(u.id, u.email, u.role, bool(u.active), bool(u.must_change_password))
            for u in s.scalars(select(User).order_by(User.email))]


def add_user(s: Session, email: str, *, actor: User | None = None, role: str = "reviewer") -> str:
    """Create an account and return its temporary password."""
    email = normalize_email(email)
    if "@" not in email or len(email) > 254:
        raise AccountError(f"Not an email address: {email!r}")
    if role not in ROLES:
        raise AccountError(f"Role must be one of: {', '.join(ROLES)}")
    password = temporary_password()
    with write_tx(s):
        if s.scalar(select(User.id).where(User.email == email)):
            raise AccountError(f"{email} already exists; reset the password instead.")
        user = User(email=email, password_hash=hash_password(password), role=role, must_change_password=True)
        s.add(user)
        s.flush()
        _audit(s, actor, "user_added", user, None)
    return password


def reset_password(s: Session, email: str, *, actor: User | None = None) -> str:
    """Issue a new temporary password, re-enable the account and end its sessions."""
    password = temporary_password()
    with write_tx(s):
        user = _find(s, email)
        before = _state(user)
        user.password_hash, user.active, user.must_change_password = hash_password(password), True, True
        user.session_version += 1
        _audit(s, actor, "password_reset", user, before)
    return password


def disable_user(s: Session, email: str, *, actor: User | None = None) -> None:
    with write_tx(s):
        user = _find(s, email)
        _guard_last_admin(s, user)
        before = _state(user)
        user.active = False
        user.session_version += 1
        _audit(s, actor, "user_disabled", user, before)


def promote(s: Session, email: str, *, actor: User | None = None) -> None:
    with write_tx(s):
        user = _find(s, email)
        if user.role == "admin":
            return
        before = _state(user)
        user.role = "admin"
        _audit(s, actor, "user_promoted", user, before)


def demote(s: Session, email: str, *, actor: User | None = None) -> None:
    with write_tx(s):
        user = _find(s, email)
        if user.role != "admin":
            return
        _guard_last_admin(s, user)
        before = _state(user)
        user.role = "reviewer"
        _audit(s, actor, "user_demoted", user, before)
