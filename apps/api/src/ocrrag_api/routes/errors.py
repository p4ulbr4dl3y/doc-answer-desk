"""Exception handlers: each failure becomes one of a small set of HTTP envelopes."""

from __future__ import annotations

import logging
from typing import Final

from litestar import Request, Response
from litestar.exceptions import (
    ClientException,
    HTTPException,
    NotFoundException,
    ValidationException,
)
from ocrrag_core import (
    ConfigError,
    DeadlineExceeded,
    OcrRagError,
    PermanentError,
    TransientError,
)
from ocrrag_services import (
    DocumentNotFound,
    Forbidden,
    LayoutConflict,
    LayoutInvalid,
    LayoutNotFound,
    SessionNotFound,
    SourceGone,
    TicketAlreadyResolved,
    Unauthenticated,
)
from ocrrag_services.jobs import JobQueueFull, TurnRunning
from ocrrag_services.keys import KeyConflict, KeyInvalid, KeyNotFound, KeyStoreLike
from pydantic import ValidationError as ModelValidationError

log = logging.getLogger("ocrrag.api.errors")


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


RETRY_AFTER_S: Final[str] = "5"
QUEUE_RETRY_AFTER_S: Final[str] = "30"
# A refusal that comes from the framework (a 405, a 413, a bad multipart body) still needs
# a name a client can branch on. `MethodNotAllowedException` is Litestar's spelling, not
# the API's: renaming the class in a dependency must not rename the wire contract.
_HTTP_CODES: Final[dict[int, str]] = {
    400: "ValidationError",
    401: "Unauthenticated",
    403: "Forbidden",
    404: "NotFound",
    405: "MethodNotAllowed",
    406: "NotAcceptable",
    409: "Conflict",
    410: "Gone",
    413: "PayloadTooLarge",
    415: "UnsupportedMediaType",
    422: "UnprocessableEntity",
    429: "RateLimited",
    500: "InternalError",
    503: "ServiceUnavailable",
}


def _http_code(status: int) -> str:
    return _HTTP_CODES.get(status, f"HttpError{status}")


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


def _decoding_request_body(exc: BaseException) -> bool:
    """Whether the error was raised while Litestar decoded the request body.

    Only that place makes a `UnicodeDecodeError` the client's fault. The same exception from
    a file the server reads, or a byte string a plugin decodes, is a server defect and must
    stay a 500 - answering it «your body is not UTF-8» would hide the bug behind the client.
    """
    tb = exc.__traceback__
    while tb is not None:
        code = tb.tb_frame.f_code
        if code.co_name in _BODY_DECODERS and "litestar" in code.co_filename:
            return True
        tb = tb.tb_next
    return False


_BODY_DECODERS: Final = frozenset({"decode_json", "decode_msgpack", "json", "msgpack", "body"})


def _undecodable_body(request: Request, exc: UnicodeDecodeError) -> Response[dict[str, object]]:
    """A body that is not UTF-8 is the client's mistake, not the server's.

    Litestar turns a malformed JSON document into a 400, but msgspec raises the bare
    `UnicodeDecodeError` for bytes that are not UTF-8 (a cp1251 console, a Latin-1 client),
    and that one reached the client as a 500. Any other `UnicodeDecodeError` is still one.
    """
    if not _decoding_request_body(exc):
        log.error("unhandled UnicodeDecodeError outside request decoding", exc_info=exc)
        return Response(
            {"status_code": 500, "detail": "Internal Server Error"},
            status_code=500,
        )
    return Response(
        {
            "error": {
                "code": "ValidationError",
                "message": "request body is not valid UTF-8",
                "fields": [],
            }
        },
        status_code=400,
    )


def _model_validation_error(
    request: Request, exc: ModelValidationError
) -> Response[dict[str, object]]:
    """A value a model refused is a bad request, not a server fault.

    The exception can escape a use case (a page built from a shape the model already
    accepted), so it is caught at the adapter boundary. Only the field path and the
    reason leave: the traceback and the source path stay in the log.
    """
    fields = [
        {
            "key": ".".join(str(part) for part in error.get("loc", ())),
            "message": str(error.get("msg", "")),
        }
        for error in exc.errors()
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
        {"error": {"code": _http_code(exc.status_code), "message": exc.detail}},
        status_code=exc.status_code,
        headers=exc.headers,
    )


def _client_error(request: Request, exc: ClientException) -> Response[dict[str, object]]:
    """Litestar's own client errors: a malformed multipart body is a validation failure.

    A missing `file` part never reaches the handler, so this is the only place where it can
    be reported in the same envelope as every other invalid request.
    """
    if exc.status_code == 400:
        # A body the parser could not read has no field list, but it does have a reason:
        # "invalid request" with no hint sends the caller to the server log.
        return Response(
            {
                "error": {
                    "code": "ValidationError",
                    "message": exc.detail or "invalid request",
                    "fields": [],
                }
            },
            status_code=400,
        )
    return _http_error(request, exc)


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


def _job_conflict(request: Request, exc: Exception) -> Response[dict[str, object]]:
    """The job already reached a terminal state, or its dialogue is already thinking.

    A dialogue that is still answering its previous question is not a stale job: the code
    says which of the two refusals this is, so a client can wait instead of reloading.
    """
    code = "TurnRunning" if isinstance(exc, TurnRunning) else "JobConflict"
    return Response(
        {"error": {"code": code, "message": str(exc)}},
        status_code=409,
    )


def _job_queue_full(request: Request, exc: JobQueueFull) -> Response[dict[str, object]]:
    """The queue is full: a capacity refusal, not a rate limit, and it names when to retry."""
    return Response(
        {"error": {"code": "JobQueueFull", "message": str(exc)}},
        status_code=429,
        headers={"Retry-After": QUEUE_RETRY_AFTER_S},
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


def _ticket_already_resolved(
    request: Request, exc: TicketAlreadyResolved
) -> Response[dict[str, object]]:
    """The question already has a published ruling: a second one would answer it twice.

    The corpus would hold two documents for one question and the assistant would cite
    whichever the search liked. `409` says «nothing to do», and the desk reads the ticket
    that is already there.
    """
    return Response(
        {"error": {"code": "TicketAlreadyResolved", "message": str(exc)}},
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
    _count_refusal(request)
    return Response(
        {"error": {"code": type(exc).__name__, "message": str(exc)}},
        status_code=401,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _count_refusal(request: Request) -> None:
    """A key that keeps hitting the wrong door is a misconfiguration someone should see."""
    key_id: str | None = getattr(request.state, "key_id", None)
    keys = getattr(request.app.state, "keyring", None)
    if key_id is not None and isinstance(keys, KeyStoreLike):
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
