"""HTTP adapter: Litestar routes over `ocrrag-services` (ADR-0018).

The app owns HTTP concerns only: DTOs, status codes, error mapping and the in-process job
queue. Pipeline construction, ingest and sessions stay use cases; `Pipeline` and plugins
never appear here (ARCH030). Routes live in `routes/`, one module per resource.
"""

from __future__ import annotations

import os
import secrets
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
from ocrrag_services import (
    DEFAULT_LAYOUTS_PATH,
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
)
from pydantic import ValidationError as ModelValidationError

from .auth import Authenticator, AuthMode, AuthSettings, build_authenticator, principal_of
from .jobs import (
    DEFAULT_JOBS_ROOT,
    JobNotCancellable,
    JobNotRetryable,
    JobRegistry,
    JobRetryActive,
)
from .keys import Bucket, KeyConflict, KeyInvalid, KeyNotFound, KeyStore
from .ratelimit import (
    RateLimiter,
    RateLimitSettings,
    is_docs_path,
    route_class,
)
from .routes.ask import ask, ask_stream
from .routes.common import _stream_turn as _stream_turn
from .routes.documents import (
    delete_document,
    delete_page_layout,
    document_chunks,
    document_page_image,
    document_pages,
    document_raw,
    document_review,
    documents,
    page_layout,
    put_page_layout,
    recognize_region,
    reindex_document,
    reread_document,
    reread_page,
    update_document_meta,
    upload_document,
)
from .routes.errors import (
    _client_error,
    _document_not_found,
    _forbidden,
    _http_error,
    _job_conflict,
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
from .routes.health import healthz, info, me, readyz
from .routes.jobs import (
    _stream_jobs as _stream_jobs,
)
from .routes.jobs import (
    cancel_job,
    ingest,
    job_status,
    jobs,
    jobs_stream,
    retry_job,
)
from .routes.keys import (
    create_key,
    get_key,
    key_audit,
    list_keys,
    revoke_key,
    rotate_key,
    update_key,
)
from .routes.search import search
from .routes.sessions import (
    delete_recorded_session,
    list_recorded_sessions,
    recorded_session,
    rename_recorded_session,
)
from .routes.sources import scan_sources, sources

PUBLIC_PATHS = frozenset({"/healthz", "/readyz", "/info"})


def create_app(
    *,
    spec_path: str | Path,
    sessions_root: str | Path = DEFAULT_SESSIONS_ROOT,
    uploads_root: str | Path = DEFAULT_UPLOADS_ROOT,
    page_cache_root: str | Path = DEFAULT_PAGE_CACHE_ROOT,
    jobs_root: str | Path | None = DEFAULT_JOBS_ROOT,
    registry: Registry | None = None,
    auth: AuthSettings | None = None,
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
    """
    settings = auth or AuthSettings()
    settings.check_bind(host)
    keys = KeyStore.open(keys_path or settings.keys_file)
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
            layouts_path=layouts_path or _layouts_path(),
        )
        try:
            async with anyio.create_task_group() as tasks:
                app.state.keyring = keys
                app.state.service = service
                app.state.chat = ChatService.attach(service, sessions_root)
                app.state.jobs = await JobRegistry.open(service, tasks, root=jobs_root)
                yield
                tasks.cancel_scope.cancel()
        finally:
            await keys.aclose()
            await service.aclose()

    return Litestar(
        route_handlers=[
            healthz,
            readyz,
            info,
            me,
            list_keys,
            get_key,
            create_key,
            update_key,
            rotate_key,
            revoke_key,
            key_audit,
            documents,
            upload_document,
            update_document_meta,
            delete_document,
            document_chunks,
            reindex_document,
            document_pages,
            document_review,
            page_layout,
            put_page_layout,
            delete_page_layout,
            recognize_region,
            reread_page,
            reread_document,
            document_page_image,
            document_raw,
            sources,
            scan_sources,
            ask,
            ask_stream,
            search,
            ingest,
            jobs,
            jobs_stream,
            job_status,
            cancel_job,
            retry_job,
            list_recorded_sessions,
            recorded_session,
            rename_recorded_session,
            delete_recorded_session,
        ],
        before_request=_guard(authenticator, keys, limiter),
        after_response=_count_usage(keys),
        middleware=[request_id_middleware],
        dependencies={"principal": Provide(principal_of, sync_to_thread=False)},
        lifespan=[lifespan],
        # The default is 10 MB, which is smaller than one phone scan; the service still
        # refuses more than MAX_UPLOAD_BYTES after reading, so this is only the backstop.
        request_max_body_size=MAX_UPLOAD_BYTES + 2 * 1024 * 1024,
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


def _layouts_path() -> Path:
    """Where corrected pages live: `OCRAG_LAYOUTS_FILE`, else the service default.

    A deployment that keeps its keys somewhere specific keeps its corrections next to them,
    so the variable exists; a laptop needs to set nothing.
    """
    configured = os.environ.get("OCRAG_LAYOUTS_FILE", "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_LAYOUTS_PATH


def request_id_middleware(app: ASGIApp) -> ASGIApp:
    """Tag every response, including ones produced by exception handlers.

    A hook on the response object cannot see the request; an ASGI middleware can, and it
    also covers 400/500 envelopes that never reach an `after_request` hook.
    """

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        request_id = _request_id(scope)
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() != b"x-request-id"
                ]
                message["headers"] = [(b"x-request-id", request_id.encode()), *headers]
            await send(message)

        await app(scope, receive, send_with_id)

    return middleware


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
    if request.method == "POST" and request.url.path == "/documents":
        return "uploads"
    return _USAGE_BUCKETS.get(request.url.path)


def _default_rate_limits(settings: AuthSettings) -> RateLimitSettings:
    """Token mode is exposed, so it gets the configured defaults; loopback does not."""
    if settings.mode is AuthMode.off:
        return RateLimitSettings.disabled()
    return RateLimitSettings.from_env()


def _guard(
    authenticator: Authenticator,
    keys: KeyStore,
    limiter: RateLimiter,
) -> Callable[[Request], Awaitable[Response[dict[str, object]] | None]]:
    """Authenticate every request except the public paths, then charge its rate bucket.

    Fail-closed by construction: a new route is closed unless it is added to
    `PUBLIC_PATHS`, so a forgotten guard is not a possible mistake. The limiter sees the
    verified `principal.subject`, so two tokens never share a budget, and the class is
    derived from the route, not from a caller-supplied header. A `Response` returned here
    short-circuits the handler: a refused call does no model, OCR or disk work. Docs and
    schema endpoints stay authenticated but are not counted.

    Counting happens after the response (`_count_usage`): a call that was refused is not
    an upload, and the status is the only place that distinction exists.
    """

    async def authenticate(request: Request) -> Response[dict[str, object]] | None:
        path = request.url.path
        if path in PUBLIC_PATHS:
            return None
        principal = await authenticator.authenticate(request)
        request.state.principal = principal
        key_id = _key_id_of(principal)
        if key_id is not None:
            request.state.key_id = key_id
        if is_docs_path(path):
            return None
        retry_after = limiter.check(principal.subject, route_class(request.method, path))
        if retry_after is None:
            return None
        # The message names no limit and no bucket: a caller learns when to retry, not
        # how to map the deployment's budget.
        request.state.rate_limited = True
        return Response(
            {"error": {"code": "RateLimited", "message": "too many requests; retry later"}},
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )

    return authenticate


def _count_usage(keys: KeyStore) -> Callable[[Request], Awaitable[None]]:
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


def _request_id(scope: Scope) -> str:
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
