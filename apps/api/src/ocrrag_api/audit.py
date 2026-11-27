"""From an HTTP request to a journal row: the adapter half of the audit (F-13).

`ocrrag_services.audit` owns the backends; this module owns the HTTP concerns — where
the `request_id`, subject and key id come from, which scope string a route reports
under, and when the row is written. It is written before the first byte of the reply
leaves: a journal failure in the Postgres profile (`AuditFailure`) replaces the reply
with a 503, in the JSONL profile it is already best-effort inside the backend.
"""

from __future__ import annotations

import json
import logging
import secrets
from typing import Final

from litestar.types import ASGIApp, Message, Receive, Scope, Send
from ocrrag_services.audit import (
    ASK,
    DELETE,
    ERROR_REPORT,
    ERROR_REPORT_DELETE,
    FEEDBACK,
    INGEST,
    JOB_CANCEL,
    JOB_RETRY,
    JOB_UNIT_RENAME,
    JOB_UNIT_SKIP,
    KEY_CREATE,
    KEY_REVOKE,
    KEY_ROTATE,
    KEY_UPDATE,
    LOGIN,
    LOGOUT,
    QUALITY_TICKET_CREATE,
    QUALITY_TICKET_EXPORT,
    QUALITY_TICKET_READ,
    QUALITY_TICKET_RESOLVE,
    READ_DOCUMENT,
    READ_PAGES,
    READ_RAW,
    SEARCH,
    SESSION_DELETE,
    SESSION_UPDATE,
    UPDATE_META,
    WRITE,
    AuditEntry,
    AuditFailure,
    AuditStoreLike,
    utcnow,
)

__all__ = ["audit_middleware"]

log = logging.getLogger(__name__)

KEY_SUBJECT_PREFIX: Final[str] = "key:"
RETRY_AFTER_S: Final[bytes] = b"5"
_MUTATING: Final[frozenset[str]] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_ANY: Final[str] = "*"

# (method, path, scope, action). Paths are matched after stripping the `/v1` prefix, so
# the deprecated alias journals exactly like its canonical twin; `*` stands for one path
# segment (an id, a page number). Query content and document bytes never become the
# resource: identifiers and volumes only.
_RULES: Final[tuple[tuple[str, str, str, str], ...]] = (
    ("POST", "/ask", "ask", ASK),
    # The two paths a turn added: joining a running one replays the answer, and stopping
    # it ends work someone else asked for — both are operations, not page loads.
    ("POST", "/ask/stream", "ask", ASK),
    ("GET", "/ask/stream", "ask", ASK),
    ("POST", "/ask/stop", "ask", ASK),
    ("POST", "/search", "search", SEARCH),
    ("POST", "/ingest", "ingest", INGEST),
    ("POST", "/sources/scan", "ingest", INGEST),
    ("GET", "/documents", "search", READ_DOCUMENT),
    ("POST", "/documents", "ingest", INGEST),
    ("POST", "/documents/uploads", "ingest", INGEST),
    ("POST", "/documents/batch", "ingest", INGEST),
    ("GET", "/documents/*", "search", READ_DOCUMENT),
    ("PATCH", "/documents/*", "ingest", UPDATE_META),
    ("DELETE", "/documents/*", "ingest", DELETE),
    ("GET", "/documents/*/chunks", "search", READ_DOCUMENT),
    ("GET", "/documents/*/raw", "search", READ_RAW),
    ("POST", "/documents/*/reindex", "ingest", INGEST),
    ("POST", "/documents/*/reread", "ingest", INGEST),
    ("POST", "/documents/*/pages/*/reread", "ingest", INGEST),
    # Reading one rectangle is a read of the page, whatever verb carries the rectangle.
    ("POST", "/documents/*/pages/*/recognize", "search", READ_PAGES),
    ("PUT", "/documents/*/pages/*/layout", "ingest", UPDATE_META),
    ("DELETE", "/documents/*/pages/*/layout", "ingest", UPDATE_META),
    ("POST", "/keys", "keys:admin", KEY_CREATE),
    ("PATCH", "/keys/*", "keys:admin", KEY_UPDATE),
    ("DELETE", "/keys/*", "keys:admin", KEY_REVOKE),
    ("POST", "/keys/*/rotate", "keys:admin", KEY_ROTATE),
    # Work that is stopped, repeated or renamed after it was submitted (sec10): each of
    # these changes what the corpus will contain, and none of them was journaled.
    ("POST", "/jobs/*/cancel", "ingest", JOB_CANCEL),
    ("POST", "/jobs/*/retry", "ingest", JOB_RETRY),
    ("POST", "/jobs/*/units/*/retry", "ingest", JOB_RETRY),
    ("DELETE", "/jobs/*/units/*", "ingest", JOB_UNIT_SKIP),
    ("PATCH", "/jobs/*/units/*", "ingest", JOB_UNIT_RENAME),
    ("PATCH", "/sessions/*", "ask", SESSION_UPDATE),
    ("DELETE", "/sessions/*", "ask", SESSION_DELETE),
    ("PUT", "/feedback/*/*", "ask", FEEDBACK),
    ("POST", "/error-reports", "ask", ERROR_REPORT),
    ("DELETE", "/error-reports/*", "feedback:read", ERROR_REPORT_DELETE),
    ("GET", "/quality-tickets", "feedback:read", QUALITY_TICKET_READ),
    ("POST", "/quality-tickets", "ask", QUALITY_TICKET_CREATE),
    ("GET", "/quality-tickets/export-sft", "feedback:read", QUALITY_TICKET_EXPORT),
    ("GET", "/quality-tickets/*", "ask", QUALITY_TICKET_READ),
    ("GET", "/quality-tickets/*/dialogue", "ask", QUALITY_TICKET_READ),
    ("POST", "/quality-tickets/*/resolve", "ingest", QUALITY_TICKET_RESOLVE),
    ("POST", "/auth/refresh", "auth", LOGIN),
    ("POST", "/auth/logout", "auth", LOGOUT),
)
_COMPILED: Final[tuple[tuple[str, tuple[str, ...], str, str], ...]] = tuple(
    (method, tuple(path.strip("/").split("/")), scope, action)
    for method, path, scope, action in _RULES
)
# Which leading segment names something a row can point at, and how many segments of the
# path that name takes: a document and its part, a job and its file, one dialogue.
_RESOURCE_DEPTH: Final[dict[str, int]] = {
    "documents": 2,
    "keys": 1,
    "jobs": 3,
    "sessions": 1,
    "feedback": 2,
    "error-reports": 1,
    "quality-tickets": 1,
}


def _segments(path: str) -> tuple[str, ...]:
    normalized = path[3:] if path.startswith("/v1/") else path
    return tuple(part for part in normalized.split("/") if part)


def _match(method: str, path: str) -> tuple[str, str] | None:
    """The (scope, action) for a request, or `None` for routes the journal ignores.

    Two defaults keep a new route from being forgotten: any other read under a document
    is a read of its pages, and any other mutating request is a `write`. Reading the
    journal itself is not journaled — every read would append a row.
    """
    parts = _segments(path)
    for rule_method, pattern, scope, action in _COMPILED:
        if (
            method == rule_method
            and len(parts) == len(pattern)
            and all(want in (_ANY, got) for want, got in zip(pattern, parts, strict=True))
        ):
            return (scope, action)
    if method == "GET" and len(parts) > 2 and parts[0] == "documents":
        return ("search", READ_PAGES)
    if method in _MUTATING:
        return (parts[0] if parts else "api", WRITE)
    return None


def _resource(path: str) -> str:
    """The identifier the operation touched: a document, key, job or dialogue — never content."""
    parts = _segments(path)
    depth = _RESOURCE_DEPTH.get(parts[0]) if parts else None
    if depth is None or len(parts) < 2 or parts[:2] == ("keys", "audit"):
        return ""
    return "/".join(parts[1 : 1 + depth])[:256]


def _content_length(message: Message) -> int:
    """What a buffered reply is about to send; a stream has no length and reports 0."""
    for name, value in message.get("headers", ()):
        if name.lower() == b"content-length":
            try:
                return max(0, int(value))
            except ValueError:
                return 0
    return 0


def _entry(scope: Scope, matched: tuple[str, str], status: int, byte_count: int) -> AuditEntry:
    state = scope.get("state") or {}
    name = str(getattr(state.get("principal"), "subject", "anonymous"))
    key_id = state.get("key_id")
    if not isinstance(key_id, str):
        key_id = name[len(KEY_SUBJECT_PREFIX) :] if name.startswith(KEY_SUBJECT_PREFIX) else None
    scope_name, action = matched
    return AuditEntry(
        request_id=str(state.get("request_id") or secrets.token_hex(8)),
        at=utcnow(),
        subject=name,
        key_id=key_id,
        scope=scope_name,
        action=action,
        resource=_resource(scope.get("path", "")),
        result="ok" if status < 400 else f"http-{status}",
        bytes=byte_count,
        status=status,
    )


async def _refuse(send: Send) -> None:
    """The reply a caller gets instead of the one the journal could not record."""
    body = json.dumps(
        {"error": {"code": "AuditFailure", "message": "operations journal is unavailable"}}
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 503,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"retry-after", RETRY_AFTER_S),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})


def audit_middleware(app: ASGIApp) -> ASGIApp:
    """Journal every journaled operation under its request id, before the reply leaves.

    The middleware wraps the whole app so no route can forget to report itself — the
    same reason usage counting lives in a hook, not in six handlers. The row is written
    when the status is known and nothing has been sent yet, so a journal that refuses it
    can still change the answer: best-effort in the JSONL profile (the backend swallows
    the failure), 503 with `Retry-After` in the Postgres profile (ADR-0074 §8,
    fail-closed) — the body the caller asked for is withheld, because a read nobody can
    trace is the thing the journal exists to prevent. Writing it after the body, as this
    middleware once did, made that 503 unreachable and cost the connection besides.

    `bytes` is the declared length of a buffered reply; a stream (SSE) is journaled when
    it opens and reports 0. A request that dies without any reply is journaled as a 500
    on the way out, best-effort: there is no answer left to withhold.
    """

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        matched = _match(scope.get("method", ""), scope.get("path", ""))
        journal = _app_audit(scope)
        if matched is None or journal is None:
            await app(scope, receive, send)
            return
        scope.setdefault("state", {})
        journaled = False
        refused = False

        async def send_wrapper(message: Message) -> None:
            nonlocal journaled, refused
            if refused:
                # The 503 already went out; the reply the handler built is dropped.
                return
            if message["type"] == "http.response.start" and not journaled:
                journaled = True
                status = int(message.get("status", 500))
                try:
                    await journal.append(_entry(scope, matched, status, _content_length(message)))
                except AuditFailure:
                    refused = True
                    log.error("operations journal refused a row; the request answers 503")
                    await _refuse(send)
                    return
            await send(message)

        try:
            await app(scope, receive, send_wrapper)
        finally:
            if not journaled:
                journaled = True
                try:
                    await journal.append(_entry(scope, matched, 500, 0))
                except AuditFailure:
                    log.error("operations journal refused the row of a failed request")

    return middleware


def _app_audit(scope: Scope) -> AuditStoreLike | None:
    """The journal from the Litestar app state, reached through the ASGI scope."""
    state = getattr(scope.get("app"), "state", None)
    journal = getattr(state, "audit", None)
    return journal if isinstance(journal, AuditStoreLike) else None
