"""PaddleOCR behind three narrow protocols: the heavy import and weights live here.

Nothing above this module knows that paddle exists: the engine talks to protocols, tests
talk to fakes, and the `build_*` functions are the only place that pays the ~1 GB import.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

import anyio
from ocrrag_core import ConfigError, OcrFailed
from ocrrag_lib_storage import open_image

from .confidence import recognition_score
from .engine import Line, Region
from .settings import PaddleSettings

TABLE_RE = re.compile(r"<table\b[^>]*>.*?</table\s*>", re.IGNORECASE | re.DOTALL)

T = TypeVar("T")


class Worker:
    """One dedicated thread for every call into paddle, construction included.

    Paddle keeps process-wide state that does not survive being entered from a thread
    other than the one that first ran inference: with layout loaded, the first page works
    and the second call from a fresh event loop (a new thread pool) dies with
    `std::exception`. Owning the thread makes the engine independent of the caller's pool
    and of how many event loops the process opens.
    """

    def __init__(self, role: str) -> None:
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"paddle-{role}")

    def call(self, function: Callable[..., T], *args: Any) -> T:
        return self._pool.submit(function, *args).result()

    async def run(self, function: Callable[..., T], *args: Any) -> T:
        return await anyio.to_thread.run_sync(self.call, function, *args)

    def aclose(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


def build_recognizer(settings: PaddleSettings) -> PaddleRecognizer:
    """Load the text pipeline once. Called off the event loop, from `setup()`."""
    worker = Worker("rec")
    try:
        pipeline = worker.call(_load_recognizer, settings)
    except BaseException:
        worker.aclose()
        raise
    return PaddleRecognizer(pipeline, worker)


def _load_recognizer(settings: PaddleSettings) -> Any:
    _quiet_model_source()
    try:
        from paddleocr import PaddleOCR  # pyright: ignore[reportMissingImports]
    except ImportError as exc:
        raise ConfigError(
            "paddle OCR needs its optional dependencies: "
            "uv sync --package ocrrag-plugin-ocr-paddle --extra paddle"
        ) from exc

    model_dir = settings.rec_model_dir or _download(settings.rec_repo)
    try:
        return PaddleOCR(
            text_detection_model_name=settings.resolved_det,
            text_recognition_model_name=settings.resolved_rec,
            text_recognition_model_dir=model_dir,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=settings.textline_orientation,
            enable_mkldnn=settings.mkldnn,
            text_det_limit_side_len=settings.det_limit_side_len,
            text_rec_score_thresh=settings.rec_score_threshold,
        )
    except Exception as exc:
        raise ConfigError(f"cannot build the PP-OCRv6 pipeline: {exc}") from exc


def build_layout(settings: PaddleSettings) -> PaddleLayout:
    """Load `PP-DocLayoutV3`: regions, classes and reading order in one pass."""
    worker = Worker("layout")
    try:
        model = worker.call(_load_layout, settings)
    except BaseException:
        worker.aclose()
        raise
    return PaddleLayout(model, worker)


def _load_layout(settings: PaddleSettings) -> Any:
    _quiet_model_source()
    try:
        from paddleocr import LayoutDetection  # pyright: ignore[reportMissingImports]
    except ImportError as exc:
        raise ConfigError(
            "paddle layout needs its optional dependencies: "
            "uv sync --package ocrrag-plugin-ocr-paddle --extra paddle"
        ) from exc

    try:
        return LayoutDetection(
            model_name=settings.layout_model,
            enable_mkldnn=settings.mkldnn,
        )
    except Exception as exc:
        raise ConfigError(f"cannot build the {settings.layout_model} layout model: {exc}") from exc


def build_table_parser(settings: PaddleSettings) -> PaddleTableParser:
    """Table cells + SLANet + the same Cyrillic recogniser as page text."""
    worker = Worker("table")
    try:
        pipeline = worker.call(_load_table_parser, settings)
    except BaseException:
        worker.aclose()
        raise
    return PaddleTableParser(pipeline, worker)


def _load_table_parser(settings: PaddleSettings) -> Any:
    _quiet_model_source()
    try:
        from paddleocr import TableRecognitionPipelineV2  # pyright: ignore[reportMissingImports]
    except ImportError as exc:
        raise ConfigError(
            "paddle tables need its optional dependencies: "
            "uv sync --package ocrrag-plugin-ocr-paddle --extra paddle"
        ) from exc

    model_dir = settings.rec_model_dir or _download(settings.rec_repo)
    kwargs: dict[str, Any] = {
        "text_detection_model_name": settings.resolved_det,
        "text_recognition_model_name": settings.resolved_rec,
        "text_recognition_model_dir": model_dir,
        "use_doc_orientation_classify": False,
        "use_doc_unwarping": False,
        "enable_mkldnn": settings.mkldnn,
    }
    if settings.table_structure_model:
        kwargs["wired_table_structure_recognition_model_name"] = settings.table_structure_model
        kwargs["wireless_table_structure_recognition_model_name"] = settings.table_structure_model
    try:
        return TableRecognitionPipelineV2(**kwargs)
    except Exception as exc:
        raise ConfigError(f"cannot build the table recognition pipeline: {exc}") from exc


class PaddleRecognizer:
    """`LineRecognizer` over one loaded `PaddleOCR` pipeline, on its own thread."""

    def __init__(self, pipeline: Any, worker: Worker) -> None:
        self._pipeline = pipeline
        self._worker = worker

    async def recognize(self, png: bytes) -> Sequence[Line]:
        if self._pipeline is None:
            raise ConfigError("paddle recognizer is closed")
        # Inference is CPU-bound and holds the GIL for most of its life: the worker thread
        # keeps the event loop free without pretending paddle is async.
        return await self._worker.run(self._recognize, png)

    async def aclose(self) -> None:
        self._pipeline = None
        self._worker.aclose()

    def _recognize(self, png: bytes) -> tuple[Line, ...]:
        pipeline = self._pipeline
        if pipeline is None:
            raise ConfigError("paddle recognizer is closed")
        image = _decode(png)
        try:
            results = pipeline.predict(image)
        except Exception as exc:
            raise OcrFailed(f"paddle inference failed: {exc}") from exc
        lines: list[Line] = []
        for result in results:
            texts = result.get("rec_texts") or ()
            scores = result.get("rec_scores") or ()
            boxes = result.get("rec_boxes")
            for position, text in enumerate(texts):
                box = _box(boxes, result.get("rec_polys"), position)
                if box is None:
                    continue
                score = recognition_score(scores[position]) if position < len(scores) else 0.0
                lines.append(Line(text=str(text), bbox=box, confidence=score))
        return tuple(lines)


class PaddleLayout:
    """`LayoutAnalyzer` over `LayoutDetection`. Boxes arrive already in reading order."""

    def __init__(self, model: Any, worker: Worker) -> None:
        self._model = model
        self._worker = worker

    async def analyze(self, png: bytes) -> Sequence[Region]:
        if self._model is None:
            raise ConfigError("paddle layout model is closed")
        return await self._worker.run(self._analyze, png)

    async def aclose(self) -> None:
        model, self._model = self._model, None
        if model is not None:
            del model
        self._worker.aclose()

    def _analyze(self, png: bytes) -> tuple[Region, ...]:
        model = self._model
        if model is None:
            raise ConfigError("paddle layout model is closed")
        image = _decode(png)
        try:
            results = model.predict(image, batch_size=1, layout_nms=True)
        except Exception as exc:
            raise OcrFailed(f"paddle layout inference failed: {exc}") from exc
        regions: list[Region] = []
        for result in results:
            boxes = _payload(result).get("boxes") or ()
            for order, box in enumerate(boxes):
                coordinate = _coordinate(box)
                if coordinate is None:
                    continue
                regions.append(
                    Region(
                        kind=str(box.get("label") or "text"),
                        bbox=coordinate,
                        confidence=float(box.get("score", 1.0)),
                        order=order,
                    )
                )
        return tuple(regions)


class PaddleTableParser:
    """`TableParser` over `TableRecognitionPipelineV2`: a crop in, `<table>` markup out."""

    def __init__(self, pipeline: Any, worker: Worker) -> None:
        self._pipeline = pipeline
        self._worker = worker

    async def parse(self, png: bytes) -> str | None:
        if self._pipeline is None:
            raise ConfigError("paddle table pipeline is closed")
        return await self._worker.run(self._parse, png)

    async def aclose(self) -> None:
        self._pipeline = None
        self._worker.aclose()

    def _parse(self, png: bytes) -> str | None:
        pipeline = self._pipeline
        if pipeline is None:
            raise ConfigError("paddle table pipeline is closed")
        image = _decode(png)
        try:
            results = pipeline.predict(image)
        except Exception as exc:
            raise OcrFailed(f"paddle table inference failed: {exc}") from exc
        for result in results:
            payload = _payload(result)
            for item in payload.get("table_res_list") or ():
                html = item.get("pred_html") if isinstance(item, dict) else None
                table = _table_markup(html)
                if table:
                    return table
            html = payload.get("pred_html")
            table = _table_markup(html)
            if table:
                return table
        return None


def _quiet_model_source() -> None:
    # PaddleX probes its model host on every start and prints a connectivity banner;
    # the rec weights come from Hugging Face, so the probe is pure noise.
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")


def _download(repo: str) -> str:
    try:
        from huggingface_hub import (  # pyright: ignore[reportMissingImports]
            snapshot_download,
        )
    except ImportError as exc:
        raise ConfigError(
            "the Cyrillic rec weights are downloaded with huggingface_hub: "
            "uv sync --package ocrrag-plugin-ocr-paddle --extra paddle"
        ) from exc
    try:
        return str(snapshot_download(repo))
    except Exception as exc:
        raise ConfigError(f"cannot download {repo}: {exc}") from exc


def _decode(png: bytes) -> Any:
    """PNG -> BGR ndarray, the layout paddle expects. No numpy at import time."""
    try:
        import numpy as np  # pyright: ignore[reportMissingImports]
    except ImportError as exc:
        raise ConfigError(
            "paddle OCR needs numpy: uv sync --package ocrrag-plugin-ocr-paddle --extra paddle"
        ) from exc
    # The raster budget and the decode errors live in one place (F-10): an over-limit
    # picture is refused on its header instead of being allocated.
    image = open_image(png)
    return np.asarray(image)[..., ::-1]


def _payload(result: Any) -> dict[str, Any]:
    """A result is a dict for models and `{"res": {...}}` for some pipelines."""
    if not isinstance(result, dict):
        data = getattr(result, "json", None)
        result = data if isinstance(data, dict) else {}
    inner = result.get("res", result)
    return inner if isinstance(inner, dict) else {}


def _coordinate(box: Any) -> tuple[float, float, float, float] | None:
    """`coordinate` is x0,y0,x1,y1; a polygon is accepted as its bounding box."""
    if not isinstance(box, dict):
        return None
    coordinate = box.get("coordinate")
    if coordinate is not None and len(coordinate) >= 4:
        x0, y0, x1, y1 = (float(value) for value in coordinate[:4])
        return x0, y0, x1, y1
    points = box.get("polygon_points")
    if not points:
        return None
    xs = [float(point[0]) for point in points]
    ys = [float(point[1]) for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def _table_markup(html: Any) -> str | None:
    if not isinstance(html, str):
        return None
    tables = [match.group(0) for match in TABLE_RE.finditer(html)]
    return "\n".join(tables) if tables else None


def _box(boxes: Any, polys: Any, position: int) -> tuple[float, float, float, float] | None:
    """`rec_boxes` is x0,y0,x1,y1; older builds only ship the 4-point polygon."""
    if boxes is not None and position < len(boxes):
        x0, y0, x1, y1 = (float(value) for value in boxes[position][:4])
        return x0, y0, x1, y1
    if polys is None or position >= len(polys):
        return None
    points = [(float(point[0]), float(point[1])) for point in polys[position]]
    if not points:
        return None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)
