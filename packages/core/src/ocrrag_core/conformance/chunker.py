"""Chunker conformance: ids, ordering, page spans, determinism, size budget."""

from __future__ import annotations

from ..packing import estimate_tokens
from ..ports import Chunker
from ..types import Block, ChunkOptions, Document, Page
from .plugin import check_plugin_identity

# The budget probe is ASCII words of four characters ("abc "), so `estimate_tokens` and a
# chunker counting `chars_per_token=4` agree exactly. Cyrillic tokenizers disagree by 1.6x,
# and the contract does not name a tokenizer: the probe proves the plugin honours the
# option, not that its tokenizer matches the core's estimate on every script.
_PROBE_WORD = "abc"
_PROBE_LIMIT = 10_000


def _budget_probe(max_tokens: int) -> tuple[Document, int]:
    words = max(8, min(4 * max_tokens, _PROBE_LIMIT))
    text = " ".join([_PROBE_WORD] * words)
    doc = Document(
        id="conformance-budget",
        source="conformance",
        content_hash="0",
        pages=(Page(index=0, blocks=(Block(id="p0-b0", text=text),)),),
    )
    return doc, estimate_tokens(text)


async def check_chunker(chunker: Chunker, doc: Document, opts: ChunkOptions | None = None) -> None:
    check_plugin_identity("chunker", chunker)
    opts = opts or ChunkOptions()

    empty = doc.model_copy(update={"pages": ()})
    assert await chunker.chunk(empty, opts) == [], "empty document must yield no chunks"

    chunks = await chunker.chunk(doc, opts)
    assert chunks, "non-empty document must yield at least one chunk"

    ids = [c.id for c in chunks]
    assert len(ids) == len(set(ids)), "duplicate chunk ids"
    assert [c.order for c in chunks] == list(range(len(chunks))), "order must be 0..n-1"

    for chunk in chunks:
        assert chunk.text.strip(), f"empty chunk text: {chunk.id}"
        assert chunk.document_id == doc.id, f"chunk.document_id != document.id in {chunk.id}"
        assert chunk.block_ids, f"chunk must reference at least one block_id: {chunk.id}"
        assert 0 <= chunk.page_from <= chunk.page_to, f"bad page span in {chunk.id}"
        assert chunk.page_to < max(1, len(doc.pages)), f"page_to out of range in {chunk.id}"

    again = await chunker.chunk(doc, opts)
    assert again == chunks, (
        "chunking must be deterministic: text, page spans, block_ids and attrs must match, "
        "not only the ids"
    )

    # A chunker that ignores `max_tokens` still passes every structural check above, so
    # run a document several times the budget through the same options. The probe is
    # longer than the budget by construction, so one chunk means the option was ignored.
    budget = max(1, opts.max_tokens)
    probe_opts = ChunkOptions(max_tokens=budget, overlap=0, min_tokens=0)
    probe_doc, probe_tokens = _budget_probe(budget)
    probe_chunks = await chunker.chunk(probe_doc, probe_opts)
    assert probe_chunks, "non-empty document must yield at least one chunk"
    for chunk in probe_chunks:
        tokens = estimate_tokens(chunk.text)
        assert tokens <= budget, (
            f"chunk {chunk.id} has ~{tokens} tokens, budget is {budget}: "
            "the chunker ignored ChunkOptions.max_tokens"
        )
    if probe_tokens > budget:
        assert len(probe_chunks) > 1, (
            f"a {probe_tokens}-token document exceeds the {budget}-token budget: "
            "the chunker must split it into more than one chunk"
        )
