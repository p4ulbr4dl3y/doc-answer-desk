"""From an HTTP request to a journal row: the adapter half of the audit (F-13).

`ocrrag_services.audit` owns the backends; this module owns the HTTP concerns — where
the `request_id`, subject and key id come from, and which scope string a route reports
under. Handlers call `record_operation` after the work is done; a journal failure in the
Postgres profile raises `AuditFailure` (503 through the existing transient handler),
in the JSONL profile it is already best-effort inside the backend.
"""

from __future__ import annotations

import secrets
from typing import Final

from litestar import Request
from litestar.types import ASGIApp, Message, Receive, Scope, Send
from ocrrag_services.audit import (
    ASK,
    DELETE,
    INGEST,
    KEY_CREATE,
    KEY_REVOKE,
    KEY_ROTATE,
    KEY_UPDATE,
    READ_DOCUMENT,
    READ_PAGES,
    READ_RAW,
    SEARCH,
    UPDATE_META,
    AuditEntry,
    AuditStoreLike,
    utcnow,
)

__all__ = ["audit_middleware", "audit_of", "record_operation"]

KEY_SUBJECT_PREFIX: Final[str] = "key:"


def audit_of(request: Request) -> AuditStoreLike:
    """The journal this process serves: opened once at startup, shared by every route."""
    return request.app.state.audit


def request_id_of(request: Request) -> str:
    """The id the middleware minted or echoed; never empty, never logged raw elsewhere."""
    state = getattr(request.state, "request_id", None)
    if isinstance(state, str) and state:
        return state
    scope_state = request.scope.get("state") or {}
    candidate = scope_state.get("request_id")
    if isinstance(candidate, str) and candidate:
        return candidate
    return secrets.token_hex(8)


def subject_of(request: Request) -> tuple[str, str | None]:
    """`(subject, key_id)`: anonymous probes journal under their own name, not a key."""
    principal = getattr(request.state, "principal", None)
    key_id = getattr(request.state, "key_id", None)
    if principal is None:
        return "anonymous", None
    subject = str(principal.subject)
    if key_id is None and subject.startswith(KEY_SUBJECT_PREFIX):
        key_id = subject[len(KEY_SUBJECT_PREFIX) :]
    return subject, key_id if isinstance(key_id, str) else None


async def record_operation(
    request: Request,
    *,
    scope: str,
    action: str,
    resource: str = "",
    result: str = "ok",
    byte_count: int = 0,
    status: int = 200,
) -> None:
    """Journal one operation under this request's id. Never carries document content."""
    subject, key_id = subject_of(request)
    await audit_of(request).append(
        AuditEntry(
            request_id=request_id_of(request),
            at=utcnow(),
            subject=subject,
            key_id=key_id,
            scope=scope,
            action=action,
            resource=resource,
            result=result,
            bytes=byte_count,
            status=status,
        )
    )


# (method, path prefix) -> (scope, action). Paths are matched after stripping the `/v1`
# prefix, so the deprecated alias journals exactly like its canonical twin. Query
# content and document bytes never become the resource: identifiers and volumes only.
_JOURNALED: Final[tuple[tuple[str, str, str, str], ...]] = (
    ("POST", "/ask/stream", "ask", ASK),
    # The two paths a turn added: joining a running one replays the answer, and stopping
    # it ends work someone else asked for — both are operations, not page loads.
    ("GET", "/ask/stream", "ask", ASK),
    ("POST", "/ask/stop", "ask", ASK),
    ("POST", "/ask", "ask", ASK),
    ("POST", "/search", "search", SEARCH),
    ("POST", "/ingest", "ingest", INGEST),
    ("POST", "/documents/uploads", "ingest", INGEST),
    ("POST", "/documents/batch", "ingest", INGEST),
    ("POST", "/documents", "ingest", INGEST),
    ("POST", "/sources/scan", "ingest", INGEST),
    ("GET", "/documents", "search", READ_DOCUMENT),
    ("POST", "/keys", "keys:admin", KEY_CREATE),
)

_PREFIX_JOURNALED: Final[tuple[tuple[str, str], ...]] = (
    ("DELETE", "/documents/"),
    ("PATCH", "/documents/"),
    ("PUT", "/documents/"),
    ("POST", "/documents/"),
    ("GET", "/documents/"),
    ("PATCH", "/keys/"),
    ("DELETE", "/keys/"),
)

_ROTATE_SUFFIX: Final[str] = "/rotate"


def _match(method: str, path: str) -> tuple[str, str] | None:
    """The (scope, action) for a request, or `None` for routes the journal ignores."""
    normalized = path[3:] if path.startswith("/v1/") else path
    if normalized in {"/keys/audit", "/audit"}:
        # Reading the journal is not journaled: every read would append a row.
        return None
    if method == "POST" and normalized.endswith(_ROTATE_SUFFIX) and "/keys/" in normalized:
        return ("keys:admin", KEY_ROTATE)
    for route_method, prefix, scope, action in _JOURNALED:
        if method == route_method and normalized == prefix:
            return (scope, action)
    for route_method, prefix in _PREFIX_JOURNALED:
        if (
            method == route_method
            and normalized.startswith(prefix)
            and len(normalized) > len(prefix)
        ):
            return _refine(method, normalized)
    return None


def _refine(method: str, path: str) -> tuple[str, str]:
    """The (scope, action) for a sub-document or key route, by method and suffix."""
    if path.startswith("/keys/"):
        if method == "PATCH":
            return ("keys:admin", KEY_UPDATE)
        return ("keys:admin", KEY_REVOKE)
    if path.endswith("/layout"):
        return ("ingest", UPDATE_META)
    if method == "POST":
        # A `POST` under a document re-runs ingest (`reindex`, `reread`) or reads one
        # rectangle (`recognize`): the suffix says which half of the call journals.
        if path.endswith(("/reindex", "/reread")):
            return ("ingest", INGEST)
        return ("search", READ_PAGES)
    if method in {"PATCH", "PUT", "DELETE"}:
        if path.endswith(("/reindex", "/reread")):
            return ("ingest", INGEST)
        if "/layout" not in path:
            return ("ingest", DELETE) if method == "DELETE" else ("ingest", UPDATE_META)
        return ("ingest", UPDATE_META)
    # Reads split by what was served: raw bytes, pages, or the document listing.
    if path.endswith("/raw"):
        return ("search", READ_RAW)
    if "/chunks" in path or path.rstrip("/").count("/") == 2:
        return ("search", READ_DOCUMENT)
    return ("search", READ_PAGES)


def _resource(path: str) -> str:
    """The identifier the operation touched: a document, key or page — never content."""
    normalized = path[3:] if path.startswith("/v1/") else path
    parts = [part for part in normalized.split("/") if part]
    if len(parts) >= 2 and parts[0] == "documents":
        resource = "/".join(parts[1:3])
        return resource[:256]
    if len(parts) >= 2 and parts[0] == "keys" and parts[1] != "audit":
        return parts[1][:128]
    return ""


def audit_middleware(app: ASGIApp) -> ASGIApp:
    """Journal every journaled operation under its request id, after the reply is sent.

    The middleware wraps the whole app so no route can forget to report itself — the
    same reason usage counting lives in a hook, not in six handlers. The row is written
    after the response body reached the transport, so journaling never delays the
    first byte; awaiting the append keeps the tests deterministic. A journal failure
    propagates: best-effort in the JSONL profile (the backend swallows it), 503 in the
    Postgres profile (ADR-0074 §8, fail-closed).
    """

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        matched = _match(scope.get("method", ""), scope.get("path", ""))
        if matched is None:
            await app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        captured: dict[str, int] = {"status": 500, "bytes": 0}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                captured["status"] = int(message.get("status", 500))
            elif message["type"] == "http.response.body":
                captured["bytes"] += len(message.get("body", b""))
            await send(message)

        try:
            await app(scope, receive, send_wrapper)
        finally:
            journal = _app_audit(scope)
            if journal is not None:
                scope_name, action = matched
                status = captured["status"]
                subject = state.get("principal")
                name = str(getattr(subject, "subject", "anonymous"))
                key_id = state.get("key_id")
                if not isinstance(key_id, str):
                    key_id = (
                        name[len(KEY_SUBJECT_PREFIX) :]
                        if name.startswith(KEY_SUBJECT_PREFIX)
                        else None
                    )
                await journal.append(
                    AuditEntry(
                        request_id=str(state.get("request_id") or secrets.token_hex(8)),
                        at=utcnow(),
                        subject=name,
                        key_id=key_id,
                        scope=scope_name,
                        action=action,
                        resource=_resource(scope.get("path", "")),
                        result="ok" if status < 400 else f"http-{status}",
                        bytes=captured["bytes"],
                        status=status,
                    )
                )

    return middleware


def _app_audit(scope: Scope) -> AuditStoreLike | None:
    """The journal from the Litestar app state, reached through the ASGI scope."""
    state = getattr(scope.get("app"), "state", None)
    journal = getattr(state, "audit", None)
    return journal if isinstance(journal, AuditStoreLike) else None
