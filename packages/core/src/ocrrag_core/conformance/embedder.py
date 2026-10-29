"""Embedder conformance: shape, dim, determinism, both kinds, finiteness."""

from __future__ import annotations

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

    per_kind: dict[EmbedKind, list[tuple[float, ...]]] = {}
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

        again = await embedder.embed(list(texts), opts, kind=kind)
        assert again == vectors, f"kind={kind}: embedding must be deterministic for same input"

        empty = await embedder.embed([], opts, kind=kind)
        assert empty == [], f"kind={kind}: empty input must yield empty output"

        per_kind[kind] = vectors

    dims = {len(vec) for vectors in per_kind.values() for vec in vectors}
    assert dims == {embedder.dim}, f"both kinds must return dim={embedder.dim}, got {dims}"
