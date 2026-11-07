"""The published contract: metadata, the bearer scheme, tags and the refusals.

The schema is a client's only source of truth: a generated client should know, without
reading `docs/API.md`, that every route but the three probes needs a bearer token, which
tag groups it belongs to, what a `404` body looks like and that `/ask/stream` answers
`text/event-stream`. Litestar derives the success shapes from the handlers; the two things
it cannot infer are declared here once, so a new route inherits them by naming a set.
"""

from __future__ import annotations

from typing import Final

from litestar.handlers.http_handlers import HTTPRouteHandler
from litestar.openapi.config import OpenAPIConfig
from litestar.openapi.datastructures import ResponseSpec
from litestar.openapi.spec import Components, SecurityRequirement, SecurityScheme, Tag
from litestar.types import Method
from litestar.types.internal_types import PathParameterDefinition

from .schemas import ErrorResponse

API_TITLE: Final[str] = "ocrrag API"
API_VERSION: Final[str] = "0.0.1"
API_DESCRIPTION: Final[str] = (
    "One pipeline over one corpus: OCR-ingested documents, corrections, retrieval, answers "
    "with citations, recorded dialogues, durable ingest jobs and the keys that grant access. "
    "Every route except `/healthz`, `/readyz` and browser CSRF/refresh needs a bearer token "
    "in `token` mode; `/info` is also open in loopback-only mode. Browser refresh uses a "
    "same-site cookie and double-submit CSRF."
)

# The one scheme this API has: a key minted by `POST /keys`, or a token from the
# deployment file. The prefix is a hint a person can recognise in a log, not a guarantee.
BEARER_SCHEME: Final[str] = "BearerAuth"
BEARER: Final[list[SecurityRequirement]] = [{BEARER_SCHEME: []}]

TAGS: Final[tuple[Tag, ...]] = (
    Tag(name="health", description="Liveness, readiness and the identity of the pipeline."),
    Tag(name="auth", description="CSRF bootstrap and browser session refresh."),
    Tag(name="access", description="What this caller may do, and the keys that grant it."),
    Tag(name="documents", description="The indexed corpus: listing, upload, metadata, chunks."),
    Tag(name="pages", description="The canonical page: reading, corrections, scans, re-reads."),
    Tag(name="sources", description="What the connector can ingest, and how the index differs."),
    Tag(name="ask", description="One turn over the corpus, buffered or streamed."),
    Tag(name="search", description="Ranked chunks without an answerer."),
    Tag(name="jobs", description="Durable ingest work: queue, progress, cancel, retry."),
    Tag(name="sessions", description="Recorded dialogues."),
)


def _error(description: str) -> ResponseSpec:
    """One refusal, in the envelope every failure uses (ADR-0023)."""
    return ResponseSpec(
        data_container=ErrorResponse,
        description=description,
        media_type="application/json",
        generate_examples=False,
    )


ERROR_RESPONSES: Final[dict[int, ResponseSpec]] = {
    400: _error("the request is invalid or violates a resource policy"),
    401: _error("the bearer token is missing, unknown, revoked or expired"),
    403: _error("the token does not carry the scope this route needs"),
    404: _error("the named document, job, session or key does not exist"),
    409: _error(
        "the request conflicts with the current state: a finished job, a stale page "
        "revision, the last administrator, or a retry that is already running"
    ),
    410: _error("the document text is indexed but its source bytes are gone"),
    413: _error("the request body is larger than this deployment accepts"),
    415: _error("the source bytes are not a PDF, PNG or JPEG"),
    422: _error("a permanent failure, for example an unsupported upload format"),
    429: _error(
        "a budget is spent: the caller's rate limit or the queue's capacity; retry after "
        "the `Retry-After` header"
    ),
    503: _error("a transient stage failure or a blown deadline; retry after `Retry-After`"),
}


def errors(*codes: int) -> dict[int, ResponseSpec]:
    """The refusals one kind of route can answer, named once and reused."""
    return {code: ERROR_RESPONSES[code] for code in codes}


def event_stream(description: str) -> ResponseSpec:
    """A server-sent event stream: text frames, not JSON, and never a buffered answer."""
    return ResponseSpec(
        data_container=str,
        description=description,
        media_type="text/event-stream",
        generate_examples=False,
    )


ME_ERRORS = errors(401, 429)
KEY_ERRORS = errors(401, 403, 404, 409, 429)
KEY_WRITE_ERRORS = errors(400, 401, 403, 404, 409, 429)
DOCUMENT_LIST_ERRORS = errors(401, 403, 429, 503)
DOCUMENT_ERRORS = errors(401, 403, 404, 429, 503)
UPLOAD_ERRORS = errors(401, 403, 409, 413, 422, 429, 503)
PAGE_ERRORS = errors(401, 403, 404, 409, 422, 429, 503)
SCAN_ERRORS = errors(401, 403, 404, 410, 415, 429, 503)
JOB_LIST_ERRORS = errors(401, 403, 429)
JOB_ERRORS = errors(401, 403, 404, 409, 429, 503)
INGEST_ERRORS = errors(401, 403, 409, 413, 422, 429, 503)
SESSION_ERRORS = errors(401, 403, 404, 429)
SOURCE_ERRORS = errors(401, 403, 429, 503)
ASK_ERRORS = errors(401, 403, 429, 503)
SEARCH_ERRORS = errors(401, 403, 429, 503)


def _camel(name: str) -> str:
    """`list_recorded_sessions` -> `listRecordedSessions`; snake_case is for functions."""
    head, *rest = name.split("_")
    return head + "".join(part.title() for part in rest)


def operation_id(
    handler: HTTPRouteHandler,
    method: Method,
    path_components: list[str | PathParameterDefinition],
) -> str:
    """Name an operation after its handler, not after its path.

    Litestar's default concatenates the path and the handler (`KeysKeyIdUpdateKey`), which
    reads as neither. Handler names are unique here, and an id is a promise to a generated
    client, so it must not move when a path parameter is renamed.
    """
    del method, path_components
    return _camel(handler.handler_name)


def openapi_config() -> OpenAPIConfig:
    """The schema served at `/schema/openapi.json` and generated into the web client."""
    return OpenAPIConfig(
        title=API_TITLE,
        version=API_VERSION,
        description=API_DESCRIPTION,
        # A handler's docstring is the description a reader needs; without this, the schema
        # publishes `summary: Ask` and nothing else.
        use_handler_docstrings=True,
        components=Components(
            security_schemes={
                BEARER_SCHEME: SecurityScheme(
                    type="http",
                    scheme="bearer",
                    bearer_format="ocr_...",
                    description=(
                        "A key minted by `POST /keys`, or a token from the deployment file. "
                        "`GET /me` reports the scopes the presented credential carries."
                    ),
                )
            }
        ),
        tags=list(TAGS),
        operation_id_creator=operation_id,
    )


__all__ = [
    "API_DESCRIPTION",
    "API_TITLE",
    "API_VERSION",
    "ASK_ERRORS",
    "BEARER",
    "BEARER_SCHEME",
    "DOCUMENT_ERRORS",
    "DOCUMENT_LIST_ERRORS",
    "ERROR_RESPONSES",
    "INGEST_ERRORS",
    "JOB_ERRORS",
    "JOB_LIST_ERRORS",
    "KEY_ERRORS",
    "KEY_WRITE_ERRORS",
    "ME_ERRORS",
    "PAGE_ERRORS",
    "SCAN_ERRORS",
    "SEARCH_ERRORS",
    "SESSION_ERRORS",
    "SOURCE_ERRORS",
    "TAGS",
    "UPLOAD_ERRORS",
    "errors",
    "event_stream",
    "openapi_config",
    "operation_id",
]
