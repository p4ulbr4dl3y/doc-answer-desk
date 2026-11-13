"""ColBERT late-interaction reranker over an HTTP service.

The service scores a (query, document) pair with MaxSim over per-token embeddings.
This plugin never loads a model: it is a thin HTTP client, so torch stays out of the
pipeline process. Scoring and ordering happen here, not on the server, so equal
scores keep the order the hits arrived in (conformance requirement).

Error policy mirrors `plugin-rerank-llamacpp`: transport failures and 5xx/408/425/429
bubble up as `TransientError`; a 4xx, a malformed body or a wrong number of scores is
`PermanentError`.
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

from .settings import ColbertHttpRerankSettings

_MAX_INFLIGHT = 4
_SCORE_KEYS: tuple[str, ...] = ("score", "relevance_score", "maxsim")
_RETRYABLE_STATUS: frozenset[int] = frozenset({408, 425, 429})
_UBATCH_HINT = "too large to process"

log = logging.getLogger(__name__)


class ColbertHttpReranker:
    name = "colberthttp"
    protocol_version = "reranker@2"
    settings_model = ColbertHttpRerankSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        max_batch=8,
        extra={
            "backend": "colbert-http",
            "score": "maxsim",
        },
    )

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._settings = ColbertHttpRerankSettings()
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self._settings = ColbertHttpRerankSettings.model_validate(config)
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

    async def rerank(self, query: str, hits: Sequence[Hit], opts: RerankOptions) -> list[Hit]:
        items = list(hits)
        if not items or opts.top_n <= 0:
            return []
        client = self._client
        if client is None:
            raise PermanentError(f"{self.name}: rerank() called before setup()")

        size = max(1, self._settings.batch)
        batches = [items[start : start + size] for start in range(0, len(items), size)]
        semaphore = asyncio.Semaphore(_MAX_INFLIGHT)

        async def run(batch: Sequence[Hit]) -> list[float]:
            async with semaphore:
                return await self._score_batch(client, query, [item.chunk.text for item in batch])

        results = await asyncio.gather(*(run(batch) for batch in batches))
        scored: list[tuple[float, int, Hit]] = []
        for start, batch, scores in zip(range(0, len(items), size), batches, results, strict=True):
            for offset, score in enumerate(scores):
                scored.append((score, start + offset, batch[offset]))

        scored.sort(key=lambda entry: (-entry[0], entry[1]))
        return [self._reranked(score, hit) for score, _, hit in scored[: opts.top_n]]

    def _reranked(self, score: float, hit: Hit) -> Hit:
        return hit.model_copy(
            update={
                "score": score,
                "score_kind": "rerank",
            }
        )

    async def _score_batch(
        self, client: httpx.AsyncClient, query: str, documents: Sequence[str]
    ) -> list[float]:
        try:
            response = await client.post(
                self._settings.path,
                json={
                    "query": query,
                    "documents": list(documents),
                    "model": self._settings.model,
                },
            )
        except httpx.TransportError as exc:
            raise TransientError(f"{self.name}: rerank transport error: {exc}") from exc
        except httpx.HTTPError as exc:
            raise PermanentError(f"{self.name}: rerank request failed: {exc}") from exc

        status = response.status_code
        if status >= 500 or status in _RETRYABLE_STATUS:
            if _UBATCH_HINT in response.text:
                raise PermanentError(
                    f"{self.name}: request does not fit the service batch: {_snippet(response)}"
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

        scores = self._scores_from_payload(payload, expected)
        if len(scores) != expected:
            raise PermanentError(f"{self.name}: got {len(scores)} scores for {expected} documents")
        return scores

    def _scores_from_payload(self, payload: dict[str, Any], expected: int) -> list[float]:
        # OpenAI-style: {"results": [{"index": i, "score": x}, ...]}
        results = payload.get("results")
        if isinstance(results, list):
            parsed: dict[int, float] = {}
            for item in results:
                if not isinstance(item, dict):
                    raise PermanentError(f"{self.name}: rerank result is not an object")
                index = item.get("index")
                if isinstance(index, bool) or not isinstance(index, int):
                    raise PermanentError(f"{self.name}: rerank result without an integer 'index'")
                if not 0 <= index < expected:
                    raise PermanentError(f"{self.name}: rerank result index {index} out of range")
                if index in parsed:
                    raise PermanentError(f"{self.name}: duplicate rerank index {index}")
                parsed[index] = self._coerce_score(item, expected)
            if len(parsed) != len(results):
                raise PermanentError(f"{self.name}: invalid rerank result")
            return [parsed[index] for index in range(expected)]

        # Compact form: {"scores": [x0, x1, ...]}
        raw_scores = payload.get("scores")
        if isinstance(raw_scores, list):
            out: list[float] = []
            for raw in raw_scores:
                if isinstance(raw, bool) or not isinstance(raw, int | float):
                    raise PermanentError(f"{self.name}: rerank score {raw!r} is not a number")
                score = float(raw)
                if not math.isfinite(score):
                    raise PermanentError(f"{self.name}: rerank score {score!r} is not finite")
                out.append(score)
            return out

        raise PermanentError(f"{self.name}: rerank body has no 'results' or 'scores' list")

    def _coerce_score(self, item: dict[str, Any], expected: int) -> float:
        for key in _SCORE_KEYS:
            if key in item:
                break
        else:
            raise PermanentError(f"{self.name}: rerank result has none of {_SCORE_KEYS}")
        raw = item[key]
        if isinstance(raw, bool) or not isinstance(raw, int | float):
            raise PermanentError(f"{self.name}: rerank score {raw!r} is not a number")
        score = float(raw)
        if not math.isfinite(score):
            raise PermanentError(f"{self.name}: rerank score {score!r} is not finite")
        return score


def _snippet(response: httpx.Response) -> str:
    return response.text[:200].replace("\n", " ")


__all__ = ["ColbertHttpReranker"]
