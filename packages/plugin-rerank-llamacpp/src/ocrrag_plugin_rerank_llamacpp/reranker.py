"""Cross-encoder reranker over a local `llama-server --rerank` (GGUF, no torch).

The server scores a (query, document) pair with one CLS logit: higher means more relevant.
The plugin does not reinterpret that scale - it stays a logit and is marked
`score_kind="rerank"`, because scores from different stages are not comparable.

Ordering is decided here, not by the server: sorting locally keeps ties in the order the
hits arrived, so two runs over the same input return the same ranking.

Error policy: transport failures and 5xx/408/425/429 bubble up as `TransientError`
(the core retries with backoff); a 4xx, a malformed body or a ubatch overflow is
`PermanentError` - retrying a server flag problem only burns the deadline.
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
    Hit,
    PermanentError,
    RerankOptions,
    TransientError,
)
from ocrrag_core.ports import PluginDeps
from pydantic import BaseModel

from .settings import LlamaCppRerankSettings

# Enough to hide one request's round trip while a local server is still the bottleneck.
_MAX_INFLIGHT = 4

log = logging.getLogger(__name__)

RERANK_PATH = "/v1/rerank"
SCORE_KEYS: tuple[str, ...] = ("relevance_score", "score")
RETRYABLE_STATUS: frozenset[int] = frozenset({408, 425, 429})
UBATCH_HINT = "too large to process"
RERANK_SCORE_KIND = "rerank"


class LlamaCppReranker:
    """Batch cross-encoder scores from an OpenAI-compatible rerank endpoint."""

    name = "llamacpp"
    protocol_version = "reranker@2"
    settings_model = LlamaCppRerankSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        max_batch=8,
        extra={
            "backend": "llama.cpp",
            "model": "ru-reranker-edge-150m",
            "context_window": "8192",
            "score": "cls-logit",
        },
    )

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        # `transport` is the test seam: httpx.MockTransport in unit tests, None in production.
        self._settings = LlamaCppRerankSettings()
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self._settings = LlamaCppRerankSettings.model_validate(config)
        headers = {"Content-Type": "application/json"}
        if self._settings.api_key:
            headers["Authorization"] = f"Bearer {self._settings.api_key}"
        self._client = httpx.AsyncClient(
            base_url=self._settings.base_url,
            timeout=self._settings.timeout_s,
            headers=headers,
            # llama-server answers the first rerank on a keep-alive socket and then leaves
            # the second one hanging until the client times out. Fresh socket per request
            # costs a TCP handshake, not a lost chunk.
            limits=httpx.Limits(max_keepalive_connections=0),
            transport=self._transport,
        )

    async def aclose(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    async def rerank(self, query: str, hits: Sequence[Hit], opts: RerankOptions) -> list[Hit]:
        items = list(hits)
        if not items or opts.top_n <= 0:
            return []
        client = self._client
        if client is None:
            raise PermanentError(f"{self.name}: rerank() called before setup()")

        size = max(1, self._settings.batch)
        batches = [items[start : start + size] for start in range(0, len(items), size)]

        # One round trip per batch adds up on a large pool; overlap them (PERF-08).
        # The semaphore bounds in-flight requests and `gather` keeps batch order, so
        # the tie-breaking index stays the position the hit arrived at.
        semaphore = asyncio.Semaphore(_MAX_INFLIGHT)

        async def run(batch: Sequence[Hit]) -> list[float]:
            async with semaphore:
                return await self._score_batch(client, query, [item.chunk.text for item in batch])

        results = await asyncio.gather(*(run(batch) for batch in batches))
        scored: list[tuple[float, int, Hit]] = []
        for start, batch, scores in zip(range(0, len(items), size), batches, results, strict=True):
            for offset, score in enumerate(scores):
                scored.append((score, start + offset, batch[offset]))

        # `index` breaks ties, so equal scores keep the order the hits arrived in.
        scored.sort(key=lambda entry: (-entry[0], entry[1]))
        return [self._reranked(score, hit) for score, _, hit in scored[: opts.top_n]]

    # --- internals ---------------------------------------------------------

    def _reranked(self, score: float, hit: Hit) -> Hit:
        # `source` is the document uri the store attached: a reranker changes the score,
        # not where the chunk came from. Overwriting it with the plugin name made every
        # citation point at `llamacpp:<model>` instead of the document.
        return hit.model_copy(
            update={
                "score": score,
                "score_kind": RERANK_SCORE_KIND,
            }
        )

    async def _score_batch(
        self, client: httpx.AsyncClient, query: str, documents: Sequence[str]
    ) -> list[float]:
        try:
            response = await client.post(
                RERANK_PATH, json={"query": query, "documents": list(documents)}
            )
        except httpx.TransportError as exc:
            raise TransientError(f"{self.name}: rerank transport error: {exc}") from exc
        except httpx.HTTPError as exc:
            raise PermanentError(f"{self.name}: rerank request failed: {exc}") from exc

        status = response.status_code
        if status >= 500 or status in RETRYABLE_STATUS:
            if UBATCH_HINT in response.text:
                # Plain 5xx, but the fix is a server flag, not a retry: name it.
                raise PermanentError(
                    f"{self.name}: request does not fit the server ubatch, start llama-server"
                    f" with -b/-ub >= total tokens of one batch: {_snippet(response)}"
                )
            raise TransientError(f"{self.name}: rerank HTTP {status}: {_snippet(response)}")
        if status >= 400:
            raise PermanentError(f"{self.name}: rerank HTTP {status}: {_snippet(response)}")

        return self._parse(response, len(documents))

    def _parse(self, response: httpx.Response, expected: int) -> list[float]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise PermanentError(f"{self.name}: rerank body is not JSON") from exc
        if not isinstance(payload, dict):
            raise PermanentError(f"{self.name}: rerank body is not an object")

        results = payload.get("results")
        if not isinstance(results, list):
            raise PermanentError(f"{self.name}: rerank body has no 'results' list")
        if len(results) != expected:
            raise PermanentError(f"{self.name}: got {len(results)} scores for {expected} documents")

        scores: dict[int, float] = {}
        for item in results:
            index, score = _entry(item, expected, self.name)
            if index in scores:
                raise PermanentError(f"{self.name}: duplicate rerank index {index}")
            scores[index] = score
        return [scores[index] for index in range(expected)]


def _entry(item: Any, expected: int, plugin: str) -> tuple[int, float]:
    if not isinstance(item, dict):
        raise PermanentError(f"{plugin}: rerank result is not an object")
    index = item.get("index")
    if not isinstance(index, int) or isinstance(index, bool):
        raise PermanentError(f"{plugin}: rerank result without an integer 'index'")
    if not 0 <= index < expected:
        raise PermanentError(f"{plugin}: rerank result index {index} out of range")
    return index, _score(item, plugin)


def _score(item: dict[str, Any], plugin: str) -> float:
    for key in SCORE_KEYS:
        if key in item and item[key] is not None:
            break
    else:
        raise PermanentError(f"{plugin}: rerank result has none of {SCORE_KEYS}")
    raw = item[key]
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        raise PermanentError(f"{plugin}: rerank score {raw!r} is not a number")
    score = float(raw)
    if not math.isfinite(score):
        raise PermanentError(f"{plugin}: rerank score {score!r} is not finite")
    return score


def _snippet(response: httpx.Response) -> str:
    return response.text[:200].replace("\n", " ")


__all__ = ["RERANK_PATH", "LlamaCppReranker"]
