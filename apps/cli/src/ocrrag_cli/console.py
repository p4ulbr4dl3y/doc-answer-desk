"""Terminal output: stdout carries the result, stderr carries what happened.

One rule decides every detail here (docs/CLI.md): a pipe or a machine reads stdout and
gets only the answer, the JSON body or the list. Progress, steps, hints, warnings and the
run footer are narration and go to stderr, and only when a person is watching. Colour is
decoration on top of that rule, never information: `NO_COLOR`, a dumb terminal and a pipe
all turn it off.

`Console` is the only place in the CLI that writes to a stream, so `make check` has one
file to grep for `print` and tests have one seam to hold.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Final, TextIO

JSON_VERSION: Final = 1

_ERASE_LINE: Final = "\r\033[2K"
_BOLD: Final = "\033[1m"
_DIM: Final = "\033[2m"
_GREEN: Final = "\033[32m"
_RED: Final = "\033[31m"
_YELLOW: Final = "\033[33m"
_RESET: Final = "\033[0m"


class Console:
    """One writer, two streams, three output modes: human, `--json`, `--jsonl`."""

    def __init__(
        self,
        *,
        json_mode: bool = False,
        jsonl: bool = False,
        quiet: bool = False,
        verbose: int = 0,
        color: bool = True,
        assume_yes: bool = False,
        out: TextIO | None = None,
        err: TextIO | None = None,
        interactive: bool | None = None,
    ) -> None:
        self.out: TextIO = out if out is not None else sys.stdout
        self.err: TextIO = err if err is not None else sys.stderr
        self.json = json_mode
        self.jsonl = jsonl
        self.quiet = quiet
        self.verbose = verbose
        self.assume_yes = assume_yes
        self.interactive = self.out.isatty() if interactive is None else interactive
        self.color = (
            color
            and self.interactive
            and os.environ.get("TERM", "") != "dumb"
            and os.environ.get("NO_COLOR") is None
        )
        self._status_live = False

    # --- modes -----------------------------------------------------------

    @property
    def machine(self) -> bool:
        """True when stdout must be parseable rather than pleasant."""
        return self.json or self.jsonl

    # --- the result ------------------------------------------------------

    def write(self, text: str) -> None:
        """Raw stdout: the answer as it streams, with no newline of its own."""
        self.out.write(text)
        self.out.flush()

    def line(self, text: str = "") -> None:
        self.write(text + "\n")

    def emit(self, payload: dict[str, object]) -> None:
        """The `--json` result: one object, versioned, wrapped exactly once."""
        body = {"version": JSON_VERSION, **payload}
        self.line(json.dumps(body, ensure_ascii=False, indent=2))

    def event(self, name: str, payload: dict[str, object]) -> None:
        """One `--jsonl` line: the same vocabulary the HTTP stream speaks."""
        if self.jsonl:
            self.line(json.dumps({"event": name, **payload}, ensure_ascii=False))

    # --- narration -------------------------------------------------------

    def note(self, text: str = "") -> None:
        if self.quiet:
            return
        self.clear_status()
        self.err.write(text + "\n")
        self.err.flush()

    def detail(self, text: str = "") -> None:
        """Narration a person opts into with `-v`."""
        if self.verbose:
            self.note(text)

    def status(self, text: str) -> None:
        """One updating line, rewritten in place; invisible to a pipe."""
        if self.quiet or not self.interactive:
            return
        self.err.write(_ERASE_LINE + text)
        self.err.flush()
        self._status_live = True

    def clear_status(self) -> None:
        if not self._status_live:
            return
        self.err.write(_ERASE_LINE)
        self.err.flush()
        self._status_live = False

    def warn(self, text: str) -> None:
        self.note(self.yellow(f"warning: {text}"))

    # --- failures --------------------------------------------------------

    def fail(self, kind: str, message: str) -> None:
        """A failure is narration too: stderr, never stdout."""
        if self.machine:
            body = {"version": JSON_VERSION, "error": {"kind": kind, "message": message}}
            self.err.write(json.dumps(body, ensure_ascii=False) + "\n")
        else:
            self.err.write(f"ocrrag: {message}\n")
        self.err.flush()

    # --- confirmation ----------------------------------------------------

    def ask(self, question: str) -> bool:
        """Ask on stderr, read stdin. Only a terminal gets asked."""
        self.clear_status()
        self.err.write(f"{question} [y/N] ")
        self.err.flush()
        answer = sys.stdin.readline().strip().casefold()
        return answer in {"y", "yes", "д", "да"}

    # --- colour ----------------------------------------------------------

    def _paint(self, text: str, code: str) -> str:
        return f"{code}{text}{_RESET}" if self.color else text

    def bold(self, text: str) -> str:
        return self._paint(text, _BOLD)

    def dim(self, text: str) -> str:
        return self._paint(text, _DIM)

    def green(self, text: str) -> str:
        return self._paint(text, _GREEN)

    def red(self, text: str) -> str:
        return self._paint(text, _RED)

    def yellow(self, text: str) -> str:
        return self._paint(text, _YELLOW)


__all__ = ["JSON_VERSION", "Console"]
