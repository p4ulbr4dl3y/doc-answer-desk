"""Exception handlers: each failure becomes one of a small set of HTTP envelopes."""

from __future__ import annotations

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
    Unauthenticated,
)
from pydantic import ValidationError as ModelValidationError

from ..jobs import JobNotCancellable
from ..keys import KeyConflict, KeyInvalid, KeyNotFound, KeyStore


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
