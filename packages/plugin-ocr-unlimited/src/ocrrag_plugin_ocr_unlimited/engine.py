"""`OcrEngine` over Unlimited-OCR-2 served by a patched `llama-server`.

One request carries `pages_per_request` rasterised pages, the answer is the model's
marker stream; this module turns it into typed pages and blocks and translates every
failure into a core error type. Rendering happens lazily, window by window, so a long
PDF costs one window of RAM instead of one PNG per page.
"""

from __future__ import annotations

import hashlib
import itertools
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

import anyio
from ocrrag_core import (
    BBox,
    Block,
    Capabilities,
    ConfigError,
    Document,
    OcrFailed,
    Page,
    RawDoc,
)
from ocrrag_core.ports import PluginDeps
from ocrrag_lib_office import extract_office_document, is_office_or_text
from ocrrag_lib_pdf import PreprocessReport, RenderedPage, iter_pages, preprocess_png_bytes
from ocrrag_lib_uocr_format import attach_tables, parser
from pydantic import BaseModel, ValidationError

from .cache import DocumentCache, NullCache, PgDocumentCache, engine_fingerprint
from .client import LlamaServerClient, ParseClient
from .settings import UnlimitedSettings

log = logging.getLogger(__name__)

# The model emits boxes in a fixed 0..1000 page frame, independent of the render dpi.
FRAME = 1000.0
COORD_DIGITS = 2

# Unlimited-OCR v1 (`deepseek2-ocr`) writes `<|det|>type [box]<|/det|>text` or, depending
# on the checkpoint, `<PAGE>type [box]text` - with no `<BLOCK>` and no `<FORK>`. v2 always
# opens a block with `<BLOCK>`, so "text after `<PAGE>` but no `<BLOCK>`" is the v1
# signature. Without this check a v1 checkpoint parses into empty pages and the pipeline
# indexes nothing without an error.
_V1_DET_MARKER: Final = re.compile(r"<\|/?det\|>")


class UnlimitedOcr:
    """Multi-page OCR of PDFs and images; needs a live server, hence `needs_gpu`."""

    name = "unlimited"
    protocol_version = "ocr@2"
    settings_model = UnlimitedSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        bbox=True,
        tables=True,
        layout=True,
        needs_gpu=True,
        max_batch=1,
    )

    def __init__(
        self,
        client: ParseClient | None = None,
        cache: DocumentCache | None = None,
    ) -> None:
        self._client = client
        self._owns_client = False
        self._cache = cache
        self._owns_cache = False
        self._fingerprint = ""
        self._settings: UnlimitedSettings | None = None

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        """Store validated settings; build the HTTP client unless a test injected one."""
        del deps  # the OCR stage depends on no other stage
        settings = _as_settings(config)
        self._settings = settings
        if self._client is None:
            self._client = LlamaServerClient(
                settings.base_url,
                timeout_s=settings.timeout_s,
                api_key=settings.api_key,
            )
            self._owns_client = True
        try:
            if self._cache is None:
                self._cache = (
                    await PgDocumentCache.connect(
                        settings.cache_dsn,
                        settings.cache_table,
                        pool_size=settings.cache_pool_size,
                    )
                    if settings.cache_dsn
                    else NullCache()
                )
                self._owns_cache = True
            self._fingerprint = engine_fingerprint(settings)
        except BaseException:
            await self.aclose()
            raise

    async def to_document(self, raw: RawDoc) -> Document:
        if is_office_or_text(raw.media_type):
            return extract_office_document(raw)
        settings = self._require_settings()
        cache = self._require_cache()
        sha = raw.content_hash or hashlib.sha256(raw.data).hexdigest()
        cached = await cache.get(sha, self._fingerprint)
        if cached is not None:
            log.info(
                "ocr cache hit", extra={"document": sha[:16], "fingerprint": self._fingerprint}
            )
            # The IR belongs to the bytes, not to the path they arrived on.
            if cached.source == raw.uri:
                return cached
            return cached.model_copy(update={"source": raw.uri})
        client = self._require_client()
        rendered = iter_pages(
            raw.data,
            media_type=raw.media_type,
            dpi=settings.dpi,
            max_side=settings.max_side,
            adaptive_dpi_enabled=settings.adaptive_dpi,
        )
        pages: list[Page] = []
        recovery = _Recovery()
        prep_report = PreprocessReport()
        while True:
            window = await _window(rendered, settings.pages_per_request)
            if not window:
                break
            if settings.preprocess:
                window = await _preprocess_window(window, prep_report)
            pages.extend(await _ocr_window(client, window, settings, sha, recovery))
        document = attach_tables(
            Document(
                id=sha[:16],
                source=raw.uri,
                content_hash=sha,
                media_type=raw.media_type,
                pages=tuple(pages),
                attrs={"ocr": self.name, "mode": settings.mode, "dpi": str(settings.dpi)}
                | recovery.attrs()
                | prep_report.to_attrs(),
            )
        )
        await cache.put(sha, self._fingerprint, document)
        return document

    async def forget_document(self, content_hash: str) -> None:
        """Drop every cached IR for these bytes, for a document being deleted.

        This is the plugin-side half of `DELETE /documents/{id}` (ADR-0062). The core
        `ocr@2` port has no cleanup method, so the use case cannot reach it without a
        port bump; the method exists so the adapter that owns the cache can be wired
        when that decision is made.
        """
        if not content_hash:
            return
        await self._require_cache().delete(content_hash)

    async def aclose(self) -> None:
        client, self._client = self._client, None
        cache, self._cache = self._cache, None
        if client is not None and self._owns_client:
            await client.aclose()
        if cache is not None and self._owns_cache:
            await cache.aclose()
        self._owns_client = False
        self._owns_cache = False
        self._fingerprint = ""
        self._settings = None

    # --- internals ---------------------------------------------------------

    def _require_settings(self) -> UnlimitedSettings:
        if self._settings is None:
            raise ConfigError(f"{self.name}: setup() was not called")
        return self._settings

    def _require_client(self) -> ParseClient:
        if self._client is None:
            raise ConfigError(f"{self.name}: no client — setup() was not called")
        return self._client

    def _require_cache(self) -> DocumentCache:
        if self._cache is None:
            raise ConfigError(f"{self.name}: no cache — setup() was not called")
        return self._cache


async def _window(
    pages: Iterator[RenderedPage],
    size: int,
) -> list[RenderedPage]:
    """Rasterise the next `size` pages off the event loop; `[]` means the PDF is done."""
    return await anyio.to_thread.run_sync(lambda: list(itertools.islice(pages, size)))


async def _preprocess_window(
    window: list[RenderedPage],
    report: PreprocessReport,
) -> list[RenderedPage]:
    def _run() -> list[RenderedPage]:
        out: list[RenderedPage] = []
        for page in window:
            png, w, h, rep = preprocess_png_bytes(page.png)
            report.merge(rep)
            out.append(RenderedPage(index=page.index, png=png, width=w, height=h))
        return out

    return await anyio.to_thread.run_sync(_run)


async def _ocr_window(
    client: ParseClient,
    window: list[RenderedPage],
    settings: UnlimitedSettings,
    sha: str,
    recovery: _Recovery,
) -> tuple[Page, ...]:
    span = _span(window)
    base_budget = settings.max_tokens_per_page * len(window)
    result = await client.parse(
        [page.png for page in window],
        gundam=settings.mode == "gundam",
        max_tokens=base_budget,
        no_repeat_ngram_size=settings.no_repeat_ngram_size,
        no_repeat_ngram_window=settings.no_repeat_ngram_window,
    )
    if _looks_like_v1(result.text):
        raise OcrFailed(
            f"model output at {span} is Unlimited-OCR v1, not v2: this plugin parses "
            "`<PAGE><BLOCK>type[box]<FORK>text`, and the response has no `<BLOCK>`. Point "
            "llama-server at the v2 checkpoint (`general.architecture = unlimited-ocr2`), "
            "not the v1 weights"
        )
    retries_left = settings.truncation_retries
    cur_budget = base_budget
    while result.finish_reason != "stop" and retries_left > 0:
        retries_left -= 1
        cur_budget *= 2
        result = await client.parse(
            [page.png for page in window],
            gundam=settings.mode == "gundam",
            max_tokens=cur_budget,
            no_repeat_ngram_size=settings.no_repeat_ngram_size,
            no_repeat_ngram_window=settings.no_repeat_ngram_window,
        )
        if result.finish_reason == "stop":
            recovery.retried_truncated_pages += len(window)
    if result.finish_reason != "stop":
        raise OcrFailed(f"truncated: finish_reason={result.finish_reason} at {span}")
    try:
        parsed = parser.parse_pages(
            result.text,
            first_index=window[0].index,
            allow_missing_marker=len(window) == 1,
            tolerant=not settings.strict_parse,
        )
    except parser.ParseError as exc:
        raise OcrFailed(f"unparsable model output at {span}: {exc}") from exc
    if len(parsed) != len(window):
        raise OcrFailed(f"model returned {len(parsed)} page(s) at {span}, expected {len(window)}")
    for page in parsed:
        recovery.add(page)
    return tuple(_page(sha, rendered, page) for rendered, page in zip(window, parsed, strict=True))


@dataclass
class _Recovery:
    """Parser repairs for one document, kept in `Document.attrs` so the loss stays visible.

    `dropped` is the only real loss (a header cut before its box); an empty attrs dict means
    every page was structurally clean and every label was classified, which keeps the IR of
    healthy documents unchanged.
    """

    recovered: int = 0
    dropped: int = 0
    extra_forks: int = 0
    unknown_labels: int = 0
    retried_truncated_pages: int = 0

    def add(self, page: parser.ParsedPage) -> None:
        self.recovered += page.recovered
        self.dropped += page.dropped
        self.extra_forks += page.extra_forks
        self.unknown_labels += page.unknown_labels

    def attrs(self) -> dict[str, str]:
        counts = {
            "recovered_blocks": self.recovered,
            "dropped_blocks": self.dropped,
            "extra_forks": self.extra_forks,
            "unknown_labels": self.unknown_labels,
            "retried_truncated_pages": self.retried_truncated_pages,
        }
        return {name: str(value) for name, value in counts.items() if value}


def _page(sha: str, rendered: RenderedPage, parsed: parser.ParsedPage) -> Page:
    blocks: list[Block] = []
    for position, item in enumerate(parsed.blocks):
        bbox = (
            _bbox(item.bbox, width=rendered.width, height=rendered.height)
            if item.bbox is not None
            else None
        )
        if not item.text and bbox is None:
            continue  # a picture the model could not place and quoted nothing for
        blocks.append(
            Block(
                id=f"{sha[:8]}-p{rendered.index}-b{position}",
                type=item.type,
                text=item.text,
                bbox=bbox,
            )
        )
    return Page(
        index=rendered.index,
        width=rendered.width,
        height=rendered.height,
        blocks=tuple(blocks),
    )


def _bbox(
    frame: tuple[int, int, int, int],
    *,
    width: int,
    height: int,
) -> BBox | None:
    """0..1000 model frame -> pixels of this page, normalised, clamped, rounded."""
    if width <= 0 or height <= 0:
        return None
    x0, x1 = sorted((frame[0], frame[2]))
    y0, y1 = sorted((frame[1], frame[3]))
    return BBox(
        x0=_clamp(x0, width),
        y0=_clamp(y0, height),
        x1=_clamp(x1, width),
        y1=_clamp(y1, height),
    )


def _clamp(value: int, side: int) -> float:
    scaled = value * side / FRAME
    return round(min(max(scaled, 0.0), float(side)), COORD_DIGITS)


def _looks_like_v1(text: str) -> bool:
    """v1 emits text without a single `<BLOCK>`; a blank v2 page emits `<PAGE>` alone."""
    if _V1_DET_MARKER.search(text):
        return True
    if parser.BLOCK_MARKER in text or parser.PAGE_MARKER not in text:
        return False
    return bool(text.replace(parser.PAGE_MARKER, "").strip())


def _span(window: list[RenderedPage]) -> str:
    first, last = window[0].index + 1, window[-1].index + 1
    return f"page {first}" if first == last else f"pages {first}-{last}"


def _as_settings(config: BaseModel) -> UnlimitedSettings:
    if isinstance(config, UnlimitedSettings):
        return config
    try:
        return UnlimitedSettings.model_validate(config.model_dump())
    except ValidationError as exc:
        raise ConfigError(f"unlimited OCR settings are invalid: {exc}") from exc
