"""Manage reviewer accounts from the command line.

    python -m workbench.users add someone@utexas.edu   # prints a temporary password
    python -m workbench.users reset someone@utexas.edu # new temporary password
    python -m workbench.users disable someone@utexas.edu
    python -m workbench.users list
"""
from __future__ import annotations

import argparse
import secrets

from sqlalchemy import select

from .auth import hash_password, normalize_email
from .db import SessionLocal, User, init_db


def _temporary_password() -> str:
    return secrets.token_urlsafe(12)  # 16 characters


def add_user(email: str) -> str:
    email = normalize_email(email)
    if "@" not in email:
        raise SystemExit(f"Not an email address: {email!r}")
    password = _temporary_password()
    with SessionLocal() as session:
        if session.scalar(select(User).where(User.email == email)):
            raise SystemExit(f"{email} already exists; use 'reset' to issue a new password.")
        session.add(User(email=email, password_hash=hash_password(password)))
        session.commit()
    return password


def reset_user(email: str) -> str:
    password = _temporary_password()
    with SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == normalize_email(email)))
        if not user:
            raise SystemExit(f"No user {email}")
        user.password_hash, user.active = hash_password(password), True
        user.session_version += 1
        session.commit()
    return password


def disable_user(email: str) -> None:
    with SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == normalize_email(email)))
        if not user:
            raise SystemExit(f"No user {email}")
        user.active = False
        user.session_version += 1
        session.commit()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m workbench.users")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("add", "reset", "disable"):
        sub.add_parser(name).add_argument("email")
    sub.add_parser("list")
    args = parser.parse_args()
    init_db()
    if args.command == "add":
        print(f"Created {normalize_email(args.email)}. Temporary password: {add_user(args.email)}")
        print("Ask them to sign in and change it under 'Change password'.")
    elif args.command == "reset":
        print(f"New temporary password for {normalize_email(args.email)}: {reset_user(args.email)}")
    elif args.command == "disable":
        disable_user(args.email)
        print(f"Disabled {normalize_email(args.email)} and ended their sessions.")
    else:
        with SessionLocal() as session:
            for user in session.scalars(select(User).order_by(User.email)):
                print(f"{user.email}\t{'active' if user.active else 'disabled'}\t{user.created_at:%Y-%m-%d}")


if __name__ == "__main__":
    main()
