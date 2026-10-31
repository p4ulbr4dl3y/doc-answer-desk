"""`OcrEngine` that replays recorded output instead of calling a model.

Why a port implementation and not a test double: the same object has to work inside a
real `Pipeline` (ingest -> chunk -> embed -> store), because tuning the chunker against
a fake pipeline measures the fake. Recorded pages arrive as `RawDoc` bytes with
`REPLAY_MEDIA_TYPE`, one JSONL line per page.

The markup is the one `<PAGE><BLOCK>type[..]<FORK>text` stream the model emitted, so the
parser is shared with the OCR plugin that produced it: two parsers would drift apart and
the drift would only show up as wrong chunks.
"""

from __future__ import annotations

import json
from typing import Any

from ocrrag_core import (
    BBox,
    Block,
    Capabilities,
    Document,
    OcrFailed,
    Page,
    RawDoc,
    Spec,
)
from ocrrag_lib_uocr_format import parser
from pydantic import BaseModel

REPLAY_MEDIA_TYPE = "application/vnd.ocrrag.replay+jsonl"
FRAME = 1000.0


class ReplaySettings(Spec):
    """Controls how a recorded corpus is allowed to be imperfect.

    `require_stop` keeps truncated pages out: a cut-off page is not a document.
    `skip_broken` is for corpus-wide experiments: one corrupt page in 2.5k must not
    abort a grid run, but it must be counted, never silently dropped. With the tolerant
    parser it only catches pages that have no readable block left at all.
    `strict_parse` measures the pre-tolerance behaviour: a page whose marker counters
    disagree is skipped instead of rebuilt.
    """

    require_stop: bool = True
    skip_broken: bool = False
    strict_parse: bool = False


class ReplayOcr:
    """Deterministic, offline, model-free OCR over a recorded corpus."""

    name = "replay"
    protocol_version = "ocr@1"
    # Declared against the port: protocol metadata is invariant, so a narrower
    # `type[ReplaySettings]` would not satisfy `Plugin`.
    settings_model: type[BaseModel] = ReplaySettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        bbox=True,
        tables=True,
        layout=True,
        needs_gpu=False,
    )

    def __init__(self) -> None:
        self._settings = ReplaySettings()

    async def setup(self, config: Any, deps: Any) -> None:
        del deps
        self._settings = config if isinstance(config, ReplaySettings) else ReplaySettings()

    async def to_document(self, raw: RawDoc) -> Document:
        if raw.media_type != REPLAY_MEDIA_TYPE:
            raise OcrFailed(f"replay reads {REPLAY_MEDIA_TYPE!r}, not {raw.media_type!r}")

        rows = _rows(raw)
        pages: list[Page] = []
        skipped = 0
        recovered = dropped = extra_forks = unknown = 0
        for row in rows:
            raw_text = str(row["raw"])
            finish = str(row.get("finish_reason") or "stop")
            if self._settings.require_stop and finish != "stop":
                raise OcrFailed(f"{raw.uri}: page {row['page']} stopped as {finish!r}")
            try:
                parsed = parser.parse_pages(
                    raw_text,
                    first_index=int(row["page"]) - 1,
                    allow_missing_marker=True,
                    tolerant=not self._settings.strict_parse,
                )
            except parser.ParseError as exc:
                if not self._settings.skip_broken:
                    raise OcrFailed(f"{raw.uri}: page {row['page']}: {exc}") from exc
                skipped += 1
                continue
            width, height = _size(row.get("px"))
            for single in parsed:
                recovered += single.recovered
                dropped += single.dropped
                extra_forks += single.extra_forks
                unknown += single.unknown_labels
                pages.append(_page(single, width=width, height=height, seed=_seed(raw)))

        pages.sort(key=lambda page: page.index)
        first = rows[0] if rows else {}
        document_id = raw.content_hash[:16] or _seed(raw)[:16]
        return Document(
            id=document_id,
            source=raw.uri,
            # The recorded hash is of the container file, the dataset header carries the
            # real PDF hash: keep the provenance the source actually provides instead of
            # degrading it to "some file" (ADR-0031).
            content_hash=_text(first.get("doc_sha256")) or raw.content_hash,
            source_name=_text(first.get("doc")),
            media_type="application/pdf" if _is_pdf(first.get("doc")) else "",
            pages=tuple(pages),
            attrs={"ocr": self.name}
            | _provenance(first)
            | _counters(skipped, recovered, dropped, extra_forks, unknown),
        )

    async def aclose(self) -> None:
        return None


def _counters(
    skipped: int,
    recovered: int,
    dropped: int,
    extra_forks: int,
    unknown: int,
) -> dict[str, str]:
    """Loss counters for the report; healthy documents carry none of them."""
    counts = {
        "skipped_pages": skipped,
        "recovered_blocks": recovered,
        "dropped_blocks": dropped,
        "extra_forks": extra_forks,
        "unknown_labels": unknown,
    }
    return {name: str(value) for name, value in counts.items() if value}


def _rows(raw: RawDoc) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in raw.data.decode("utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    if not rows:
        raise OcrFailed(f"{raw.uri}: recorded document has no pages")
    return sorted(rows, key=lambda row: int(row["page"]))


def _size(px: object) -> tuple[int, int]:
    if isinstance(px, (list, tuple)) and len(px) == 2:
        return int(px[0]), int(px[1])
    return 0, 0


def _seed(raw: RawDoc) -> str:
    return raw.content_hash or "0" * 64


PROVENANCE_KEYS: tuple[str, ...] = ("category", "source_url", "pages", "doc_sha256")


def _provenance(row: dict[str, Any]) -> dict[str, str]:
    """Fields the recorder kept about the original PDF, preserved verbatim.

    The dataset knows the category, the public url and the page count; losing them at the
    replay boundary is exactly how a corpus becomes a pile of anonymous text (ADR-0031).
    """
    return {key: str(row[key]) for key in PROVENANCE_KEYS if row.get(key) not in (None, "")}


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _is_pdf(value: object) -> bool:
    return isinstance(value, str) and value.lower().endswith(".pdf")


def _page(parsed: parser.ParsedPage, *, width: int, height: int, seed: str) -> Page:
    blocks: list[Block] = []
    for position, item in enumerate(parsed.blocks):
        bbox = _bbox(item.bbox, width=width, height=height) if item.bbox is not None else None
        if not item.text and bbox is None:
            continue
        blocks.append(
            Block(
                id=f"{seed[:8]}-p{parsed.index}-b{position}",
                type=item.type,
                text=item.text,
                bbox=bbox,
            )
        )
    return Page(index=parsed.index, width=width, height=height, blocks=tuple(blocks))


def _bbox(frame: tuple[int, int, int, int], *, width: int, height: int) -> BBox | None:
    if width <= 0 or height <= 0:
        return None
    x0, x1 = sorted((frame[0], frame[2]))
    y0, y1 = sorted((frame[1], frame[3]))
    return BBox(
        x0=_scale(x0, width),
        y0=_scale(y0, height),
        x1=_scale(x1, width),
        y1=_scale(y1, height),
    )


def _scale(value: int, side: int) -> float:
    scaled = value * side / FRAME
    return round(min(max(scaled, 0.0), float(side)), 2)


__all__ = ["REPLAY_MEDIA_TYPE", "ReplayOcr", "ReplaySettings"]
