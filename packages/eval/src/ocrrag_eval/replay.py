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

import hashlib
import json
from pathlib import Path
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
from ocrrag_core.ports import PluginDeps
from ocrrag_lib_uocr_format import attach_tables, parser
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
    # Where the recording of *other* bytes lives. Empty means the raw document is the
    # recording itself: the corpus arrived as one JSONL per document and the container is
    # the only bytes there are. When set, the raw document is the real file (a PDF) and
    # `<markup_dir>/<stem>.jsonl` is the page stream recorded for it. That mode is what
    # makes the identity a PDF hash and the raster reachable: a document whose bytes are a
    # container cannot render a page, and an editing client needs the page.
    markup_dir: str = ""


class ReplayOcr:
    """Deterministic, offline, model-free OCR over a recorded corpus."""

    name = "replay"
    protocol_version = "ocr@2"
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

    async def setup(self, config: Any, deps: PluginDeps) -> None:
        del deps
        self._settings = config if isinstance(config, ReplaySettings) else ReplaySettings()

    async def to_document(self, raw: RawDoc) -> Document:
        rows = _rows(self._recording(raw))
        pages: list[Page] = []
        skipped = 0
        recovered = dropped = extra_forks = unknown = 0
        # Identity is the bytes the connector fetched, never a field of the record. The
        # recorded PDF hash is provenance from the dataset; a replay document is the JSONL
        # container, and scan has to compare it with the same hash a real connector reports.
        digest = _digest(raw)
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
                pages.append(_page(single, width=width, height=height, seed=digest))

        pages.sort(key=lambda page: page.index)
        first = rows[0] if rows else {}
        return attach_tables(
            Document(
                id=digest[:16],
                source=raw.uri,
                # The bytes the connector delivered are the identity; `doc_sha256` is a
                # dataset header and must not become a document's content hash.
                content_hash=digest,
                source_name=_text(first.get("doc")) or Path(raw.uri).name,
                media_type=_media_type(raw, first),
                pages=tuple(pages),
                attrs={"ocr": self.name}
                | _counters(skipped, recovered, dropped, extra_forks, unknown),
            )
        )

    async def aclose(self) -> None:
        return None

    def _recording(self, raw: RawDoc) -> bytes:
        """The page stream for these bytes: the raw itself, or the recording beside it."""
        if raw.media_type == REPLAY_MEDIA_TYPE:
            return raw.data
        if not self._settings.markup_dir:
            raise OcrFailed(
                f"replay reads {REPLAY_MEDIA_TYPE!r}, not {raw.media_type!r}; "
                "set markup_dir to record real bytes"
            )
        path = Path(self._settings.markup_dir).expanduser() / f"{Path(raw.uri).stem}.jsonl"
        try:
            return path.read_bytes()
        except OSError as exc:
            raise OcrFailed(f"{raw.uri}: no recording at {path}") from exc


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


def _rows(data: bytes) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in data.decode("utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    if not rows:
        raise OcrFailed("recorded document has no pages")
    return sorted(rows, key=lambda row: int(row["page"]))


def _size(px: object) -> tuple[int, int]:
    if isinstance(px, (list, tuple)) and len(px) == 2:
        return int(px[0]), int(px[1])
    return 0, 0


def _digest(raw: RawDoc) -> str:
    """The hash of the bytes the connector fetched; pipeline fills it before OCR."""
    return raw.content_hash or hashlib.sha256(raw.data).hexdigest()


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _is_pdf(value: object) -> bool:
    return isinstance(value, str) and value.lower().endswith(".pdf")


def _media_type(raw: RawDoc, first: dict[str, Any]) -> str:
    """What the bytes are: the container's own type, or what the record says it stands for."""
    if raw.media_type and raw.media_type != REPLAY_MEDIA_TYPE:
        return raw.media_type
    return "application/pdf" if _is_pdf(first.get("doc")) else ""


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
