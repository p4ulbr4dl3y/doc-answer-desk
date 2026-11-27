"""Browser session bootstrap: a same-site HttpOnly cookie plus double-submit CSRF."""

from __future__ import annotations

import hmac
import secrets
from datetime import UTC, datetime
from typing import Any, cast

from litestar import Request, Response, get, post
from litestar.datastructures import State
from ocrrag_services import Unauthenticated

from ..auth import Authenticator
from ..openapi import errors
from ..throttle import charge_failed_auth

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


@post("/auth/refresh", status_code=200, responses=errors(401, 429))
async def refresh(request: Request, state: State) -> Response[Any]:
    """Validate a bearer (initial login) or refresh cookie and return it to tab memory.

    This is a public path, so the guard never charges it: every refusal below goes
    through `_refused`, which spends the caller's failed-authentication budget and
    answers 429 once it is gone (F-23). Without that this route was the one place a
    credential could be guessed at the speed of the network.
    """
    csrf_cookie = request.cookies.get(CSRF_COOKIE, "")
    csrf_header = request.headers.get(CSRF_HEADER, "")
    if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
        return _refused(request, state, message="CSRF validation failed", clear=False)

    scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
    token = supplied.strip() if scheme.lower() == "bearer" else ""
    if not token:
        token = request.cookies.get(SESSION_COOKIE, "")
    if not token:
        return _refused(request, state)

    authenticator: Authenticator = state.authenticator
    try:
        await authenticator.authenticate_token(token, request)
    except Unauthenticated:
        key_id = getattr(request.state, "key_id", None)
        if key_id is not None:
            state.keyring.count_refusal(key_id)
        return _refused(request, state)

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


@post("/auth/logout", status_code=204, responses=errors(429))
async def logout(request: Request, state: State) -> Response[None]:
    """End the browser session: expire the refresh cookie this origin holds.

    Without this route "sign out" was a client-side gesture: the tab forgot its key, the
    cookie lived on for up to ninety days, and the next page load traded it for the key
    again (F-25). No credential is required — a tab that already lost its key must still
    be able to sign out, and the only thing a caller can do here is drop its own cookie —
    and no CSRF token either: a forged call signs the reader out and nothing more, while
    a sign-out that fails because a helper cookie expired leaves the session alive. The
    key itself is not revoked: it is the reader's API key and may be in use elsewhere;
    revoking is `DELETE /keys/{id}`.

    The call is charged to the address's `auth` budget like a failed sign-in, so a
    public route that writes a journal row cannot be driven at the speed of the network.
    """
    refusal = charge_failed_auth(request, state.limiter)
    if refusal is not None:
        # The 429 carries its own status and envelope; only the declared success is empty.
        return cast("Response[None]", refusal)
    response: Response[None] = Response(
        None, status_code=204, headers={"Cache-Control": "no-store"}
    )
    _clear_cookie(response, SESSION_COOKIE)
    response.delete_cookie(key=CSRF_COOKIE, path="/")
    return response


def _refused(
    request: Request,
    state: State,
    *,
    message: str = "a valid key is required",
    clear: bool = True,
) -> Response[Any]:
    """The 401 of a failed sign-in, or the 429 that replaces it once the budget is spent."""
    throttled = charge_failed_auth(request, state.limiter)
    if throttled is not None:
        return throttled
    response = Response(
        {"error": {"code": "Unauthenticated", "message": message}},
        status_code=401,
        headers={"WWW-Authenticate": "Bearer"},
    )
    if clear:
        _clear_cookie(response, SESSION_COOKIE)
    return response
