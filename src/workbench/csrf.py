"""Double-submit CSRF tokens.

Every browser gets a random token in an HttpOnly, SameSite=Strict cookie. Pages put
the same token in a hidden ``csrf_token`` form field (``csrf_field``) and in a
``<meta name="csrf-token">`` tag that scripts send back as ``X-CSRF-Token``.

``protect`` is a route dependency installed on the whole app: every state-changing
request except sign-in must echo the cookie's token, otherwise it gets 403. The check
never runs in middleware, so upload bodies are parsed only once, by the route (FastAPI
and Starlette cache the parsed form on the request).
"""
from __future__ import annotations

import hmac
import secrets

from fastapi import HTTPException, Request, Response
from markupsafe import Markup, escape

from . import auth

COOKIE_NAME = "census_csrf"
HEADER_NAME = "X-CSRF-Token"
FIELD_NAME = "csrf_token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}
# Sign-in has no session yet; SameSite=Strict on the session cookie still covers it.
EXEMPT_PATHS = {"/login"}
_FORM_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")


def _valid(token: str | None) -> bool:
    return bool(token) and 20 <= len(token) <= 128 and token.isascii()


def token_for(request: Request) -> str:
    """The browser's token, or a new one (stored on request.state for templates)."""
    token = getattr(request.state, "csrf_token", None)
    if token:
        return token
    token = request.cookies.get(COOKIE_NAME)
    if not _valid(token):
        token = secrets.token_urlsafe(32)
    request.state.csrf_token = token
    return token


def set_cookie(request: Request, response: Response) -> None:
    """Send the token cookie when the browser doesn't have it yet."""
    token = getattr(request.state, "csrf_token", None)
    if token and request.cookies.get(COOKIE_NAME) != token:
        response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="strict",
                            secure=auth.COOKIE_SECURE, path="/")


def csrf_field(request: Request) -> Markup:
    """Hidden form input carrying this browser's token (Jinja global)."""
    return Markup(f'<input type="hidden" name="{FIELD_NAME}" value="{escape(token_for(request))}">')


async def protect(request: Request) -> None:
    """Refuse state-changing requests whose token doesn't match the cookie (403)."""
    if request.method in SAFE_METHODS or request.url.path in EXEMPT_PATHS:
        return
    expected = request.cookies.get(COOKIE_NAME)
    sent = request.headers.get(HEADER_NAME)
    if not sent and request.headers.get("content-type", "").startswith(_FORM_TYPES):
        sent = (await request.form()).get(FIELD_NAME)
    if not (_valid(expected) and isinstance(sent, str) and hmac.compare_digest(sent, expected)):
        raise HTTPException(status_code=403, detail="This form expired or came from another site. "
                                                    "Reload the page and try again.")
