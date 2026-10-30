"""Settings for the LLM contextualizer. Frozen, closed, no environment reads."""

from __future__ import annotations

from ocrrag_core import Spec
from pydantic import Field

DEFAULT_PROMPT = """Ты помогаешь поисковой системе. Тебе дан документ и фрагмент из него.
Напиши одно-два предложения контекста, которые ставят фрагмент в рамки документа: о чём
документ, какая это часть, какие сущности, период или раздел имеются в виду.
Не пересказывай фрагмент и не добавляй фактов, которых нет в документе.
Документ может быть показан вырезкой: многоточие в начале или в конце означает, что текст
продолжается. Не утверждай ничего о частях, которых не видно.
Ответ - только контекст, на языке документа, без вводных слов и без кавычек."""


class ContextualizerSettings(Spec):
    """Connection to an OpenAI-compatible `/v1/chat/completions`.

    The plugin owns the enrichment policy: what goes into the prompt, how long the prefix
    may be, how many chunks are in flight. The core only checks the chunk contract.
    """

    base_url: str = "http://127.0.0.1:8091"
    model: str = "Qwen2.5-7B-Instruct"
    headers: dict[str, str] = Field(default_factory=dict)
    api_key: str = ""
    timeout_s: float = Field(default=120.0, gt=0)
    retry_attempts: int = Field(default=2, ge=0)
    retry_backoff_s: float = Field(default=0.5, ge=0)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=256, ge=16)
    # Window of the document shown to the model when the document is longer than this.
    max_doc_chars: int = Field(default=20000, ge=1000)
    # Head of the document, so a chunk from the middle knows which document it is in.
    head_chars: int = Field(default=800, ge=0)
    max_chunk_chars: int = Field(default=4000, ge=100)
    max_context_chars: int = Field(default=400, ge=50)
    concurrency: int = Field(default=4, ge=1, le=32)
    # SQLite file for generated context; empty keeps the cache in memory only.
    cache_path: str = ""
    prompt: str = DEFAULT_PROMPT
