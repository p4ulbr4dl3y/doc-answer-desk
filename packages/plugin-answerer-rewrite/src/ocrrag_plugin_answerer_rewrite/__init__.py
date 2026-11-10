"""Answerer plugin: single-pass reformulation with MultiSearchFn fusion."""

from .answerer import RewriteAnswerer
from .settings import (
    DEFAULT_SYSTEM_PROMPT,
    DUAL_REWRITE_SCHEMA,
    RewriteSettings,
    default_system_prompt,
    served_system_prompt,
)

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "DUAL_REWRITE_SCHEMA",
    "RewriteAnswerer",
    "RewriteSettings",
    "default_system_prompt",
    "served_system_prompt",
]
