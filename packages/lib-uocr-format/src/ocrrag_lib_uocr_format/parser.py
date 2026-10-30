"""Parser for Unlimited-OCR-2 output: `<PAGE><BLOCK>type[x0,y0,x1,y1]<FORK>text`.

Pure functions, no I/O, no model. Coordinates are the model's 0-1000 page frame;
conversion to pixels happens in the engine, so this stays testable on saved pages.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from ocrrag_core.types import BlockType

PAGE_MARKER = "<PAGE>"
BLOCK_MARKER = "<BLOCK>"
FORK_MARKER = "<FORK>"

PAGE_RE = re.compile(re.escape(PAGE_MARKER))
# `<｜end▁of▁sentence｜>`: a control token the server emits because the markers must stay
# visible (`skip_special_tokens=false`). It is never part of a page's text.
SPECIAL_RE = re.compile(r"<\uff5c[^\uff5c\n]{0,40}\uff5c>")
# The box is captured loosely on purpose: the model sometimes writes `[92. 303, …]`,
# `[138,, 661, …]` or drops a separator. Geometry is optional in the IR, so a malformed
# box must cost the box, not the page. `[^\]<\n]*` keeps the match inside one header and
# stops a missing `]` from swallowing the next block.
BLOCK_RE = re.compile(
    re.escape(BLOCK_MARKER)
    + r"(?P<type>[a-z_]+)"
    # `title<LEVEL1>`, `text<LEVEL2>`: the checkpoint tags heading levels inline.
    + r"(?:<LEVEL\d+>)?"
    + r"\[(?P<box>[^\]<\n]*)\]"
    + re.escape(FORK_MARKER)
    + r"(?P<text>.*?)(?=(?:"
    + re.escape(BLOCK_MARKER)
    + r")|$)",
    re.DOTALL,
)
NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")

# Tolerant pass. Strict parsing is the normal path; the patterns below only run when the
# marker counters disagree, i.e. the response is already known to be malformed.
#
# A block that starts with a complete header but is missing its `<FORK>`: the model then
# just writes the text after the box.
# A header with no type is still a header: the type is unknown, not the block absent.
HEADER_RE = re.compile(
    r"(?P<type>[a-z_]+)(?:<LEVEL\d+>)?\[(?P<box>[^\]<\n]*)\]" + re.escape(FORK_MARKER)
)
LOOSE_HEADER_RE = re.compile(r"\s*(?P<type>[a-z_]+)?(?:<LEVEL\d+>)?\[(?P<box>[^\]\n]*)\]")
# `image` followed by `[` and then nothing that closes: the header itself was cut off.
HEADER_FRAGMENT_RE = re.compile(r"\s*[a-z_]+(?:<LEVEL\d+>)?\[")
# `image[79, 583, 149, 935]` written right before the real header: geometry with no text.
GEOMETRY_ONLY_RE = re.compile(r"\A[a-z_]+(?:<LEVEL\d+>)?\[[^\]\n]*\]\s*\Z")


def parse_bbox(raw: str) -> tuple[int, int, int, int] | None:
    """Four ordered, non-negative integers from the model's 0-1000 frame, or nothing.

    Exactly four numbers are required and they must describe a box: a merged or negative
    value is dropped instead of guessed at. Refusing here keeps a broken coordinate out of
    the IR while the block text survives.
    """
    numbers = [float(match.group()) for match in NUMBER_RE.finditer(raw)]
    if len(numbers) != 4:
        return None
    x0, y0, x1, y1 = (round(value) for value in numbers)
    if min(x0, y0, x1, y1) < 0 or x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


# Every label the checkpoints emit, mapped onto the closed IR `BlockType`. The same model
# spells the same role differently across domains: a seal is a figure, a table footnote is
# a footnote, and a continuation fragment carries an `append_`/`cross_` prefix. An alias
# costs one line; leaving it out silently turns the block into `other`.
TO_BLOCK_TYPE: Final[dict[str, BlockType]] = {
    "text": "text",
    "aside_text": "text",
    "ref_text": "text",
    "algorithm": "text",
    "title": "title",
    "header": "header",
    "footer": "footer",
    "page_number": "page_number",
    "page_footnote": "footnote",
    "page_foot": "footnote",
    "image_footnote": "footnote",
    "table_footnote": "footnote",
    "footnote": "footnote",
    "image": "figure",
    "figure": "figure",
    "picture": "figure",
    "chart": "figure",
    "img": "figure",
    "seal": "figure",
    "image_caption": "caption",
    "figure_caption": "caption",
    "table_caption": "caption",
    "table": "table",
    "equation": "formula",
    "formula": "formula",
    "list": "list",
    "other": "other",
}
# `append_table` continues a table, `cross_text` starts a new reading block after a column
# split. The prefix describes the layout, not the block type, so it is stripped before lookup.
CHAIN_PREFIXES: Final[tuple[str, ...]] = ("append_", "cross_")


def _classify(label: str) -> tuple[BlockType, bool]:
    """IR type for one model label, plus whether the label itself is unknown.

    An unknown label is not a parse failure: the text survives as `other`. The flag exists
    so the loss can be counted and seen in `Document.attrs`, the way structural repairs are.
    """
    base = label
    for prefix in CHAIN_PREFIXES:
        if base.startswith(prefix):
            base = base[len(prefix) :]
            break
    mapped = TO_BLOCK_TYPE.get(base)
    if mapped is None:
        return "other", bool(label)
    return mapped, False


class ParseError(ValueError):
    """The model emitted something we refuse to guess about."""


@dataclass(frozen=True)
class ParsedBlock:
    type: BlockType
    bbox: tuple[int, int, int, int] | None
    text: str


@dataclass(frozen=True)
class ParsedPage:
    index: int
    blocks: tuple[ParsedBlock, ...]
    # Recovery accounting. Zero on every page that was structurally well-formed.
    recovered: int = 0
    dropped: int = 0
    extra_forks: int = 0
    # Blocks whose label is outside `TO_BLOCK_TYPE`: the text is kept as `other`, but the
    # classification loss is counted instead of disappearing into the IR.
    unknown_labels: int = 0


def parse_pages(
    text: str,
    *,
    first_index: int = 0,
    allow_missing_marker: bool = False,
    tolerant: bool = True,
) -> tuple[ParsedPage, ...]:
    """Split one model response into pages of blocks.

    `allow_missing_marker` exists because llama.cpp strips the special `<PAGE>` token
    from the output stream: a single-page request then starts straight at `<BLOCK>`.
    With several pages expected the marker is mandatory — splitting blind would
    silently shift page boundaries.

    Structural damage is decided by `<BLOCK>` separators, not by the strict header regex.
    A `<BLOCK>` opens exactly one block, so the only unrecoverable failure is a marker
    sequence with no readable block left at all. With `tolerant=True` (the default) a
    response whose counters disagree is rebuilt block by block instead of being dropped:

    - a stray `<FORK>` inside text is a line break, counted in `extra_forks`;
    - a header without `<FORK>` still carries its type, box and text (`recovered`);
    - a geometry-only header repeated before the real one is discarded (`recovered`);
    - a header cut off before `]` has no content to keep (`dropped`).

    `tolerant=False` keeps the old all-or-nothing rule. In both modes a response with
    no `<PAGE>`/`<BLOCK>` markers, or one that yields no block on any page, raises
    `ParseError`: there is nothing to reconstruct from.
    """
    if allow_missing_marker:
        # The caller says this response is one page. A `<PAGE>` the model repeats in the
        # middle of that page must not invent a second page: its index would collide with
        # the next real page, and the blocks before the repeated marker would be dropped.
        if BLOCK_MARKER not in text:
            raise ParseError(
                f"response has neither {PAGE_MARKER} nor {BLOCK_MARKER}: {_preview(text)}"
            )
        segments = [text]
    elif PAGE_MARKER not in text:
        raise ParseError(f"response has no {PAGE_MARKER} marker: {_preview(text)}")
    else:
        segments = PAGE_RE.split(text)[1:]

    strict: list[ParsedPage] = []
    for offset, segment in enumerate(segments):
        blocks, unknown = _parse_blocks(segment)
        strict.append(
            ParsedPage(
                index=first_index + offset,
                blocks=blocks,
                unknown_labels=unknown,
            )
        )
    pages = tuple(strict)
    if _well_formed(text, pages):
        return pages
    if not tolerant:
        raise ParseError(_mismatch(text, pages))

    recovered = tuple(
        _recover_page(index=first_index + offset, segment=segment)
        for offset, segment in enumerate(segments)
    )
    if not any(page.blocks for page in recovered):
        raise ParseError(_mismatch(text, pages))
    return recovered


def _well_formed(text: str, pages: tuple[ParsedPage, ...]) -> bool:
    opened = text.count(BLOCK_MARKER)
    forked = text.count(FORK_MARKER)
    parsed = sum(len(page.blocks) for page in pages)
    return opened == forked == parsed


def _mismatch(text: str, pages: tuple[ParsedPage, ...]) -> str:
    return (
        f"malformed blocks: {text.count(BLOCK_MARKER)} {BLOCK_MARKER}, "
        f"{text.count(FORK_MARKER)} {FORK_MARKER}, "
        f"{sum(len(page.blocks) for page in pages)} parsed — response is truncated or corrupt"
    )


def _recover_page(*, index: int, segment: str) -> ParsedPage:
    """One block per `<BLOCK>` payload: every piece of text finds a block or is counted."""
    blocks: list[ParsedBlock] = []
    recovered = dropped = extra_forks = unknown = 0
    for payload in segment.split(BLOCK_MARKER)[1:]:
        header = _header_of(payload)
        if header is not None:
            text = payload[header.end() :]
            repaired = bool(payload[: header.start()].strip())
        else:
            loose = LOOSE_HEADER_RE.match(payload)
            if loose is not None:
                header, text, repaired = loose, payload[loose.end() :], True
                if text.startswith(FORK_MARKER):
                    text = text[len(FORK_MARKER) :]
            elif HEADER_FRAGMENT_RE.match(payload) or not payload.strip():
                dropped += 1  # a header cut before its box: nothing to keep
                continue
            else:
                # No header at all: keep the text untyped rather than lose the content.
                blocks.append(ParsedBlock(type="other", bbox=None, text=_clean(payload)))
                recovered += 1
                continue

        block_type, is_unknown = _classify(header.group("type") or "")
        unknown += is_unknown
        bbox = parse_bbox(header.group("box"))
        extra_forks += text.count(FORK_MARKER)
        cleaned = _clean(text.replace(FORK_MARKER, "\n"))
        if not cleaned and bbox is None:
            dropped += 1  # a header with neither text nor usable geometry
            continue
        blocks.append(ParsedBlock(type=block_type, bbox=bbox, text=cleaned))
        recovered += int(repaired)
    return ParsedPage(
        index=index,
        blocks=tuple(blocks),
        recovered=recovered,
        dropped=dropped,
        extra_forks=extra_forks,
        unknown_labels=unknown,
    )


def _header_of(payload: str) -> re.Match[str] | None:
    """A complete header, allowing a geometry-only header to precede the real one."""
    for match in HEADER_RE.finditer(payload):
        prefix = payload[: match.start()]
        if not prefix.strip() or GEOMETRY_ONLY_RE.match(prefix):
            return match
    return None


def _parse_blocks(segment: str) -> tuple[tuple[ParsedBlock, ...], int]:
    blocks: list[ParsedBlock] = []
    unknown = 0
    for match in BLOCK_RE.finditer(segment):
        block_type, is_unknown = _classify(match.group("type"))
        unknown += is_unknown
        blocks.append(
            ParsedBlock(
                type=block_type,
                bbox=parse_bbox(match.group("box")),
                text=_clean(match.group("text")),
            )
        )
    return tuple(blocks), unknown


def _clean(text: str) -> str:
    # A `<PAGE>` inside one block is marker noise: the segment boundaries were decided by
    # the caller, and on a single-page request a repeated marker carries no page break.
    text = SPECIAL_RE.sub("", text).replace(PAGE_MARKER, "")
    lines = [line.rstrip() for line in text.strip().splitlines()]
    return "\n".join(lines).strip()


def _preview(text: str, limit: int = 120) -> str:
    flat = " ".join(text.split())
    return flat[:limit] + ("…" if len(flat) > limit else "")
