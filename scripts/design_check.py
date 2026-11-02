"""Design gate: the interface is a sheet of paper, and these are its laws.

Prose lives in `docs/DESIGN.md`; this script is the part a machine can hold. It reads the
web client's TSX for the things that quietly break the system — a rounded corner, a raw
colour, a size from outside the scale, a shadow nobody named — and fails the web job.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "web" / "src"

# Only these radius utilities exist: the design is square, except for dots and 1px bars.
RADIUS_TOKEN = re.compile(r"\brounded-[a-z0-9\[\].%-]+")
RADIUS_ALLOWED = re.compile(r"^rounded-(?:[trblse]{1,2}-)?(?:control|panel|full|none)$")

# A colour is a token from `styles.css`, never a literal in a component.
PALETTE = (
    "white|black|slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald"
    "|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose"
)
COLOUR = re.compile(
    rf"#[0-9a-fA-F]{{3,8}}\b"
    rf"|\brgba?\(|\boklch\("
    rf"|\b(?:bg|text|border|fill|stroke)-(?:{PALETTE})\b"
    rf"|\b(?:bg|text|border|fill|stroke)-(?:white|black)/"
)

# The type scale is closed: `--text-micro` … `--text-hero`, nothing else, no arbitrary values.
SIZES = "xs|sm|base|lg|xl|2xl|3xl|4xl|5xl|6xl|7xl|8xl|9xl"
TYPE = re.compile(rf"\btext-(?:{SIZES})\b|\btext-\[|\bfont-\[")

# One weight above regular, and no others.
WEIGHT = re.compile(r"\bfont-(?:semibold|bold|extrabold|black|light|thin)\b")

# A shadow says what kind of object this is: a sheet on a desk, or a thing that floated up.
SHADOW = re.compile(r"\bshadow-\[")

# A theme is a token override, not a second set of classes: `dark:` would fork every rule.
DARK_VARIANT = re.compile(r"\bdark:")

# A radius written in a style prop bypasses every utility in the system.
STYLE_RADIUS = re.compile(r"borderRadius|border-radius")

# A native control paints itself in the platform's palette - rounded on Chrome, filled on
# iOS - and `accent-*` only moves the fill. Controls are drawn by `Checkbox`/`Radio`.
NATIVE_CONTROL = re.compile(r"\baccent-[a-z-]+\b")


def tokens(line: str, pattern: re.Pattern[str]) -> list[str]:
    return pattern.findall(line)


def bad_radius(line: str) -> list[str]:
    return [token for token in RADIUS_TOKEN.findall(line) if not RADIUS_ALLOWED.match(token)]


RULES = (
    ("radius", bad_radius, "radius is 0: use rounded-control, rounded-panel or rounded-full"),
    (
        "colour",
        lambda line: tokens(line, COLOUR),
        "colour comes from a token in styles.css, not from a literal",
    ),
    (
        "type",
        lambda line: tokens(line, TYPE),
        "type size comes from --text-*: no default names, no arbitrary values",
    ),
    ("weight", lambda line: tokens(line, WEIGHT), "one extra weight: font-medium"),
    (
        "shadow",
        lambda line: tokens(line, SHADOW),
        "shadow is --shadow-sheet or --shadow-pop: no arbitrary shadows",
    ),
    (
        "theme",
        lambda line: tokens(line, DARK_VARIANT),
        "a theme redefines tokens: no dark: variants in components",
    ),
    (
        "style",
        lambda line: tokens(line, STYLE_RADIUS),
        "radius is a token, not an inline style",
    ),
    (
        "native",
        lambda line: tokens(line, NATIVE_CONTROL),
        "a native control paints itself: use Checkbox/Radio from ui.tsx",
    ),
)


def check_file(path: Path, errors: list[str]) -> None:
    text = path.read_text(encoding="utf-8")
    try:
        rel = path.relative_to(ROOT)
    except ValueError:  # a file handed to the checker by hand, not from the tree
        rel = path
    for number, line in enumerate(text.splitlines(), start=1):
        for name, find, message in RULES:
            for found in find(line):
                errors.append(f"{rel}:{number}: {name}: {message} ({found.strip()!r})")


def main() -> int:
    errors: list[str] = []
    for path in sorted(SRC.rglob("*.tsx")):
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
