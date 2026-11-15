"""Single-shot answerer plugin: one retrieval, one answer, no tools."""

from ocrrag_lib_answer import DEFAULT_SYSTEM_PROMPT, default_system_prompt

from .answerer import PlainAnswerer
from .settings import PlainSettings, served_system_prompt

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "PlainAnswerer",
    "PlainSettings",
    "default_system_prompt",
    "served_system_prompt",
]
