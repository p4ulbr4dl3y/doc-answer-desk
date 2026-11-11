"""Engine settings. Validated by the core at pipeline-build time, before any document."""

from __future__ import annotations

import re
from typing import Literal

from ocrrag_core import Spec
from pydantic import Field, field_validator, model_validator

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,39}$")


class UnlimitedSettings(Spec):
    """Knobs of the managed `llama-server` and of the rasteriser.

    `base` reads several pages per request, `gundam` re-crops a single page; both are
    properties of the checkpoint, so the mode is config, not a runtime guess.
    """

    base_url: str = "http://127.0.0.1:8099"
    mode: Literal["base", "gundam"] = "base"
    # A response whose marker counters disagree is rebuilt block by block (see parser);
    # `strict_parse` restores the old all-or-nothing rule and fails the whole page.
    strict_parse: bool = False
    # llama.cpp strips <PAGE> and returns a single page per request; >1 needs SGLang.
    pages_per_request: int = Field(1, ge=1, le=50)
    dpi: int = Field(200, ge=72, le=600)
    max_side: int = Field(2600, ge=512)
    preprocess: bool = False
    adaptive_dpi: bool = False
    truncation_retries: int = Field(1, ge=0, le=2)
    max_tokens_per_page: int = Field(8192, ge=256)
    timeout_s: float = Field(600, gt=0)
    # The model degenerates into repeated table rows without this guard; the run that
    # produced the reference corpus used exactly these numbers.
    no_repeat_ngram_size: int = Field(24, ge=0)
    no_repeat_ngram_window: int = Field(1024, ge=0)
    api_key: str = ""
    # Canonical IR cache (ADR-0008). Empty dsn keeps the cache off; when it is on,
    # `model_fp` is mandatory because no setting can identify the checkpoint itself.
    cache_dsn: str = ""
    cache_table: str = "ocr_documents"
    cache_pool_size: int = Field(2, ge=1, le=20)
    model_fp: str = ""

    @field_validator("cache_table")
    @classmethod
    def _check_cache_table(cls, value: str) -> str:
        """The table name becomes a DDL identifier: keep it boring and safe."""
        if not _IDENT_RE.match(value):
            raise ValueError(
                f"cache_table {value!r} must match {_IDENT_RE.pattern} (lowercase identifier)"
            )
        return value

    @model_validator(mode="after")
    def _cache_needs_a_checkpoint(self) -> UnlimitedSettings:
        if self.cache_dsn and not self.model_fp:
            raise ValueError(
                "cache_dsn requires model_fp: the cache key must name the checkpoint "
                "(weights + quantization + revision) that produced the IR"
            )
        return self
