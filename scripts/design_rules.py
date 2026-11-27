"""Rule catalog for the design gate: laws R1-R21 and the legacy aliases beside them.

`design_check.py` decides which files and lines to feed to these checks; this module owns
the patterns and the rule functions, so each law has one narrow place to change.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

# A comment may opt one line out of one rule when the law names an exception. It has to be
# on the line itself, so the exception is visible next to the thing it excuses. The ADR is
# mandatory: a mark without one is an undocumented deviation, not an exception.
MARK = re.compile(r"design-allow:\s*([^*\n/]+)")
ADR = re.compile(r"\bADR-\d{3,4}\b")
RULE_TOKEN = re.compile(r"\b(?:R\d{1,2}|radius|type|weight|glass|focus|theme|style|native)\b")

# Only these radius utilities exist: the design is square, except for dots and 1px bars.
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
    rf"|\b(?:bg|text|border|fill|stroke|decoration|outline|ring|divide|from|via|to|shadow)"
    rf"-(?:{PALETTE})\b"
    rf"|\b(?:bg|text|border|fill|stroke|ring|divide|from|via|to|shadow)-(?:white|black)/"
)

# The type scale is closed: `--text-micro` … `--text-hero`, nothing else, no arbitrary values.
SIZES = "xs|sm|base|lg|xl|2xl|3xl|4xl|5xl|6xl|7xl|8xl|9xl"
TYPE = re.compile(rf"\btext-(?:{SIZES})\b|\btext-\[|\bfont-\[")

# One weight above regular, and no others.
WEIGHT = re.compile(r"\bfont-(?:semibold|bold|extrabold|black|light|thin)\b")

# A shadow names its object: a sheet on a desk, or a thing that floated up.
SHADOW_TOKEN = re.compile(r"(?<![\w-])shadow-(?!\[)([a-z0-9-]+)")
SHADOW_ARBITRARY = re.compile(r"\bshadow-\[[^\]]*\]")
SHADOW_BARE = re.compile(r"(?<![\w-])shadow(?![\w-])")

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

# Arbitrary values are allowed only when they compute from a real length: `calc()`, `min()`,
# `var()` or `env()`. A bare `tracking-[0.14em]` is a number that escaped the scale.
ARBITRARY = re.compile(r"(?<![\w-])(?:tracking|leading|border(?:-[trblse]{1,2})?|w|h)-\[([^\]]*)\]")
ARBITRARY_OK = re.compile(r"\b(?:calc|min|max|clamp|var|env)\(|\b\d+(?:dvh|svh|lvh)\b")

# A quoted string is where a class list lives; `const rounded =` is a variable, not a class.
QUOTED = re.compile(r"['\"`]([^'\"`]*)['\"`]")

DISPLAY_FILES = frozenset({"NewChatScreen.tsx"})

MIN_H = re.compile(r"(?<![\w-])min-h-(?:(\d+)|\[([^\]]*)\]|(dvh|svh|lvh))\b")
MIN_H_ALLOWED = frozenset({"0", "6", "7", "8", "9", "11", "14"})
FIXED_H = re.compile(r"(?<![\w-])h-(?:10|12)\b")

FULL_RADIUS = re.compile(r"\brounded-full\b")
FULL_RADIUS_OK = re.compile(r"(?<![\w-])(?:h-1|size-1\.5|h-0\.5)(?![\w.])")

DOUBLE_BORDER = re.compile(r"(?<![\w-])border-2\b")
SIDE_BORDER = re.compile(r"(?<![\w-])border-[trblse]{1,2}-2\b")
SIDE_BORDER_OK = re.compile(
    r"\bborder-(?:ink|marker|rule|transparent)\b|\bOPTION_BASE\b|\boptionTone\("
)

LEADING = re.compile(r"(?<![\w-])leading-([a-z0-9\[\].%_-]+)")
LEADING_ALLOWED = frozenset({"none", "4", "5", "6"})
TRACKING_VAGUE = re.compile(r"(?<![\w-])tracking-(?:tight|wide)\b")

PLURAL_HACK = re.compile(r"===\s*1\s*\?[^\n]*[А-Яа-яЁё][^\n]*:")
CARD_HANDWRITTEN = re.compile(r"rounded-panel border border-rule bg-sheet")
RULE_LABEL = re.compile(
    r"\bfont-mono\b[^\n]*\btext-caption\b[^\n]*\buppercase\b[^\n]*\btracking-"
    r"|\bfont-mono\b[^\n]*\buppercase\b[^\n]*\btracking-"
)
MEMORY_LITERAL = re.compile(r"\b\d+\s?(?:МБ|MB|ГБ|GB|КБ|KB)\b")

LETTER_KEY = re.compile(
    r"\.key(?:\.toLowerCase\(\))?\s*(?:===|!==)\s*['\"]([A-Za-zА-Яа-яЁё0-9])['\"]"
    r"|['\"]([A-Za-zА-Яа-яЁё0-9])['\"]\s*(?:===|!==)\s*[^;\n]*\.key\b"
)


@dataclass(frozen=True)
class Line:
    rel: Path
    number: int
    raw: str
    clean: str
    text: str


def bad_radius(line: Line) -> list[str]:
    return [
        token
        for token in RADIUS_TOKEN.findall(line.clean)
        if not RADIUS_ALLOWED.match(token) and token != "rounded-full"
    ]


def rule_r1(line: Line) -> list[str]:
    if line.rel.name in DISPLAY_FILES:
        return []
    return re.findall(r"\btext-(?:display|hero)\b", line.clean)


def rule_r2(line: Line) -> list[str]:
    found = [
        match.group(0)
        for match in SHADOW_TOKEN.finditer(line.clean)
        if match.group(1) not in {"sheet", "pop", "none"}
    ]
    found.extend(SHADOW_ARBITRARY.findall(line.clean))
    found.extend(SHADOW_BARE.findall(line.clean))
    return found


def rule_r3(line: Line) -> list[str]:
    return [
        match.group(0)
        for match in ARBITRARY.finditer(line.clean)
        if not ARBITRARY_OK.search(match.group(1))
    ]


def rule_r4(line: Line) -> list[str]:
    return UNGUARDED_HOVER.findall(line.clean)


def rule_r5(line: Line) -> list[str]:
    found = re.findall(r"\b(?:can-hover|hover|focus-visible):bg-paper\b", line.clean)
    if line.rel.name == "listbox.ts" and re.search(r"\bbg-paper\b", line.clean):
        found.append("bg-paper")
    return found


def rule_r6(line: Line) -> list[str]:
    if "focus-visible:" in line.clean or "focus-within:" in line.clean:
        return []
    return re.findall(r"\boutline-none\b", line.clean)


def rule_r7(line: Line) -> list[str]:
    found: list[str] = []
    for match in MIN_H.finditer(line.clean):
        digits, arbitrary, viewport = match.groups()
        if viewport or (arbitrary and ARBITRARY_OK.search(arbitrary)):
            continue
        if digits is not None and digits not in MIN_H_ALLOWED:
            found.append(match.group(0))
    found.extend(FIXED_H.findall(line.clean))
    return found


def rule_r8(line: Line) -> list[str]:
    if not FULL_RADIUS.search(line.clean) or FULL_RADIUS_OK.search(line.clean):
        return []
    return FULL_RADIUS.findall(line.clean)


def rule_r9(line: Line) -> list[str]:
    if line.rel.name == "listbox.ts":
        return []
    found: list[str] = DOUBLE_BORDER.findall(line.clean)
    if not SIDE_BORDER_OK.search(line.clean):
        found.extend(SIDE_BORDER.findall(line.clean))
    return found


def rule_r10(line: Line) -> list[str]:
    return COLOUR.findall(line.clean)


def rule_r11(line: Line) -> list[str]:
    found: list[str] = []
    for string in QUOTED.findall(line.clean):
        found.extend(re.findall(r"(?<![\w-])rounded(?![\w-])", string))
    return found


def rule_r12(line: Line) -> list[str]:
    found = [
        match.group(0)
        for match in LEADING.finditer(line.clean)
        if not match.group(1).startswith("[") and match.group(1) not in LEADING_ALLOWED
    ]
    if "text-read" in line.clean:
        found.extend(
            match.group(0) for match in LEADING.finditer(line.clean) if match.group(1) != "none"
        )
    found.extend(TRACKING_VAGUE.findall(line.clean))
    return found


def rule_r15(line: Line) -> list[str]:
    return [match.group(0) for match in LETTER_KEY.finditer(line.clean)]


def rule_r17(line: Line) -> list[str]:
    return SMOOTH_SCROLL.findall(line.clean)


def rule_r18(line: Line) -> list[str]:
    return PLURAL_HACK.findall(line.clean)


def rule_r19(line: Line) -> list[str]:
    if line.rel.name == "ui.tsx":
        return []
    return CARD_HANDWRITTEN.findall(line.clean)


def rule_r20(line: Line) -> list[str]:
    if line.rel.suffix == ".css" or ".rule-label" in line.clean:
        return []
    return RULE_LABEL.findall(line.clean)


def rule_r21(line: Line) -> list[str]:
    return MEMORY_LITERAL.findall(line.clean)


Rule = tuple[str, Callable[[Line], list[str]], str]

RULES: tuple[Rule, ...] = (
    ("R1", rule_r1, "text-display/text-hero are only for the entry screen (NewChatScreen)"),
    ("R2", rule_r2, "shadow is --shadow-sheet, --shadow-pop or none"),
    ("R3", rule_r3, "an arbitrary value needs calc/min/var/env; otherwise use a token"),
    ("R4", rule_r4, "hover belongs under can-hover: (the hover) or hoverable: (the ability)"),
    ("R5", rule_r5, "hover and focus step towards the ink, never to the page: no bg-paper"),
    ("R6", rule_r6, "outline-none needs focus-visible:/focus-within: on the same line"),
    ("R7", rule_r7, "min-h is 0/6/7/8/9/11/14; a tap target is min-h-11"),
    ("R8", rule_r8, "rounded-full is for dots and progress bars: mark the line or square it"),
    ("R9", rule_r9, "one hairline: border-2 is for the list cursor or a quote only"),
    ("R10", rule_r10, "colour comes from a token in styles.css, not from a literal"),
    ("R11", rule_r11, "rounded needs a size: rounded-control, rounded-panel or none"),
    ("R12", rule_r12, "leading is none/4/5/6 and never beside text-read; no vague tracking"),
    ("R15", rule_r15, "single-letter shortcuts use event.code, not event.key"),
    ("R17", rule_r17, "smooth scrolling is motion: ask scrollBehavior() first"),
    ("R18", rule_r18, "Russian plurals use plural(), not `=== 1 ?`"),
    ("R19", rule_r19, "a card is ui.tsx Card: do not hand-write its frame"),
    ("R20", rule_r20, "an uppercase mono caption is .rule-label, not a second recipe"),
    ("R21", rule_r21, "a size in MB is a constant, not a literal in the copy"),
    (
        "radius",
        bad_radius,
        "radius is 0: use rounded-control or rounded-panel",
    ),
    (
        "type",
        lambda line: TYPE.findall(line.clean),
        "type size comes from --text-*: no default names, no arbitrary values",
    ),
    (
        "weight",
        lambda line: WEIGHT.findall(line.clean),
        "one extra weight: font-medium",
    ),
    (
        "glass",
        lambda line: GLASS.findall(line.clean),
        "no glass and no gradients: surfaces are opaque paper",
    ),
    (
        "focus",
        lambda line: CUSTOM_FOCUS_RING.findall(line.clean),
        "one focus ring: let the global :focus-visible rule paint it",
    ),
    (
        "theme",
        lambda line: DARK_VARIANT.findall(line.clean),
        "a theme redefines tokens: no dark: variants in components",
    ),
    (
        "style",
        lambda line: STYLE_RADIUS.findall(line.clean),
        "radius is a token, not an inline style",
    ),
    (
        "native",
        lambda line: NATIVE_CONTROL.findall(line.clean),
        "a native control paints itself: use Checkbox/Radio from ui.tsx",
    ),
)


def allowed_rules(rel: Path, number: int, raw: str, errors: list[str]) -> frozenset[str]:
    """Read the line's `design-allow:` marks; a mark without an ADR is itself an error."""

    allowed: set[str] = set()
    for payload in MARK.findall(raw):
        payload = payload.strip()
        if not payload:
            continue
        if not ADR.search(payload):
            errors.append(
                f"{rel}:{number}: allow: `design-allow: {payload}` must name an ADR "
                "(e.g. `design-allow: R4 ADR-0064`)"
            )
        tokens = RULE_TOKEN.findall(payload)
        if not tokens:
            errors.append(
                f"{rel}:{number}: allow: `design-allow: {payload}` must name a rule "
                "(e.g. `design-allow: R4 ADR-0064`)"
            )
        allowed.update(tokens)
    return frozenset(allowed)


def check_line(
    line: Line, allowed: frozenset[str], errors: list[str], skip: frozenset[str]
) -> None:
    for name, find, message in RULES:
        if name in allowed or name in skip:
            continue
        for found in find(line):
            errors.append(f"{line.rel}:{line.number}: {name}: {message} ({found.strip()!r})")
