---
port: core
version: 1
status: frozen
---

# Contracts: ports@1

Source of truth: `packages/core/src/ocrrag_core/ports.py` + `types.py` + `conformance/`.
This page only explains; if it disagrees with the code, the code wins.

## Plugin identity (every port)

| Member | Rule |
|---|---|
| `name` | non-empty str, unique per port |
| `protocol_version` | `"<port>@N"`, N = major; a plugin implementing two ports declares one of them |
| `settings_model` | pydantic `BaseModel` subclass, `extra="forbid"`; core validates stage config with it |
| `capabilities` | `Capabilities`, validated against options **before** `setup()` |
| `setup(config, deps)` | receives validated settings + already built stages (`deps["store"]`, `deps["search"]`, ...) |
| `aclose()` | releases resources; called in reverse stage order |

Registration: entry point group `ocrrag.<port>` (name = plugin name) or `Registry.register`.

## Ports

port: connector
```python
def discover() -> AsyncIterator[SourceRef]
async def fetch(ref: SourceRef) -> RawDoc
```

port: ocr
```python
async def to_document(raw: RawDoc) -> Document
```
Rasterization and text-layer shortcuts live inside the plugin. Blocks carry optional `bbox`;
ids must be unique within a document; output must be deterministic.

port: chunker
```python
async def chunk(doc: Document, opts: ChunkOptions) -> list[Chunk]
```
`order` is 0..n-1 globally; `page_from`/`page_to` in range; empty document -> `[]`; deterministic ids.

port: contextualizer
```python
async def contextualize(doc: Document, chunks: Sequence[Chunk]) -> list[Chunk]
```
Ingest-only stage between `chunker` and `embedder`: it prepends a situating sentence to every
chunk before anything is embedded or indexed (contextual retrieval). Prepending to `text`
instead of adding a field keeps one indexable string, so vectors and BM25 see the context
without any store-side support.

The contract is narrow, and the core enforces it on every ingest (a violation is
`ContextFailed`, raised before anything is embedded):

- same `id`, `order`, `page_from`, `page_to`, `document_id`; nothing but `text` may change;
- `text` only grows by a prefix - the old text stays its suffix, never rewritten or dropped;
- empty input yields empty output, and a non-empty input never comes back shorter;
- the output is deterministic for the same document and chunks. A model-backed plugin can
  only promise that by caching generated context by content, and conformance checks a second,
  freshly built instance when the plugin can provide one.

port: embedder
```python
dim: int
async def embed(texts: Sequence[str], opts: EmbedOptions, *, kind: EmbedKind = "document") -> list[Embedding]
```
`dim` must equal `store.dim`; vectors are unit-normalised; cosine is the only supported metric.
`kind` is `"document"` for indexed chunk text and `"query"` for a user question: the core
chooses it (ingest vs retrieve), the plugin owns the template (instruction prefix for
asymmetric models). Both kinds must share one space and one `dim`; conformance calls both.

port: store
```python
dim: int
async def upsert(ns: str, items: Sequence[ChunkVec]) -> None
async def query(ns: str, vec: Embedding, k: int, flt: StoreFilter | None) -> list[Hit]
async def delete_document(ns: str, document_id: str) -> int
async def count(ns: str) -> int
```
Upsert idempotent per chunk id; hits sorted by score desc; filter = `document_ids` + flat `attrs` equality only.
Namespace encodes the corpus, the embedding space and the index fingerprint:
`<corpus>_<corpus_version>_<model>_<dim>_<index_hash[:8]>`. It is derived from the ingest
stages only, so changing an answerer or a reranker does not orphan the index (ADR-0020).

port: lexical
```python
async def search_lexical(ns, query, k, flt) -> list[Hit]
async def count_lexical(ns) -> int
```
Lexical search over the same chunk text. A capability of `store`, not a stage of its own:
the core composes `store` and requires the same object to implement `lexical` in hybrid
mode, so vectors, metadata and the lexical index share one transaction. There is no
`ocrrag.lexical` entry point and no way to configure a second index. Parity is checked by
conformance.
Hits report `score_kind="lexical"`; `"bm25"` is reserved for an implementation with corpus IDF
and TF saturation (ADR-0012). Neither is comparable with `cosine`.

port: retriever
```python
async def retrieve(req: RetrievalRequest) -> list[Hit]
```
Optional stage for exotic strategies (multi-vector, parent-doc). Default dense/hybrid retrieval
is composed by the core from `embedder` + `store` + `fusion`.

port: reranker
```python
async def rerank(query: str, hits: Sequence[Hit], opts: RerankOptions) -> list[Hit]
```

port: answerer
```python
async def answer(query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer
```
Plain and agentic answerers share this contract. Agentic ones get `deps["search"]`
(`SearchFn` facade) at `setup()` and loop inside `answer()`; the core enforces the
wall-clock deadline from `StageOptions.budget` around `answer()` (see ADR-0004).
A plugin may keep a smaller turn budget of its own: the core deadline is the hard stop,
the plugin budget is what turns a slow provider into a partial answer instead of
`DeadlineExceeded` (ADR-0017).
An answerer that searched through the facade may cite chunks found there: citations must
stay within everything it saw - the initial `hits` plus tool results. The conformance
suite takes those tool results as `seen_hits`, because it cannot observe the facade.

`AnswerOptions.history` carries earlier `Turn(role, text, citations)` messages. It is
per-request input, not pipeline configuration: the core stays stateless and stores nothing.
`ask()` copies the caller's turns into the options; a plain answerer may ignore them, an
agentic one prepends them to its message list. `Turn.citations` are the evidence of an
earlier assistant turn: an agent may cite those chunks even when they are not in the current
`hits`, because it saw them in the dialogue. Persisting a dialogue is the application's job -
the core neither reads nor writes session storage.

## Non-ports (core)

`reciprocal_rank_fusion`, `pack`, `estimate_tokens`, eval metrics, citation assembly, budget
enforcement. Pure functions or policy: 20 lines of arithmetic with no I/O and no vendor.
`SearchFn` is a dependency type, not a registered port: no entry point, no version.

## Changing a contract

1. `docs/tasks/contract-<port>-<change>.md` with `status: proposed`.
2. Owner of core approves, bumps `port@N+1`, adds a compatibility shim if needed.
3. ADR records the reason; conformance suite updated in the same PR.
