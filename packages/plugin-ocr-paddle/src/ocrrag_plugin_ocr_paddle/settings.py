"""Engine settings. Validated by the core at pipeline-build time, before any document."""

from __future__ import annotations

from typing import Literal

from ocrrag_core import Spec
from pydantic import Field


class PaddleSettings(Spec):
    """Which PP-OCRv6 pair to run and how to rasterise pages.

    `size` picks the pair measured in `docs/experiments/2026-11-01-ocr-ru-cpu.md`:
    `tiny` is `PP-OCRv6_small_det` + the 2.4 MB Cyrillic rec model (CER 0.088, 24 pages
    per minute), `medium` is the same det family plus the medium rec model (CER 0.148,
    4 pages per minute). Explicit `det_model`/`rec_model` override the pair without
    losing the rest of the defaults.

    The rec weights are not in the PaddleOCR zoo: they are published on Hugging Face by
    `metrika-labs`, so `rec_model_dir` (or a download at setup time) is always involved.
    """

    size: Literal["tiny", "medium"] = "tiny"
    det_model: str = ""
    rec_model: str = ""
    # Empty means "download `rec_repo` at setup time". Point it at a local snapshot to
    # run offline; the directory must match `rec_model`.
    rec_model_dir: str = ""
    dpi: int = Field(200, ge=72, le=600)
    max_side: int = Field(2600, ge=512)
    # Detector input cap. 960 and 1600 gave identical page text on the benchmark, so the
    # cheaper value is the default; raising it only helps tiny print on huge scans.
    det_limit_side_len: int = Field(960, ge=32)
    # oneDNN is the difference between 22 s and 131 s per page on 12 CPU cores.
    mkldnn: bool = True
    textline_orientation: bool = False
    # Lines below this confidence are dropped before they reach the index.
    rec_score_threshold: float = Field(0.0, ge=0.0, le=1.0)

    @property
    def resolved_det(self) -> str:
        if self.det_model:
            return self.det_model
        return f"PP-OCRv6_{'small' if self.size == 'tiny' else 'medium'}_det"

    @property
    def resolved_rec(self) -> str:
        return self.rec_model or f"PP-OCRv6_{self.size}_rec"

    @property
    def rec_repo(self) -> str:
        return f"metrika-labs/PP-OCRv6_{self.size}_rec_cyrillic"
