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
