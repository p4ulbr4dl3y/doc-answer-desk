"""Embedder conformance: shape, dim, determinism, finiteness."""

from __future__ import annotations

from collections.abc import Sequence

from ..ports import Embedder
from ..types import EmbedOptions
from .plugin import check_plugin_identity


async def check_embedder(
    embedder: Embedder,
    texts: Sequence[str] = ("hello world", "привет мир", "a" * 4000),
    *,
    opts: EmbedOptions | None = None,
) -> None:
    check_plugin_identity("embedder", embedder)
    opts = opts or EmbedOptions()
    assert isinstance(embedder.dim, int), "dim must be an int"
    assert embedder.dim > 0, "dim must be positive"

    vectors = await embedder.embed(list(texts), opts)
    assert len(vectors) == len(texts), f"got {len(vectors)} vectors for {len(texts)} texts"

    for vec in vectors:
        assert len(vec) == embedder.dim, f"vector dim {len(vec)} != declared {embedder.dim}"
        assert all(v == v and abs(v) != float("inf") for v in vec), "vector has NaN/Inf"

    again = await embedder.embed(list(texts), opts)
    assert again == vectors, "embedding must be deterministic for the same input"

    empty = await embedder.embed([], opts)
    assert empty == [], "empty input must yield empty output"
