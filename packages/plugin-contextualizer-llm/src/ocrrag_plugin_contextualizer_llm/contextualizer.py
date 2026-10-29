"""Contextual retrieval: a situating prefix per chunk, generated once at ingest.

A chunk such as "выручка выросла на 3%" cannot be found by a dense or lexical index until
it says which company, document and quarter it is about. This plugin asks a chat model for
that sentence and prepends it to `text`, so vectors *and* BM25 index the same enriched
string - no store-side support is needed.

The document goes into the system message and the chunk into the user message, so a server
with prefix caching pays for the document once per chunk group instead of once per chunk.

The contract is narrow (see `ports@1`): ids, order and page spans survive, `text` only grows
by a prefix. The generated context is cached by content hash, which makes a repeated ingest
of the same document deterministic and free.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping, Sequence
from typing import Any

import anyio
import httpx
from ocrrag_core import (
    Capabilities,
    Chunk,
    Document,
    PermanentError,
)
from ocrrag_core.ports import Contextualizer
from ocrrag_lib_llm import ChatClient
from pydantic import BaseModel

from .settings import ContextualizerSettings

log = logging.getLogger(__name__)

SEPARATOR = "\n\n"


class LlmContextualizer(Contextualizer):
    """Prefixes every chunk with a model-written sentence about its place in the document."""

    name = "llm"
    protocol_version = "contextualizer@1"
    settings_model = ContextualizerSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        extra={"prefix": "context", "model": "chat-completions"},
    )

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        # `transport` is the test seam: httpx.MockTransport in unit tests, None in production.
        self._settings = ContextualizerSettings()
        self._transport = transport
        self._client: ChatClient | None = None
        self._cache: dict[str, str] = {}

    async def setup(self, config: BaseModel, deps: Mapping[str, Any]) -> None:
        self._settings = ContextualizerSettings.model_validate(config)
        self._cache = {}
        self._client = ChatClient(
            self._settings.base_url,
            model=self._settings.model,
            api_key=self._settings.api_key,
            headers=self._settings.headers,
            timeout_s=self._settings.timeout_s,
            retry_attempts=self._settings.retry_attempts,
            retry_backoff_s=self._settings.retry_backoff_s,
            transport=self._transport,
        )

    async def aclose(self) -> None:
        client, self._client = self._client, None
        self._cache = {}
        if client is not None:
            await client.aclose()

    async def contextualize(self, doc: Document, chunks: Sequence[Chunk]) -> list[Chunk]:
        if not chunks:
            return []
        client = self._client
        if client is None:
            raise PermanentError(f"{self.name}: contextualize() called before setup()")

        document = _clip(doc.text, self._settings.max_doc_chars)
        enriched: dict[int, Chunk] = {}
        limiter = anyio.CapacityLimiter(self._settings.concurrency)
        try:
            async with anyio.create_task_group() as group:
                for index, chunk in enumerate(chunks):
                    group.start_soon(
                        self._enrich, client, document, chunk, index, enriched, limiter
                    )
        except BaseExceptionGroup as exc:
            # anyio wraps child failures; the core classifies plain errors, not groups.
            raise _leaf(exc) from None
        return [_present(enriched, index) for index in range(len(chunks))]

    # --- internals ---------------------------------------------------------

    async def _enrich(
        self,
        client: ChatClient,
        document: str,
        chunk: Chunk,
        index: int,
        out: dict[int, Chunk],
        limiter: anyio.CapacityLimiter,
    ) -> None:
        async with limiter:
            context = await self._context(client, document, chunk)
            out[index] = chunk.model_copy(update={"text": f"{context}{SEPARATOR}{chunk.text}"})

    async def _context(self, client: ChatClient, document: str, chunk: Chunk) -> str:
        key = _key(self._settings.model, self._settings.prompt, document, chunk)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        reply = await client.complete(
            [
                {
                    "role": "system",
                    "content": f"{self._settings.prompt}\n\nДокумент:\n{document}",
                },
                {
                    "role": "user",
                    "content": f"Фрагмент:\n{_clip(chunk.text, self._settings.max_chunk_chars)}",
                },
            ],
            temperature=self._settings.temperature,
            max_tokens=self._settings.max_tokens,
        )
        context = _clip(" ".join(reply.content.split()), self._settings.max_context_chars)
        if not context:
            raise PermanentError(f"{self.name}: model returned an empty context for {chunk.id}")

        self._cache[key] = context
        return context


def _key(model: str, prompt: str, document: str, chunk: Chunk) -> str:
    """Content-addressed: same model, prompt, document and chunk -> same prefix, no request."""
    payload = "\x00".join((model, prompt, document, chunk.id, chunk.text))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _leaf(exc: BaseExceptionGroup[BaseException]) -> BaseException:
    """Unwrap single-child groups; keep a multi-failure group as is."""
    current: BaseException = exc
    while isinstance(current, BaseExceptionGroup) and len(current.exceptions) == 1:
        current = current.exceptions[0]
    return current


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip()


def _present(out: Mapping[int, Chunk], index: int) -> Chunk:
    chunk = out.get(index)
    if chunk is None:
        raise PermanentError(f"llm: chunk {index} was not enriched")
    return chunk


__all__ = ["SEPARATOR", "LlmContextualizer"]
