"""HTTP adapter: Litestar routes over `ocrrag-services` (ADR-0018).

The app owns HTTP concerns only: DTOs, status codes, error mapping and the in-process job
queue. Pipeline construction, ingest and sessions stay use cases; `Pipeline` and plugins
never appear here (ARCH030). Routes live in `routes/`, one module per resource.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final

import anyio
from litestar import Litestar, Request, Response
from litestar.di import Provide
from litestar.exceptions import (
    ClientException,
    HTTPException,
    NotFoundException,
    ValidationException,
)
from litestar.types import ASGIApp, Message, Receive, Scope, Send
from ocrrag_core import OcrRagError, Registry
from ocrrag_lib_pgstate import assert_databases_are_not_public_secrets
from ocrrag_services import (
    DEFAULT_PAGE_CACHE_ROOT,
    DEFAULT_SESSIONS_ROOT,
    DEFAULT_UPLOADS_ROOT,
    MAX_UPLOAD_BYTES,
    ChatService,
    DocumentNotFound,
    Forbidden,
    LayoutConflict,
    LayoutInvalid,
    LayoutNotFound,
    PipelineService,
    Principal,
    SessionNotFound,
    SourceGone,
    Unauthenticated,
    default_layouts_path,
)
from ocrrag_services.jobs import (
    DEFAULT_JOBS_ROOT,
    JobNotCancellable,
    JobNotRetryable,
    JobQueueFull,
    JobRegistry,
    JobRetryActive,
    JobUnitConflict,
    open_jobs_ledger,
)
from ocrrag_services.keys import (
    Bucket,
    KeyConflict,
    KeyInvalid,
    KeyNotFound,
    KeyStoreLike,
    open_keys_store,
    validate_key_ttl_configuration,
)
from pydantic import ValidationError as ModelValidationError

from .auth import Authenticator, AuthMode, AuthSettings, build_authenticator, principal_of
from .edge import EdgeSettings, edge_middleware
from .openapi import openapi_config
from .ratelimit import (
    RateLimiter,
    RateLimitSettings,
    RouteClass,
    is_docs_path,
    public_client_ip,
    route_class,
)
from .routes.common import _stream_turn as _stream_turn
from .routes.errors import (
    _client_error,
    _document_not_found,
    _forbidden,
    _http_error,
    _job_conflict,
    _job_queue_full,
    _key_conflict,
    _key_invalid,
    _key_not_found,
    _layout_conflict,
    _layout_invalid,
    _layout_not_found,
    _model_validation_error,
    _not_found,
    _ocrrag_error,
    _session_not_found,
    _source_gone,
    _unauthorized,
    _validation_error,
)
from .routes.health import readyz as readyz
from .routes.jobs import _stream_jobs as _stream_jobs
from .versioning import (
    canonical_path,
    deprecation_headers,
    is_versioned,
    unversioned_path,
)
from .wiring import routers

# The two probes answer without a token, in both spellings: a load balancer's target path
# is infrastructure and cannot follow a release note.
PROBES: Final[tuple[str, ...]] = ("/healthz", "/readyz")
# `/info` describes the deployment: corpus name, namespace, index fingerprint and the
# plugin names behind it. That is a useful fingerprint for an attacker and no use at all
# to a load balancer, so it is a probe only where the whole server is loopback-private
# (F-07, ADR-0074 §2). In token mode it is an authenticated route like any other.
OPERATOR_PROBES: Final[tuple[str, ...]] = ("/info",)


def public_paths(*, auth_off: bool) -> frozenset[str]:
    """The paths that answer without a token, in both spellings.

    Fail-closed stays the construction: a new route is closed unless it is named here, and
    the only thing `auth_off` adds is the operator view of a server that is private by
    bind address anyway (`AuthSettings.check_bind` refuses `off` on a non-loopback host).
    """
    probes = (*PROBES, *(OPERATOR_PROBES if auth_off else ()))
    browser_auth = ("/auth/csrf", "/auth/refresh")
    public = (*probes, *browser_auth)
    return frozenset({*public, *(canonical_path(path) for path in public)})


# Litestar's default is 10 MB, smaller than one phone scan. The service still refuses more
# than MAX_UPLOAD_BYTES after parsing, so this is only the backstop that keeps a runaway
# body out of memory; the two megabytes of slack carry the multipart envelope.
MAX_BODY_BYTES: Final[int] = MAX_UPLOAD_BYTES + 2 * 1024 * 1024
_LITESTAR_INIT_LOCK: Final[threading.Lock] = threading.Lock()


def create_app(
    *,
    spec_path: str | Path,
    sessions_root: str | Path = DEFAULT_SESSIONS_ROOT,
    uploads_root: str | Path = DEFAULT_UPLOADS_ROOT,
    page_cache_root: str | Path = DEFAULT_PAGE_CACHE_ROOT,
    jobs_root: str | Path | None = DEFAULT_JOBS_ROOT,
    registry: Registry | None = None,
    auth: AuthSettings | None = None,
    edge: EdgeSettings | None = None,
    rate_limits: RateLimitSettings | None = None,
    rate_limit_clock: Callable[[], float] | None = None,
    keys_path: str | Path | None = None,
    layouts_path: str | Path | None = None,
    host: str = "127.0.0.1",
) -> Litestar:
    """Build the ASGI app; `registry` is a test seam, production resolves entry points.

    Auth defaults to `off` and is refused on a non-loopback bind (ADR-0021), so a
    deployment that forgets to configure tokens cannot silently expose the corpus.
    `host` is the bind address the caller is about to serve on: this factory cannot see
    the socket, so an embedder that serves the app elsewhere must pass the real address.
    `uploads_root` and `jobs_root` are durable state: they must survive a restart, so a
    deployment points them at a real directory, not a temporary one. `keys_path` holds the
    managed keys and their audit log: it is the one file an administrator cares about, and
    losing it revokes every key it describes (ADR-0041); by default it comes from
    `OCRAG_KEYS_FILE`, so a deployment chooses where credentials are kept. `layouts_path`
    holds the corrected pages (ADR-0044): the same kind of durable state, taken from
    `OCRAG_LAYOUTS_FILE` unless the caller says otherwise.

    `rate_limits` are per-principal, per-route-class token buckets (ADR-0021 left them
    out of the auth boundary). Token mode gets the defaults, read from
    `OCRAG_RATE_LIMIT_<CLASS>`; loopback-only mode stays unlimited unless limits are
    passed explicitly. `rate_limit_clock` is a test seam, not a deployment knob.

    Two consequences of the mode reach the surface. In token mode `/info` needs a token
    like any other route: it names the corpus, the namespace and the plugins, which is a
    fingerprint of the deployment and no use to a probe (F-07). And a failed
    authentication is charged to the client address (`OCRAG_RATE_LIMIT_AUTH`), so guessing
    tokens costs the guesser, not the process (ADR-0074 §5).
    """
    settings = auth or AuthSettings()
    settings.check_bind(host)
    validate_key_ttl_configuration()
    edge_settings = edge or EdgeSettings.from_env()
    edge_settings.check_exposure(host, token_mode=settings.mode is AuthMode.token)
    # Same rule, other secret: an exposed server must not be reachable with a database
    # password that this repository prints in its examples (F-01, ADR-0074 §2).
    assert_databases_are_not_public_secrets(host, spec_path)
    keys = open_keys_store(keys_path or settings.keys_file)
    # Fail fast, like a broken journal directory: an unavailable Postgres is a startup
    # error, never a silent fallback to the file journal.
    jobs_ledger = open_jobs_ledger(jobs_root)
    authenticator = build_authenticator(settings, keys)
    limiter = RateLimiter(
        rate_limits if rate_limits is not None else _default_rate_limits(settings),
        clock=rate_limit_clock,
    )

    @asynccontextmanager
    async def lifespan(app: Litestar) -> AsyncIterator[None]:
        service = await PipelineService.open(
            spec_path,
            registry=registry,
            uploads_root=uploads_root,
            page_cache_root=page_cache_root,
            layouts_path=layouts_path or default_layouts_path(),
        )
        try:
            async with anyio.create_task_group() as tasks:
                app.state.keyring = keys
                app.state.authenticator = authenticator
                app.state.service = service
                app.state.chat = ChatService.attach(service, sessions_root)
                app.state.jobs = await JobRegistry.open(service, tasks, ledger=jobs_ledger)
                yield
                tasks.cancel_scope.cancel()
        finally:
            await jobs_ledger.aclose()
            await keys.aclose()
            await service.aclose()

    # One router per resource: tags and the bearer requirement are declared once, so a
    # route added to a group is documented the moment it is registered (ADR-0070). Every
    # path is versioned (ADR-0071); the pre-version spelling is an alias of the same
    # handler, not a second implementation.
    with _LITESTAR_INIT_LOCK:
        return Litestar(
            route_handlers=routers(),
            openapi_config=openapi_config(),
            before_request=_guard(
                authenticator,
                keys,
                limiter,
                public_paths=public_paths(auth_off=settings.mode is AuthMode.off),
            ),
            after_response=_count_usage(keys),
            before_send=[_stamp_headers],
            middleware=[edge_middleware(edge_settings), request_id_middleware],
            dependencies={"principal": Provide(principal_of, sync_to_thread=False)},
            lifespan=[lifespan],
            request_max_body_size=MAX_BODY_BYTES,
            exception_handlers={
                OcrRagError: _ocrrag_error,
                HTTPException: _http_error,
                ClientException: _client_error,
                NotFoundException: _not_found,
                ValidationException: _validation_error,
                ModelValidationError: _model_validation_error,
                SessionNotFound: _session_not_found,
                DocumentNotFound: _document_not_found,
                SourceGone: _source_gone,
                JobNotCancellable: _job_conflict,
                JobNotRetryable: _job_conflict,
                JobRetryActive: _job_conflict,
                JobUnitConflict: _job_conflict,
                JobQueueFull: _job_queue_full,
                Unauthenticated: _unauthorized,
                Forbidden: _forbidden,
                KeyNotFound: _key_not_found,
                KeyConflict: _key_conflict,
                KeyInvalid: _key_invalid,
                LayoutConflict: _layout_conflict,
                LayoutNotFound: _layout_not_found,
                LayoutInvalid: _layout_invalid,
            },
        )


def request_id_middleware(app: ASGIApp) -> ASGIApp:
    """Mint or accept the request id before a handler runs, so logs and the reply meet.

    The header itself is stamped by `_stamp_headers`: Litestar's exception middleware
    sits outside every ASGI middleware here, so a 404 or 405 for an unmatched path is sent
    without passing through this one. A `before_send` hook is the outermost send wrapper and
    sees those responses too (ADR-0070).
    """

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            _ensure_request_id(scope)
        await app(scope, receive, send)

    return middleware


def _stamp_headers(message: Message, scope: Scope) -> None:
    """Every response leaves with `X-Request-ID`, and an alias also says it is one.

    `before_send` is the outermost send wrapper: it sees handler responses, error envelopes
    and the router-level 404/405 that never reach a handler. A deprecated alias answers the
    same body as its `/v1` twin; the difference is the three headers that announce the move
    and its end date (ADR-0071).
    """
    if message["type"] != "http.response.start":
        return
    headers = [
        (name, value)
        for name, value in message.get("headers", [])
        if name.lower() != b"x-request-id"
    ]
    headers.insert(0, (b"x-request-id", _ensure_request_id(scope).encode()))
    state = scope.get("state") or {}
    path = scope.get("path", "")
    if unversioned_path(path).startswith(("/feedback", "/error-reports")):
        headers = [(name, value) for name, value in headers if name.lower() != b"cache-control"]
        headers.append((b"cache-control", b"no-store"))
    if state.get("legacy_alias") and not is_versioned(path):
        headers.extend(
            (name.lower().encode(), value.encode())
            for name, value in deprecation_headers(path).items()
        )
    message["headers"] = headers
    if message.get("status", 0) >= 500:
        # A caller can choose X-Request-ID; hash it so arbitrary headers never enter logs.
        fingerprint = hashlib.sha256(_ensure_request_id(scope).encode()).hexdigest()[:16]
        logging.getLogger("ocrrag.api.failures").warning(
            "http_failure request_hash=%s status=%s", fingerprint, message["status"]
        )


KEY_SUBJECT_PREFIX: Final[str] = "key:"
# Which counter a route feeds. A key's usefulness is measured in questions asked, searches
# run and documents added, not in a single total nobody can interpret.
_USAGE_BUCKETS: Final[dict[str, Bucket]] = {
    "/ask": "questions",
    "/ask/stream": "questions",
    "/search": "searches",
    "/ingest": "uploads",
    "/sources/scan": "uploads",
}


def _key_id_of(principal: Principal) -> str | None:
    if not principal.subject.startswith(KEY_SUBJECT_PREFIX):
        return None
    return principal.subject[len(KEY_SUBJECT_PREFIX) :]


def _usage_bucket(request: Request) -> Bucket | None:
    """Count a call under the same name whichever spelling it used."""
    path = unversioned_path(request.url.path)
    if request.method == "POST" and path in ("/documents", "/documents/uploads"):
        return "uploads"
    return _USAGE_BUCKETS.get(path)


def _default_rate_limits(settings: AuthSettings) -> RateLimitSettings:
    """Token mode is exposed, so it gets the configured defaults; loopback does not."""
    if settings.mode is AuthMode.off:
        return RateLimitSettings.disabled()
    return RateLimitSettings.from_env()


def _guard(
    authenticator: Authenticator,
    keys: KeyStoreLike,
    limiter: RateLimiter,
    *,
    public_paths: frozenset[str],
) -> Callable[[Request], Awaitable[Response[dict[str, object]] | None]]:
    """Authenticate every request except the public paths, then charge its rate bucket.

    Fail-closed by construction: a new route is closed unless it is named in
    `public_paths`, so a forgotten guard is not a possible mistake. The limiter sees the
    verified `principal.subject`, so two tokens never share a budget, and the class is
    derived from the route, not from a caller-supplied header. A `Response` returned here
    short-circuits the handler: a refused call does no model, OCR or disk work. Docs and
    schema endpoints stay authenticated but are not counted.

    A *failed* authentication is charged too, to the client address instead of a principal
    (ADR-0074 §5): without it the only cost of guessing tokens is one SHA-256 per attempt.
    Successful calls never touch that bucket, so a working client is not limited by
    somebody else's mistyped token.

    Counting happens after the response (`_count_usage`): a call that was refused is not
    an upload, and the status is the only place that distinction exists.
    """

    async def authenticate(request: Request) -> Response[dict[str, object]] | None:
        path = request.url.path
        if path in public_paths:
            return None
        shape = unversioned_path(path)
        # A route reached through the pre-version spelling says so on the way out. The flag
        # is set here rather than by a router hook: a handler-level `before_request` would
        # replace this guard instead of running beside it (ADR-0071).
        if not is_versioned(path) and not is_docs_path(shape):
            request.state.legacy_alias = True
        try:
            principal = await authenticator.authenticate(request)
        except Unauthenticated:
            refusal = _charge_failed_auth(request, limiter)
            if refusal is not None:
                return refusal
            raise
        request.state.principal = principal
        key_id = _key_id_of(principal)
        if key_id is not None:
            request.state.key_id = key_id
        if is_docs_path(shape):
            return None
        retry_after = limiter.check(principal.subject, route_class(request.method, shape))
        if retry_after is None:
            return None
        # The message names no limit and no bucket: a caller learns when to retry, not
        # how to map the deployment's budget.
        request.state.rate_limited = True
        return _rate_limited(retry_after)

    return authenticate


def _charge_failed_auth(
    request: Request, limiter: RateLimiter
) -> Response[dict[str, object]] | None:
    """Charge one failed authentication to the client address; answer 429 when spent.

    `None` means "let the 401 through": either the budget is not spent, or the caller has
    no public address to charge (loopback CLI, a probe inside the compose network, a test
    transport). The 401 itself is raised by the caller, so a refusal keeps the shape a
    client already knows - the throttle only replaces it once the address is out of budget.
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
    return _rate_limited(retry_after)


def _rate_limited(retry_after: int) -> Response[dict[str, object]]:
    """One 429 shape for both budgets.

    The message names no limit and no bucket: a caller learns when to retry, not how to
    map the deployment's budget.
    """
    return Response(
        {"error": {"code": "RateLimited", "message": "too many requests; retry later"}},
        status_code=429,
        headers={"Retry-After": str(retry_after)},
    )


def _count_usage(keys: KeyStoreLike) -> Callable[[Request], Awaitable[None]]:
    """Count what a key did. This hook runs after a response was sent, so only work counts.

    A refusal never reaches it: the exception path returns through the error handlers, and
    `_forbidden` counts those separately. A 429 sets `rate_limited` so the refused call is
    not counted as an upload or a question either. One hook instead of six handler calls,
    so a new route cannot forget to report itself.
    """

    async def count(request: Request) -> None:
        if getattr(request.state, "rate_limited", False):
            return
        key_id: str | None = getattr(request.state, "key_id", None)
        if key_id is not None:
            await keys.touch(key_id, _usage_bucket(request))

    return count


def _ensure_request_id(scope: Scope) -> str:
    """The id for this request: the caller's if it is well formed, otherwise a fresh one."""
    state = scope.setdefault("state", {})
    existing = state.get("request_id")
    if isinstance(existing, str):
        return existing
    request_id = _mint_request_id(scope)
    state["request_id"] = request_id
    return request_id


def _mint_request_id(scope: Scope) -> str:
    """Echo a well-formed caller id, otherwise mint one: logs and client reports meet."""
    supplied = ""
    for name, value in scope["headers"]:
        if name.lower() == b"x-request-id":
            supplied = value.decode("ascii", "ignore")
            break
    if (
        supplied
        and len(supplied) <= 64
        and all(char.isalnum() or char in "._-" for char in supplied)
    ):
        return supplied
    return secrets.token_hex(8)


__all__ = ["create_app"]
