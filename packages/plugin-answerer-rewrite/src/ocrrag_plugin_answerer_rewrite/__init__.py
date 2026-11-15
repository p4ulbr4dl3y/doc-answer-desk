"""Answerer plugin: single-pass reformulation with MultiSearchFn fusion."""

from ocrrag_lib_answer import DEFAULT_SYSTEM_PROMPT, default_system_prompt

from .answerer import RewriteAnswerer
from .settings import DUAL_REWRITE_SCHEMA, RewriteSettings, served_system_prompt

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "DUAL_REWRITE_SCHEMA",
    "RewriteAnswerer",
    "RewriteSettings",
    "default_system_prompt",
    "served_system_prompt",
]
