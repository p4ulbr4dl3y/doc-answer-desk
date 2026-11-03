"""HTTP adapter: Litestar routes over `ocrrag-services` (ADR-0018).

The app owns HTTP concerns only: DTOs, status codes, error mapping and the in-process job
queue. Pipeline construction, ingest and sessions stay use cases; `Pipeline` and plugins
never appear here (ARCH030).
"""

from __future__ import annotations

import json
import math
import os
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Final, Literal

import anyio
from litestar import Litestar, Request, Response, delete, get, patch, post, put
from litestar.datastructures import State
from litestar.di import NamedDependency, Provide
from litestar.enums import RequestEncodingType
from litestar.exceptions import (
    ClientException,
    HTTPException,
    NotFoundException,
    ValidationException,
)
from litestar.params import Body, FromPath, JSONBody, Parameter
from litestar.response import ServerSentEvent
from litestar.types import ASGIApp, Message, Receive, Scope, Send
from ocrrag_core import (
    AnswerCompleted,
    AnswerDelta,
    BBox,
    ConfigError,
    DeadlineExceeded,
    HitsFound,
    OcrRagError,
    PermanentError,
    ProgressEvent,
    ProgressSink,
    Registry,
    StepStarted,
    StoreFilter,
    TransientError,
    UnsupportedFormat,
)
from ocrrag_services import (
    DEFAULT_LAYOUTS_PATH,
    DEFAULT_PAGE_CACHE_ROOT,
    DEFAULT_PAGE_MAX_SIDE,
    DEFAULT_PAGE_SIZE,
    DEFAULT_SESSIONS_ROOT,
    DEFAULT_UPLOADS_ROOT,
    MAX_CORPUS_QUERY_CHARS,
    MAX_PAGE_MAX_SIDE,
    MAX_PAGE_SIZE,
    MAX_UPLOAD_BYTES,
    SESSION_ID_PATTERN,
    BlockView,
    ChatService,
    DeleteReport,
    DocumentInfo,
    DocumentNotFound,
    DocumentPages,
    DocumentReview,
    Forbidden,
    LayoutConflict,
    LayoutInvalid,
    LayoutNotFound,
    PageLayout,
    PageView,
    PipelineInfo,
    PipelineService,
    Principal,
    RegionReport,
    ReindexReport,
    RereadPageReport,
    ScanReport,
    SessionDetail,
    SessionInfo,
    SessionNotFound,
    SourceGone,
    TableView,
    Unauthenticated,
    delete_session,
    list_session_page,
    read_session,
    rename_session,
)

from .auth import Authenticator, AuthSettings, build_authenticator, principal_of
from .jobs import (
    DEFAULT_JOBS_ROOT,
    Job,
    JobNotCancellable,
    JobNotRetryable,
    JobRegistry,
    JobRetryActive,
)
from .keys import (
    ADMIN_SCOPE,
    Bucket,
    KeyConflict,
    KeyInvalid,
    KeyNotFound,
    KeyRecord,
    KeyStore,
)
from .schemas import (
    AskRequest,
    AskResponse,
    AuditEventResponse,
    BlockResponse,
    CellResponse,
    ChunksResponse,
    CreatedKeyResponse,
    CreateKeyRequest,
    DocumentMetaRequest,
    DocumentsResponse,
    IngestAccepted,
    IngestRequest,
    JobFailure,
    JobsResponse,
    JobStatus,
    KeyAuditResponse,
    KeysResponse,
    KeyUsageResponse,
    KeyView,
    MeResponse,
    PageLayoutRequest,
    PageResponse,
    PagesResponse,
    RegionRequest,
    RenameRequest,
    RowResponse,
    SearchRequest,
    SearchResponse,
    SessionsResponse,
    SourcesResponse,
    TableResponse,
    UpdateKeyRequest,
    UploadForm,
)

PUBLIC_PATHS = frozenset({"/healthz", "/readyz", "/info"})
# A key id is minted here (`token_hex(8)`), so the path only has to reject what cannot be one.
KeyId = Annotated[str, FromPath[str], Parameter(min_length=8, max_length=64)]


def create_app(
    *,
    spec_path: str | Path,
    sessions_root: str | Path = DEFAULT_SESSIONS_ROOT,
    uploads_root: str | Path = DEFAULT_UPLOADS_ROOT,
    page_cache_root: str | Path = DEFAULT_PAGE_CACHE_ROOT,
    jobs_root: str | Path | None = DEFAULT_JOBS_ROOT,
    registry: Registry | None = None,
    auth: AuthSettings | None = None,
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
    """
    settings = auth or AuthSettings()
    settings.check_bind(host)
    keys = KeyStore.open(keys_path or settings.keys_file)
    authenticator = build_authenticator(settings, keys)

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
                app.state.sessions_root = Path(sessions_root)
                app.state.jobs = await JobRegistry.open(service, tasks, root=jobs_root)
                yield
                tasks.cancel_scope.cancel()
        finally:
            keys.close()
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
        before_request=_guard(authenticator, keys),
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


def _guard(authenticator: Authenticator, keys: KeyStore) -> Callable[[Request], Awaitable[None]]:
    """Authenticate every request except the public paths.

    Fail-closed by construction: a new route is closed unless it is added to
    `PUBLIC_PATHS`, so a forgotten guard is not a possible mistake.

    Counting happens after the response (`_count_usage`): a call that was refused is not
    an upload, and the status is the only place that distinction exists.
    """

    async def authenticate(request: Request) -> None:
        if request.url.path in PUBLIC_PATHS:
            return
        principal = await authenticator.authenticate(request)
        request.state.principal = principal
        key_id = _key_id_of(principal)
        if key_id is not None:
            request.state.key_id = key_id

    return authenticate


def _count_usage(keys: KeyStore) -> Callable[[Request], Awaitable[None]]:
    """Count what a key did. This hook runs after a response was sent, so only work counts.

    A refusal never reaches it: the exception path returns through the error handlers, and
    `_forbidden` counts those separately. One hook instead of six handler calls, so a new
    route cannot forget to report itself.
    """

    async def count(request: Request) -> None:
        key_id: str | None = getattr(request.state, "key_id", None)
        if key_id is not None:
            keys.touch(key_id, _usage_bucket(request))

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


# --- streaming --------------------------------------------------------------

# A proxy that buffers would hide every event until the turn ends; the header tells it not
# to. `no-cache` keeps the browser from replaying a finished turn as if it were current.
SSE_HEADERS: Final[dict[str, str]] = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}
# The queue is already polled by the screen; the stream only needs to be faster than a
# person noticing a change, not faster than the job itself.
JOB_STREAM_POLL_S = 0.5


def _json(payload: object) -> str:
    """One compact line per event: a newline inside `data` would end the frame."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


async def _stream_turn(
    run: Callable[[ProgressSink], Awaitable[None]],
    encode: Callable[[ProgressEvent], tuple[str, str]],
) -> AsyncIterator[dict[str, str]]:
    """Run one turn with a synchronous sink and yield its events as SSE frames.

    The answerer emits from plain code while the response body is an async generator, so
    an unbounded memory stream bridges the two and the producer never blocks. Closing the
    generator (a disconnect) exits the task group, which cancels the turn: the scope that
    owns the answerer is cancelled with it, so a closed tab stops work instead of leaving
    an orphan.
    """
    send, receive = anyio.create_memory_object_stream[ProgressEvent](math.inf)

    def emit(event: ProgressEvent) -> None:
        # The listener is gone; the task group is already unwinding.
        with suppress(anyio.ClosedResourceError, anyio.BrokenResourceError):
            send.send_nowait(event)

    async def produce() -> None:
        try:
            await run(emit)
        finally:
            send.close()

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(produce)
        try:
            async with receive:
                async for event in receive:
                    name, data = encode(event)
                    yield {"event": name, "data": data}
        except GeneratorExit:
            # `aclose()` means the listener is gone: cancel the turn instead of leaving
            # an answer running for nobody. Returning keeps the close a normal one.
            tasks.cancel_scope.cancel()
            return


def _job_change(previous: JobStatus | None, current: JobStatus) -> tuple[str, str] | None:
    """The smallest event that explains what changed, or nothing when nothing did.

    A new job and a terminal transition carry the whole status: a client needs both to
    draw a card. A stage or counter move is one field, so the frame stays small on a job
    that runs for minutes.
    """
    if previous is None or previous.state != current.state:
        return "state", current.model_dump_json()
    if previous.stage != current.stage:
        return "stage", _json({"job_id": current.job_id, "stage": current.stage})
    if previous.processed != current.processed:
        return "processed", _json(
            {"job_id": current.job_id, "processed": current.processed, "total": current.total}
        )
    if previous != current:
        return "state", current.model_dump_json()
    return None


async def _stream_jobs(
    registry: JobRegistry, principal: Principal, poll: float
) -> AsyncIterator[dict[str, str]]:
    """Push the queue: one snapshot on connect, then only what changed.

    The snapshot exists because a screen may attach mid-upload and has no history to
    diff against; after it, an idle queue sends nothing at all.
    """
    seen: dict[str, JobStatus] = {}
    snapshot_sent = False
    while True:
        current = {job.id: _job_status(job) for job in registry.list(principal)}
        if not snapshot_sent:
            snapshot_sent = True
            yield {
                "event": "snapshot",
                "data": JobsResponse(jobs=tuple(current.values())).model_dump_json(),
            }
        else:
            for job_id, status in current.items():
                change = _job_change(seen.get(job_id), status)
                if change is not None:
                    name, data = change
                    yield {"event": name, "data": data}
        # A job that fell out of `MAX_JOBS` disappears from the list without an event:
        # the snapshot is a window, not a ledger, and the screen already has its result.
        seen = current
        await anyio.sleep(poll)


# --- routes -----------------------------------------------------------------


@get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Deliberately touches no plugin."""
    return {"status": "ok"}


@get("/readyz")
async def readyz(state: State) -> Response[dict[str, str]]:
    """Readiness: probe-friendly 503 until the pipeline is built, then the namespace."""
    service = getattr(state, "service", None)
    if service is None:
        return Response({"status": "not_ready"}, status_code=503)
    return Response({"status": "ready", "namespace": service.namespace})


@get("/info")
async def info(state: State) -> PipelineInfo:
    """Pipeline identity, the HTTP counterpart of `ocrrag doctor`."""
    return state.service.describe()


@get("/me")
async def me(request: Request, principal: NamedDependency[Principal], state: State) -> MeResponse:
    """Who may do what, so a client hides actions its token cannot exercise.

    A UI that draws the Search button and then eats a 403 is showing a permission model
    it was never told about; one call fixes that without a second round trip per screen.
    """
    name: str | None = None
    key_id: str | None = getattr(request.state, "key_id", None)
    if key_id is not None:
        with suppress(KeyNotFound):
            name = state.keyring.get(key_id).name
    return MeResponse(kind=principal.kind, scopes=tuple(sorted(principal.scopes)), name=name)


# --- keys -------------------------------------------------------------------
#
# Keys are an administrator's objects, not the caller's own credential: every route below
# needs `keys:admin`, and a key without it does not learn that these routes exist
# (ADR-0041). The one thing the API never does is hand a secret back: it is returned by the
# call that mints it and by nothing else.


def _key_view(record: KeyRecord, now: datetime) -> KeyView:
    return KeyView(
        id=record.id,
        name=record.name,
        hint=record.hint,
        scopes=record.scopes,
        status=record.status_at(now),
        created_at=record.created_at,
        created_by=record.created_by,
        expires_at=record.expires_at,
        revoked_at=record.revoked_at,
        last_used_at=record.last_used_at,
        usage=KeyUsageResponse(**record.usage.model_dump()),
    )


@get("/keys")
async def list_keys(state: State, principal: NamedDependency[Principal]) -> KeysResponse:
    """Every key, and the count an administrator acts on: live and unused for a month."""
    principal.require(ADMIN_SCOPE)
    now = datetime.now(UTC)
    return KeysResponse(
        keys=tuple(_key_view(record, now) for record in state.keyring.list()),
        stale=len(state.keyring.stale()),
    )


@get("/keys/{key_id:str}")
async def get_key(key_id: KeyId, state: State, principal: NamedDependency[Principal]) -> KeyView:
    """One key. Still no secret: the caller may be looking at a colleague's key."""
    principal.require(ADMIN_SCOPE)
    return _key_view(state.keyring.get(key_id), datetime.now(UTC))


@post("/keys", status_code=201)
async def create_key(
    data: JSONBody[CreateKeyRequest], state: State, principal: NamedDependency[Principal]
) -> CreatedKeyResponse:
    """Mint a key. The secret is generated here, shown once, and never stored in readable form."""
    principal.require(ADMIN_SCOPE)
    created = state.keyring.create(
        name=data.name,
        scopes=data.scopes,
        expires_at=data.expires_at,
        actor=principal.subject,
    )
    return CreatedKeyResponse(key=_key_view(created.key, datetime.now(UTC)), secret=created.secret)


@patch("/keys/{key_id:str}")
async def update_key(
    key_id: KeyId,
    data: JSONBody[UpdateKeyRequest],
    state: State,
    principal: NamedDependency[Principal],
) -> KeyView:
    """Rename, re-scope or re-date a key. The secret and the id are not part of the request."""
    principal.require(ADMIN_SCOPE)
    sent = data.model_fields_set
    if "name" in sent and not data.name:
        raise KeyInvalid("a key needs a name")
    if "scopes" in sent and not data.scopes:
        raise KeyInvalid("a key needs at least one scope")
    record = state.keyring.update(
        key_id,
        actor=principal.subject,
        name=data.name,
        scopes=data.scopes,
        expires_at=data.expires_at,
        # `"expires_at": null` is an answer ("never"), an absent field is a question not asked.
        clear_expiry="expires_at" in sent and data.expires_at is None,
    )
    return _key_view(record, datetime.now(UTC))


@post("/keys/{key_id:str}/rotate", status_code=201)
async def rotate_key(
    key_id: KeyId, state: State, principal: NamedDependency[Principal]
) -> CreatedKeyResponse:
    """A new secret for the same key: same id, so the dialogues it started stay put."""
    principal.require(ADMIN_SCOPE)
    created = state.keyring.rotate(key_id, actor=principal.subject)
    return CreatedKeyResponse(key=_key_view(created.key, datetime.now(UTC)), secret=created.secret)


@delete("/keys/{key_id:str}", status_code=204)
async def revoke_key(key_id: KeyId, state: State, principal: NamedDependency[Principal]) -> None:
    """Revoke, not delete: the audit log and the dialogues keep naming a key that existed."""
    principal.require(ADMIN_SCOPE)
    state.keyring.revoke(key_id, actor=principal.subject)
    return None


@get("/keys/audit")
async def key_audit(state: State, principal: NamedDependency[Principal]) -> KeyAuditResponse:
    """Who did what to which key, newest first, append-only: no endpoint empties it."""
    principal.require(ADMIN_SCOPE)
    return KeyAuditResponse(
        events=tuple(
            AuditEventResponse(
                at=event.at,
                actor=event.actor,
                action=event.action,
                key_id=event.key_id,
                name=event.name,
                detail=event.detail,
            )
            for event in state.keyring.audit()
        )
    )


@get("/documents")
async def documents(
    principal: NamedDependency[Principal],
    state: State,
    limit: Annotated[int, Parameter(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    after: Annotated[str | None, Parameter(max_length=128)] = None,
    q: Annotated[str | None, Parameter(max_length=MAX_CORPUS_QUERY_CHARS)] = None,
    sort: Annotated[Literal["id", "title", "pages", "chunks"], Parameter()] = "id",
) -> DocumentsResponse:
    """Indexed documents, one page at a time: the values a `document_ids` filter accepts.

    `q` filters by title, file name, source or OCR heading, and `sort` orders the filtered
    set before the cursor. Both are applied server-side so a search over a large corpus
    does not silently stop at the first page the client happened to load.
    """
    page = await state.service.document_page(principal, limit=limit, after=after, q=q, sort=sort)
    return DocumentsResponse(
        namespace=page.namespace,
        documents=page.documents,
        total=page.total,
        next_after=page.next_after,
    )


@post("/documents", status_code=202)
async def upload_document(
    data: Annotated[UploadForm, Body(media_type=RequestEncodingType.MULTI_PART)],
    principal: NamedDependency[Principal],
    state: State,
) -> IngestAccepted:
    """Upload one PDF, PNG or JPEG and queue its OCR.

    The body is multipart: `file` is required; `title` is an optional name typed by the
    uploader. The bytes are content-addressed and persisted before the 202, so a restart
    or a retried request cannot lose a file the client already sent. Ingest itself runs as
    a durable job, because OCR takes minutes on a phone scan (ADR-0033).
    """
    principal.require("ingest")
    try:
        # Read one byte past the limit: enough to refuse without buffering a huge body.
        body = await data.file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await data.file.close()
    if len(body) > MAX_UPLOAD_BYTES:
        raise PermanentError(f"upload is larger than {MAX_UPLOAD_BYTES} bytes")
    staged = await state.service.stage_upload(principal, name=data.file.filename, data=body)
    job = await state.jobs.submit(
        principal,
        upload_id=staged.upload_id,
        upload_name=staged.name,
        upload_title=data.title,
    )
    return IngestAccepted(job_id=job.id, state=job.state)


@patch("/documents/{document_id:str}", status_code=200)
async def update_document_meta(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    data: JSONBody[DocumentMetaRequest],
    principal: NamedDependency[Principal],
    state: State,
) -> DocumentInfo:
    """Rename a document and set or remove its tags, without re-ingesting it.

    `attrs` is a merge: only the named keys change, and an empty value removes a tag. The
    response is the fresh corpus row, so a client updates its list without a refetch. A
    stale id is a 404, like delete: a metadata edit that silently applied to nothing would
    look like a save.
    """
    return await state.service.update_document_meta(
        principal, document_id, title=data.title, attrs=data.attrs
    )


@delete("/documents/{document_id:str}", status_code=200)
async def delete_document(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    principal: NamedDependency[Principal],
    state: State,
) -> DeleteReport:
    """Remove a document from the index and from the reader.

    A hard delete: the API answers 404 when the id is not indexed, so a stale link or a
    typo is visible instead of silently succeeding. Citations in old sessions keep their
    stored snippet (ADR-0033).
    """
    return await state.service.delete_document(principal, document_id)


@post("/documents/{document_id:str}/reindex", status_code=200)
async def reindex_document(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    principal: NamedDependency[Principal],
    state: State,
) -> ReindexReport:
    """Rebuild one document's chunks from its stored pages, corrections included.

    A correction edits the page and every citation at once; the chunk rows are the part of
    the document that has to be rebuilt. Re-reading the source would not help an upload —
    the same bytes hash to the document that is already indexed — so this reads the pages
    the store holds and writes the chunks again. `ingest` is the right, like any write.
    """
    return await state.service.reindex_document(principal, document_id)


@get("/documents/{document_id:str}/chunks")
async def document_chunks(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    principal: NamedDependency[Principal],
    state: State,
    page_from: Annotated[int | None, Parameter(ge=0)] = None,
    page_to: Annotated[int | None, Parameter(ge=0)] = None,
) -> ChunksResponse:
    """The text behind a citation: one page window, or the document when unbounded.

    A window selects chunks whose page span overlaps it, so a citation on page 7 shows the
    whole page rather than only the chunk that starts there. An unknown document is an
    empty window: a stale citation is not a client error.
    """
    window = await state.service.document_chunks(
        principal, document_id, page_from=page_from, page_to=page_to
    )
    return ChunksResponse(
        namespace=window.namespace,
        document_id=window.document_id,
        source=window.source,
        chunks=window.chunks,
    )


@get("/documents/{document_id:str}/pages")
async def document_pages(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    principal: NamedDependency[Principal],
    state: State,
    page_from: Annotated[int | None, Parameter(ge=0)] = None,
    page_to: Annotated[int | None, Parameter(ge=0)] = None,
) -> PagesResponse:
    """The canonical document: pages, typed blocks and tables, not chunks.

    A reader wants the text OCR saw, not a retrieval window: chunks overlap and cut
    tables at their boundaries. The window is the same zero-based, inclusive range
    `chunks` accepts, so a citation link keeps pointing at the right pages. An unknown
    document is an empty page list, never a 404 (ADR-0031).
    """
    view = await state.service.document_pages(
        principal, document_id, page_from=page_from, page_to=page_to
    )
    return _pages_response(view)


@get("/documents/{document_id:str}/review")
async def document_review(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    principal: NamedDependency[Principal],
    state: State,
) -> DocumentReview:
    """The pages of this document a person should check, with the reason and the revision.

    A queue, not a report of everything: the rule predicts the harm a fallback reading does,
    so «no band» on a dense single column is not listed. `revision` is what a `PUT` must echo
    back — 0 while the page is still the machine's.
    """
    return await state.service.document_review(principal, document_id)


@get("/documents/{document_id:str}/pages/{index:int}/layout")
async def page_layout(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
    principal: NamedDependency[Principal],
    state: State,
) -> PageLayout:
    """One page's revision: what an editor must echo back, and whether the page is human.

    The blocks are not repeated here — `/pages` already returns the corrected page, and two
    copies of one page are two chances to disagree.
    """
    return await state.service.page_layout(principal, document_id, index)


@put("/documents/{document_id:str}/pages/{index:int}/layout")
async def put_page_layout(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
    data: Annotated[
        PageLayoutRequest,
        Body(description="The page as the reader left it, and the revision they saw"),
    ],
    principal: NamedDependency[Principal],
    state: State,
) -> PageLayout:
    """Store a corrected page: the interpretation layer, never a chunk (ADR-0044).

    The page is a whole version, not a patch, because re-recognition renumbers blocks. A
    stale `expected_revision` is `409`: two people correcting one page is exactly where the
    last write silently wins. Chunks are rebuilt on the next ingest; `reindex_required` says
    so instead of pretending search already knows.
    """
    return await state.service.put_page_layout(
        principal,
        document_id,
        index,
        data.page,
        expected_revision=data.expected_revision,
    )


@delete("/documents/{document_id:str}/pages/{index:int}/layout", status_code=200)
async def delete_page_layout(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
    principal: NamedDependency[Principal],
    state: State,
    expected_revision: Annotated[int, Parameter(ge=0)],
) -> PageLayout:
    """Return the page to the machine's reading; the audit line stays."""
    return await state.service.delete_page_layout(
        principal, document_id, index, expected_revision=expected_revision
    )


@post("/documents/{document_id:str}/pages/{index:int}/recognize", status_code=200)
async def recognize_region(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
    data: Annotated[
        RegionRequest,
        Body(description="The rectangle to read, in the page's own units"),
    ],
    principal: NamedDependency[Principal],
    state: State,
) -> RegionReport:
    """Read one rectangle of a page — the figure whose labels nobody read (ADR-0044).

    A `POST` that writes nothing: the answer is text a person has not accepted yet, and it
    becomes part of the page only through `PUT …/layout`. Scope `ingest`, because this is OCR
    work and its only use is a page someone is about to write.
    """
    box = BBox(x0=data.box[0], y0=data.box[1], x1=data.box[2], y1=data.box[3])
    return await state.service.recognize_region(principal, document_id, index, box)


@post("/documents/{document_id:str}/pages/{index:int}/reread", status_code=200)
async def reread_page(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
    principal: NamedDependency[Principal],
    state: State,
) -> RereadPageReport:
    """Read one page again and replace only that page's machine reading (ADR-0044).

    No body: the page and its scan name everything the call needs. A page a person corrected
    is refused (`400`) — the machine reading under a correction is what its fingerprint
    vouches for — and a page that is not there is a `404`, like the image route.

    Why a request and not a job: this is one OCR call. The whole document is the slow thing,
    and that one is a job.
    """
    return await state.service.reread_page(principal, document_id, index)


@post("/documents/{document_id:str}/reread", status_code=202)
async def reread_document(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    principal: NamedDependency[Principal],
    state: State,
) -> IngestAccepted:
    """Queue a re-read of every page of one document; human pages are left alone.

    The engine may have changed and the index should say what it says now. A document is
    168 OCR calls, so this is a durable job like an upload; the pages a person corrected are
    not re-read, and the job reports how many it kept.
    """
    # Authorize before looking anything up: a 404 for a document the caller may not read is
    # an oracle, and a 403 for a missing one is not.
    principal.require("ingest")
    label = await state.service.document_label(document_id)
    job = await state.jobs.submit(principal, reread_id=document_id, reread_label=label)
    return IngestAccepted(job_id=job.id, state=job.state)


@get("/documents/{document_id:str}/pages/{index:int}/image")
async def document_page_image(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
    principal: NamedDependency[Principal],
    state: State,
    max_side: Annotated[int, Parameter(ge=64, le=MAX_PAGE_MAX_SIDE)] = DEFAULT_PAGE_MAX_SIDE,
) -> Response[bytes]:
    """One page as WebP, fetched by the client with its token (ADR-0034).

    The bytes are addressed by the source hash, page index and long side, so the response
    can live in the browser cache forever: the same URL can never describe another image.
    `private` keeps a shared proxy from serving one caller's scan to another.
    """
    image = await state.service.page_image(principal, document_id, index, max_side=max_side)
    return Response(
        content=image.data,
        media_type=image.media_type,
        headers={
            "ETag": _page_etag(image.content_hash, image.index, image.max_side),
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


@get("/documents/{document_id:str}/raw")
async def document_raw(
    document_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)],
    principal: NamedDependency[Principal],
    state: State,
) -> Response[bytes]:
    """The original file behind a document, served inline and never re-encoded.

    The type comes from the bytes, not the name: a PDF is a PDF only when it starts with
    `%PDF-`. Anything else is `415` rather than a guess that a browser executes.
    """
    try:
        raw = await state.service.document_raw(principal, document_id)
    except UnsupportedFormat as exc:
        raise HTTPException(
            status_code=415,
            detail="the original bytes are not a PDF, PNG or JPEG",
        ) from exc
    return Response(
        content=raw.data,
        media_type=raw.media_type,
        headers={
            "ETag": f'"{raw.content_hash}"',
            "Cache-Control": "private, max-age=31536000, immutable",
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
        },
    )


@get("/sources")
async def sources(principal: NamedDependency[Principal], state: State) -> SourcesResponse:
    """What the connector can ingest right now.

    Without this a client can only say "ingest everything": paths are a server-side
    detail and connector uris are the connector's own namespace (ADR-0025).
    """
    view = await state.service.sources(principal)
    return SourcesResponse(
        namespace=state.service.namespace,
        sources=view.sources,
        connector=view.connector,
        location=view.location,
    )


@post("/sources/scan", status_code=200)
async def scan_sources(principal: NamedDependency[Principal], state: State) -> ScanReport:
    """Compare the connector with the index: added, changed, unchanged, missing.

    A read-only diff. Fetching and hashing happen here; nothing is indexed until the
    client submits the uris it wants through `POST /ingest` (ADR-0033).
    """
    return await state.service.scan_sources(principal)


@post("/ask", status_code=200)
async def ask(
    data: JSONBody[AskRequest], principal: NamedDependency[Principal], state: State
) -> AskResponse:
    flt = StoreFilter(document_ids=data.document_ids) if data.document_ids else None
    escalate = data.escalation == "auto"
    if data.session:
        answer = await state.chat.ask(
            principal,
            data.session,
            data.query,
            k=data.k,
            candidates=data.candidates,
            max_per_document=data.max_per_document,
            flt=flt,
            escalate=escalate,
        )
    else:
        answer = await state.service.ask(
            principal,
            data.query,
            k=data.k,
            candidates=data.candidates,
            max_per_document=data.max_per_document,
            flt=flt,
            escalate=escalate,
        )
    return AskResponse(namespace=state.service.namespace, answer=answer, session=data.session)


@post("/ask/stream", status_code=200)
async def ask_stream(
    data: JSONBody[AskRequest], principal: NamedDependency[Principal], state: State
) -> ServerSentEvent:
    """The same turn as `POST /ask`, delivered as it happens.

    Events are `step`, `hits`, `delta…`, then one final `answer` that carries the whole
    `AskResponse`, so a listener that missed every delta still has the answer. The scope
    is checked before the stream opens: a denied caller gets a normal 403, not an empty
    200. A disconnect cancels the turn: the streaming response owns the `http.disconnect`
    watch (Litestar `ASGIStreamingResponse.send_body`) and cancels this generator, whose
    task group then cancels the answerer.
    """
    principal.require("ask")
    flt = StoreFilter(document_ids=data.document_ids) if data.document_ids else None
    namespace = state.service.namespace
    session = data.session

    escalate = data.escalation == "auto"

    async def run(sink: ProgressSink) -> None:
        if session:
            await state.chat.ask(
                principal,
                session,
                data.query,
                k=data.k,
                candidates=data.candidates,
                max_per_document=data.max_per_document,
                flt=flt,
                escalate=escalate,
                progress=sink,
            )
        else:
            await state.service.ask(
                principal,
                data.query,
                k=data.k,
                candidates=data.candidates,
                max_per_document=data.max_per_document,
                flt=flt,
                escalate=escalate,
                progress=sink,
            )

    def encode(event: ProgressEvent) -> tuple[str, str]:
        if isinstance(event, StepStarted):
            return "step", _json({"step": event.step, "kind": event.kind, "query": event.query})
        if isinstance(event, HitsFound):
            return "hits", _json(
                {
                    "step": event.step,
                    "kind": event.kind,
                    "query": event.query,
                    "duration_ms": event.duration_ms,
                    "hits": [fragment.model_dump(mode="json") for fragment in event.hits],
                }
            )
        if isinstance(event, AnswerDelta):
            return "delta", _json({"text": event.text})
        if isinstance(event, AnswerCompleted):
            return "answer", AskResponse(
                namespace=namespace, answer=event.answer, session=session
            ).model_dump_json()
        raise PermanentError(f"unsupported progress event: {type(event).__name__}")

    return ServerSentEvent(_stream_turn(run, encode), headers=SSE_HEADERS)


@post("/search", status_code=200)
async def search(
    data: JSONBody[SearchRequest], principal: NamedDependency[Principal], state: State
) -> SearchResponse:
    """Ranked chunks, no answerer: the retrieval behind `/ask`, exposed for inspection."""
    flt = StoreFilter(document_ids=data.document_ids) if data.document_ids else None
    hits = await state.service.search(
        principal,
        data.query,
        k=data.k,
        candidates=data.candidates,
        max_per_document=data.max_per_document,
        flt=flt,
    )
    return SearchResponse(namespace=state.service.namespace, hits=hits)


@post("/ingest", status_code=202)
async def ingest(
    principal: NamedDependency[Principal],
    state: State,
    data: JSONBody[IngestRequest | None] = None,
) -> IngestAccepted:
    """Queue ingest; no body means the connector corpus, a body names paths or sources.

    OCR is slow, so the request only observes authorization and enqueues; progress,
    timestamps and per-document results live on `/jobs/{id}`.
    """
    request = data or IngestRequest()
    job = await state.jobs.submit(principal, paths=request.paths, sources=request.sources)
    return IngestAccepted(job_id=job.id, state=job.state)


@get("/jobs")
async def jobs(principal: NamedDependency[Principal], state: State) -> JobsResponse:
    """This caller's jobs, newest first: a client need not remember ids across restarts."""
    return JobsResponse(jobs=tuple(_job_status(job) for job in state.jobs.list(principal)))


@get("/jobs/stream")
async def jobs_stream(
    principal: NamedDependency[Principal],
    state: State,
    poll: Annotated[float, Parameter(ge=0, le=30)] = JOB_STREAM_POLL_S,
) -> ServerSentEvent:
    """The queue as it changes: a snapshot, then `stage`, `processed` or `state`.

    The scope check happens before the stream opens, so a token without `ingest` gets a
    normal 403 instead of a connection that closes without saying why.
    """
    principal.require("ingest")
    return ServerSentEvent(_stream_jobs(state.jobs, principal, poll), headers=SSE_HEADERS)


@get("/jobs/{job_id:str}")
async def job_status(
    job_id: FromPath[str], principal: NamedDependency[Principal], state: State
) -> JobStatus:
    job = state.jobs.get(job_id)
    if job is None or (not principal.sees_every_session() and job.subject != principal.subject):
        raise NotFoundException(detail=f"unknown job {job_id!r}")
    return _job_status(job)


def _job_status(job: Job) -> JobStatus:
    return JobStatus(
        job_id=job.id,
        state=job.state,
        kind=job.kind,
        targets=job.targets,
        current=job.current,
        stage=job.stage,
        total=job.total,
        processed=job.processed,
        error=job.error,
        retry_of=job.retry_of,
        failures=tuple(
            JobFailure(target=unit.label, error=unit.error or "failed") for unit in job.failures
        ),
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        documents=tuple(job.documents),
    )


@post("/jobs/{job_id:str}/cancel", status_code=202)
async def cancel_job(
    job_id: FromPath[str], principal: NamedDependency[Principal], state: State
) -> JobStatus:
    """Stop a queued or running job; the current OCR request is interrupted.

    A running job is marked as cancelling here and becomes `cancelled` on its next await;
    the client sees that through the same polling it already does. Cancelling twice is not
    an error, but cancelling a finished job is a state conflict.
    """
    job = await state.jobs.cancel(principal, job_id)
    if job is None:
        raise NotFoundException(detail=f"unknown job {job_id!r}")
    return _job_status(job)


@post("/jobs/{job_id:str}/retry", status_code=202)
async def retry_job(
    job_id: FromPath[str], principal: NamedDependency[Principal], state: State
) -> JobStatus:
    """Retry only a failed or partial job's unfinished units, as a new job.

    The parent stays terminal: its history is what happened, and the child's `retry_of`
    makes the relationship visible. A retry that is already queued or running is a
    conflict rather than a second worker racing the same files.
    """
    job = await state.jobs.retry(principal, job_id)
    if job is None:
        raise NotFoundException(detail=f"unknown job {job_id!r}")
    return _job_status(job)


@get("/sessions")
async def list_recorded_sessions(
    principal: NamedDependency[Principal],
    state: State,
    limit: Annotated[int, Parameter(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    before: Annotated[str | None, Parameter(max_length=128)] = None,
    q: Annotated[str | None, Parameter(max_length=MAX_CORPUS_QUERY_CHARS)] = None,
) -> SessionsResponse:
    """Sessions this caller may see, newest first, one page at a time.

    `q` filters by the name the list prints, on the server and before the cursor: a history
    search that only looked at the page the client happened to load would report «не
    найдено» about dialogues it never looked at.
    """
    page = await list_session_page(
        principal, state.sessions_root, limit=limit, before=before, q=q
    )
    return SessionsResponse(sessions=page.sessions, next_before=page.next_before)


@get("/sessions/{session_id:str}")
async def recorded_session(
    session_id: Annotated[str, FromPath[str], Parameter(pattern=SESSION_ID_PATTERN)],
    principal: NamedDependency[Principal],
    state: State,
    limit: Annotated[int, Parameter(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    before: Annotated[int | None, Parameter(ge=0)] = None,
) -> SessionDetail:
    """One dialogue, oldest message first; `before` walks towards the start."""
    return await read_session(
        principal, session_id, state.sessions_root, limit=limit, before=before
    )


@patch("/sessions/{session_id:str}", status_code=200)
async def rename_recorded_session(
    session_id: Annotated[str, FromPath[str], Parameter(pattern=SESSION_ID_PATTERN)],
    data: JSONBody[RenameRequest],
    principal: NamedDependency[Principal],
    state: State,
) -> SessionInfo:
    """Give a dialogue the name a person chose; the file keeps its original header.

    Renaming is journaled as an event, so a list screen shows the latest name and an old
    reader still parses the file it already understands.
    """
    return await rename_session(principal, session_id, data.title, state.sessions_root)


@delete("/sessions/{session_id:str}", status_code=204)
async def delete_recorded_session(
    session_id: Annotated[str, FromPath[str], Parameter(pattern=SESSION_ID_PATTERN)],
    principal: NamedDependency[Principal],
    state: State,
) -> None:
    """Remove one dialogue; a foreign id is a 404, never a delete."""
    await delete_session(principal, session_id, state.sessions_root)


# --- error mapping ----------------------------------------------------------


def _status_for(exc: OcrRagError) -> int:
    if isinstance(exc, ConfigError):
        return 400
    if isinstance(exc, DeadlineExceeded):
        # The core never retries a blown budget, but for a caller a retry may succeed on a
        # quieter node; 500 would say "bug", which this is not.
        return 503
    if isinstance(exc, TransientError):
        return 503
    if isinstance(exc, PermanentError):
        return 422
    return 500


RETRY_AFTER_S = "5"


def _ocrrag_error(request: Request, exc: OcrRagError) -> Response[dict[str, object]]:
    status = _status_for(exc)
    headers = {"Retry-After": RETRY_AFTER_S} if status == 503 else None
    return Response(
        {"error": {"code": type(exc).__name__, "message": str(exc)}},
        status_code=status,
        headers=headers,
    )


def _validation_error(request: Request, exc: ValidationException) -> Response[dict[str, object]]:
    """One envelope for every failure: a client should not parse two error schemas."""
    extra = exc.extra or []
    fields = [
        {"key": str(item.get("key", "")), "message": str(item.get("message", ""))}
        for item in extra
        if isinstance(item, dict)
    ]
    return Response(
        {
            "error": {
                "code": "ValidationError",
                "message": "invalid request",
                "fields": fields,
            }
        },
        status_code=400,
    )


def _not_found(request: Request, exc: NotFoundException) -> Response[dict[str, object]]:
    return Response(
        {"error": {"code": "NotFound", "message": exc.detail}},
        status_code=404,
    )


def _http_error(request: Request, exc: HTTPException) -> Response[dict[str, object]]:
    """Envelope for Litestar's own failures, e.g. a 413 from the body-size backstop."""
    return Response(
        {"error": {"code": type(exc).__name__, "message": exc.detail}},
        status_code=exc.status_code,
        headers=exc.headers,
    )


def _client_error(request: Request, exc: ClientException) -> Response[dict[str, object]]:
    """Litestar's own client errors: a malformed multipart body is a validation failure.

    A missing `file` part never reaches the handler, so this is the only place where it can
    be reported in the same envelope as every other invalid request.
    """
    if exc.status_code == 400:
        return _validation_error(request, ValidationException(detail=exc.detail))
    return _http_error(request, exc)


def _page_etag(content_hash: str, index: int, max_side: int) -> str:
    """A strong tag: the three values that make a page unique, in one quoted string."""
    return f'"{content_hash}-p{index}-{max_side}"'


def _source_gone(request: Request, exc: SourceGone) -> Response[dict[str, object]]:
    """The text stays usable; only its scan is gone, so this is not a 404 or a 500."""
    return Response(
        {"error": {"code": "SourceGone", "message": str(exc)}},
        status_code=410,
    )


def _document_not_found(request: Request, exc: DocumentNotFound) -> Response[dict[str, object]]:
    """A document that is not indexed cannot be deleted or opened: one 404 shape."""
    return Response(
        {"error": {"code": "NotFound", "message": str(exc)}},
        status_code=404,
    )


def _session_not_found(request: Request, exc: SessionNotFound) -> Response[dict[str, object]]:
    """A foreign session and a missing one look the same: no dialogue id enumeration."""
    return Response(
        {"error": {"code": "NotFound", "message": str(exc)}},
        status_code=404,
    )


def _job_conflict(request: Request, exc: JobNotCancellable) -> Response[dict[str, object]]:
    """The job already reached a terminal state; its result is not an error to hide."""
    return Response(
        {"error": {"code": "JobConflict", "message": str(exc)}},
        status_code=409,
    )


def _key_not_found(request: Request, exc: KeyNotFound) -> Response[dict[str, object]]:
    return Response(
        {"error": {"code": "NotFound", "message": str(exc)}},
        status_code=404,
    )


def _key_conflict(request: Request, exc: KeyConflict) -> Response[dict[str, object]]:
    """A refusal the administrator must understand: the message names the lock, not the key."""
    return Response(
        {"error": {"code": "KeyConflict", "message": str(exc)}},
        status_code=409,
    )


def _layout_conflict(request: Request, exc: LayoutConflict) -> Response[dict[str, object]]:
    """A stale revision is a refusal with a reason: someone else got to this page first."""
    return Response(
        {"error": {"code": "LayoutConflict", "message": str(exc)}},
        status_code=409,
    )


def _layout_not_found(request: Request, exc: LayoutNotFound) -> Response[dict[str, object]]:
    """There is no correction to undo: the page is already the machine's."""
    return Response(
        {"error": {"code": "NotFound", "message": str(exc)}},
        status_code=404,
    )


def _layout_invalid(request: Request, exc: LayoutInvalid) -> Response[dict[str, object]]:
    """An unusable correction: an empty page, a negative index, a versions file that is not."""
    return Response(
        {"error": {"code": "LayoutInvalid", "message": str(exc)}},
        status_code=400,
    )


def _key_invalid(request: Request, exc: KeyInvalid) -> Response[dict[str, object]]:
    return Response(
        {"error": {"code": "KeyInvalid", "message": str(exc)}},
        status_code=400,
    )


def _unauthorized(request: Request, exc: Unauthenticated) -> Response[dict[str, object]]:
    return Response(
        {"error": {"code": type(exc).__name__, "message": str(exc)}},
        status_code=401,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _count_refusal(request: Request) -> None:
    """A key that keeps hitting the wrong door is a misconfiguration someone should see."""
    key_id: str | None = getattr(request.state, "key_id", None)
    keys = getattr(request.app.state, "keyring", None)
    if key_id is not None and isinstance(keys, KeyStore):
        keys.count_refusal(key_id)


def _forbidden(request: Request, exc: Forbidden) -> Response[dict[str, object]]:
    """A constant message: neither the missing scope nor the subject leaves the adapter.

    The detailed reason stays on the exception for logs; a caller must not be able to map
    the permission model or recover a token-derived subject from a 403 (ADR-0021 §7).
    """
    _count_refusal(request)
    return Response(
        {"error": {"code": type(exc).__name__, "message": "not allowed"}},
        status_code=403,
    )


def _pages_response(view: DocumentPages) -> PagesResponse:
    """Service view -> wire shape: one conversion, so the two cannot drift field by field."""
    return PagesResponse(
        namespace=view.namespace,
        document_id=view.document_id,
        source=view.source,
        source_name=view.source_name,
        content_hash=view.content_hash,
        media_type=view.media_type,
        title=view.title,
        title_source=view.title_source,
        heading=view.heading,
        origin=view.origin,
        page_count=view.page_count,
        pages=tuple(_page_response(page) for page in view.pages),
    )


def _page_response(page: PageView) -> PageResponse:
    return PageResponse(
        index=page.index,
        width=page.width,
        height=page.height,
        blocks=tuple(_block_response(block) for block in page.blocks),
    )


def _block_response(block: BlockView) -> BlockResponse:
    return BlockResponse(
        block_id=block.block_id,
        type=block.type,
        text=block.text,
        bbox=list(block.bbox) if block.bbox is not None else None,
        tables=tuple(_table_response(table) for table in block.tables),
    )


def _table_response(table: TableView) -> TableResponse:
    return TableResponse(
        rows=tuple(
            RowResponse(
                cells=tuple(
                    CellResponse(
                        text=cell.text,
                        rowspan=cell.rowspan,
                        colspan=cell.colspan,
                        header=cell.header,
                    )
                    for cell in row.cells
                )
            )
            for row in table.rows
        )
    )


__all__ = ["create_app"]
