"""Eval and replay infrastructure.

`replay` turns recorded OCR output back into typed documents, so a pipeline can be
exercised end to end without a model, a GPU or a PDF. `datasets` (later) owns the
golden sets; `metrics` (later) the scoring.
"""

from __future__ import annotations

from .corpus import CorpusDoc, load_corpus
from .replay import REPLAY_MEDIA_TYPE, ReplayOcr, ReplaySettings

__all__ = [
    "REPLAY_MEDIA_TYPE",
    "CorpusDoc",
    "ReplayOcr",
    "ReplaySettings",
    "load_corpus",
]
