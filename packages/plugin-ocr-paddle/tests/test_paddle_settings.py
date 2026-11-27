"""Settings: the tiny pair is the default, overrides are explicit, unknown keys fail."""

from __future__ import annotations

import pytest
from ocrrag_plugin_ocr_paddle import PaddleSettings
from pydantic import ValidationError


def test_tiny_is_the_default_pair() -> None:
    settings = PaddleSettings()
    assert settings.size == "tiny"
    assert settings.resolved_det == "PP-OCRv6_small_det"
    assert settings.resolved_rec == "PP-OCRv6_tiny_rec"
    assert settings.rec_repo == "metrika-labs/PP-OCRv6_tiny_rec_cyrillic"


def test_medium_switches_both_models() -> None:
    settings = PaddleSettings(size="medium")
    assert settings.resolved_det == "PP-OCRv6_medium_det"
    assert settings.resolved_rec == "PP-OCRv6_medium_rec"
    assert settings.rec_repo == "metrika-labs/PP-OCRv6_medium_rec_cyrillic"


def test_explicit_models_win_over_the_pair() -> None:
    settings = PaddleSettings(det_model="custom_det", rec_model="custom_rec")
    assert settings.resolved_det == "custom_det"
    assert settings.resolved_rec == "custom_rec"


def test_local_snapshot_skips_the_download() -> None:
    assert PaddleSettings(rec_model_dir="/models/rec").rec_model_dir == "/models/rec"


def test_unknown_key_is_rejected() -> None:
    with pytest.raises(ValidationError):
        PaddleSettings.model_validate({"lang": "ru"})


def test_score_threshold_is_a_probability() -> None:
    with pytest.raises(ValidationError):
        PaddleSettings(rec_score_threshold=1.5)
