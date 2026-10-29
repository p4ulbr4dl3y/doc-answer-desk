"""Settings for the pgvector store plugin.

Config arrives through `setup()`: no env vars, no module-level singletons.
"""

from __future__ import annotations

import re

from ocrrag_core.types import Spec
from pydantic import Field, field_validator

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,39}$")

# Local compose only (packages/plugin-store-pgvector/docker-compose.yml). Real deployments
# pass their own dsn; the default never leaves this machine.
LOCAL_DSN = "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag"


class PgVectorSettings(Spec):
    """`dim` is mandatory: an HNSW index needs a fixed vector width."""

    dsn: str = LOCAL_DSN
    dim: int = Field(ge=1, le=16000)
    pool_size: int = Field(default=5, ge=1, le=100)
    hnsw_ef_search: int = Field(default=40, ge=1, le=1000)
    table: str = "chunks"

    @field_validator("table")
    @classmethod
    def _check_table(cls, value: str) -> str:
        """Table name goes into DDL as an identifier: keep it boring and safe."""
        if not _IDENT_RE.match(value):
            raise ValueError(
                f"table {value!r} must match {_IDENT_RE.pattern} (lowercase identifier)"
            )
        return value
