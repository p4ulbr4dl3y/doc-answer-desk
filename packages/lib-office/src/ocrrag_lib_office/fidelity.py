"""Provenance and explicit loss accounting for direct format extractors (ADR-0088)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

MAX_ATTR_CHARS: Final[int] = 64


def _clip(value: str) -> str:
    cleaned = " ".join(value.split())
    if len(cleaned) <= MAX_ATTR_CHARS:
        return cleaned
    return cleaned[: MAX_ATTR_CHARS - 1] + "…"


@dataclass
class FidelityReport:
    """Collects provenance and non-silent drop counts into `Document.attrs`.

    Zero-valued counters and empty strings are omitted so clean documents keep a minimal
    `attrs` dictionary while every unpreserved construct is explicitly counted.
    """

    extractor: str = "office"
    encoding: str = ""
    delimiter: str = ""
    frontmatter_title: str = ""
    frontmatter_keys: list[str] = field(default_factory=list)
    code_blocks: int = 0
    formula_cells: int = 0
    formula_cached_missing: int = 0
    dropped_headers: int = 0
    dropped_footers: int = 0
    dropped_images: int = 0
    dropped_textboxes: int = 0
    dropped_comments: int = 0
    dropped_revisions: int = 0
    dropped_charts: int = 0
    dropped_hidden_sheets: int = 0
    dropped_hidden_rows: int = 0
    dropped_hidden_cols: int = 0
    dropped_html: int = 0
    dropped_annotations: int = 0
    dropped_scripts: int = 0
    warnings: list[str] = field(default_factory=list)

    def warn(self, token: str) -> None:
        if token and token not in self.warnings:
            self.warnings.append(token)

    def to_attrs(self) -> dict[str, str]:
        attrs: dict[str, str] = {}
        if self.extractor:
            attrs["extractor"] = _clip(self.extractor)
        if self.encoding:
            attrs["encoding"] = _clip(self.encoding)
        if self.delimiter:
            delim_label = {"\t": "tab", ",": ",", ";": ";", "|": "|"}.get(
                self.delimiter, self.delimiter
            )
            attrs["delimiter"] = _clip(delim_label)
        if self.frontmatter_keys:
            attrs["frontmatter_keys"] = _clip(",".join(self.frontmatter_keys))

        counters: tuple[tuple[str, int], ...] = (
            ("code_blocks", self.code_blocks),
            ("formula_cells", self.formula_cells),
            ("formula_cached_missing", self.formula_cached_missing),
            ("dropped_headers", self.dropped_headers),
            ("dropped_footers", self.dropped_footers),
            ("dropped_images", self.dropped_images),
            ("dropped_textboxes", self.dropped_textboxes),
            ("dropped_comments", self.dropped_comments),
            ("dropped_revisions", self.dropped_revisions),
            ("dropped_charts", self.dropped_charts),
            ("dropped_hidden_sheets", self.dropped_hidden_sheets),
            ("dropped_hidden_rows", self.dropped_hidden_rows),
            ("dropped_hidden_cols", self.dropped_hidden_cols),
            ("dropped_html", self.dropped_html),
            ("dropped_annotations", self.dropped_annotations),
            ("dropped_scripts", self.dropped_scripts),
        )
        for name, count in counters:
            if count > 0:
                attrs[name] = str(count)
        if self.warnings:
            attrs["warnings"] = _clip(",".join(self.warnings))
        return attrs
