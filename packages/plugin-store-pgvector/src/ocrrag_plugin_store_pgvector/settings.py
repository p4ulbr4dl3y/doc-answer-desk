"""Settings for the pgvector store plugin.

Config arrives through `setup()`: no env vars, no module-level singletons.
"""

from __future__ import annotations

import os
import re
from typing import Final

from ocrrag_core.types import Spec
from pydantic import Field, field_validator, model_validator

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,39}$")

# Local compose only (packages/plugin-store-pgvector/docker-compose.yml). Real deployments
# pass their own dsn; the default never leaves this machine.
LOCAL_DSN = "postgresql://ocrrag_store:ocrrag@127.0.0.1:55432/ocrrag"

# Knobs a spec must state: each one moves recall or precision, so the value that was
# measured has to be visible in the pipeline spec.
_REQUIRED_QUALITY_KNOBS: Final[dict[str, str]] = {
    "hnsw_ef_search": "a quality parameter, the HNSW search width",
    "bm25_k1": "a quality parameter, the BM25 term-frequency saturation",
    "bm25_b": "a quality parameter, the BM25 document-length normalisation",
}


class PgVectorSettings(Spec):
    """`dim` is mandatory: an HNSW index needs a fixed vector width.

    `hnsw_ef_search`, `bm25_k1` and `bm25_b` are mandatory too: each of them trades recall
    against latency or precision, so the value belongs to the spec that was measured, not
    to this plugin. A plugin default would let a deployment change its own quality by
    upgrading the package.
    """

    dsn: str = LOCAL_DSN
    dim: int = Field(ge=1, le=16000)
    pool_size: int = Field(default=5, ge=1, le=100)
    # HNSW search width: the recall/latency knob of the dense read.
    hnsw_ef_search: int = Field(ge=1, le=1000)
    # BM25 defaults from the paper/Elasticsearch; `k1` saturates term frequency, `b` how much
    # document length normalizes it. Not tuned on the golden set: dev has 50 questions.
    # Both are mandatory in the spec because that is a decision about quality, not a
    # constant of the plugin: the number that was measured must be readable in git.
    bm25_k1: float = Field(gt=0.0, le=10.0)
    bm25_b: float = Field(ge=0.0, le=1.0)
    table: str = "chunks"

    @model_validator(mode="before")
    @classmethod
    def _name_missing_quality_knobs(cls, value: object) -> object:
        """Say which knob is missing and why, instead of pydantic's bare "Field required"."""
        if not isinstance(value, dict):
            return value
        for name, hint in _REQUIRED_QUALITY_KNOBS.items():
            if name not in value:
                raise ValueError(f"{name} is required: {hint}, state it in the spec")
        return value

    @model_validator(mode="before")
    @classmethod
    def _dsn_from_environment(cls, value: object) -> object:
        """The per-service store credential comes from env, not the pipeline spec."""
        dsn = os.environ.get("OCRAG_STORE_DSN", "").strip()
        if dsn and isinstance(value, dict):
            return {**value, "dsn": dsn}
        return value

    @field_validator("table")
    @classmethod
    def _check_table(cls, value: str) -> str:
        """Table name goes into DDL as an identifier: keep it boring and safe."""
        if not _IDENT_RE.match(value):
            raise ValueError(
                f"table {value!r} must match {_IDENT_RE.pattern} (lowercase identifier)"
            )
        return value
