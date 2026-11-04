"""Design gate: the interface is a sheet of paper, and these are its laws.

Prose lives in `docs/DESIGN.md`; this script is the part a machine can hold. It reads the
web client's components, the class strings they keep in plain `.ts` helpers, and the
component layer of `styles.css` for the things that quietly break the system — a rounded
corner, a raw colour, a size from outside the scale, a shadow nobody named, a hover that
sticks to a finger — and fails the web job.

Rules are named `R1` … `R21` (the blind spots of the 2026-11-05 audit). A line that must
break a law carries `// design-allow: R4 ADR-0064` (CSS: `/* design-allow: R4 ADR-0064 */`),
so every exception names the decision that granted it. A mark without an ADR is an error.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from design_rules import Line, allowed_rules, check_line  # noqa: E402

ROOT = SCRIPTS.parent
SRC = ROOT / "apps" / "web" / "src"

TAG = re.compile(r"<([A-Za-z][\w.]*)\b([^>]*)>", re.S)


def strip_comments(text: str) -> str:
    """Blank out comments while keeping every line and column where it was."""

    def blank(match: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", match.group(0))

    text = re.sub(r"/\*.*?\*/", blank, text, flags=re.S)
    return re.sub(
        r"(?m)(^|\s)//.*$",
        lambda match: match.group(1) + " " * (len(match.group(0)) - len(match.group(1))),
        text,
    )


def relative(path: Path) -> Path:
    try:
        return path.relative_to(ROOT)
    except ValueError:  # a file handed to the checker by hand, not from the tree
        return path


def rule_r13(rel: Path, text: str) -> Iterator[tuple[int, str]]:
    for match in TAG.finditer(text):
        attrs = match.group(2)
        if not re.search(r"\b(?:truncate|line-clamp-\d+)\b", attrs):
            continue
        if "title=" in attrs:
            continue
        yield text.count("\n", 0, match.start()) + 1, match.group(0)


def rule_r14(rel: Path, text: str) -> Iterator[tuple[int, str]]:
    for match in TAG.finditer(text):
        name, attrs = match.group(1), match.group(2)
        if re.search(r"role\s*=\s*['\"]progressbar['\"]", attrs) and "aria-label=" not in attrs:
            yield text.count("\n", 0, match.start()) + 1, match.group(0)
        if name in {"div", "aside", "section"} and "autoFocus" in attrs:
            yield text.count("\n", 0, match.start()) + 1, match.group(0)


def rule_r16(rel: Path, text: str) -> Iterator[tuple[int, str]]:
    if not rel.name.endswith("Screen.tsx"):
        return
    if re.search(r"<h1\b|<PageHeader\b|<SessionHeader\b", text):
        return
    if re.search(r"<EmptyState\b[^>]*titleAs\s*=\s*['\"]h1['\"]", text, re.S):
        return
    yield 1, rel.name


FileRule = tuple[str, Callable[[Path, str], Iterator[tuple[int, str]]], str]

FILE_RULES: tuple[FileRule, ...] = (
    (
        "R13",
        rule_r13,
        "a truncated element carries title= so the whole text stays reachable",
    ),
    (
        "R14",
        rule_r14,
        "progressbar has aria-label; autoFocus belongs on a form control, not a container",
    ),
    (
        "R16",
        rule_r16,
        'a screen renders <h1>, PageHeader or a verdict EmptyState with titleAs="h1"',
    ),
)


def check_ts(path: Path, errors: list[str]) -> None:
    rel = relative(path)
    text = strip_comments(path.read_text(encoding="utf-8"))
    raw_lines = path.read_text(encoding="utf-8").splitlines()
    clean_lines = text.splitlines()
    allowed: list[frozenset[str]] = []
    for number, (raw, line) in enumerate(zip(raw_lines, clean_lines, strict=True), start=1):
        allowed.append(allowed_rules(rel, number, raw, errors))
        check_line(Line(rel, number, raw, line, text), allowed[-1], errors, frozenset())
    for name, find, message in FILE_RULES:
        for number, found in find(rel, text):
            if name in allowed[number - 1]:
                continue
            errors.append(f"{rel}:{number}: {name}: {message} ({found.strip()!r})")


@dataclass(frozen=True)
class CssLine:
    number: int
    raw: str
    clean: str
    theme: bool
    root: bool
    hover: bool
    print: bool


def css_lines(raw_text: str, clean_text: str) -> Iterator[CssLine]:
    """Every CSS line, with whether it sits in `@theme`, `:root`, hover or print."""

    stack: list[tuple[str | None, bool, bool]] = []
    for number, (raw, clean) in enumerate(
        zip(raw_text.splitlines(), clean_text.splitlines(), strict=True), start=1
    ):
        theme = any(kind == "theme" for kind, _, _ in stack)
        root = any(kind == "root" for kind, _, _ in stack)
        hover = any(opened_hover for _, opened_hover, _ in stack)
        printed = any(printed for _, _, printed in stack)
        yield CssLine(number, raw, clean, theme, root, hover, printed)

        opens = clean.count("{")
        closes = clean.count("}")
        for _ in range(opens):
            theme_now = theme or (
                bool(re.search(r"@theme\b", clean)) and not any(k == "theme" for k, _, _ in stack)
            )
            root_now = root or (
                bool(re.search(r"(?<![\w-]):root\b", clean))
                and not any(k == "root" for k, _, _ in stack)
            )
            kind = "theme" if theme_now else "root" if root_now else None
            stack.append(
                (
                    kind,
                    hover or bool(re.search(r"@media[^{]*hover", clean)),
                    printed or bool(re.search(r"@media[^{]*print", clean)),
                )
            )
        for _ in range(closes):
            if stack:
                stack.pop()


def check_css(path: Path, errors: list[str]) -> None:
    rel = relative(path)
    raw_text = path.read_text(encoding="utf-8")
    clean_text = strip_comments(raw_text)
    for css_line in css_lines(raw_text, clean_text):
        # `@theme` owns the palette and `:root` only overrides it; print is a fixed medium
        # that forces white paper and black ink on purpose.
        if css_line.theme or css_line.root or css_line.print:
            continue
        allowed = allowed_rules(rel, css_line.number, css_line.raw, errors)
        check_line(
            Line(rel, css_line.number, css_line.raw, css_line.clean, clean_text),
            allowed,
            errors,
            frozenset({"hover", "R4"}),
        )
        if not css_line.hover and ":hover" in css_line.clean:
            errors.append(
                f"{rel}:{css_line.number}: hover: a bare :hover sticks on touch; "
                "wrap it in @media (hover: hover)"
            )


def sources() -> list[Path]:
    files: list[Path] = []
    for path in SRC.rglob("*"):
        if any(part in {"node_modules", "dist"} for part in path.parts):
            continue
        if path.suffix not in {".ts", ".tsx", ".css"}:
            continue
        if path.name.endswith(".d.ts"):
            continue
        if ".test." in path.name or "src/test/" in path.as_posix():
            continue
        files.append(path)
    return sorted(files)


def check_file(path: Path, errors: list[str]) -> None:
    if path.suffix == ".css":
        check_css(path, errors)
    else:
        check_ts(path, errors)


def main() -> int:
    errors: list[str] = []
    for path in sources():
        check_file(path, errors)
    for error in errors:
        print(error)
    if errors:
        print(f"\ndesign_check: {len(errors)} finding(s); see docs/DESIGN.md")
        return 1
    print("design_check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
