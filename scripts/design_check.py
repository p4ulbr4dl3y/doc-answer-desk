"""Design gate: the interface is a sheet of paper, and these are its laws.

Prose lives in `docs/DESIGN.md`; this script is the part a machine can hold. It reads the
web client's components, the class strings they keep in plain `.ts` helpers, and the
component layer of `styles.css` for the things that quietly break the system — a rounded
corner, a raw colour, a size from outside the scale, a shadow nobody named, a hover that
sticks to a finger — and fails the web job.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "web" / "src"

# A comment may opt one line out of one rule when the law names an exception. It has to be
# on the line itself, so the exception is visible next to the thing it excuses.
ALLOW = re.compile(r"design-allow:\s*([a-z-]+)")

# Only these radius utilities exist: the design is square, except for dots and 1px bars.
# `rounded-full` is legal on a dot or a progress bar, so a line that draws one says so with
# `design-allow: radius`; a handle or a card cannot borrow the exception by accident.
RADIUS_TOKEN = re.compile(r"\brounded-[a-z0-9\[\].%-]+")
RADIUS_ALLOWED = re.compile(r"^rounded-(?:[trblse]{1,2}-)?(?:control|panel|none)$")

# A colour is a token from `styles.css`, never a literal in a component.
PALETTE = (
    "white|black|slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald"
    "|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose"
)
COLOUR = re.compile(
    rf"#[0-9a-fA-F]{{3,8}}\b"
    rf"|\brgba?\(|\boklch\("
    rf"|\b(?:bg|text|border|fill|stroke|decoration|outline|ring)-(?:{PALETTE})\b"
    rf"|\b(?:bg|text|border|fill|stroke)-(?:white|black)/"
)

# The type scale is closed: `--text-micro` … `--text-hero`, nothing else, no arbitrary values.
SIZES = "xs|sm|base|lg|xl|2xl|3xl|4xl|5xl|6xl|7xl|8xl|9xl"
TYPE = re.compile(rf"\btext-(?:{SIZES})\b|\btext-\[|\bfont-\[")

# One weight above regular, and no others.
WEIGHT = re.compile(r"\bfont-(?:semibold|bold|extrabold|black|light|thin)\b")

# A shadow says what kind of object this is: a sheet on a desk, or a thing that floated up.
SHADOW = re.compile(
    r"\bshadow-\["
    r"|(?<![\w-])shadow(?![\w-])"
    r"|(?<![\w-])shadow-(?:2xs|xs|sm|md|lg|xl|2xl|inner)(?![\w-])"
)

# Glass and Tailwind gradients are the web's default depth, not this paper's.
GLASS = re.compile(r"\b(?:backdrop-blur|bg-gradient-to-|bg-linear-|bg-radial)\b")

# A theme is a token override, not a second set of classes: `dark:` would fork every rule.
DARK_VARIANT = re.compile(
    r"\bdark:(?:bg|text|border|fill|stroke|ring|shadow|from|to|via|decoration|outline"
    r"|placeholder|divide|opacity|hover|focus|group|motion|active|disabled)-"
)

# A radius written in a style prop bypasses every utility in the system.
STYLE_RADIUS = re.compile(r"borderRadius|border-radius")

# A native control paints itself in the platform's palette - rounded on Chrome, filled on
# iOS - and `accent-*` only moves the fill. Controls are drawn by `Checkbox`/`Radio`.
NATIVE_CONTROL = re.compile(r"\baccent-[a-z-]+\b")

# Hover is a mouse idea. Every `hover:` must sit behind `can-hover:` (the hover itself) or
# `hoverable:` (the ability, for a control that appears when the pointer arrives).
UNGUARDED_HOVER = re.compile(
    r"(?<![\w:-])hover:"
    r"|(?<![\w:-])group-hover:"
    r"|can-hover:(?:enabled:)?hover:"
    r"|(?<!can-hover:)(?<!hoverable:)(?:enabled|disabled):hover:"
)

# One focus ring for the whole app: `:focus-visible` in styles.css. A local ring forks it.
CUSTOM_FOCUS_RING = re.compile(r"\bfocus(?:-visible|-within)?:ring-")

# Smooth scrolling is motion: the caller must ask `scrollBehavior()` first.
SMOOTH_SCROLL = re.compile(r"\bbehavior:\s*['\"]smooth['\"]")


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


def bad_radius(line: str, allowed: frozenset[str]) -> list[str]:
    return [
        token
        for token in RADIUS_TOKEN.findall(line)
        if not RADIUS_ALLOWED.match(token) and token != "rounded-full"
    ]


def bad_full_radius(line: str, allowed: frozenset[str]) -> list[str]:
    if "radius" in allowed:
        return []
    return [token for token in RADIUS_TOKEN.findall(line) if token == "rounded-full"]


Rule = tuple[str, Callable[[str, frozenset[str]], list[str]], str]

RULES: tuple[Rule, ...] = (
    ("radius", bad_radius, "radius is 0: use rounded-control or rounded-panel"),
    (
        "radius",
        bad_full_radius,
        "rounded-full is for dots and progress bars: mark the line or square it",
    ),
    (
        "colour",
        lambda line, allowed: COLOUR.findall(line),
        "colour comes from a token in styles.css, not from a literal",
    ),
    (
        "type",
        lambda line, allowed: TYPE.findall(line),
        "type size comes from --text-*: no default names, no arbitrary values",
    ),
    (
        "weight",
        lambda line, allowed: WEIGHT.findall(line),
        "one extra weight: font-medium",
    ),
    (
        "shadow",
        lambda line, allowed: SHADOW.findall(line),
        "shadow is --shadow-sheet or --shadow-pop: no default or arbitrary shadows",
    ),
    (
        "glass",
        lambda line, allowed: GLASS.findall(line),
        "no glass and no gradients: surfaces are opaque paper",
    ),
    (
        "hover",
        lambda line, allowed: UNGUARDED_HOVER.findall(line),
        "hover belongs under can-hover: (the hover) or hoverable: (the ability)",
    ),
    (
        "focus",
        lambda line, allowed: CUSTOM_FOCUS_RING.findall(line),
        "one focus ring: let the global :focus-visible rule paint it",
    ),
    (
        "motion",
        lambda line, allowed: SMOOTH_SCROLL.findall(line),
        "smooth scrolling is motion: ask scrollBehavior() first",
    ),
    (
        "theme",
        lambda line, allowed: DARK_VARIANT.findall(line),
        "a theme redefines tokens: no dark: variants in components",
    ),
    (
        "style",
        lambda line, allowed: STYLE_RADIUS.findall(line),
        "radius is a token, not an inline style",
    ),
    (
        "native",
        lambda line, allowed: NATIVE_CONTROL.findall(line),
        "a native control paints itself: use Checkbox/Radio from ui.tsx",
    ),
)


def check_line(
    rel: Path,
    number: int,
    raw: str,
    line: str,
    errors: list[str],
    skip: frozenset[str] = frozenset(),
) -> None:
    allowed = frozenset(ALLOW.findall(raw))
    for name, find, message in RULES:
        if name in allowed or name in skip:
            continue
        for found in find(line, allowed):
            errors.append(f"{rel}:{number}: {name}: {message} ({found.strip()!r})")


def relative(path: Path) -> Path:
    try:
        return path.relative_to(ROOT)
    except ValueError:  # a file handed to the checker by hand, not from the tree
        return path


def check_ts(path: Path, errors: list[str]) -> None:
    rel = relative(path)
    text = path.read_text(encoding="utf-8")
    raw_lines = text.splitlines()
    clean_lines = strip_comments(text).splitlines()
    for number, (raw, line) in enumerate(zip(raw_lines, clean_lines, strict=True), start=1):
        check_line(rel, number, raw, line, errors)


def component_lines(text: str) -> list[tuple[int, str, bool, bool]]:
    """Lines of `@layer components`, with whether they sit in a hover/print media block.

    `@theme` owns the palette and `@custom-variant` defines the hover variants themselves;
    scanning them would flag the tokens the rest of the file is required to use.
    """
    inside = False
    depth = 0
    stack: list[tuple[bool, bool]] = []
    found: list[tuple[int, str, bool, bool]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not inside:
            if re.search(r"@layer\s+components\s*\{", line):
                inside = True
                depth = line.count("{") - line.count("}")
                if depth <= 0:
                    inside = False
            continue
        found.append((number, line, any(hover for hover, _ in stack), any(p for _, p in stack)))
        hover_media = bool(re.search(r"@media[^{]*hover", line))
        print_media = bool(re.search(r"@media[^{]*print", line))
        for _ in range(line.count("{")):
            stack.append((hover_media, print_media))
        for _ in range(line.count("}")):
            if stack:
                stack.pop()
        depth += line.count("{") - line.count("}")
        if depth <= 0:
            inside = False
    return found


def check_css(path: Path, errors: list[str]) -> None:
    rel = relative(path)
    text = strip_comments(path.read_text(encoding="utf-8"))
    for number, line, hover_media, print_media in component_lines(text):
        # Print is a fixed medium: it forces white paper and black ink on purpose.
        if print_media:
            continue
        check_line(rel, number, line, line, errors, skip=frozenset({"hover"}))
        if not hover_media and ":hover" in line:
            errors.append(
                f"{rel}:{number}: hover: a bare :hover sticks on touch; "
                "wrap it in @media (hover: hover)"
            )


def sources() -> list[Path]:
    files: list[Path] = []
    for suffix in ("*.ts", "*.tsx"):
        files.extend(
            path
            for path in SRC.rglob(suffix)
            if ".test." not in path.name and "src/test/" not in path.as_posix()
        )
    files.append(SRC / "styles.css")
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
