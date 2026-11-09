"""Browser session bootstrap: a same-site HttpOnly cookie plus double-submit CSRF."""

from __future__ import annotations

import hmac
import secrets
from datetime import UTC, datetime
from typing import Any

from litestar import Request, Response, get, post
from litestar.datastructures import State
from ocrrag_services import Unauthenticated

from ..auth import Authenticator
from ..openapi import errors

SESSION_COOKIE = "ocrrag.refresh"
CSRF_COOKIE = "ocrrag.csrf"
CSRF_HEADER = "x-ocrrag-csrf"
REFRESH_PATH = "/v1/auth"
REFRESH_MAX_AGE_S = 90 * 24 * 60 * 60


def _cookie(
    response: Response,
    request: Request,
    key: str,
    value: str,
    *,
    http_only: bool,
    max_age: int,
    path: str = REFRESH_PATH,
) -> None:
    response.set_cookie(
        key=key,
        value=value,
        max_age=max_age,
        path=path,
        secure=request.url.scheme == "https",
        httponly=http_only,
        samesite="lax",
    )


def _clear_cookie(response: Response, key: str) -> None:
    # Cookie identity is its name/path/domain; Litestar's helper emits max-age=0.
    # Secure/HttpOnly attributes do not need to be repeated for browser deletion.
    response.delete_cookie(key=key, path=REFRESH_PATH)


@get("/auth/csrf")
async def csrf(request: Request) -> Response[dict[str, str]]:
    """Issue a short-lived double-submit value; it is deliberately readable by JS."""
    value = secrets.token_urlsafe(32)
    response = Response({"csrf_token": value}, headers={"Cache-Control": "no-store"})
    _cookie(
        response,
        request,
        CSRF_COOKIE,
        value,
        http_only=False,
        max_age=REFRESH_MAX_AGE_S,
        path="/",
    )
    return response


@post("/auth/refresh", status_code=200, responses=errors(401))
async def refresh(request: Request, state: State) -> Response[Any]:
    """Validate a bearer (initial login) or refresh cookie and return it to tab memory."""
    csrf_cookie = request.cookies.get(CSRF_COOKIE, "")
    csrf_header = request.headers.get(CSRF_HEADER, "")
    if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
        raise Unauthenticated("CSRF validation failed")

    scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
    token = supplied.strip() if scheme.lower() == "bearer" else ""
    if not token:
        token = request.cookies.get(SESSION_COOKIE, "")
    if not token:
        return _unauthorized(request)

    authenticator: Authenticator = state.authenticator
    try:
        await authenticator.authenticate_token(token, request)
    except Unauthenticated:
        key_id = getattr(request.state, "key_id", None)
        if key_id is not None:
            state.keyring.count_refusal(key_id)
        return _unauthorized(request)

    expiry: datetime | None = getattr(request.state, "auth_expires_at", None)
    max_age = REFRESH_MAX_AGE_S
    if expiry is not None:
        max_age = min(max_age, max(0, int((expiry - datetime.now(UTC)).total_seconds())))
    response = Response(
        {"access_token": token},
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )
    _cookie(response, request, SESSION_COOKIE, token, http_only=True, max_age=max_age)
    return response


def _unauthorized(request: Request) -> Response[Any]:
    response = Response(
        {"error": {"code": "Unauthenticated", "message": "a valid key is required"}},
        status_code=401,
        headers={"WWW-Authenticate": "Bearer"},
    )
    _clear_cookie(response, SESSION_COOKIE)
    return response
