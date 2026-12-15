"""/admin/users: admins add, reset, disable, promote and demote accounts.

All changes go through ``workbench.accounts`` (the same service the CLI uses), so the
last-admin guard and the audit trail apply here too. CSRF is checked by the app-wide
``csrf.protect`` dependency.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from . import accounts
from .db import AuditEvent, SessionLocal, User
from .frontend import pick, render


def require_admin(request: Request) -> User:
    user = getattr(request.state, "user", None)
    if user is None or user.role != "admin":
        raise HTTPException(status_code=403, detail="Only an admin can do this.")
    return user


router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


def _page(request: Request, *, status_code: int = 200, error: str | None = None,
          notice: str | None = None, temporary: tuple[str, str] | None = None):
    with SessionLocal() as session:
        users = accounts.list_accounts(session)
        emails = dict(session.execute(select(User.id, User.email)).all())
        events = session.scalars(select(AuditEvent).where(AuditEvent.target.like("user:%"))
                                 .order_by(AuditEvent.id.desc()).limit(25)).all()
    return render(request, "accounts", {
        "users": users, "events": [{**pick(e, "created_at", "action", "target"),
                                     "actor": emails.get(e.actor_id, "command line")} for e in events], "error": error, "notice": notice,
        "temporary": temporary, "roles": accounts.ROLES,
    }, status_code=status_code)


def _change(request: Request, fn, email: str, notice: str):
    with SessionLocal() as session:
        try:
            result = fn(session, email, actor=request.state.user)
        except accounts.AccountError as exc:
            return None, _page(request, status_code=409 if isinstance(exc, accounts.LastAdminError) else 400,
                               error=str(exc))
    return result, RedirectResponse(f"/admin/users?notice={notice}", status_code=303)


def _email_for(user_id: int) -> str:
    with SessionLocal() as session:
        email = session.scalar(select(User.email).where(User.id == user_id))
    if email is None:
        raise HTTPException(status_code=404, detail="User not found")
    return email


NOTICES = {"disabled": "Account disabled; its sessions have ended.", "promoted": "Account is now an admin.",
           "demoted": "Account is now a reviewer."}


@router.get("/users")
def users_page(request: Request, notice: str | None = None):
    return _page(request, notice=NOTICES.get(notice or ""))


@router.post("/users")
def add_user(request: Request, email: str = Form(...), role: str = Form("reviewer")):
    with SessionLocal() as session:
        try:
            password = accounts.add_user(session, email, actor=request.state.user, role=role)
        except accounts.AccountError as exc:
            return _page(request, status_code=400, error=str(exc))
    return _page(request, temporary=(email.strip().lower(), password))


@router.post("/users/{user_id}/reset")
def reset_password(request: Request, user_id: int):
    email = _email_for(user_id)
    password, response = _change(request, accounts.reset_password, email, "reset")
    if password is None:
        return response
    return _page(request, temporary=(email, password))


@router.post("/users/{user_id}/disable")
def disable_user(request: Request, user_id: int):
    return _change(request, accounts.disable_user, _email_for(user_id), "disabled")[1]


@router.post("/users/{user_id}/promote")
def promote_user(request: Request, user_id: int):
    return _change(request, accounts.promote, _email_for(user_id), "promoted")[1]


@router.post("/users/{user_id}/demote")
def demote_user(request: Request, user_id: int):
    return _change(request, accounts.demote, _email_for(user_id), "demoted")[1]
