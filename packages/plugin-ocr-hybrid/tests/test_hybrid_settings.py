"""Tests for Hybrid OCR settings."""

from __future__ import annotations

import pytest
from ocrrag_plugin_ocr_hybrid import HybridSettings
from pydantic import ValidationError


def test_hybrid_settings_defaults():
    settings = HybridSettings()
    assert settings.digital_extraction is True
    assert settings.min_digital_chars == 50
    assert settings.fast_engine_name == "paddle"
    assert settings.vlm_engine_name == "unlimited"
    assert settings.fast_settings == {}
    assert settings.vlm_settings == {}
    assert settings.vlm_for_tables is True


def test_hybrid_settings_custom():
    settings = HybridSettings(
        digital_extraction=False,
        min_digital_chars=100,
        fast_engine_name="custom_fast",
        vlm_engine_name="custom_vlm",
        fast_settings={"dpi": 300},
        vlm_settings={"pages_per_request": 2},
        vlm_for_tables=False,
    )
    assert settings.digital_extraction is False
    assert settings.min_digital_chars == 100
    assert settings.fast_engine_name == "custom_fast"
    assert settings.vlm_engine_name == "custom_vlm"
    assert settings.fast_settings == {"dpi": 300}
    assert settings.vlm_settings == {"pages_per_request": 2}
    assert settings.vlm_for_tables is False


def test_hybrid_settings_forbids_negative_chars():
    with pytest.raises(ValidationError):
        HybridSettings(min_digital_chars=-1)


def test_hybrid_settings_forbids_extra_fields():
    with pytest.raises(ValidationError):
        HybridSettings(extra_field="invalid")


def test_routing_thresholds_default_to_the_shipped_decisions():
    settings = HybridSettings()
    assert settings.max_garbled_ratio == 0.04
    assert settings.min_layer_words == 2
    assert settings.min_avg_word_length == 1.5
    assert settings.max_avg_word_length == 30.0
    assert settings.min_alnum_share == 0.4
    assert settings.min_layer_ratio == 0.9
    assert settings.min_vertical_chars == 12
    assert settings.vertical_aspect_ratio == 1.5
    assert settings.max_vertical_share == 0.5
    assert settings.min_column_blocks == 4
    assert settings.column_margin_ratio == 0.05
    assert settings.min_column_y_overlap == 5.0
    assert settings.min_column_overlaps == 2
    assert settings.min_tab_numeric_rows == 2
    assert settings.adaptive_dpi_compact_pt == 280.0
    assert settings.adaptive_dpi_full_pt == 540.0
    assert settings.min_coverage_ink_pixels == 32


def test_ordered_bounds_reject_a_meaningless_range():
    with pytest.raises(ValidationError, match="min_avg_word_length"):
        HybridSettings(min_avg_word_length=40.0, max_avg_word_length=30.0)
    with pytest.raises(ValidationError, match="adaptive_dpi_compact_pt"):
        HybridSettings(adaptive_dpi_compact_pt=540.0, adaptive_dpi_full_pt=280.0)
