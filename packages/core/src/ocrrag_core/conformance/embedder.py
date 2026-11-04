"""Embedder conformance: shape, dim, determinism, both kinds, finiteness, unit norm."""

from __future__ import annotations

import math
from collections.abc import Sequence

from ..ports import Embedder
from ..types import EmbedKind, EmbedOptions
from .plugin import check_plugin_identity

KINDS: tuple[EmbedKind, ...] = ("document", "query")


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

    for kind in KINDS:
        vectors = await embedder.embed(list(texts), opts, kind=kind)
        assert len(vectors) == len(texts), (
            f"kind={kind}: got {len(vectors)} vectors for {len(texts)} texts"
        )

        for vec in vectors:
            assert len(vec) == embedder.dim, (
                f"kind={kind}: vector dim {len(vec)} != declared {embedder.dim}"
            )
            assert all(v == v and abs(v) != float("inf") for v in vec), (
                f"kind={kind}: vector has NaN/Inf"
            )
            # ports@1: vectors are unit-normalised; cosine is the only supported metric.
            # An unnormalised vector silently skews every ranking in the store.
            norm = math.hypot(*vec)
            assert math.isclose(norm, 1.0, rel_tol=1e-5, abs_tol=1e-6), (
                f"kind={kind}: vector L2 norm {norm!r} != 1.0; return unit vectors"
            )

        again = await embedder.embed(list(texts), opts, kind=kind)
        assert again == vectors, f"kind={kind}: embedding must be deterministic for same input"

        empty = await embedder.embed([], opts, kind=kind)
        assert empty == [], f"kind={kind}: empty input must yield empty output"
