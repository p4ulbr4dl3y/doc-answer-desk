"""Deterministic lexical embedder for the CI smoke run: no model, no server, no network.

It is not a quality model. It hashes word tokens into a fixed-width vector, so a span query
shares dimensions with the chunk it came from and recall@k is a real signal about the
harness instead of noise from random vectors. Conformance-tested like any other embedder.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence

from ocrrag_core import (
    Capabilities,
    Embedding,
    EmbedKind,
    EmbedOptions,
    Hit,
    RerankOptions,
    Spec,
)
from ocrrag_core.ports import PluginDeps
from pydantic import BaseModel

DIM = 256
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


class SmokeSettings(Spec):
    """No knobs: the smoke embedder exists to be the same on every machine."""


class SmokeEmbedder:
    name = "smoke"
    protocol_version = "embedder@2"
    # Declared against the port: protocol metadata is invariant, so a narrower
    # `type[SmokeSettings]` would not satisfy `Plugin`.
    settings_model: type[BaseModel] = SmokeSettings
    capabilities = Capabilities(extra={"dim": str(DIM), "context_window": "8192"})
    dim = DIM

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        del config, deps

    async def aclose(self) -> None:
        return None

    async def embed(
        self,
        texts: Sequence[str],
        opts: EmbedOptions,
        *,
        kind: EmbedKind = "document",
    ) -> list[Embedding]:
        del opts, kind  # symmetric on purpose: the smoke run measures plumbing, not asymmetry
        return [_vector(text) for text in texts]


class SmokeReranker:
    """Longest text first, and the reported score is what produced the order.

    A cache can only reproduce a reranker that sorts by the scores it returns; ordering by
    length while leaving the incoming score untouched would change after a cache round-trip.
    The tiny id-derived fraction breaks length ties the same way on every run.
    """

    name = "smoke"
    protocol_version = "reranker@2"
    settings_model: type[BaseModel] = SmokeSettings
    capabilities = Capabilities(extra={"backend": "smoke", "score": "length"})

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        del config, deps

    async def aclose(self) -> None:
        return None

    async def rerank(self, query: str, hits: Sequence[Hit], opts: RerankOptions) -> list[Hit]:
        del query
        ordered = sorted(hits, key=lambda hit: -_rerank_score(hit))[: opts.top_n]
        return [
            hit.model_copy(update={"score": _rerank_score(hit), "score_kind": "rerank"})
            for hit in ordered
        ]


def _rerank_score(hit: Hit) -> float:
    tie = int.from_bytes(hashlib.blake2b(hit.chunk.id.encode(), digest_size=8).digest()[:4])
    return float(len(hit.chunk.text)) + tie / 2**40


def _vector(text: str) -> Embedding:
    values = [0.0] * DIM
    for token in _TOKEN_RE.findall(text.lower()):
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "big") % DIM
        values[index] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(value * value for value in values))
    if norm == 0.0:
        # An empty or punctuation-only text has no lexical content; keep the vector finite.
        return tuple(values)
    return tuple(value / norm for value in values)
