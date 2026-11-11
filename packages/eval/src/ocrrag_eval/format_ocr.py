"""Run the registered OCR plugin on the annotated raster format corpus."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from ocrrag_core import ConfigError, Document, RawDoc, Registry
from ocrrag_core.ports import OcrEngine, PluginDeps
from pydantic import ValidationError


async def recognize_rasters(
    corpus: Path,
    engine: OcrEngine,
    specs: list[dict],
) -> dict[str, Document]:
    """Call the actual OCR port for each annotated raster; propagate inference failures."""
    predictions: dict[str, Document] = {}
    for case in specs:
        if case.get("kind") != "raster" or "quality_reference" not in case:
            continue
        name = case["file"]
        if Path(name).name != name:
            raise ConfigError(f"invalid corpus filename: {name!r}")
        raw = RawDoc(uri=name, data=(corpus / name).read_bytes(), media_type=case["media_type"])
        predictions[name] = await engine.to_document(raw)
    if not predictions:
        raise ConfigError("no annotated raster cases for OCR")
    return predictions


async def run_raster_ocr(corpus: Path, plugin_name: str, settings: dict) -> dict[str, Document]:
    registry = Registry()
    registry.load()
    engine = cast(OcrEngine, registry.create("ocr", plugin_name))
    try:
        config = engine.settings_model.model_validate(settings)
    except ValidationError as exc:
        raise ConfigError(f"invalid OCR settings: {exc}") from exc
    try:
        await engine.setup(config, PluginDeps())
        specs = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))["cases"]
        return await recognize_rasters(corpus, engine, specs)
    finally:
        await engine.aclose()
