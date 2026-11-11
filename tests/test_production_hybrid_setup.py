"""Exercise production hybrid sub-settings without models, database or network."""

from pathlib import Path

import pytest
import yaml
from ocrrag_core import Capabilities, Document, RawDoc
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings
from ocrrag_plugin_ocr_paddle.settings import PaddleSettings
from ocrrag_plugin_ocr_unlimited.settings import UnlimitedSettings
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[1]


class _PaddleStub:
    name = "paddle"
    protocol_version = "ocr@2"
    settings_model = PaddleSettings
    capabilities = Capabilities()
    config: BaseModel | None = None

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self.config = config

    async def to_document(self, raw: RawDoc) -> Document:
        raise NotImplementedError

    async def aclose(self) -> None:
        pass


class _UnlimitedStub(_PaddleStub):
    name = "unlimited"
    settings_model = UnlimitedSettings


@pytest.mark.asyncio
async def test_production_hybrid_setup_passes_key_only_to_supported_engine() -> None:
    pipeline = yaml.safe_load(
        (ROOT / "configs/pipeline/production.yaml.example").read_text(encoding="utf-8")
    )
    config = next(stage["config"] for stage in pipeline["stages"] if stage["port"] == "ocr")
    fast, vlm = _PaddleStub(), _UnlimitedStub()
    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings.model_validate(config), PluginDeps())
    assert isinstance(fast.config, PaddleSettings)
    assert isinstance(vlm.config, UnlimitedSettings)
    assert vlm.config.api_key == config["api_key"]
    await engine.aclose()


@pytest.mark.asyncio
async def test_shared_key_is_applied_to_both_keyed_engines_and_can_be_overridden() -> None:
    fast, vlm = _UnlimitedStub(), _UnlimitedStub()
    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(
        HybridSettings(api_key="shared", vlm_settings={"api_key": "explicit"}), PluginDeps()
    )
    assert isinstance(fast.config, UnlimitedSettings)
    assert isinstance(vlm.config, UnlimitedSettings)
    assert fast.config.api_key == "shared"
    assert vlm.config.api_key == "explicit"
    await engine.aclose()


@pytest.mark.asyncio
async def test_explicit_invalid_sub_engine_settings_still_fail_validation() -> None:
    from pydantic import ValidationError

    engine = HybridOcr(fast_engine=_PaddleStub(), vlm_engine=_UnlimitedStub())
    with pytest.raises(ValidationError):
        await engine.setup(
            HybridSettings(api_key="shared", fast_settings={"not_an_option": True}), PluginDeps()
        )


@pytest.mark.asyncio
async def test_missing_paddle_can_fall_back_to_keyed_vlm() -> None:
    from ocrrag_core import ConfigError

    class MissingPaddle(_PaddleStub):
        async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
            raise ConfigError("Paddle unavailable")

    vlm = _UnlimitedStub()
    engine = HybridOcr(fast_engine=MissingPaddle(), vlm_engine=vlm)
    await engine.setup(HybridSettings(api_key="shared"), PluginDeps())
    assert engine.fast_engine is None
    assert engine.vlm_engine is vlm
    assert isinstance(vlm.config, UnlimitedSettings)
    assert vlm.config.api_key == "shared"
    await engine.aclose()
