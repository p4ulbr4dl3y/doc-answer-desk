"""Fast semantic guardrails for the web (WB01–WB08; see docs/DESIGN.md).

This is a deliberately small lexical check, not a TypeScript type checker. It ignores test
fixtures and comments, retains line numbers, and recognises static/side-effect/dynamic
imports, re-exports and require for the module graph. ESLint and TypeScript remain responsible
for syntax and type safety. Rules have no baseline; an exception must name an ADR on the
same line as the offending token.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "apps/web/src"
ALLOW = re.compile(r"\bboundary-allow:\s*(WB0[1-8])\s+(ADR-\d{4})\b")
BOUNDS = re.compile(r"(?<![\w.])(200|90|300|80|50)(?![\w.])")
IMPORT = re.compile(
    r"\b(?:import\s*(?:type\s+)?(?:[^;]*?\s+from\s*)?|"
    r"export\s+(?:[^;]*?\s+from\s*)|(?:import|require)\s*\(\s*)"
    r"['\"]([^'\"]+)['\"]",
    re.MULTILINE,
)


def is_test(path: Path) -> bool:
    return path.name.endswith((".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx", ".d.ts"))


def sources(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.suffix in {".ts", ".tsx"} and not is_test(p))


def lexical(text: str) -> tuple[str, str, list[tuple[int, str, str]]]:
    """Return comment-free text, code-only text, and (offset, kind, literal) tokens.

    Blanks preserve newlines and offsets. Regexes are distinguished from division using
    preceding syntax; quoted strings and regex character classes protect comment delimiters.
    Template literals are kept whole (not parsed as nested TypeScript expressions).
    """
    clean = list(text)
    code = list(text)
    tokens: list[tuple[int, str, str]] = []
    n = len(text)
    i = 0
    previous = ""

    def blank(buf: list[str], start: int, end: int) -> None:
        for k in range(start, end):
            if text[k] != "\n":
                buf[k] = " "

    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
            continue
        if text.startswith("//", i) or text.startswith("/*", i):
            end = text.find("\n", i + 2) if text.startswith("//", i) else text.find("*/", i + 2)
            end = n if end < 0 else end + (0 if text.startswith("//", i) else 2)
            blank(clean, i, end)
            blank(code, i, end)
            i = end
            continue
        regex_start = c == "/" and (
            not previous or previous in "=(:,[!&|?{;>" or previous == "return"
        )
        if c in "'\"`" or regex_start:
            start = i
            delimiter = c
            in_class = False
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if delimiter == "/":
                    if text[i] == "[":
                        in_class = True
                    elif text[i] == "]":
                        in_class = False
                if text[i] == delimiter and not in_class:
                    i += 1
                    break
                if delimiter != "`" and text[i] == "\n":
                    break
                i += 1
            kind = "regex" if delimiter == "/" else "string"
            tokens.append((start, kind, text[start:i]))
            blank(code, start, i)
            previous = "literal"
            continue
        if c.isalpha() or c in "_$":
            m = re.match(r"[\w$]+", text[i:])
            assert m is not None
            previous = m.group()
            i += len(previous)
            continue
        previous = c
        i += 1
    return "".join(clean), "".join(code), tokens


def line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def matched_end(code: str, start: int, opening: str, closing: str) -> int:
    depth = 0
    for i in range(start, len(code)):
        if code[i] == opening:
            depth += 1
        elif code[i] == closing:
            depth -= 1
            if depth == 0:
                return i + 1
    return len(code)


def allowed(text: str, clean: str, line: int, rule: str, *, jsx: bool = False) -> bool:
    lines, clean_lines = text.splitlines(), clean.splitlines()
    if line < 1 or line > len(lines):
        return False
    original, visible = lines[line - 1], clean_lines[line - 1]
    for marker in ALLOW.finditer(original):
        if marker.group(1) == rule and not visible[marker.start() : marker.end()].strip():
            return True
    # Prettier forces JSX child comments onto the preceding line. Only WB03 JSX tags
    # have this exception: it does not make a whole file or block exempt.
    if jsx and line > 1:
        prior = lines[line - 2].strip()
        match = re.fullmatch(r"\{/\*\s*boundary-allow:\s*(WB03)\s+(ADR-\d{4})\s*\*/\}", prior)
        return match is not None and not clean_lines[line - 2].strip().strip("{} ")
    return False


def scan_file(path: Path, root: Path) -> tuple[list[tuple[int, str, str]], list[int]]:
    text = path.read_text(encoding="utf-8")
    clean, code, literals = lexical(text)
    relative = path.relative_to(root).as_posix()
    lib = relative.startswith("lib/")
    findings: list[tuple[int, str, str]] = []
    stems: list[int] = []
    lines = text.splitlines()
    clean_lines = clean.splitlines()

    def report(offset: int, rule: str, message: str, *, jsx: bool = False) -> None:
        line = line_number(text, offset)
        if not allowed(text, clean, line, rule, jsx=jsx):
            findings.append((line, rule, message))

    # Misformatted exceptions are never silently accepted, including on otherwise legal lines.
    for number, original in enumerate(lines, 1):
        for marker in re.finditer("boundary-allow:", original):
            if not clean_lines[number - 1][
                marker.start() : marker.end()
            ].strip() and not ALLOW.match(original, marker.start()):
                findings.append((number, "ALLOW", "exception must name WB01–WB08 and ADR-0000"))

    for start, kind, token in literals:
        if (
            lib
            and (
                kind == "regex"
                or re.search(r"\bRegExp\s*\(\s*$", code[max(0, start - 80) : start])
                or re.search(r"\\?\[chunk(?:[_ -]|\[_ -\]\??)?id\\?\]", token, re.I)
            )
            and (
                re.search(r"chunk(?:[_ -]|\[_ -\]\??)?id", token, re.I)
                or (kind == "regex" and token.startswith(r"/\[(") and r"\]" in token)
            )
        ):
            report(start, "WB01", "citation marker parsing belongs on the server")
        if re.search("обрезано", token, re.I):
            report(start, "WB02", "truncation marker belongs on the server")
        if re.search(r"<\s*/?\s*(?:tr|td|table)\b", token, re.I):
            report(start, "WB03", "HTML table markup belongs on the server")
        if lib and relative != "lib/wire.ts" and kind == "regex":
            for match in BOUNDS.finditer(token):
                report(start + match.start(), "WB05", "wire limit literal in lib")

    for match in re.finditer("обрезано", code, re.I):
        report(match.start(), "WB02", "truncation marker belongs on the server")
    for match in re.finditer(r"<\s*/?\s*(?:tr|td|table)\b", code, re.I):
        report(match.start(), "WB03", "HTML table markup belongs on the server", jsx=True)
    for match in re.finditer(r"\bmaxLength\s*=\s*\{\s*\d", code):
        report(match.start(), "WB04", "maxLength must use a generated bound")
    if lib and relative != "lib/wire.ts":
        for match in BOUNDS.finditer(code):
            report(match.start(), "WB05", "wire limit literal in lib")
    if lib:
        stems = [m.start() for m in re.finditer(r"\bfunction\s+stem\s*\(", code)]
    if relative.startswith("routes/") or "/hooks/" in f"/{relative}":
        for match in re.finditer(r"\bfor\s*(?:await\s*)?\(", code):
            paren = code.find("(", match.start())
            end = matched_end(code, paren, "(", ")")
            body_start = end
            while body_start < len(code) and code[body_start].isspace():
                body_start += 1
            body_end = (
                matched_end(code, body_start, "{", "}")
                if body_start < len(code) and code[body_start] == "{"
                else (code.find(";", body_start) + 1 or len(code))
            )
            body = code[body_start:body_end]
            call = re.search(r"\bawait\s+(?:api\s*\.|[\w$.]+\s*\.\s*mutateAsync\s*\()", body)
            if call:
                report(body_start + call.start(), "WB06", "batch calls belong in a use case")
    return findings, stems


def imports(path: Path, root: Path, known: set[Path]) -> set[Path]:
    clean, code, _ = lexical(path.read_text(encoding="utf-8"))
    result: set[Path] = set()
    for match in IMPORT.finditer(clean):
        if not code[match.start() : match.start() + 6].strip():
            continue
        name = match.group(1)
        if name.startswith("@/"):
            target = root / name[2:]
        elif name.startswith("."):
            target = path.parent / name
        else:
            continue
        target = target.resolve()
        for candidate in (
            target,
            Path(str(target) + ".ts"),
            Path(str(target) + ".tsx"),
            target / "index.ts",
            target / "index.tsx",
        ):
            if candidate in known:
                result.add(candidate)
                break
    return result


def check(root: Path) -> list[str]:
    root = root.resolve()
    files = sources(root)
    known = set(files)
    errors: list[str] = []
    stems: list[tuple[Path, int]] = []
    graph: dict[Path, set[Path]] = {}
    for path in files:
        findings, declarations = scan_file(path, root)
        errors.extend(
            f"{path.relative_to(root)}:{line}: {rule}: {message}"
            for line, rule, message in findings
        )
        stems.extend((path, offset) for offset in declarations)
        graph[path] = imports(path, root, known)
    if len(stems) > 1:
        for path, offset in stems:
            text = path.read_text(encoding="utf-8")
            line = line_number(text, offset)
            clean, _, _ = lexical(text)
            if not allowed(text, clean, line, "WB07"):
                errors.append(f"{path.relative_to(root)}:{line}: WB07: duplicate stem function")
    # Start from production modules outside lib. Tests and orphaned lib cycles cannot make a
    # module look used; imports and re-exports through a live lib are followed transitively.
    reachable = {p for p in files if not p.relative_to(root).as_posix().startswith("lib/")}
    pending = list(reachable)
    while pending:
        for dependency in graph[pending.pop()]:
            if dependency not in reachable:
                reachable.add(dependency)
                pending.append(dependency)
    for path in files:
        if path.relative_to(root).as_posix().startswith("lib/") and path not in reachable:
            text = path.read_text(encoding="utf-8")
            clean, _, _ = lexical(text)
            if not allowed(text, clean, 1, "WB08"):
                errors.append(
                    f"{path.relative_to(root)}:1: WB08: lib module is not used by production"
                )
    return sorted(errors)


def main() -> int:
    errors = check(SOURCE)
    for error in errors:
        print(f"web-boundary: {error}")
    if errors:
        return 1
    print("web-boundary: WB01–WB08 ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
