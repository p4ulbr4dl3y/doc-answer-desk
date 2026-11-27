"""One filter on the root logger: secrets never reach a log line (F-13, ADR-0074 §8).

New code must not remember to redact: the filter is installed once at startup and every
record passes through it. A plain `addFilter` on the root logger only sees records
logged *at* the root — children propagate to the root handlers without running the
root's logger-level filters — so the same scrub also runs in the log-record factory,
which every logger calls at creation. Both halves scrub the rendered message — whatever
its arguments were — and the traceback: tokens (`ocr_…`), bearer values, `Authorization`
headers, DSN
userinfo (`postgresql://user:pass@…`) and `password`/`secret`/`token` key-value pairs —
and stamps the record with the current `request_id` from the request middleware, so a log
line meets the audit row and the `X-Request-Id` response header.
"""

from __future__ import annotations

import logging
import re
import secrets
from contextvars import ContextVar
from typing import Final

from litestar.types import ASGIApp, Receive, Scope, Send

__all__ = [
    "RedactionFilter",
    "get_request_id",
    "install_redaction",
    "request_id_middleware",
    "set_request_id",
]

_REDACTED: Final[str] = "[REDACTED]"

_PATTERNS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    # Minted API secrets: `ocr_` plus the urlsafe payload (`hint_of` keeps 8+4 of it,
    # which is why the hint itself is matched separately and left alone).
    (re.compile(r"ocr_[A-Za-z0-9_-]{16,}"), _REDACTED),
    # Bearer values in logged headers or error text.
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/-]+=*"), r"\1" + _REDACTED),
    # DSN userinfo: scheme and host stay (they name the deployment), the secret goes.
    (re.compile(r"((?:postgresql|postgres)://)[^/\s@]+@"), r"\1" + _REDACTED + "@"),
    # Logged `Authorization: …` header lines: the whole tail goes, including `Bearer`.
    (re.compile(r"(Authorization['\"]?\s*[:=]\s*['\"]?)[^\n}]+"), r"\1" + _REDACTED),
    # Credential mappings that end up in debug logs (`password='…'`, `"token": "…"`).
    (
        re.compile(
            r"(['\"]?(?:password|passwd|secret|api[_-]?key|access[_-]?token)['\"]?"
            r"\s*[:=]\s*['\"]?)[^'\"\s,}]+",
            re.IGNORECASE,
        ),
        r"\1" + _REDACTED,
    ),
)

_request_id: ContextVar[str] = ContextVar("ocrrag_request_id", default="-")


def set_request_id(value: str) -> None:
    """Remember the request id for the current task; the middleware calls this first."""
    _request_id.set(value)


def get_request_id() -> str:
    """The request id for the current task, or `"-"` outside a request."""
    return _request_id.get()


def redact(text: str) -> str:
    """Scrub one rendered string: every secret pattern becomes `[REDACTED]`."""
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class RedactionFilter(logging.Filter):
    """Root-logger filter: redact the message and stamp the record with `request_id`.

    The message is rendered first and scrubbed whole. Scrubbing only the arguments that
    were already strings let everything else through: `log.warning("failed: %s", exc)`
    hands over an exception, and a driver's exception is exactly where a DSN with its
    password is quoted. A traceback is scrubbed the same way — it ends with that text.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        try:
            rendered = record.getMessage()
        except (TypeError, ValueError, KeyError):
            # Arguments that do not fit the format: logging reports that itself at emit
            # time. Scrub what can be scrubbed and leave the report to it.
            rendered = None
        if rendered is not None:
            record.msg = redact(rendered)
            record.args = None
        elif isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if record.exc_info and record.exc_info[0] is not None and not record.exc_text:
            # A formatter reuses `exc_text` when it is set, so this is the text it prints.
            record.exc_text = redact(_TRACEBACKS.formatException(record.exc_info))
        return True


_TRACEBACKS: Final[logging.Formatter] = logging.Formatter()


def install_redaction() -> RedactionFilter:
    """Attach the filter to the root logger and the record factory, once.

    The factory half is what covers child loggers: propagation runs the root's
    *handlers*, not its logger-level filters, so scrubbing at creation is the only
    single point every record passes through. Installing twice is a no-op.
    """
    filt = RedactionFilter()
    root = logging.getLogger()
    if not any(isinstance(existing, RedactionFilter) for existing in root.filters):
        root.addFilter(filt)
    global _FACTORY_INSTALLED
    if not _FACTORY_INSTALLED:
        previous = logging.getLogRecordFactory()

        def _factory(*args: object, **kwargs: object) -> logging.LogRecord:
            record = previous(*args, **kwargs)
            filt.filter(record)
            return record

        logging.setLogRecordFactory(_factory)
        _FACTORY_INSTALLED = True
    return filt


_FACTORY_INSTALLED = False


def request_id_middleware(app: ASGIApp) -> ASGIApp:
    """Mint or accept the request id before a handler runs, so logs and the reply meet.

    The header itself is stamped by `_stamp_headers`: Litestar's exception middleware
    sits outside every ASGI middleware here, so a 404 or 405 for an unmatched path is sent
    without passing through this one. A `before_send` hook is the outermost send wrapper and
    sees those responses too (ADR-0070).
    """

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            set_request_id(_ensure_request_id(scope))
        await app(scope, receive, send)

    return middleware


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
