"""The two refusals the rate limiter hands to HTTP: one 429 shape, one failed-auth charge.

They lived in `app.py` beside the guard, which was the only caller. The browser sign-in
routes are public paths — the guard never sees them — so they have to charge the same
bucket themselves (F-23): a control that only the guard can reach is a control the one
unauthenticated credential check in the API does not have.
"""

from __future__ import annotations

from litestar import Request, Response

from .ratelimit import RateLimiter, RouteClass, public_client_ip

__all__ = ["charge_failed_auth", "rate_limited"]


def rate_limited(retry_after: int) -> Response[dict[str, object]]:
    """One 429 shape for both budgets.

    The message names no limit and no bucket: a caller learns when to retry, not how to
    map the deployment's budget.
    """
    return Response(
        {"error": {"code": "RateLimited", "message": "too many requests; retry later"}},
        status_code=429,
        headers={"Retry-After": str(retry_after)},
    )


def charge_failed_auth(
    request: Request, limiter: RateLimiter
) -> Response[dict[str, object]] | None:
    """Charge one failed authentication to the client address; answer 429 when spent.

    `None` means "let the 401 through": either the budget is not spent, or the caller has
    no public address to charge (loopback CLI, a probe inside the compose network, a test
    transport). The 401 itself is the caller's, so a refusal keeps the shape a client
    already knows - the throttle only replaces it once the address is out of budget.
    """
    # Edge middleware has already replaced the socket peer with the validated client IP.
    # Never inspect X-Forwarded-For here: doing so would re-open the trust decision.
    address = public_client_ip(request.scope.get("client"), None)
    if address is None:
        return None
    retry_after = limiter.check(f"ip:{address}", RouteClass.auth)
    if retry_after is None:
        return None
    request.state.rate_limited = True
    return rate_limited(retry_after)
