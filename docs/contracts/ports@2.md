---
port: core
version: 2
status: frozen
---

# Contracts: ports@2

Source of truth: `packages/core/src/ocrrag_core/ports.py` + `types.py` + `conformance/`.
This page only explains; if it disagrees with the code, the code wins.

## Plugin identity (every port)

| Member | Rule |
|---|---|
| `name` | non-empty str, unique per port |
| `protocol_version` | `"<port>@N"`, N = major; a plugin implementing two ports declares one of them. `ports@2` = every port except `store`; `store` is at `@10` (see `ports@10.md`) |
| `settings_model` | pydantic `BaseModel` subclass, `extra="forbid"`; core validates stage config with it |
| `capabilities` | `Capabilities`, validated against options **before** `setup()` |
| `setup(config, deps)` | receives validated settings + a `PluginDeps` with only the capabilities this stage declares in `STAGE_KINDS[port].injects` |
| `aclose()` | releases resources; called in reverse stage order |

Registration: entry point group `ocrrag.<port>` (name = plugin name) or `Registry.register`.

## Ports

port: connector
```python
def describe() -> ConnectorInfo
def discover() -> AsyncIterator[SourceRef]
async def fetch(ref: SourceRef) -> RawDoc
```
`describe()` names the place the connector reads (`ConnectorInfo(name, location)`) in its
own words, so a list or an error can say where the corpus is without scraping stage config.
`discover()` enumerates entries; `fetch()` returns bytes and never parses them.

port: ocr
```python
async def to_document(raw: RawDoc) -> Document
```
Rasterization and text-layer shortcuts live inside the plugin. Blocks carry optional `bbox`;
ids must be unique within a document; output must be deterministic. Provenance and explicit
loss counters are emitted in `Document.attrs` (`extractor`, `encoding`, `delimiter`,
`code_blocks`, `formula_cells`, `formula_cached_missing`, `frontmatter_keys`, `rotated_deg`,
`deskewed`, `contrast_stretched`, `retried_truncated_pages`, `dropped_*`, `warnings`;
zero-valued counters are omitted, see ADR-0011 and ADR-0088).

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
The current store contract is `store@10`: see `docs/contracts/ports@10.md`. It covers
`replace_document`, canonical pages (`Page.ordered`), hash lookup, document stats, chunk
windows, `update_document_meta` and the shared `setup(config, deps: PluginDeps)` change;
this page does not restate it.

Hits are sorted by score descending; `StoreFilter(document_ids, attrs)` keeps `@>`
semantics. The namespace encodes the corpus, the embedding space and the index fingerprint:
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
Plain and agentic answerers share this contract. Agentic ones get `deps.search`
(`SearchFn` facade) at `setup()` and loop inside `answer()`; the core enforces the
wall-clock deadline from `StageOptions.budget` around `answer()` (see ADR-0004).
A plugin may keep a smaller turn budget of its own: the core deadline is the hard stop,
the plugin budget is what turns a slow provider into a partial answer instead of
`DeadlineExceeded` (ADR-0017).
An answerer that searched through the facade may cite chunks found there: citations must
stay within everything it saw - the initial `hits` plus tool results. The conformance
suite takes those tool results as `seen_hits`, because it cannot observe the facade.

A spec may declare a **second answerer** and point the first one at it with
`escalate_to: <id>`. The core owns the chain: it validates the shape at load (two stages
at most, one step deep, the target named by the primary), runs the second answerer only
when the caller asked for escalation *and* the first answer set `refused=True`, and hands
it `AnswerOptions.prior` - a `PriorAttempt(refusal_text, chunk_ids, queries)`. A plugin may
ignore `prior`; one that reads it does not re-read fragments the first pass already saw.

`Answer.escalation` is how the attempt is reported back: `EscalationInfo(answerer, outcome,
first_refusal, prior_chunks, seconds, error)`, where `outcome` is `answered`, `refused` or
`failed`. A first-pass answer always carries `escalation=None`. A failed attempt returns
the first refusal with `outcome="failed"`: a deeper answerer that breaks must not turn an
honest refusal into an error.

`budget.escalation_s` is the slice the second answerer gets; it is a deadline around that
call, not around the whole request (the caller already paid for retrieval and the first
answer). A plugin must therefore stay cancellable: blocking the event loop inside
`answer()` delays the core's own deadline and the first pass pays for it.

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
`SearchFn` and `MultiSearchFn` are dependency types, not registered ports: no entry point,
no version. An answerer gets both at `setup()` through `PluginDeps`; `MultiSearchFn` fuses several
reformulations of one question into a single ranked list (RRF, one rerank anchored on the
question) so a model does not have to choose which of its own queries to believe.

## Dependency injection (`PluginDeps`)

`setup(config, deps)` receives a frozen `PluginDeps` dataclass, never a mapping and never
every built stage. A field is populated only when `STAGE_KINDS[port].injects` names it:

| Field | Type | Injected into |
|---|---|---|
| `search` | `SearchFn \| None` | `answerer` |
| `search_many` | `MultiSearchFn \| None` | `answerer` |
| `store` | `Store \| None` | `retriever` |

- A plugin reads `deps.search`; a field that its stage does not declare is `None`, and the
  plugin must handle that explicitly instead of mistaking it for a working capability.
- The core is the only writer: `Pipeline._plugin_deps(port)` builds the object from the
  stage table, so least privilege is structural, not a convention.
- ARCH010 forbids `Any` in port signatures, including `deps`; ARCH032 keeps `PluginDeps`
  and `injects` in step, so a new field cannot appear in one without the other.
- Settings stay plugin-owned: `setup` takes `config: BaseModel`, validated with
  `settings_model` before the call. The port does not parameterise the settings type.

## Changing a contract

1. `docs/tasks/contract-<port>-<change>.md` with `status: proposed`.
2. Owner of core approves, bumps `port@N+1`, adds a compatibility shim if needed.
3. ADR records the reason; conformance suite updated in the same PR.
