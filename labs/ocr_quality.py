"""Качество OCR на русском: CER/WER/1-NED по страницам, без retrieval.

Меряет ровно то, что приезжает в индекс: текст страницы и порядок чтения. Детекция,
распознавание и склейка блоками — внутреннее дело движка, поэтому адаптер отдаёт только
строку страницы, а метрика одна для всех.

Датасет: `metrika-labs/ru-ocr-benchmark-hard` — 155 страниц, 31 документ в пяти вариантах
(originals, scan, low_quality, print_defects, distortions) с эталонным текстом.

Usage:
    # Tesseract 5 + rus, CPU
    uv run python labs/ocr_quality.py --engine tesseract \
        --bench ~/work/bench/ru-ocr-hard --out /tmp/opencode/ocr-tesseract.json

    # PP-OCRv6: det PP-OCRv6 + rec metrika-labs/PP-OCRv6_medium_rec_cyrillic
    uv run --with paddleocr --with paddlepaddle python labs/ocr_quality.py \
        --engine ppocrv6-medium --bench ~/work/bench/ru-ocr-hard \
        --out /tmp/opencode/ocr-ppocrv6-medium.json

    # текущий plugin-ocr-unlimited, сервер llama.cpp на 8099
    uv run python labs/ocr_quality.py --engine unlimited \
        --bench ~/work/bench/ru-ocr-hard --out /tmp/opencode/ocr-unlimited.json

Кропы (распознавание отдельно от детекции):
    uv run python labs/ocr_quality.py --engine ppocrv6-tiny \
        --crops ~/work/bench/ru-ocr-hard/crops --out /tmp/opencode/crops-tiny.json

Сравнение двух прогонов:
    uv run python labs/ocr_quality.py --compare \
        /tmp/opencode/ocr-tesseract.json /tmp/opencode/ocr-ppocrv6-medium.json
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
import logging
import re
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
from rapidfuzz.distance import Levenshtein

LOGGER = logging.getLogger("ocr_quality")

# Variants in the order the benchmark reports them.
VARIANTS = ("originals", "scan", "low_quality", "print_defects", "distortions")

# Markdown that a document-VLM emits around plain text. The reference is plain text, so a
# table row `| a | b |` must not be scored as pipes and dashes.
_HEADING_RE = re.compile(r"^#{1,6}\s+", re.MULTILINE)
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]*$", re.MULTILINE)
_FENCE_RE = re.compile(r"```[a-zA-Z]*\n?")
_EMPHASIS_RE = re.compile(r"(\*\*|__|\*|_|`)")
_LIST_RE = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def strip_markdown(text: str) -> str:
    """Drop structural markdown, keep the words. Idempotent on plain text."""
    text = _FENCE_RE.sub("", text)
    text = _HEADING_RE.sub("", text)
    text = _TABLE_SEP_RE.sub("", text)
    text = text.replace("|", " ")
    text = _LIST_RE.sub("", text)
    text = _LINK_RE.sub(r"\1", text)
    text = _EMPHASIS_RE.sub("", text)
    return text


def normalize(text: str) -> str:
    """Whitespace-collapsed text; case and punctuation are kept on purpose."""
    return re.sub(r"\s+", " ", strip_markdown(text)).strip()


def words(text: str) -> list[str]:
    return text.split(" ") if text else []


@dataclass(frozen=True)
class PageCase:
    file_name: str
    page_id: str
    variant: str
    text: str


@dataclass(frozen=True)
class PageScore:
    file_name: str
    page_id: str
    variant: str
    char_edits: int
    word_edits: int
    ref_chars: int
    ref_words: int
    pred_chars: int
    exact: bool
    latency_s: float
    empty: bool
    runaway: bool

    @property
    def cer(self) -> float:
        return self.char_edits / self.ref_chars if self.ref_chars else 0.0

    @property
    def wer(self) -> float:
        return self.word_edits / self.ref_words if self.ref_words else 0.0

    @property
    def ned(self) -> float:
        longest = max(self.ref_chars, self.pred_chars)
        return 1 - self.char_edits / longest if longest else 0.0


def load_pages(bench: Path, *, limit: int | None, variants: Sequence[str]) -> list[PageCase]:
    table = pq.read_table(bench / "pages" / "metadata.parquet")
    columns = table.select(["file_name", "page_id", "variant", "text"]).to_pydict()
    cases = [
        PageCase(file_name, page_id, variant, text)
        for file_name, page_id, variant, text in zip(
            columns["file_name"],
            columns["page_id"],
            columns["variant"],
            columns["text"],
            strict=True,
        )
        if variant in variants
    ]
    if limit is not None:
        cases = cases[:limit]
    return cases


@dataclass(frozen=True)
class CropCase:
    """One benchmark crop: a single text line cut out of a page."""

    file_name: str
    text: str


def load_crops(crops: Path, *, limit: int | None) -> list[CropCase]:
    """Read `crops/metadata.csv`; the column names differ between benchmark releases."""
    with (crops / "metadata.csv").open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        names = reader.fieldnames or []
        file_column = _column(names, ("file_name", "image", "image_path", "path", "crop"))
        text_column = _column(names, ("text", "transcription", "ground_truth", "reference"))
        cases = [
            CropCase(file_name=row[file_column], text=row[text_column] or "") for row in reader
        ]
    if limit is not None:
        cases = cases[:limit]
    return cases


def _column(names: Sequence[str], candidates: Sequence[str]) -> str:
    for name in candidates:
        if name in names:
            return name
    raise SystemExit(f"metadata.csv has none of {list(candidates)}; columns are {list(names)}")


def _crop_path(crops: Path, file_name: str) -> Path:
    """`metadata.csv` stores `crops/images/x.png`; older exports store `images/x.png` or `x.png`."""
    relative = file_name.removeprefix("crops/")
    direct = crops / relative
    return direct if direct.exists() else crops / "images" / Path(relative).name


def score_page(case: PageCase, prediction: str, latency_s: float) -> PageScore:
    ref = normalize(case.text)
    pred = normalize(prediction)
    ref_len = len(ref)
    pred_len = len(pred)
    char_edits = Levenshtein.distance(pred, ref)
    ref_words = words(ref)
    word_edits = Levenshtein.distance(words(pred), ref_words)
    return PageScore(
        file_name=case.file_name,
        page_id=case.page_id,
        variant=case.variant,
        char_edits=char_edits,
        word_edits=word_edits,
        ref_chars=ref_len,
        ref_words=len(ref_words),
        pred_chars=pred_len,
        exact=pred == ref,
        latency_s=latency_s,
        empty=pred_len == 0,
        # A VLM that loops until max_tokens is a failure, not a long answer.
        runaway=pred_len > 3 * ref_len and pred_len > 1000,
    )


def summarize(scores: Sequence[PageScore]) -> dict[str, Any]:
    """Corpus-level rates (total edits / total length) plus per-page means.

    Corpus-level CER is the headline number; the benchmark's `WER` and `1-NED` are read
    next to it, and CER is what predicts how much garbage lands in the index.
    """
    ref_chars = sum(s.ref_chars for s in scores)
    ref_words = sum(s.ref_words for s in scores)
    return {
        "pages": len(scores),
        "cer": round(sum(s.char_edits for s in scores) / ref_chars, 4) if ref_chars else 0.0,
        "cer_mean": round(statistics.fmean(s.cer for s in scores), 4),
        "wer": round(sum(s.word_edits for s in scores) / ref_words, 4) if ref_words else 0.0,
        "wer_mean": round(statistics.fmean(s.wer for s in scores), 4),
        "ned_mean": round(statistics.fmean(s.ned for s in scores), 4),
        "exact": round(sum(s.exact for s in scores) / len(scores), 4),
        "empty": sum(s.empty for s in scores),
        "runaway": sum(s.runaway for s in scores),
        "latency_s_mean": round(statistics.fmean(s.latency_s for s in scores), 3),
        "pages_per_min": round(60 / statistics.fmean(s.latency_s for s in scores), 2)
        if any(s.latency_s > 0 for s in scores)
        else None,
    }


def by_variant(scores: Sequence[PageScore]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[PageScore]] = {}
    for score in scores:
        grouped.setdefault(score.variant, []).append(score)
    return {variant: summarize(grouped[variant]) for variant in VARIANTS if variant in grouped}


# --- engines ---------------------------------------------------------------


def tesseract_engine(*, psm: int = 3) -> Callable[[Path], str]:
    def recognize(image: Path) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "page"
            subprocess.run(
                ["tesseract", str(image), str(base), "-l", "rus", "--psm", str(psm)],
                check=True,
                capture_output=True,
            )
            return base.with_suffix(".txt").read_text(encoding="utf-8", errors="replace")

    return recognize


def ppocrv6_engine(rec_size: str, det_size: str, *, mkldnn: bool = True) -> Callable[[Path], str]:
    """PaddleOCR pipeline: PP-OCRv6 det + metrika-labs Cyrillic rec.

    Detection is paired the way the benchmark pairs it (medium rec -> medium det,
    tiny rec -> small det), so the page numbers stay comparable.

    Pin `paddlepaddle<3.3`: on 3.3.1 the PP-OCRv6 det graph dies in oneDNN with
    `ConvertPirAttribute2RuntimeAttribute not support`, and `enable_mkldnn=False` is a
    6x slowdown (130 s vs 22 s per page on 12 CPU cores).
    """
    from huggingface_hub import snapshot_download
    from paddleocr import PaddleOCR

    model_dir = snapshot_download(f"metrika-labs/PP-OCRv6_{rec_size}_rec_cyrillic")
    ocr = PaddleOCR(
        text_recognition_model_name=f"PP-OCRv6_{rec_size}_rec",
        text_recognition_model_dir=model_dir,
        text_detection_model_name=f"PP-OCRv6_{det_size}_det",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        enable_mkldnn=mkldnn,
    )

    def recognize(image: Path) -> str:
        result = ocr.predict(str(image))
        return "\n".join(
            text
            for page in result
            for text in page["rec_texts"]  # pyright: ignore[reportUnknownVariableType]
        )

    return recognize


def ppocrv6_rec_engine(size: str) -> Callable[[Path], str]:
    """Recognition only, no detector: the protocol the benchmark's crop table uses.

    The crop is already a line, so a detector can only help by not being there. Running
    this next to `ppocrv6-*` on the same crops splits the loss into "detector dropped the
    line" and "recogniser misread it".
    """
    from huggingface_hub import snapshot_download
    from paddleocr import TextRecognition

    model_dir = snapshot_download(f"metrika-labs/PP-OCRv6_{size}_rec_cyrillic")
    rec = TextRecognition(model_name=f"PP-OCRv6_{size}_rec", model_dir=model_dir)

    def recognize(image: Path) -> str:
        result = rec.predict(str(image))
        return "\n".join(page["rec_text"] for page in result)

    return recognize


def ppocrv6_onnx_engine(size: str) -> Callable[[Path], str]:
    """RapidOCR (ONNX Runtime) with the metrika-labs Cyrillic rec model.

    Ten times faster than the paddle CPU path on this box (6 s/page vs 60 s/page): the
    paddle 3.3 + oneDNN det graph fails, and without oneDNN the rec loop crawls.

    The published ONNX export carries no `character` metadata, so RapidOCR silently falls
    back to its default Chinese/Latin dict and "Форма" comes out as "ΦopMa". The dict has
    to be passed through the config file; `rec_keys_path` also needs CRLF stripped, or the
    decoded text carries a stray `\\r` per character.
    """
    import rapidocr_onnxruntime
    import yaml
    from huggingface_hub import snapshot_download

    model_dir = Path(snapshot_download(f"metrika-labs/PP-OCRv6_{size}_rec_cyrillic_onnx"))
    keys = Path(tempfile.mkdtemp(prefix="ppocrv6-keys-")) / "rec_keys.txt"
    keys.write_text(
        (model_dir / "rec_keys.txt").read_text(encoding="utf-8").replace("\r\n", "\n"),
        encoding="utf-8",
    )
    config = yaml.safe_load(
        (Path(rapidocr_onnxruntime.__file__).parent / "config.yaml").read_text()
    )
    config["Rec"]["model_path"] = str(model_dir / "model.onnx")
    config["Rec"]["rec_keys_path"] = str(keys)
    # RapidOCR's default 736 px side limit drops the top line of a dense A4 page and
    # squeezes word gaps shut ("УЛГАГАРИНА61,ОФ42"). 1600 keeps the line boxes and the
    # spaces; the cost is ~2x detection time.
    config["Det"]["limit_side_len"] = 1600
    config_path = keys.with_suffix(".yaml")
    config_path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")

    ocr = rapidocr_onnxruntime.RapidOCR(config_path=str(config_path))

    def recognize(image: Path) -> str:
        result, _ = ocr(str(image))
        return "\n".join(line[1] for line in (result or []))

    return recognize


def paddle_plugin_engine(*, layout: bool, tables: bool) -> Callable[[Path], str]:
    """The plugin's own `to_document`, page text in the order the plugin asserts.

    Unlike `ppocrv6-*`, this measures the whole `ocr@1` stage: layout regions, block
    types, merged paragraphs and table markup. A table is flattened the way the pipeline
    does it (`parse_tables` -> `TableData.text()`), because the markup itself is not text.

    One engine per run: model loading is seconds, a page is tens of seconds.
    """
    import anyio
    from ocrrag_core import RawDoc
    from ocrrag_lib_uocr_format import parse_tables
    from ocrrag_plugin_ocr_paddle import PaddleOcr, PaddleSettings

    engine = PaddleOcr()
    anyio.run(engine.setup, PaddleSettings(layout=layout, tables=tables), {})

    async def one_page(image: Path) -> str:
        data = await anyio.to_thread.run_sync(image.read_bytes)
        media_type = "image/png" if image.suffix.lower() == ".png" else "image/jpeg"
        raw = RawDoc(uri=image.name, data=data, media_type=media_type)
        document = await engine.to_document(raw)
        parts: list[str] = []
        for page in document.pages:
            for block in page.blocks:
                # A table block carries markup when the structure model parsed it and
                # plain text when it did not; `attach_tables` keeps the text either way,
                # so dropping the markup-less case here would score a page as empty.
                tables = parse_tables(block.text) if block.type == "table" else ()
                if tables:
                    parts.extend(table.text() for table in tables)
                elif block.text:
                    parts.append(block.text)
        return "\n".join(parts)

    return lambda image: anyio.run(one_page, image)


def _uocr_blocks(text: str) -> str:
    """`<BLOCK>type[box]<FORK>text` dialect, parsed by the plugin's own parser."""
    from ocrrag_lib_uocr_format import parser

    pages = parser.parse_pages(text, allow_missing_marker=True, tolerant=True)
    return "\n".join(block.text for page in pages for block in page.blocks)


# The checkpoint on this box (`unlimited-ocr-Q4_K_M.gguf`, 2026-10-26) emits
# `<|det|>type [x0,y0,x1,y1]<|/det|>text`, not the `<BLOCK>…<FORK>` dialect that
# `plugin-ocr-unlimited` parses. Reading both keeps the run a measurement of the model
# instead of a measurement of the plugin's format expectations.
_DET_RE = re.compile(r"<\|det\|>[^<]*<\|/det\|>(?P<text>.*?)(?=<\|det\|>|\Z)", re.DOTALL)


def _uocr_det_blocks(text: str) -> str:
    if "<|det|>" not in text:
        return _uocr_blocks(text)
    return "\n".join(match["text"].strip() for match in _DET_RE.finditer(text))


def _unlimited_raw(base_url: str, image: Path, max_tokens: int) -> str:
    """One page through the llama.cpp OpenAI-compatible endpoint.

    The request mirrors `plugin-ocr-unlimited` byte for byte, because the checkpoint is
    trained on this exact order: `<PAGE>` *before* the image, prompt tail after. The model
    card is blunt about it - "Image first produces garbage".

    `no_repeat_ngram_size` is sent but only honoured by a server built with
    `llama.cpp-patch/no-repeat-ngram.patch`; mainline llama.cpp ignores the field and the
    model then loops on dense tables until `max_tokens`.
    """
    import httpx

    payload = base64.b64encode(image.read_bytes()).decode()
    body = {
        "model": "unlimited-ocr2",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "<PAGE>"},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{payload}"},
                    },
                    {"type": "text", "text": "Multi page parsing."},
                ],
            }
        ],
        "temperature": 0.0,
        "top_k": 1,
        "max_tokens": max_tokens,
        # Without this the server replays the previous page's KV prefix and the decoder
        # drifts into the neighbouring page.
        "cache_prompt": False,
        "skip_special_tokens": False,
        "no_repeat_ngram_size": 24,
        "no_repeat_ngram_window": 1024,
    }
    with httpx.Client(base_url=base_url, timeout=900) as client:
        response = client.post("/v1/chat/completions", json=body)
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]


def unlimited_engine(
    *,
    base_url: str,
    max_tokens: int = 4096,
    parse: Callable[[str], str] = _uocr_blocks,
) -> Callable[[Path], str]:
    """Unlimited-OCR-2 over the llama.cpp API, decoded by the plugin's parser."""

    def recognize(image: Path) -> str:
        return parse(_unlimited_raw(base_url, image, max_tokens))

    return recognize


def unlimited_det_engine(*, base_url: str, max_tokens: int = 4096) -> Callable[[Path], str]:
    """Same model and endpoint, but tolerant to the `<|det|>` checkpoint dialect."""

    def recognize(image: Path) -> str:
        return _uocr_det_blocks(_unlimited_raw(base_url, image, max_tokens))

    return recognize


ENGINES: dict[str, Callable[[], Callable[[Path], str]]] = {
    "tesseract": tesseract_engine,
    # Crops are single lines: psm 3 is a page-layout mode and finds nothing to segment.
    "tesseract-lines": lambda: tesseract_engine(psm=7),
    "ppocrv6-medium": lambda: ppocrv6_engine("medium", "medium"),
    "ppocrv6-tiny": lambda: ppocrv6_engine("tiny", "small"),
    "ppocrv6-medium-rec": lambda: ppocrv6_rec_engine("medium"),
    "ppocrv6-tiny-rec": lambda: ppocrv6_rec_engine("tiny"),
    "ppocrv6-medium-onnx": lambda: ppocrv6_onnx_engine("medium"),
    "ppocrv6-tiny-onnx": lambda: ppocrv6_onnx_engine("tiny"),
    # The plugin end to end: layout regions, typed blocks, tables. `-lines` is the same
    # engine with structure off, so the pair isolates what layout costs and buys.
    "paddle-plugin": lambda: paddle_plugin_engine(layout=True, tables=True),
    "paddle-plugin-lines": lambda: paddle_plugin_engine(layout=False, tables=False),
    "unlimited": lambda: unlimited_engine(base_url="http://127.0.0.1:8099"),
    "unlimited-det": lambda: unlimited_det_engine(base_url="http://127.0.0.1:8099"),
}


# --- run / report ----------------------------------------------------------


def run(engine: str, bench: Path, out: Path, limit: int | None, variants: Sequence[str]) -> None:
    recognize = ENGINES[engine]()
    cases = load_pages(bench, limit=limit, variants=variants)
    LOGGER.info("engine=%s pages=%d", engine, len(cases))
    scores: list[PageScore] = []
    started = time.monotonic()
    for number, case in enumerate(cases, start=1):
        image = bench / "pages" / case.file_name
        page_started = time.monotonic()
        try:
            prediction = recognize(image)
        except Exception as error:  # a broken page must not kill the run
            LOGGER.warning("page %s failed: %s", case.file_name, error)
            prediction = ""
        elapsed = time.monotonic() - page_started
        score = score_page(case, prediction, elapsed)
        scores.append(score)
        if number % 10 == 0 or number == len(cases):
            LOGGER.info(
                "%d/%d cer=%.3f wer=%.3f %.1fs/page",
                number,
                len(cases),
                score.cer,
                score.wer,
                elapsed,
            )
    report = {
        "engine": engine,
        "bench": str(bench),
        "variants": list(variants),
        "summary": summarize(scores),
        "by_variant": by_variant(scores),
        "wall_s": round(time.monotonic() - started, 1),
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        "pages": [
            {
                "file_name": s.file_name,
                "page_id": s.page_id,
                "variant": s.variant,
                "cer": round(s.cer, 4),
                "wer": round(s.wer, 4),
                "ned": round(s.ned, 4),
                "exact": s.exact,
                "ref_chars": s.ref_chars,
                "pred_chars": s.pred_chars,
                "latency_s": round(s.latency_s, 3),
                "empty": s.empty,
                "runaway": s.runaway,
            }
            for s in scores
        ],
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print_table([report])


def run_crops(engine: str, crops: Path, out: Path, limit: int | None) -> None:
    """Score every crop on its own: detection on one line is trivial, so CER here is rec.

    Comparing this number with the page run separates the two losses: a gap means the
    detector dropped or merged lines, equality means the recogniser is the bottleneck.
    """
    recognize = ENGINES[engine]()
    cases = load_crops(crops, limit=limit)
    LOGGER.info("engine=%s crops=%d", engine, len(cases))
    scores: list[PageScore] = []
    line_counts: Counter[str] = Counter()
    started = time.monotonic()
    for number, case in enumerate(cases, start=1):
        image = _crop_path(crops, case.file_name)
        crop_started = time.monotonic()
        try:
            prediction = recognize(image)
        except Exception as error:  # a broken crop must not kill the run
            LOGGER.warning("crop %s failed: %s", case.file_name, error)
            prediction = ""
        elapsed = time.monotonic() - crop_started
        score = score_page(
            PageCase(case.file_name, case.file_name, "crops", case.text), prediction, elapsed
        )
        scores.append(score)
        lines = len([line for line in prediction.splitlines() if line.strip()])
        line_counts["none" if lines == 0 else "one" if lines == 1 else "many"] += 1
        if number % 200 == 0 or number == len(cases):
            LOGGER.info(
                "%d/%d cer=%.3f wer=%.3f %.3fs/crop",
                number,
                len(cases),
                score.cer,
                score.wer,
                elapsed,
            )
    report = {
        "engine": engine,
        "kind": "crops",
        "crops_dir": str(crops),
        "summary": summarize(scores),
        "line_counts": dict(line_counts),
        "wall_s": round(time.monotonic() - started, 1),
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        "crops": [
            {
                "file_name": s.file_name,
                "cer": round(s.cer, 4),
                "wer": round(s.wer, 4),
                "ned": round(s.ned, 4),
                "exact": s.exact,
                "ref_chars": s.ref_chars,
                "pred_chars": s.pred_chars,
                "latency_s": round(s.latency_s, 3),
                "empty": s.empty,
                "runaway": s.runaway,
            }
            for s in scores
        ],
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print_table([report])
    print()
    print("lines per crop:", report["line_counts"])


def print_table(reports: Sequence[dict[str, Any]]) -> None:
    header = (
        f"{'engine':<18} {'CER':>7} {'WER':>7} {'1-NED':>7} {'exact':>7} {'p/min':>7} {'empty':>6}"
    )
    print(header)
    print("-" * len(header))
    for report in reports:
        summary = report["summary"]
        print(
            f"{report['engine']:<18} {summary['cer']:>7.3f} {summary['wer']:>7.3f} "
            f"{summary['ned_mean']:>7.3f} {summary['exact']:>7.3f} "
            f"{summary['pages_per_min'] or 0:>7.1f} {summary['empty']:>6}"
        )


def compare(paths: Sequence[Path]) -> None:
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    print_table(reports)
    variants = [v for v in VARIANTS if any(v in r["by_variant"] for r in reports)]
    if not variants:
        return
    print()
    header = "variant " + " ".join(f"{r['engine']:>18}" for r in reports)
    print(header)
    print("-" * len(header))
    for variant in variants:
        cells = []
        for report in reports:
            summary = report["by_variant"].get(variant)
            cells.append(f"{summary['cer']:>18.3f}" if summary else f"{'-':>18}")
        print(f"{variant:<8}" + " ".join(cells))


def main(argv: Sequence[str] | None = None) -> int:
    parser_ = argparse.ArgumentParser(prog="ocr_quality", description=__doc__)
    parser_.add_argument("--engine", choices=sorted(ENGINES))
    parser_.add_argument("--bench", type=Path, help="каталог датасета ru-ocr-benchmark-hard")
    parser_.add_argument("--out", type=Path, help="куда писать JSON-отчёт")
    parser_.add_argument("--limit", type=int, default=None)
    parser_.add_argument("--variants", default=",".join(VARIANTS))
    parser_.add_argument("--crops", type=Path, help="каталог crops/ (images/ + metadata.csv)")
    parser_.add_argument("--crops-limit", type=int, default=None)
    parser_.add_argument("--compare", nargs="+", type=Path, metavar="JSON")
    args = parser_.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.compare:
        compare(args.compare)
        return 0
    if not (args.engine and args.out):
        parser_.error("--engine и --out обязательны без --compare")
    if args.crops:
        run_crops(args.engine, args.crops, args.out, args.crops_limit)
        return 0
    if not args.bench:
        parser_.error("--bench обязателен без --crops и --compare")
    run(args.engine, args.bench, args.out, args.limit, args.variants.split(","))
    return 0


if __name__ == "__main__":
    sys.exit(main())
