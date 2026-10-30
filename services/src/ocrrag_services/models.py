"""Shared shape of data crossing the use-case boundary."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class ServiceModel(BaseModel):
    """Frozen, closed data crossing the use-case boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)


__all__ = ["ServiceModel"]
