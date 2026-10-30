"""Single-shot answerer plugin: one retrieval, one answer, no tools."""

from .answerer import PlainAnswerer
from .settings import DEFAULT_SYSTEM_PROMPT, PlainSettings

__all__ = ["DEFAULT_SYSTEM_PROMPT", "PlainAnswerer", "PlainSettings"]
