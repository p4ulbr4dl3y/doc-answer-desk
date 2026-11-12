"""Settings for the Hybrid OCR router plugin."""

from __future__ import annotations

from typing import Any

from ocrrag_core import Spec
from pydantic import Field


class HybridSettings(Spec):
    """Configuration for routing between native digital extraction, fast OCR and VLM OCR."""

    digital_extraction: bool = True
    min_digital_chars: int = Field(50, ge=0)
    fast_engine_name: str = "paddle"
    vlm_engine_name: str = "unlimited"
    fast_settings: dict[str, Any] = Field(default_factory=dict)
    vlm_settings: dict[str, Any] = Field(default_factory=dict)
    vlm_for_tables: bool = True
    min_ocr_chars: int = Field(5, ge=0)
    min_ocr_confidence: float = Field(0.5, ge=0, le=1)
    min_vlm_text_ratio: float = Field(0.5, ge=0, le=1)
    # Original-first, contrast-only retry after a quality failure; at most one extra call.
    preprocess_scans: bool = False
    adaptive_dpi: bool = True
    check_completeness: bool = True
    min_raster_area_fraction: float = Field(0.1, gt=0, le=1)
    max_uncovered_ink_fraction: float = Field(0.35, ge=0, le=1)
    # Shared default only for sub-engines declaring api_key; per-engine values win.
    api_key: str = ""
