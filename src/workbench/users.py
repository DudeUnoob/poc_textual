"""Manage reviewer accounts from the command line.

    python -m workbench.users add someone@utexas.edu      # prints a temporary password
    python -m workbench.users reset someone@utexas.edu    # new temporary password
    python -m workbench.users disable someone@utexas.edu
    python -m workbench.users promote someone@utexas.edu  # make an admin
    python -m workbench.users demote someone@utexas.edu   # back to reviewer
    python -m workbench.users list

The same rules as /admin/users apply (workbench.accounts): temporary passwords must
be changed at the next sign-in, the last active admin can't be disabled or demoted,
and every change is written to audit_events.
"""
from __future__ import annotations

import argparse

from sqlalchemy import select

from . import accounts
from .auth import normalize_email
from .db import SessionLocal, User, init_db


def _run(fn, *args):
    with SessionLocal() as session:
        try:
            return fn(session, *args)
        except accounts.AccountError as exc:
            raise SystemExit(str(exc)) from None


def add_user(email: str) -> str:
    return _run(accounts.add_user, email)


def reset_user(email: str) -> str:
    return _run(accounts.reset_password, email)


def disable_user(email: str) -> None:
    _run(accounts.disable_user, email)


def promote_user(email: str) -> None:
    _run(accounts.promote, email)


def demote_user(email: str) -> None:
    _run(accounts.demote, email)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m workbench.users")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("add", "reset", "disable", "promote", "demote"):
        sub.add_parser(name).add_argument("email")
    sub.add_parser("list")
    args = parser.parse_args(argv)
    init_db()
    email = normalize_email(getattr(args, "email", ""))
    if args.command == "add":
        print(f"Created {email}. Temporary password: {add_user(args.email)}")
        print("They must change it the first time they sign in.")
    elif args.command == "reset":
        print(f"New temporary password for {email}: {reset_user(args.email)}")
    elif args.command == "disable":
        disable_user(args.email)
        print(f"Disabled {email} and ended their sessions.")
    elif args.command == "promote":
        promote_user(args.email)
        print(f"{email} is now an admin.")
    elif args.command == "demote":
        demote_user(args.email)
        print(f"{email} is now a reviewer.")
    else:
        with SessionLocal() as session:
            for user in session.scalars(select(User).order_by(User.email)):
                flags = "must change password" if user.must_change_password else ""
                print(f"{user.email}\t{user.role}\t{'active' if user.active else 'disabled'}"
                      f"\t{user.created_at:%Y-%m-%d}\t{flags}".rstrip())


if __name__ == "__main__":
    main()
