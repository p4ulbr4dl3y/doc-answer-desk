"""Single-shot answerer plugin: one retrieval, one answer, no tools."""

from .answerer import PlainAnswerer
from .settings import (
    DEFAULT_SYSTEM_PROMPT,
    PlainSettings,
    default_system_prompt,
    served_system_prompt,
)

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "PlainAnswerer",
    "PlainSettings",
    "default_system_prompt",
    "served_system_prompt",
]
