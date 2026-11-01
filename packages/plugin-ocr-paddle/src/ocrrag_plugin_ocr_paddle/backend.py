"""PaddleOCR behind a narrow `LineRecognizer`: the heavy import and weights live here.

Nothing above this module knows that paddle exists: the engine talks to a protocol, tests
talk to a fake, and `build_recognizer` is the only place that pays the ~1 GB import.
"""

from __future__ import annotations

import io
import os
from collections.abc import Sequence
from typing import Any

import anyio
from ocrrag_core import ConfigError, OcrFailed
from PIL import Image

from .engine import Line
from .settings import PaddleSettings


def build_recognizer(settings: PaddleSettings) -> PaddleRecognizer:
    """Load the pipeline once. Called off the event loop, from `setup()`."""
    # PaddleX probes its model host on every start and prints a connectivity banner;
    # the rec weights come from Hugging Face, so the probe is pure noise.
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    try:
        from paddleocr import PaddleOCR  # pyright: ignore[reportMissingImports]
    except ImportError as exc:
        raise ConfigError(
            "paddle OCR needs its optional dependencies: "
            "uv sync --package ocrrag-plugin-ocr-paddle --extra paddle"
        ) from exc

    model_dir = settings.rec_model_dir or _download(settings.rec_repo)
    try:
        pipeline = PaddleOCR(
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
    return PaddleRecognizer(pipeline)


class PaddleRecognizer:
    """`LineRecognizer` over one loaded `PaddleOCR` pipeline. Not thread-safe by contract."""

    def __init__(self, pipeline: Any) -> None:
        self._pipeline = pipeline

    async def recognize(self, png: bytes) -> Sequence[Line]:
        # Inference is CPU-bound and holds the GIL for most of its life: one thread hop
        # per page keeps the event loop free without pretending paddle is async.
        return await anyio.to_thread.run_sync(self._recognize, png)

    async def aclose(self) -> None:
        pipeline, self._pipeline = self._pipeline, None
        if pipeline is not None:
            # PaddleOCR has no close(); dropping the reference frees the predictor on GC.
            del pipeline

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
                score = float(scores[position]) if position < len(scores) else 1.0
                lines.append(Line(text=str(text), bbox=box, confidence=score))
        return tuple(lines)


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
    try:
        image = Image.open(io.BytesIO(png)).convert("RGB")
    except Exception as exc:
        raise OcrFailed(f"cannot decode rasterised page: {exc}") from exc
    return np.asarray(image)[..., ::-1]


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
