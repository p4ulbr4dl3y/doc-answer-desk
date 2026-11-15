"""Settings for the Hybrid OCR router plugin."""

from __future__ import annotations

from typing import Any

from ocrrag_core import Spec
from pydantic import Field, model_validator


class HybridSettings(Spec):
    """Configuration for routing between native digital extraction, fast OCR and VLM OCR.

    Every threshold a routing decision compares against lives here, not in the router's
    module body: a spec shows what the router was allowed to decide on, and a reader can
    tell a policy change from a code change. Values are the shipped decisions.
    """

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
    # Text layer health: broken `/ToUnicode`, PUA mojibake or a layer without word gaps.
    max_garbled_ratio: float = Field(0.04, ge=0, le=1)
    min_layer_words: int = Field(2, ge=0)
    min_avg_word_length: float = Field(1.5, gt=0)
    max_avg_word_length: float = Field(30.0, gt=0)
    min_alnum_share: float = Field(0.4, ge=0, le=1)
    # Native layout trust: text lost by grouping, or a page rotated into vertical strips.
    min_layer_ratio: float = Field(0.9, ge=0, le=1)
    min_vertical_chars: int = Field(12, ge=0)
    vertical_aspect_ratio: float = Field(1.5, gt=0)
    max_vertical_share: float = Field(0.5, ge=0, le=1)
    # Layout-driven escalation, decided per page: tables and multi-column gutters.
    min_column_blocks: int = Field(4, ge=1)
    column_margin_ratio: float = Field(0.05, ge=0, le=0.5)
    min_column_y_overlap: float = Field(5.0, ge=0)
    min_column_overlaps: int = Field(2, ge=1)
    min_tab_numeric_rows: int = Field(2, ge=1)
    adaptive_dpi: bool = True
    # Ramp of `adaptive_dpi`: compact pages (receipts, A5) at the top, A4 and larger at base.
    adaptive_dpi_compact_pt: float = Field(280.0, gt=0)
    adaptive_dpi_full_pt: float = Field(540.0, gt=0)
    check_completeness: bool = True
    min_raster_area_fraction: float = Field(0.1, gt=0, le=1)
    max_uncovered_ink_fraction: float = Field(0.35, ge=0, le=1)
    # Fewer strokes than this is no evidence either way, not a clean page.
    min_coverage_ink_pixels: int = Field(32, ge=0)
    # Shared default only for sub-engines declaring api_key; per-engine values win.
    api_key: str = ""

    @model_validator(mode="after")
    def _ordered_bounds(self) -> HybridSettings:
        """Reject ranges that would make a threshold meaningless instead of guessing one."""
        if self.min_avg_word_length >= self.max_avg_word_length:
            raise ValueError("min_avg_word_length must be below max_avg_word_length")
        if self.adaptive_dpi_compact_pt >= self.adaptive_dpi_full_pt:
            raise ValueError("adaptive_dpi_compact_pt must be below adaptive_dpi_full_pt")
        return self
