"""Giga-Embeddings-instruct-480M over a local `llama-server` (GGUF, no torch).

Asymmetry comes from the model card: the query carries an instruction prefix, documents
go in as they are. The core passes `kind`, the plugin owns the template.

Error policy: retryable transport problems and 5xx/429 bubble up as `TransientError`
(the core retries with backoff); a wrong shape, a wrong dim or a 4xx is `EmbedFailed`.
Never truncate a vector to fit `dim` — that hides a broken server.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Sequence
from typing import Any

import httpx
from ocrrag_core import (
    Capabilities,
    Embedding,
    EmbedFailed,
    EmbedKind,
    EmbedOptions,
    TransientError,
)
from ocrrag_core.ports import PluginDeps
from pydantic import BaseModel

from .settings import GigaSettings

# Enough to hide one request's round trip while a local server is still the bottleneck.
_MAX_INFLIGHT = 4

log = logging.getLogger(__name__)

EMBEDDINGS_PATH = "/v1/embeddings"
KINDS: frozenset[EmbedKind] = frozenset({"document", "query"})
RETRYABLE_STATUS: frozenset[int] = frozenset({408, 425, 429})
UBATCH_HINT = "too large to process"


class GigaEmbedder:
    """Mean-pooled, L2-normalised vectors from an OpenAI-compatible embeddings endpoint."""

    name = "giga"
    protocol_version = "embedder@2"
    settings_model = GigaSettings
    capabilities = Capabilities(
        extra={"dim": "1024", "context_window": "8192", "asymmetric": "true"}
    )

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        # `transport` is the test seam: httpx.MockTransport in unit tests, None in production.
        self.dim = GigaSettings().dim
        self._settings = GigaSettings()
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self._settings = GigaSettings.model_validate(config)
        self.dim = self._settings.dim
        headers = {"Content-Type": "application/json"}
        if self._settings.api_key:
            headers["Authorization"] = f"Bearer {self._settings.api_key}"
        self._client = httpx.AsyncClient(
            base_url=self._settings.base_url,
            timeout=self._settings.timeout_s,
            headers=headers,
            transport=self._transport,
        )

    async def aclose(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    async def embed(
        self,
        texts: Sequence[str],
        opts: EmbedOptions,
        *,
        kind: EmbedKind = "document",
    ) -> list[Embedding]:
        if kind not in KINDS:
            raise EmbedFailed(f"giga: unknown embedding kind {kind!r}")
        client = self._client
        if client is None:
            raise EmbedFailed("giga: embed() called before setup()")

        prepared = [self._prepare(text, kind) for text in texts]
        size = max(1, min(opts.batch, self._settings.batch))

        batches = [prepared[start : start + size] for start in range(0, len(prepared), size)]
        if len(batches) <= 1:
            return await self._embed_batch(client, batches[0]) if batches else []

        # Batches are independent requests: overlap them instead of paying one round
        # trip per batch (PERF-08). The semaphore bounds how many a server sees at
        # once; `gather` keeps the results in batch order.
        semaphore = asyncio.Semaphore(_MAX_INFLIGHT)

        async def run(batch: Sequence[str]) -> list[Embedding]:
            async with semaphore:
                return await self._embed_batch(client, batch)

        results = await asyncio.gather(*(run(batch) for batch in batches))
        return [vector for result in results for vector in result]

    # --- internals ---------------------------------------------------------

    def _prepare(self, text: str, kind: EmbedKind) -> str:
        """Query gets the instruction prefix; a document is embedded verbatim."""
        if kind == "query":
            return f"{self._settings.query_instruction}{text}"
        return text

    async def _embed_batch(
        self, client: httpx.AsyncClient, batch: Sequence[str]
    ) -> list[Embedding]:
        try:
            body: dict[str, object] = {"input": list(batch)}
            # Omitted, not sent empty: llama-server is happy either way, an MLX server is
            # not (`giga-embeddings-mlx serve` 404s on a mismatch), and the field is only
            # there for the servers that demand it.
            if self._settings.model:
                body["model"] = self._settings.model
            response = await client.post(EMBEDDINGS_PATH, json=body)
        except httpx.TransportError as exc:
            raise TransientError(f"giga: embeddings transport error: {exc}") from exc
        except httpx.HTTPError as exc:
            raise EmbedFailed(f"giga: embeddings request failed: {exc}") from exc

        status = response.status_code
        if status >= 500 or status in RETRYABLE_STATUS:
            if UBATCH_HINT in response.text:
                # Plain 5xx, but the fix is a server flag, not a retry: name it.
                raise EmbedFailed(
                    "giga: request does not fit the server ubatch, start llama-server with"
                    f" -b/-ub >= -c: {_snippet(response)}"
                )
            raise TransientError(f"giga: embeddings HTTP {status}: {_snippet(response)}")
        if status >= 400:
            raise EmbedFailed(f"giga: embeddings HTTP {status}: {_snippet(response)}")

        return self._parse(response, len(batch))

    def _parse(self, response: httpx.Response, expected: int) -> list[Embedding]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise EmbedFailed("giga: embeddings body is not JSON") from exc
        if not isinstance(payload, dict):
            raise EmbedFailed("giga: embeddings body is not an object")

        data = payload.get("data")
        if not isinstance(data, list):
            raise EmbedFailed("giga: embeddings body has no 'data' list")
        if len(data) != expected:
            raise EmbedFailed(f"giga: got {len(data)} vectors for {expected} texts")

        ordered = sorted(data, key=_index)
        return [self._vector(item) for item in ordered]

    def _vector(self, item: Any) -> Embedding:
        if not isinstance(item, dict) or not isinstance(item.get("embedding"), list):
            raise EmbedFailed("giga: embeddings item without an 'embedding' list")
        raw = item["embedding"]
        try:
            values = [float(value) for value in raw]
        except (TypeError, ValueError) as exc:
            raise EmbedFailed("giga: embeddings item has non-numeric values") from exc
        if len(values) != self.dim:
            raise EmbedFailed(f"giga: server returned dim {len(values)}, declared {self.dim}")
        return _l2(values)


def _index(item: Any) -> int:
    if isinstance(item, dict):
        index = item.get("index")
        if isinstance(index, int):
            return index
    return 0


def _l2(values: Sequence[float]) -> Embedding:
    norm = math.sqrt(math.fsum(value * value for value in values))
    if not math.isfinite(norm) or norm == 0.0:
        raise EmbedFailed("giga: server returned a zero or non-finite vector")
    return tuple(value / norm for value in values)


def _snippet(response: httpx.Response) -> str:
    return response.text[:200].replace("\n", " ")


__all__ = ["EMBEDDINGS_PATH", "GigaEmbedder"]
