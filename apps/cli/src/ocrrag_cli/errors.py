"""Exit codes, and the one place where an expected failure becomes a message.

The codes are a contract scripts branch on (docs/CLI.md): `0` did what was asked, `1` the
environment said no, `2` the caller asked for something impossible. A batch reports `1`
when any item failed even if the rest succeeded - a script must not read "some documents
were indexed" as success.
"""

from __future__ import annotations

from typing import Final

from ocrrag_core import ConfigError, OcrRagError
from ocrrag_services import (
    DocumentNotFound,
    LayoutFailure,
    LayoutNotFound,
    SessionCorrupt,
    SessionError,
    SessionNotFound,
    SourceGone,
)

from .console import Console

EXIT_OK: Final = 0
EXIT_FAILURE: Final = 1
EXIT_USAGE: Final = 2
EXIT_INTERRUPTED: Final = 130

# Failures a person can act on: the message is the whole answer, no traceback.
EXPECTED: Final[tuple[type[BaseException], ...]] = (
    ConfigError,
    OcrRagError,
    DocumentNotFound,
    SourceGone,
    SessionNotFound,
    SessionCorrupt,
    SessionError,
    LayoutFailure,
    LayoutNotFound,
)


def classify(exc: BaseException) -> tuple[str, int]:
    """`(kind, exit code)` for the JSON error body and the shell."""
    if isinstance(exc, ConfigError):
        return "config", EXIT_USAGE
    return "runtime", EXIT_FAILURE


def confirm(console: Console, question: str, *, yes: bool) -> None:
    """Destructive commands ask a terminal and refuse a pipe: no silent deletes."""
    if yes:
        return
    if not console.interactive:
        raise ConfigError(f"{question}: pass --yes to confirm")
    if not console.ask(question):
        raise ConfigError("aborted")


__all__ = [
    "EXIT_FAILURE",
    "EXIT_INTERRUPTED",
    "EXIT_OK",
    "EXIT_USAGE",
    "EXPECTED",
    "classify",
    "confirm",
]
