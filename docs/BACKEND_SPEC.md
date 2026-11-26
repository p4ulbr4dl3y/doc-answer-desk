# ocrrag backend specification

Status: current implementation, 2026-11-22.
Scope: the backend that is actually deployed for the production topology described in
`configs/pipeline/production-colab.yaml` — a Colab T4 running three models, a Mac running
the API, OCR, Paddle and Postgres/pgvector. The Compose stack in `docker-compose.yml`
with `configs/pipeline/production.yaml.example` is documented as the alternative
deployment where it differs.

This document is a specification of behaviour, not a tutorial. Every number below is a
constant in the code; the module that owns it is named so the value can be checked.

---

## 1. What the system is

ocrrag is an OCR-first retrieval-augmented generation backend. It turns documents
(PDF, scans, Office files, text) into a typed page model, indexes overlapping chunks of
that model in Postgres/pgvector, and answers questions over the index with citations
back to pages and blocks.

Three properties define the architecture:

1. **The core is pipeline-agnostic.** `packages/core` knows ports and stage kinds, never
   plugin names. A pipeline is data: a YAML list of stages plus options.
2. **Adapters sit above use cases.** `apps/*` own HTTP, argparse, cookies and status
   codes; `services/` owns use cases, sessions, jobs, keys, audit and policy; `core`
   owns the pipeline. Apps may import services; services may import core; core imports
   neither.
3. **Contracts are versioned and conformance-tested.** A port is a `Protocol` with a
   `protocol_version` (`connector@2`, `ocr@2`, `chunker@2`, `embedder@2`, `store@10`,
   `retriever@2`, `reranker@2`, `answerer@2`). Data models are frozen pydantic models
   with `extra="forbid"`.

The backend is synchronous inside one process per request, with durable jobs for slow
work and Postgres as the shared state when more than one process is used.

---

## 2. Production topology

### 2.1 Processes and network addresses

| Process | Host | Address | Role |
|---|---|---|---|
| `ocrrag-api` (uvicorn, one worker) | Mac | `127.0.0.1:8021` in the documented run (`--port` default is 8000) | HTTP API, auth, jobs producer, chat, keys, audit |
| `ocrrag-worker` (optional) | any node with the same image | no socket | consumes the shared Postgres job queue when `OCRAG_PARSE_WORKER=on` |
| gemma-4-E2B-it via `llama-server` | Colab T4 | `:8081`, tunnelled to `127.0.0.1:18081` | answerer (`plain`, escalation `rewrite`) |
| Giga-Embeddings-480m (`q8_0`) via `llama-server` | Colab T4 | `:8098`, tunnelled to `127.0.0.1:18098` | embedder, dimension 1024 |
| ru-reranker-edge-150m via `llama-server` | Colab T4 | `:8090`, tunnelled to `127.0.0.1:18090` | reranker |
| Unlimited-OCR-2 VLM via MLX | Mac | `127.0.0.1:8099` | VLM half of `ocr:hybrid` |
| PaddleOCR | Mac | in-process | fast half of `ocr:hybrid` |
| Postgres 17 + pgvector | Mac | `postgresql://localhost:5432/ocrrag` | the retrieval store (chunks and canonical pages) always; jobs, keys, sessions, audit and blobs only when their `OCRAG_*_BACKEND` selects `pg` |

The documented production-colab run leaves jobs, keys, sessions and audit on their file
backends; Postgres is required for the index itself. §4.4 lists the switches, and §12.4
says which of them a multi-replica deployment must move.

The Colab side is raised with `colab claim -s rag --gpu T4 -p rag-stack-gemma4`; ports reach
the Mac through `colab forward ... 18081:8081 18090:8090 18098:8098`. The Mac-side model
rig (`configs/pipeline/mac-mlx.yaml`) owns `8081/8090/8098`, so production uses `18xxx`
locally to avoid collision.

The documented production-colab run is:

```bash
bash labs/mlx_rig.sh ocr
uv run ocrrag-api --spec configs/pipeline/production-colab.yaml --port 8021
npm run dev --prefix apps/web
```

No `OCRAG_AUTH` is set by that command, so auth defaults to `off`. `off` is accepted only
on a loopback bind (`AuthSettings.check_bind`); the documented command binds loopback.
Exposing this API requires `OCRAG_AUTH=token`, `OCRAG_AUTH_TOKENS_FILE`, and
`OCRAG_TRUSTED_PROXIES` when a proxy is in front.

### 2.2 Data flow

```
files connector (data/corpus)
        │
        ▼
hybrid OCR: digital PDF text → Paddle (CPU) → Unlimited-OCR-2 (MLX :8099)
        │
        ▼
layout chunker (tokenizer-giga.json, 800 tokens, 120 overlap)
        │
        ▼
Giga embedder (:18098) ──► pgvector store (table chunks + canonical tables)
                                      │
question ──► embed ──► hybrid retrieval (dense + BM25, RRF-60)
                                      │
                                      ▼
                         reranker (:18090, top_n 15)
                                      │
                                      ▼
                    answerer gemma (:18081, max_hits 8) ──► citations
                                      │
                            refusal + escalation=auto
                                      ▼
                    rewrite answerer (2 rewritten queries)
```

Ingest is a durable job; ask is either an inline request (no dialogue) or a durable turn
job attached to a dialogue. Search is a single request.

---

## 3. Runtime entry points

### 3.1 `ocrrag-api`

Module: `apps/api/src/ocrrag_api/__main__.py`.

```
ocrrag-api --spec PATH [--sessions DIR] [--host ADDR] [--port N] [--log-level LEVEL]
```

- `--spec` is required, a YAML pipeline spec.
- `--sessions` defaults to `data/sessions`.
- `--host` defaults to `127.0.0.1`; `--port` defaults to `8000`; documented production uses
  `8021`.
- `--log-level` is one of `critical|error|warning|info|debug|trace`.
- Auth settings are read from the environment (`AuthSettings.from_env()`), then passed to
  `create_app`.
- The server is `uvicorn.run(app, host, port)` with no worker count: one process, one
  event loop. Scaling is more replicas, not more workers per container (ADR-0073 §9).

### 3.2 `ocrrag-worker`

Module: `apps/worker/src/ocrrag_worker/__main__.py`.

```
ocrrag-worker --spec PATH
```

- No HTTP surface, no auth.
- Refuses to start unless `OCRAG_JOBS_BACKEND=pg` (`ledger.supports_leases`): a file
  journal cannot be consumed by a second process.
- Opens `PipelineService`, attaches `ChatService` to the same session journal, then runs
  `JobRegistry.open(..., ledger=pg, chat=chat)` and sleeps forever.
- Reads `OCRAG_UPLOADS_ROOT` (default `data/uploads`) and `OCRAG_SESSIONS_ROOT` (default
  `data/sessions`).

When `OCRAG_PARSE_WORKER=on`, the API admits jobs but does not consume them
(`consume=False`); the worker claims them. When `off` (default with a file journal), the
API runs jobs in-process.

### 3.3 App construction and lifecycle

Module: `apps/api/src/ocrrag_api/app.py`.

Startup checks, in order:

1. `AuthSettings.check_bind(host)`: `off` refuses a non-loopback host; `token` requires a
   tokens file.
2. `validate_key_ttl_configuration()`: `OCRAG_KEYS_MAX_TTL_DAYS` must be a positive
   integer.
3. `EdgeSettings.from_env()` and `check_exposure(host, token_mode=...)`: token mode on a
   non-loopback host with no `OCRAG_TRUSTED_PROXIES` is a startup error.
4. `assert_databases_are_not_public_secrets(host, spec_path)`: an exposed bind cannot use
   the example database passwords from the repository.
5. Keys store, jobs ledger and audit store are opened. A broken Postgres profile stops
   startup rather than silently falling back to a file backend.
6. Redaction is installed on logging.
7. The pipeline is built inside the lifespan: `PipelineService.open(spec, ...)`.
8. State is populated: `keyring`, `authenticator`, `service`, `chat`, `upload_staging`,
   `upload_semaphore`, `jobs`, `audit`, `limiter`.
9. On shutdown: the task group is cancelled, then ledger, audit, keys and service are
   closed.

The request body backstop is `MAX_UPLOAD_BYTES + 2 MiB` (66 MiB), slack for the multipart
envelope. The service re-checks the real 64 MiB upload limit after parsing.

Middleware order: `edge_middleware` → `request_id_middleware` → `audit_middleware`.
`before_request` is the authentication/rate-limit guard; `after_response` counts key
usage; `before_send` stamps `X-Request-ID`, deprecated-alias headers, `Cache-Control:
no-store` on feedback/error-report responses, and logs a hashed request id on 5xx.

---

## 4. Configuration

### 4.1 Pipeline spec

Loader: `packages/core/src/ocrrag_core/spec.py`. Schema version 2.

Top level:

```yaml
version: "2"
corpus: docs
corpus_version: v1
options: {...}
stages: [...]
```

`corpus`, `corpus_version` and the index-affecting stages define the **namespace**.
`pipeline_hash` hashes every stage and option (diagnostics); `index_hash` hashes only what
changes stored bytes, so changing an answerer does not orphan the index. See
`pipeline_identity.py`, `Pipeline.__init__`, `Pipeline.build`.

Stage order is validated before any plugin is created (`validate_structure`): unknown
port, duplicate non-chained stage, or a stage before its prerequisite is a `ConfigError`.
At most two answerers are allowed; the second must be named by the first's `escalate_to`
and may not escalate further.

Stage kinds (`stage_kinds.py`):

| port | requires before | ingest | query | index | injects | chained |
|---|---|---|---|---|---|---|
| connector | — | no | no | no | — | no |
| ocr | — | yes | no | yes | — | no |
| chunker | ocr | yes | no | yes | — | no |
| embedder | chunker | yes | yes | yes | — | no |
| store | embedder | yes | no | yes | — | no |
| retriever | embedder | no | no | no | store | no |
| reranker | embedder | no | no | no | — | no |
| answerer | embedder | no | yes | no | search, search_many | yes |

`lexical` is a capability port, not a stage: a store may implement it.

Quality knobs with no defaults, because they belong to the measured spec:
`retrieve.rrf_k`, `rerank.top_n`; for pgvector additionally `hnsw_ef_search`,
`bm25_k1`, `bm25_b`.

### 4.2 The deployed production spec

File: `configs/pipeline/production-colab.yaml`.

Global options:

| key | value |
|---|---|
| `budget.deadline_s` | 120 |
| `budget.escalation_s` | 30.0 |
| `ocr.languages` | `[ru, en]` |
| `ocr.bbox` | true |
| `ocr.tables` | true |
| `chunk.max_tokens` | 800 |
| `chunk.overlap` | 120 |
| `chunk.min_tokens` | 24 |
| `chunk.respect_layout` | true |
| `embed.batch` | 32 |
| `retrieve.k` | 40 |
| `retrieve.mode` | hybrid |
| `retrieve.rrf_k` | 60 |
| `rerank.top_n` | 15 |
| `answer.max_citations` | 5 |
| `answer.prompt` | `cite_v1` |
| `answer.auto_citations` | false |
| `answer.context.max_per_document` | 3 |
| `answer.context.reorder` | true |

Anything the spec does not state keeps the core default: `budget.stage_deadline_s = 300`,
`retry.transient = 2` with 0.2 s backoff capped at 5 s. `rrf_k` and `top_n` are the two
quality knobs a `rerank: {}` block would not be allowed to omit; this spec states both.

Stages:

| stage | plugin | config |
|---|---|---|
| connector | `files` | `root: data/corpus`; default patterns cover PDF, Office, text |
| ocr | `hybrid` | digital extraction on, min 50 digital chars, VLM for tables, fast `paddle`, VLM `unlimited`, VLM base URL `http://127.0.0.1:8099`, dpi 200, max side 2600, no-repeat n-gram 24 / window 1024 |
| chunker | `layout` | tokenizer `~/models/gguf/tokenizer-giga.json`, reading order `geometry`, drop once-only blocks, cut without boilerplate |
| embedder | `giga` | `base_url: http://127.0.0.1:18098`, `dim: 1024` |
| store | `pgvector` | `dsn: postgresql://localhost:5432/ocrrag`, dim 1024, `hnsw_ef_search: 40`, `bm25_k1: 1.2`, `bm25_b: 0.75`, table `chunks` |
| reranker | `llamacpp` | `base_url: http://127.0.0.1:18090`, `model: ru-reranker-edge-150m`, batch 8 |
| answerer `plain` | `plain` | `escalate_to: rewrite`; gemma-4-E2B-it at `:18081`; `thinking: auto`, `temperature 0.7`, `max_tokens 1200`, `max_hits 8`, `max_hit_chars 3200`, `max_context_chars 24000`, `max_history_tokens 0`, `timeout_s 120`, `retry_attempts 2`; extra body `enable_thinking: false`, `top_p 0.8`, `top_k 20`, `min_p 0.0`; JSON verdict and JSON schema on |
| answerer `rewrite` | `rewrite` | same model/limits, `num_queries: 2` |

`OCRAG_STORE_DSN` overrides the store `dsn` from the spec. The table name is
identifier-checked and defaults to `chunks`.

### 4.3 Plugin entry points

Plugins are resolved through `importlib.metadata` entry points, never imported by name:

| group | name | class |
|---|---|---|
| `ocrrag.connector` | `files` | `FilesConnector` |
| `ocrrag.ocr` | `hybrid` | `HybridOcr` |
| `ocrrag.ocr` | `paddle` | `PaddleOcr` (in-process, CPU) |
| `ocrrag.ocr` | `unlimited` | `UnlimitedOcr` (VLM over HTTP) |
| `ocrrag.chunker` | `layout` | `LayoutChunker` |
| `ocrrag.embedder` | `giga` | `GigaEmbedder` |
| `ocrrag.store` | `pgvector` | `PgVectorStore` |
| `ocrrag.reranker` | `llamacpp` | `LlamaCppReranker` |
| `ocrrag.answerer` | `plain` | `PlainAnswerer` |
| `ocrrag.answerer` | `rewrite` | `RewriteAnswerer` |

A plugin declares `name`, `protocol_version`, `settings_model` and `capabilities`; the
core checks required capabilities against what the plugin declares. Plugin setup receives
only the dependencies its stage kind injects.

This build ships no `retriever` plugin and the production spec declares no `retriever`
stage: retrieval goes directly to the store, which is also the `LexicalIndex`. The port
exists for a pipeline that forwards to a different search backend.

### 4.4 Environment variables

The API/worker read the environment; the pipeline spec itself is data and does not expand
shell variables.

**Deployment and auth**

| variable | default | meaning |
|---|---|---|
| `OCRAG_AUTH` | `off` | `off` (loopback only) or `token` |
| `OCRAG_AUTH_TOKENS_FILE` | — | required in token mode; one credential per line |
| `OCRAG_AUTH_SCOPES` | `ask,search,ingest,sessions:read,sessions:write` | scopes of plain token-file lines |
| `OCRAG_TRUSTED_PROXIES` | — | comma-separated IPs/CIDRs allowed to supply forwarded headers |
| `OCRAG_KEYS_FILE` | `~/.local/share/ocrrag/keys.json` | managed keys + key audit (file backend) |
| `OCRAG_KEYS_BACKEND` | `file` | `file` or `pg` |
| `OCRAG_KEYS_DSN` | `postgresql://ocrrag_keys:ocrrag@127.0.0.1:55432/ocrrag` | keys Postgres |
| `OCRAG_KEYS_IMPORT` | — | one-shot import of an existing `keys.json` |
| `OCRAG_KEYS_MAX_TTL_DAYS` | `365` | ceiling for issued/extended keys; default lifetime 90 days |
| `OCRAG_LAYOUTS_FILE` | `~/.local/share/ocrrag/layouts.json` | corrected pages + layout audit |

**State backends**

| variable | default | meaning |
|---|---|---|
| `OCRAG_SESSIONS_BACKEND` | `jsonl` | `jsonl` or `pg` |
| `OCRAG_SESSIONS_DSN` | `postgresql://ocrrag_state:ocrrag@127.0.0.1:55432/ocrrag` | sessions Postgres |
| `OCRAG_BLOBS` | `fs` | `fs` or `pg` |
| `OCRAG_BLOBS_DSN` | `postgresql://ocrrag_state:ocrrag@127.0.0.1:55432/ocrrag` | blobs Postgres |
| `OCRAG_UPLOADS_ROOT` | `data/uploads` | content-addressed uploads / staging |
| `OCRAG_JOBS_BACKEND` | `file` | `file` or `pg` |
| `OCRAG_JOBS_DSN` | `postgresql://ocrrag_state:ocrrag@127.0.0.1:55432/ocrrag` | jobs Postgres |
| `OCRAG_JOBS_IMPORT` | — | one-shot import of a file jobs directory |
| `OCRAG_AUDIT_BACKEND` | `jsonl` | `jsonl` or `pg` |
| `OCRAG_AUDIT_DSN` | `postgresql://ocrrag_audit:ocrrag@127.0.0.1:55432/ocrrag` | operations journal Postgres |
| `OCRAG_AUDIT_FILE` | `operations.jsonl` next to keys | operations journal file |

**Limits and modes**

| variable | default | meaning |
|---|---|---|
| `OCRAG_MAX_CONCURRENT_UPLOADS` | `4` | staging slots per process; past it uploads get 503 |
| `OCRAG_PARSE_WORKER` | `off` | `on` requires `OCRAG_JOBS_BACKEND=pg` |
| `OCRAG_RATE_LIMIT_ASK` | `30` | requests/minute per subject |
| `OCRAG_RATE_LIMIT_INGEST` | `10` | requests/minute |
| `OCRAG_RATE_LIMIT_READ` | `300` | requests/minute |
| `OCRAG_RATE_LIMIT_ADMIN` | `20` | requests/minute |
| `OCRAG_RATE_LIMIT_AUTH` | `10` | failed auth per minute per client address |
| `OCRAG_RATE_LIMIT_MAX_BUCKETS` | `4096` | memory bound of the limiter |
| `OCRAG_TENANCY` | `single` | `single` or `multi` |
| `OCRAG_TENANCY_BACKFILL_OWNER` | — | owner assigned to pre-tenancy rows at switchover |
| `OCRAG_TENANCY_RLS` | `on` (in multi) | Postgres row-level security second layer |
| `OCRAG_STORE_DSN` | — | overrides the spec store DSN |
| `OCRAG_SESSIONS_ROOT` | `data/sessions` | used by the worker |

The Compose stack additionally uses `POSTGRES_*`, role passwords, `OCRAG_SITE_ADDRESS`,
`OCRAG_TLS_BIND`, `OCRAG_MODELS_API_KEY`, and pins the pgvector image digest. The API
container does not receive the bootstrap superuser credentials.

---

## 5. Core contracts

### 5.1 Ports

`packages/core/src/ocrrag_core/ports.py`:

| port | version | required surface |
|---|---|---|
| `Connector` | `connector@2` | `list()`, `fetch(uri)`, `stat(uri)`; `SourcesView` data |
| `OcrEngine` | `ocr@2` | `recognize(RawDoc) -> Document`; capabilities; effort support |
| `Chunker` | `chunker@2` | `chunk(Document) -> Sequence[Chunk]` |
| `Embedder` | `embedder@2` | `embed(texts) -> Sequence[Embedding]`; `dim` |
| `Store` | `store@10` | upsert/replace/delete, document stat/list/pages, chunk reads, search, metadata, lexical; `LexicalIndex` optional |
| `LexicalIndex` | `lexical@2` | optional capability port a store may implement: BM25 over the store's own rows |
| `Retriever` | `retriever@2` | alternate store resolution |
| `Reranker` | `reranker@2` | `rerank(query, hits)` |
| `Answerer` | `answerer@2` | `answer(query, hits, AnswerOptions) -> Answer` |

`PROTOCOL_MAJOR = {port: 2 for port in PORTS} | {"store": 10}`. A contract change is a
new version plus an ADR; `make arch` and conformance suites enforce the shape.

### 5.2 Data model

Core types (`types.py`) are frozen pydantic models. Important ones:

- `RawDoc`, `Page`, `Block`, `Table`, `Document`: the canonical OCR representation.
  A `Document` keeps `source`, `source_name`, `content_hash`, `media_type`, `title`,
  `title_source`, `heading`, `origin`, `attrs`, `pages`.
- `Chunk`: `id`, `document_id`, `text`, `page_from`, `page_to`, `order_idx`,
  `block_ids`, `attrs`.
- `ChunkVec`: a chunk plus embedding.
- `Hit`: a chunk plus score and `score_kind` (`dense`, `lexical`, `rrf`, `rerank`).
- `Answer`: `text`, `body`, `citations`, `refused`, `grounding`, `steps`, `escalation`,
  `attrs` (the service's `AnswerView` adds `fragments_cut` and `truncated`).
- `StoreFilter`: `document_ids` and `attrs`; the only filter a retrieval may apply.
- `Turn`: prior dialogue turn passed to the answerer.

Wire DTOs live in `apps/api/src/ocrrag_api/*_schemas.py` and are frozen with
`extra="forbid"`.

### 5.3 Errors

Core errors (`OcrRagError` subclasses):

- `ConfigError` → HTTP 400
- `DeadlineExceeded` → 503 with `Retry-After: 5`
- `TransientError` → 503 with `Retry-After: 5`
- `PermanentError` → 422
- any other `OcrRagError` → 500

Service errors:

- `DocumentNotFound`, `SessionNotFound`, `KeyNotFound`, `LayoutNotFound` → 404 with code
  `NotFound` (a foreign id and a missing one are indistinguishable)
- `SourceGone` → 410 with code `SourceGone`
- `Unauthenticated` → 401 with code `Unauthenticated` and `WWW-Authenticate: Bearer`
- `Forbidden` → 403 with code `Forbidden` and the constant message `not allowed`
- `JobNotCancellable`, `JobNotRetryable`, `JobRetryActive`, `JobUnitConflict` → 409 with
  code `JobConflict`; `TurnRunning` → 409 with code `TurnRunning`
- `JobQueueFull` → 429 with code `JobQueueFull` and `Retry-After: 30`
- `KeyConflict`, `LayoutConflict` → 409 with the class name as code
- `KeyInvalid`, `LayoutInvalid` → 400 with the class name as code
- `StoreUnavailable` (a `TransientError`) → 503, like every other `TransientError`

Every error body is:

```json
{"error": {"code": "...", "message": "...", "fields": [{"key": "...", "message": "..."}]}}
```

`fields` is present on validation errors (400) and omitted elsewhere; `message` for an
`OcrRagError` is the exception's own text, except for `Forbidden`, which is always
`not allowed`. `code` is stable; clients branch on it, not on the text. Framework errors
are mapped by status: 400 `ValidationError`, 401 `Unauthenticated`, 403 `Forbidden`, 404
`NotFound`, 405 `MethodNotAllowed`, 406 `NotAcceptable`, 409 `Conflict`, 410 `Gone`,
413 `PayloadTooLarge`, 415 `UnsupportedMediaType`, 422 `UnprocessableEntity`,
429 `RateLimited`, 500 `InternalError`, 503 `ServiceUnavailable`.

---

## 6. Pipeline behaviour

### 6.1 Ingest

Code: `packages/core/src/ocrrag_core/pipeline_ingest.py`; service wrapper
`services/src/ocrrag_services/use_cases/ingest.py`, `ingest_reads.py`.

`ingest_document(source)` is idempotent per document id and runs:

1. **Fetch** — a connector `SourceRef` is fetched into a `RawDoc`; an upload arrives as
   already-stored bytes under the `upload:` URI.
2. **OCR** — the OCR stage receives the raw bytes. The hybrid engine:
   - extracts a digital text layer when present and at least `min_digital_chars`
     characters are usable;
   - otherwise rasterises at the configured DPI and runs Paddle;
   - routes pages with suspected defects (tables, spacing, low coverage) to Unlimited-OCR-2
     when `vlm_for_tables` / quality routing says so;
   - returns a `Document` with typed blocks, tables, bounding boxes and page readings.
3. **Quality gate** — `require_indexable_ocr`: a document with no indexable text fails
   permanently instead of entering the index empty.
4. **Title** — `resolve_title` keeps the uploader's name when one was supplied, else the
   OCR heading, and records `title_source` (`uploader` / `ocr` / empty). The display name
   a screen prints falls back further — source name, then document id — in
   `document_display_name`, without rewriting the stored title.
5. **Chunk** — the layout chunker respects reading order, emits chunks of at most 800
   tokens with 120-token overlap and a 24-token minimum, and keeps block ids for citation.
6. **Embed** — chunks are embedded in batches of 32; the embedder's model and dimension
   are part of the namespace.
7. **Index** — `_index` writes chunks, vectors and the canonical page/block/table rows in
   one transaction and replaces the document's previous chunks atomically. A failed
   ingest leaves the previous version searchable.

Corrections: pages edited through `PUT …/layout` live in the layout store, not in the
store's chunks. `apply_page_versions` overlays the corrected page on reads; `reindex`
rebuilds chunks from stored pages (including corrections); `reread` re-OCRs machine pages
and keeps human pages. A re-read reports `kept` for pages a person corrected.

Uploaded bytes: content-addressed by SHA-256, written before the 202, never rewritten
(`INSERT … ON CONFLICT DO NOTHING` in Postgres, content-addressed path on disk). Maximum
64 MiB per file.

`POST /documents/{id}/raw` and page images come from the same bytes. The store keeps the
canonical document so a reader can show what OCR saw, not only the retrieval chunks.

### 6.2 Retrieval

Code: `pipeline_retrieval.py`; service policy `use_cases/retrieval.py`.

`retrieve(query, k, candidates, flt)`:

1. Embed the query with the same embedder used at ingest.
2. Dense search over pgvector (cosine, HNSW with `hnsw_ef_search`).
3. When the store implements `LexicalIndex` and `retrieve.mode=hybrid`, run BM25 over the
   `tsv` column with `bm25_k1` / `bm25_b`, then fuse dense and lexical lists with
   reciprocal rank fusion at `rrf_k=60`.
4. Rerank when configured: the reranker scores the candidate pool and the top `top_n=15`
   (or the requested `k`) is kept. `candidates` overrides the pre-rerank pool; `k` is the
   final window.
5. Convert hits to `SearchHit` rows with a snippet (`SEARCH_SNIPPET_CHARS = 220`), plain
   text, highlight spans, terms, file label and table-row metadata.

Service defaults: `DEFAULT_SEARCH_K = 10`, `MIN_SEARCH_K = 1`, `MAX_SEARCH_K = 50`,
`MAX_SEARCH_CANDIDATES = 200`, `MAX_QUERY_CHARS = 2000`,
`MAX_FILTER_DOCUMENTS = 200`.

`/search` additionally computes `total` (distinct places in the pool, after
`max_per_document`) and `pool` (the retrieval window before the cut), so a client can tell
a complete list from a cut one.

### 6.3 Answer

Code: `pipeline_answer.py`; service wrapper `use_cases/ask.py`.

`ask(query, flt, k, candidates, max_per_document, history, escalate, progress)`:

1. Policy checks: `ask` scope, non-blank query ≤ 2000 chars, filter ≤ 200 ids, `k` and
   `candidates` in range.
2. Retrieve `wanted` hits. The default answer window is `rerank.top_n` when a reranker is
   configured, otherwise `retrieve.k`.
3. Pack: deduplicate at most `context.max_per_document = 3` chunks per document and, when
   `context.reorder=true`, put the strongest hits at the edges and the weakest in the
   middle.
4. Run the primary answerer with the spec's `AnswerOptions`: history, progress sink, the
   request filter, `max_citations = 5`, prompt `cite_v1`, the context policy. What the
   plugin then sends to the model comes from its own config in the spec — `max_hits = 8`,
   `max_hit_chars = 3200`, `max_context_chars = 24000`, `timeout_s = 120`,
   `retry_attempts = 2`.
5. The answerer itself resolves citation markers against the blocks it actually sent,
   trims to `max_citations`, rewrites the markers in the prose and lays out `body`. The
   core's `_finalize` only attaches fallback citations when the answerer returned none
   *and* `answer.auto_citations` is on; production sets it off, so grounding stays strict.
   The service then projects the answer to `AnswerView` (adds `fragments_cut`, drops
   nothing).
6. If `escalate=true` and the answer is `refused=true`, run the `rewrite` answerer once:
   it issues up to `num_queries=2` rewritten searches through the injected `search_many`,
   sees the first pass's refusal and chunk ids (`prior`), and has a separate
   `budget.escalation_s = 30` capped by the main 120 s deadline. Its outcome is reported in
   `Answer.escalation`; if it fails, the original refusal is returned with the failure
   recorded.
7. Progress events are collected into `Answer.steps` and forwarded to the stream. The
   final event is `AnswerCompleted` and carries the named citations. The service adds
   document title and page count to each citation (`named_citations`) exactly once.

Grounding is `answerer` by default; `auto` is available for a pipeline that computes it.

### 6.4 Dialogues

Code: `services/src/ocrrag_services/sessions.py`, `journal.py`, `turn_*.py`;
`packages/session-jsonl`, `packages/session-pg`.

A session id is client-minted and must match
`^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$`. The journal is append-only:

- `SessionStarted` (version, namespace, pipeline hash, model, title, attrs)
- `UserMessage`
- `ToolCallEvent` / `ToolResultEvent` (agent steps)
- `AssistantMessage` (text, laid-out `body`, citations, grounding, `refused`,
  escalation outcome; `truncated` is read for legacy journals only)
- `SessionRenamed`

The journal is application data, not a port. Titles are at most 80 characters; the
default history window passed to the answerer is 10 turns. A session belongs to one
subject: a foreign id answers 404, never 403.

When the session backend is Postgres, `sessions` and `session_events` are in the state
schema; `(session_id, seq)` is the primary key; a `sessions` row is the listing projection
and the per-session lock serializes events. JSONL stores one file per session under
`data/sessions/`.

Answers for a dialogue are durable turns: `POST /ask/stream` with a `session` enqueues a
turn job, returns a stream that follows it, and the answer is written to the journal even
if the tab closes. `GET /ask/stream?session=...` attaches to the in-flight turn without
asking again. `POST /ask` with a session runs the turn inline under the same per-dialogue
claim, so the two transports cannot interleave two answers.

---

## 7. HTTP API

### 7.1 Versioning and common behaviour

- Canonical prefix: `/v1`; every group, health included, is reachable there.
- Every non-health group is also served under its pre-version spelling as a deprecated
  alias. Aliases answer the same body plus:
  - `Deprecation: @<unix timestamp>` (since 2026-11-07)
  - `Sunset: <HTTP date>` (2027-11-07)
  - `Link: </v1/...>; rel="successor-version"`
- `healthz`, `readyz` and `info` are additionally mounted at the root forever (the probe
  router, kept out of the schema): a load balancer's target path cannot follow a release
  note. They also answer under `/v1`.
- Every response carries `X-Request-ID`. A caller-supplied id is accepted but a 5xx log
  records only its SHA-256 prefix.
- JSON bodies are frozen and closed; unknown fields are rejected.
- SSE responses set `Cache-Control: no-cache` and `X-Accel-Buffering: no`; idle streams
  send `: keep-alive` comments (10 s for turns, 15 s for the jobs queue).
- `GET /openapi.json`, `/schema`, `/docs`, `/redoc` are authenticated but exempt from rate
  limiting.

### 7.2 Authentication and authorization

Modes (`apps/api/src/ocrrag_api/auth.py`):

- `off` — every request is `LOCAL_PRINCIPAL` (`subject="local"`, scopes `{"*"}`,
  `kind="local"`). Only allowed on loopback.
- `token` — `Authorization: Bearer <token>` is required unless the path is public. Three
  authenticators are composed:
  1. deployment tokens from `OCRAG_AUTH_TOKENS_FILE`;
  2. managed keys from the keys store (`ocr_…` secrets, SHA-256 digests only);
  3. nothing else.

Token file grammar: one credential per line; blank lines and `#` comments ignored;
`<token>` or `<token> expires=<RFC3339> scopes=<csv>`; at most three fields; an unknown
scope, duplicate attribute, bad timestamp or empty scope list is a startup error. A plain
line keeps `OCRAG_AUTH_SCOPES` (default five scopes) and does not expire. Only digests stay
in memory; comparison is constant-time.

Public paths:

- `/healthz`, `/readyz` always;
- `/info` additionally when auth is `off`;
- `/auth/csrf`, `/auth/refresh`, `/auth/logout`.

Everything else is closed by default. A new route is closed unless named here.

Subjects: a managed key is `key:<id>`; a token-file caller is derived from the digest. A
key id is never exposed by `/me`; `/me` returns `kind`, sorted `scopes` and the key's
`name` (or `null` for a deployment token).

Scopes:

| scope | grants |
|---|---|
| `ask` | questions, feedback submission/context, session turn ops |
| `search` | corpus listing, document pages/chunks/raw, search, region read |
| `ingest` | uploads, ingest, OCR writes, metadata/delete/reindex/reread, jobs, sources |
| `sessions:read` | list/read dialogues |
| `sessions:write` | rename/delete dialogues |
| `feedback:read` | list/delete feedback and error reports |
| `keys:admin` | key administration, operations audit |
| `corpus:admin` | tenancy-wide document governance |

`*` matches every scope and is carried by the local principal. Managed keys and token
lines are validated against `KNOWN_SCOPES`, which currently contains the first seven
(`corpus:admin` is recognised by policy but is not mintable through this build; in a
`multi` tenancy deployment the local principal is the only corpus admin unless this list
is extended in code).

Denied requests never reveal the missing scope: the body is always
`{"error":{"code":"Forbidden","message":"not allowed"}}`. A refusal increments the key's
`refusals` counter when the caller was a managed key.

### 7.3 Rate limiting

Module: `apps/api/src/ocrrag_api/ratelimit.py`.

- Token bucket per `(verified subject, route class)`, in process memory. With N replicas
  the effective ceiling is N × budget; this is deliberate.
- Classes and defaults: `ask` 30/min, `ingest` 10/min, `read` 300/min, `admin` 20/min,
  `auth` 10/min per client address (failed authentication only), `max_buckets` 4096.
- A class with budget 0 is unlimited; loopback auth mode is unlimited unless limits are
  passed explicitly.
- Bucket capacity is the minute budget; refill is continuous; a denied request does not
  consume a token; `Retry-After` is time to the next token.
- Route classification: `/ask` and `/ask/stream` are `ask`; `/keys` and `/keys/*` are
  `admin`; writes to ingest-shaped paths (`/ingest`, `/sources/scan`, `/documents`,
  `/documents/*`, `/jobs/*/cancel|retry`) are `ingest`; everything else is `read`.
- `POST /auth/refresh` and `POST /auth/logout` are public but every call is charged to the
  caller address's `auth` bucket, failed or not.

Response: 429 with the error envelope and `Retry-After`.

### 7.4 Tenancy and ownership

Module: `services/src/ocrrag_services/policy.py`; ADR-0075.

- `OCRAG_TENANCY=single` (default): no fence; every caller sees every document.
- `multi`: `attrs["owner"]` is stamped by the server on write and merged into every
  search filter. A caller sees public documents (`owner="*"`), its own documents, and —
  only with `corpus:admin` — everything. A foreign document reads as missing (404), never
  403.
- `owner` is reserved: a caller cannot set it, filter on it, or see it as a tag. Only
  `corpus:admin` may set `owner="*"`.
- With `OCRAG_TENANCY_RLS=on` (default in multi), Postgres row-level security is the second
  layer via `SET LOCAL ocrrag.owner`.
- `OCRAG_TENANCY_BACKFILL_OWNER` assigns pre-tenancy rows once at switchover; ownerless
  rows stay invisible until then.

### 7.5 Endpoint catalogue

All paths below are relative to `/v1`; the same handlers answer at the bare path as
deprecated aliases. “Auth” means a token in token mode; “scope” is the required principal
scope. Status codes are the success code unless an error is named.

#### Health and identity

| method | path | auth | scope | success | notes |
|---|---|---|---|---|---|
| GET | `/healthz` | public | — | 200 | `{"status":"ok"}`; touches no plugin |
| GET | `/readyz` | public | — | 200 / 503 | probes the pipeline with a non-existent document id, 2 s timeout, 1 s cache; body is only `{"status":"ready"}` or `{"status":"not_ready","reason":...}` |
| GET | `/info` | token / public in `off` | — | 200 | `PipelineInfo`: corpus, corpus_version, namespace, index_hash, pipeline_hash, stages, escalation, ocr_thorough, key_ttl |
| GET | `/me` | yes | — | 200 | `kind`, `scopes`, `name` |

#### Documents

| method | path | scope | success | notes |
|---|---|---|---|---|
| GET | `/documents` | `search` | 200 | page of corpus; query `limit` 1..200 (default 50), `after`, `q` ≤ 200 chars, `sort` = `id|title|pages|chunks|added|relevance`, repeated `origin` (`upload|connector|path|unknown`), repeated `attrs=key=value`, or `ids` (mutually exclusive with the others) |
| POST | `/documents` | `ingest` | 202 | multipart `file` (required), `title` (optional); stores bytes, admits an upload job; 503 when staging slots are exhausted |
| POST | `/documents/batch` | `ingest` | 202 | JSON `{action: tag|untag|delete|adopt_heading, document_ids[1..200], attrs}`; best effort per document |
| POST | `/documents/uploads` | `ingest` | 202 | multipart `files[]` + `titles` JSON array, 1..200 files, equal lengths; one job |
| PATCH | `/documents/{id}` | `ingest` | 200 | `{title?, attrs?}` merge; empty attr value removes a tag; returns fresh `DocumentInfo` |
| DELETE | `/documents/{id}` | `ingest` | 200 | hard delete; 404 if not indexed; returns `DeleteReport` |
| POST | `/documents/{id}/reindex` | `ingest` | 200 | rebuild chunks from stored pages, corrections applied |
| GET | `/documents/{id}/chunks` | `search` | 200 | optional `page_from`, `page_to`; window > 100 chunks is a 400; unknown document is an empty window |
| POST | `/documents/{id}/reread` | `ingest` | 202 | query `effort=auto|thorough`; `thorough` needs `info.ocr_thorough`, else 400; queues a whole-document re-read |

Upload rules: one file ≤ 64 MiB; the body backstop is 66 MiB (413 beyond it); filenames are
sanitised; bytes are sniffed, not trusted by extension; a PDF is `application/pdf` only
when it starts with `%PDF-`.

#### Canonical pages, corrections and scans

| method | path | scope | success | notes |
|---|---|---|---|---|
| GET | `/documents/{id}/pages` | `search` | 200 | optional `page_from`, `page_to`, `include_markup` (default true), `include_outline`; unknown id returns an empty page list, not 404 |
| GET | `/documents/{id}/find` | `search` | 200 | query `q` ≤ 2000 chars across the document's canonical pages |
| GET | `/documents/{id}/review` | `search` | 200 | pages a person should check, with reason and revision |
| GET | `/documents/{id}/pages/{index}/layout` | `search` | 200 | current revision and whether the page is human-corrected |
| PUT | `/documents/{id}/pages/{index}/layout` | `ingest` | 200 | whole corrected page + `expected_revision`; stale revision is 409; chunks rebuild later, `reindex_required` says so |
| DELETE | `/documents/{id}/pages/{index}/layout` | `ingest` | 200 | query `expected_revision`; returns the machine page |
| POST | `/documents/{id}/pages/{index}/recognize` | `search` + `ingest` | 200 | JSON `{box:[x0,y0,x1,y1]}` in page units; reads a rectangle, writes nothing |
| POST | `/documents/{id}/pages/{index}/reread` | `search` + `ingest` | 200 | one page; `effort=auto|thorough`; a human-corrected page is a 400 |
| GET | `/documents/{id}/pages/{index}/image` | `search` | 200/304 | WebP; `max_side` 64..2400 (default 1600); `ETag` hash+index+side, `Cache-Control: private, max-age=31536000, immutable` |
| GET | `/documents/{id}/raw` | `search` | 200/304 | original bytes inline; only PDF/PNG/JPEG/WebP/TIFF/BMP/GIF; else 415; `ETag` content hash |

Page indices are zero-based. A page that does not exist is a 404 for image/recognize/
reread; the page-list route treats an unknown document as an empty list.

`GET /documents/{id}/pages` response fields include `namespace`, `document_id`, `source`,
`source_name`, `file_label`, `content_hash`, `media_type`, `has_scan`, `title`,
`title_source`, `heading`, `origin`, `page_count`, `pages`, `outline`,
`leading_title_block_id`, `display_name`, `readings`. A page contains `index`, `width`,
`height`, and typed `blocks` (`block_id`, `type`, `text`, `text_plain`, `bbox`, `tables`,
`kind`, `tight`). Tables are data (`rows` → `cells` with spans), never markup.

#### Search

| method | path | scope | success | notes |
|---|---|---|---|---|
| POST | `/search` | `search` | 200 | `{query 1..2000, document_ids ≤ 200, k?, candidates?, max_per_document?}`; returns `namespace`, `hits`, `total`, `pool` |

#### Ask and turns

| method | path | scope | success | notes |
|---|---|---|---|---|
| POST | `/ask` | `ask` | 200 | `{query, session?, document_ids, k?, candidates?, max_per_document?, escalation: off|auto}`; no session = inline answer; session = same per-dialogue turn claim, answer journaled |
| POST | `/ask/stream` | `ask` | 200 SSE | no session: inline stream; with session: admit a durable turn job and follow it |
| GET | `/ask/stream?session=` | `ask` | 200 SSE | attach to the dialogue's in-flight turn; 404 if none; starts no work |
| POST | `/ask/stop` | `ask` | 202 | `{session}`; `{"cancelled": true|false}`; stopping nothing is not an error |

SSE events for a turn:

- `step` — `{step, kind, query}`
- `hits` — `{step, kind, query, duration_ms, hits:[CitationView]}`
- `delta` — `{text}`
- `answer` — full `AskResponse` with `namespace`, `answer`, `session`,
  `question_seq`, `message_seq`
- `error` — `{code, message}`; code is `Cancelled`, `Interrupted`, a domain error name, or
  `InternalError` for an unexpected crash

The final answer is always delivered even if intermediate deltas were dropped for a slow
consumer. A dialogue turn's ending is read from the journal, so a live and a reloaded
client cannot disagree.

`AskResponse.answer` (`AnswerView`) contains `text`, `body`, `citations` (with document
title, page count, snippet, evidence spans/terms), `grounding`, `refused`, `steps`,
`escalation`, `attrs`, `fragments_cut`, `truncated`.

#### Jobs

| method | path | scope | success | notes |
|---|---|---|---|---|
| POST | `/ingest` | `ingest` | 202 | body optional `{paths?, sources?, titles?}`; paths and sources mutually exclusive; no body = connector corpus; both lists ≤ 100; returns `{job_id, state}` |
| GET | `/jobs` | `ingest` | 200 | own ingests, newest first; optional `kind` filter; turn jobs never appear |
| GET | `/jobs/stream` | `ingest` | 200 SSE | snapshot then `state`/`stage`/`processed` events; `poll` 0..30, floored at 0.25 s |
| GET | `/jobs/{id}` | `ingest` | 200 | full `JobStatus`; unknown/foreign id is 404 |
| POST | `/jobs/{id}/cancel` | `ingest` | 202 | queued job becomes terminal; running job is interrupted; finished job is 409 |
| POST | `/jobs/{id}/retry` | `ingest` | 202 | new child job over unfinished units; parent stays terminal; active retry is 409 |
| DELETE | `/jobs/{id}/units/{index}` | `ingest` | 202 | skip one file; already read/failed is 409 |
| PATCH | `/jobs/{id}/units/{index}` | `ingest` | 200 | rename a still-waiting file; `{title}` |
| POST | `/jobs/{id}/units/{index}/retry` | `ingest` | 202 | one-file child job |

`JobStatus` fields: `job_id`, `state`, `kind`, `targets`, `target_labels`, `current`,
`stage`, `total`, `processed`, `error`, `error_code`, `retry_of`, `failures`, `units`,
`created_at`, `started_at`, `finished_at`, `documents`, `batch_action`, `batch_ids`,
`reread_id`, `reread_thorough`.

Job states: `queued`, `running`, `done`, `partial`, `failed`, `cancelled`. Unit states:
`pending`, `running`, `done`, `failed`, `skipped`. Error codes: `password_protected`,
`unsupported_format`, `empty_document`, `too_large`, `not_found`, `interrupted`,
`transient`, `permanent`, `internal`, `unknown`.

#### Sessions

| method | path | scope | success | notes |
|---|---|---|---|---|
| GET | `/sessions` | `sessions:read` | 200 | `limit` 1..200 (default 50), `before` cursor, `q` ≤ 200 chars filtered server-side before the cursor |
| GET | `/sessions/{id}` | `sessions:read` | 200 | `limit` 1..200, `before` sequence; oldest first; returns `next_before`, `questions_before` |
| PATCH | `/sessions/{id}` | `sessions:write` | 200 | `{title}` 1..80 chars; append-only rename event |
| DELETE | `/sessions/{id}` | `sessions:write` | 204 | foreign id is 404 |

#### Keys and audit

| method | path | scope | success | notes |
|---|---|---|---|---|
| GET | `/keys` | `keys:admin` | 200 | all keys plus `stale` count |
| GET | `/keys/{id}` | `keys:admin` | 200 | one key, never a secret |
| POST | `/keys` | `keys:admin` | 201 | `{name, scopes, expires_at?}`; returns `{key, secret}` once |
| PATCH | `/keys/{id}` | `keys:admin` | 200 | rename/re-scope/extend; expiry cannot be cleared; empty name or scopes 400 |
| POST | `/keys/{id}/rotate` | `keys:admin` | 201 | same id, new secret, shown once |
| DELETE | `/keys/{id}` | `keys:admin` | 204 | revoke, not delete |
| GET | `/keys/audit` | `keys:admin` | 200 | key lifecycle events, newest first |
| GET | `/audit` | `keys:admin` | 200 | operations journal; `limit` 1..200 (default 50), `action`, `request_id` |

Key rules: secret is `ocr_` + 32 random bytes urlsafe; only SHA-256 is stored; the hint is
first 8 and last 4 characters; name ≤ 80; scopes must be known and non-empty; default
lifetime 90 days, ceiling `OCRAG_KEYS_MAX_TTL_DAYS` (365); the last key holding `keys:admin`
cannot be revoked or narrowed; usage counters (`requests`, `questions`, `searches`,
`uploads`, `refusals`) are aggregates only and flush at most every 5 s in the file
backend.

#### Feedback and error reports

| method | path | scope | success | notes |
|---|---|---|---|---|
| GET | `/feedback/availability` | `ask` | 200 | `{available}`; true only with the Postgres session backend |
| PUT | `/feedback/{session_id}/{answer_seq}` | `ask` | 200 | explicit consent required; rating `helpful|problem`; problem needs a reason; comment ≤ 2000 |
| GET | `/feedback` | `feedback:read` | 200 | `limit` 1..100, `before` |
| POST | `/error-reports` | `ask` | 201 | voluntary report |
| GET | `/error-reports` | `feedback:read` | 200 | `limit` 1..100, `before` |
| DELETE | `/error-reports/{id}` | `feedback:read` | 204 | |

Feedback is available only when `OCRAG_SESSIONS_BACKEND=pg`: the table
`session_feedback` shares the session deletion transaction and cascades on delete. In the
default JSONL production-colab configuration these endpoints answer 503
(`StoreUnavailable`), and `/feedback/availability` reports `false`.

#### Sources

| method | path | scope | success | notes |
|---|---|---|---|---|
| GET | `/sources` | `ingest` | 200 | connector entries + `connector`, `location`; no fetching or hashing |
| POST | `/sources/scan` | `ingest` | 200 | read-only diff `added|changed|unchanged|missing`; nothing is indexed |

#### Browser auth

| method | path | auth | success | notes |
|---|---|---|---|---|
| GET | `/auth/csrf` | public | 200 | sets readable `ocrrag.csrf` cookie, returns `{csrf_token}` |
| POST | `/auth/refresh` | public + CSRF | 200 | bearer (initial login) or `ocrrag.refresh` cookie; returns `{access_token}` and sets HttpOnly refresh cookie; 401 or 429 |
| POST | `/auth/logout` | public | 204 | clears refresh and CSRF cookies; charged to the auth bucket |

Cookies are `SameSite=Lax`, `Secure` when the request scheme is https, `Path=/v1/auth`
for the refresh cookie, `Path=/` for CSRF; refresh lifetime is 90 days, clipped to the
credential's expiry. The CSRF check is a double-submit comparison of
`x-ocrrag-csrf` against the cookie using constant-time equality. Logout does not revoke
the API key; that is `DELETE /keys/{id}`.

---

## 8. Persistence

### 8.1 Postgres

The production store is Postgres 17 with the `vector` extension. The API expects the
extension/type to exist; table DDL is applied idempotently by the owning plugin under the
advisory lock `ocrrag:schema`.

Store tables (table prefix defaults to `chunks`):

| table | key columns |
|---|---|
| `chunks` | `(ns, chunk_id)` PK; `document_id`, `text`, `page_from`, `page_to`, `order_idx`, `block_ids text[]`, `attrs jsonb`, `embedding vector(1024)`, `tsv tsvector`, `doc_len` |
| `chunks_documents` | `(ns, document_id)` PK; `source`, `source_name`, `content_hash`, `media_type`, `page_count`, `chunk_count`, chunk page span, `chunk_len_sum`, `title`, `title_source`, `heading`, `origin`, `attrs jsonb`, `created_at` |
| `chunks_pages` | `(ns, document_id, page_no)` PK; `width`, `height`, `text`, `ordered` |
| `chunks_blocks` | `(ns, document_id, page_no, block_id)` PK; `order_idx`, `kind`, `text`, `bbox jsonb`, `confidence` |
| `chunks_tables` | `(ns, document_id, table_id)` PK; `table_no`, `page_no`, `block_id`, `n_rows`, `n_cols` |
| `chunks_cells` | `(ns, document_id, table_id, row_no, col_no)` PK; `rowspan`, `colspan`, `header`, `text` |

Indexes: HNSW cosine on `embedding`, GIN on `tsv`, `(ns, document_id)`, GIN on chunk
`attrs`, expression index on `attrs->>'owner'`, the same two on `chunks_documents`, and
`(ns, content_hash)`.

Application tables:

| schema.table | owner | purpose |
|---|---|---|
| `jobs` | jobs backend | one row per job; `id` PK, `subject`, `state`, `retry_of`, `created_at`, `lease_owner`, `lease_until`, `payload jsonb` (the journal document), plus stored generated columns `domain` and `kind`; indexes for state FIFO, retries and the one-active-turn partial unique index |
| `keys` | keys backend | key id, name, hint, digest, scopes, created/expiry/revocation, usage counts |
| `audit.key_audit` | operator bootstrap | append-only key lifecycle log |
| `audit.operations` | audit backend | `id bigserial`, `request_id`, `at`, `subject`, `key_id`, `scope`, `action`, `resource`, `result`, `bytes`, `status`; indexes on `request_id` and `(action, at DESC)` |
| `sessions` | session backend | `session_id` PK, `namespace`, `pipeline_hash`, `model`, `title`, `attrs`, `version`, `created_at` |
| `session_events` | session backend | `(session_id, seq)` PK, `type`, `payload jsonb`, `ts`; FK cascade |
| `session_feedback` | session backend | `id bigserial`, `session_id` FK cascade, `answer_seq`, `context jsonb`, rating/reason/comment, `updated_at`; unique `(session_id, answer_seq)` |
| `error_reports` | session backend | `id bigserial`, `category`, `status`, `request_id`, `comment`, `created_at`; no session FK, so deleting a dialogue keeps the report |
| `blobs` | blobs backend | `digest` PK, `bytes bytea`, `size_bytes`, `created_at` |

The Compose bootstrap (`scripts/db_roles.sql`) creates the roles and schemas; app roles
create their own tables. The API never creates schemas or grants. Separate roles:
`ocrrag_store`, `ocrrag_state`, `ocrrag_keys`, `ocrrag_audit`.

### 8.2 Filesystem

| path | content |
|---|---|
| `data/uploads/<first two hash chars>/<sha256>` | uploaded bytes, content-addressed |
| `data/uploads/.staging/…` | private 0600 multipart spill files, deleted after staging |
| `data/cache/pages/…` | rendered page-image cache (local per node; not shared by design) |
| `~/.local/share/ocrrag/layouts.json` | corrected pages |
| `~/.local/share/ocrrag/layout-audit.jsonl` | correction audit |
| `~/.local/share/ocrrag/keys.json` | managed keys (file backend) |
| `~/.local/share/ocrrag/audit.jsonl` | key audit (file backend) |
| `operations.jsonl` next to keys | operations journal (JSONL backend) |
| `data/sessions/<session_id>.jsonl` | dialogue journals (JSONL backend) |
| `data/jobs/…` | one JSON document per job (file backend) |

`OCRAG_LAYOUTS_FILE`, `OCRAG_KEYS_FILE`, `OCRAG_AUDIT_FILE`, `OCRAG_UPLOADS_ROOT` relocate
these.

---

## 9. Jobs subsystem

Code: `services/src/ocrrag_services/jobs/`.

### 9.1 Model

A job belongs to one domain:

- `ingest` — documents enter or change the index.
- `turn` — one question in a dialogue.

Kinds: `upload`, `sources`, `paths`, `corpus`, `reread`, `batch`, `ask`. `IngestKind` is
the wire-visible subset without `ask`: a turn is a job but not a queue entry, and the
public queue type cannot describe one.

A job has units (one file or one batch item), each with a key, label, optional title,
state, error, error code, document id and attempt count. Units are addressable by position
`/jobs/{id}/units/{index}`.

### 9.2 Admission and retention

- `MAX_JOBS = 100` finished jobs retained per domain (`MAX_INGEST_JOBS`,
  `MAX_TURN_JOBS`); pruning is per domain so a busy chat cannot evict the document queue.
- `MAX_PENDING_JOBS = 32` unfinished ingests per node (cluster-wide with pg).
- `MAX_PENDING_TURNS = 16` unfinished turns; a dialogue may have at most one turn in
  flight — that is enforced by the ledger, not by a UI.
- Admission happens before staging bytes or starting work. A full queue is
  `JobQueueFull` (429, `Retry-After: 30`).
- A job is durable before the 202.

### 9.3 Execution

- **File backend**: one process, one ingest lane and one turn lane, tasks in the API's
  task group; state is a JSON document per job; `reset_interrupted` requeues work left
  running by a restart.
- **Postgres backend**: a shared `jobs` table. A claim is `FOR UPDATE SKIP LOCKED` with a
  30 s lease (`LEASE_SECONDS`), heartbeat every 5 s (`HEARTBEAT_SECONDS`). A worker that
  lost its lease cannot write the row. A sweep requeues expired leases and fails queues
  that crashed more than `MAX_ATTEMPTS = 3` times. Cross-node cancel is a flag the
  heartbeat observes.
- `OCRAG_PARSE_WORKER=on` makes the API a producer only; `ocrrag-worker` consumes.
- Cancellation interrupts the in-flight OCR request through the job's cancel scope.
- Retry creates a child job over failed/pending/running units, preserving names and
  leaving the parent terminal; skipped units are not retried.

### 9.4 Turn execution

A turn job carries `AskTurn`: session id, query, `k`, `candidates`, `max_per_document`,
escalation flag and document ids. Whoever runs it asks the same question against the same
evidence and writes to the same journal. `TurnWatch` is the live edge for followers in the
same process (bounded 256 events, replay of up to 64 steps and 4000 characters); a follower
on another node replays journal events and polls the ledger every 0.5 s. Process death is
detected by the ledger, and the journal records `Interrupted`/`Cancelled` endings.

---

## 10. Security controls

Detailed rationale: `docs/SECURITY.md`; invariants: `docs/ARCHITECTURE.md`.

- **Fail-closed routing**: auth guard covers every path not in `public_paths`.
- **Fail-closed startup**: auth mode vs bind address, token file presence, trusted
  proxies, example DB passwords, key TTL, backend availability.
- **Secrets never stored in clear**: managed keys keep SHA-256 only; token file keeps
  digests; logs are scrubbed for `ocr_…` secrets, bearer values, `Authorization` headers,
  DSN userinfo and password/token key-value pairs, in both message and traceback.
- **Managed keys**: mandatory expiry, per-key scopes, last-admin protection, rotate
  without losing identity, revoke rather than delete, append-only key audit.
- **Upload handling**: bounded body, bounded per-file size, private 0600 staging spill,
  content sniffing, `nosniff` on raw/page responses, media allow-list for inline serving.
- **Reverse proxy trust**: forwarded headers are used only when the socket peer is in
  `OCRAG_TRUSTED_PROXIES`; the chain is walked from the nearest proxy and forged left-hand
  entries ignored. An unnamed private proxy produces one warning and its headers are
  ignored.
- **Tenancy**: server-stamped owner, 404 for foreign ids, optional RLS second layer,
  `owner` reserved.
- **Audit**: every mutating operation and the named reads are journaled with request id,
  subject, key id, scope, action, resource, result, bytes, status. In the Postgres profile
  a failed journal write fails the request (503); in JSONL it warns and the operation
  stands.
- **Rate limits**: per subject and route class, plus a failed-auth budget per address.
- **Browser sessions**: HttpOnly refresh cookie, double-submit CSRF, no-store on responses,
  logout that clears cookies, no token in a URL.
- **Process isolation in Compose**: API and worker run read-only, non-root, with tmpfs for
  `/tmp`; the worker drops all capabilities, sets `no-new-privileges`, and caps memory and
  PIDs because it parses untrusted bytes.

---

## 11. Limits and policy constants

| constant | value | owner |
|---|---|---|
| `MAX_UPLOAD_BYTES` | 64 MiB | `lib-storage` |
| `MAX_IMAGE_PIXELS` | 100 Mpx per decoded page | `lib-storage` |
| `MAX_PAGE_CACHE_BYTES` | 512 MiB per node | `lib-storage` |
| `PAGE_DPI` (cache render) | 144 | `lib-storage` |
| `MAX_NAME_CHARS` (sanitised file name) | 200 | `lib-storage` |
| request body backstop | 64 MiB + 2 MiB | `apps/api/app.py` |
| `MAX_CONCURRENT_UPLOADS` default | 4 per process | `private_fs` / env |
| `MAX_QUERY_CHARS` | 2000 | `services/policy.py` |
| `MAX_SEARCH_K` | 50 | `services/policy.py` |
| `DEFAULT_SEARCH_K` | 10 | `services/policy.py` |
| `MAX_SEARCH_CANDIDATES` | 200 | `services/policy.py` |
| `MAX_FILTER_DOCUMENTS` | 200 | `services/policy.py` |
| `MAX_INGEST_ITEMS` | 100 | `services/policy.py` |
| `MAX_READ_CHUNKS` | 100 | `services/policy.py` |
| `DEFAULT_PAGE_SIZE` / `MAX_PAGE_SIZE` | 50 / 200 | `services/policy.py` |
| `DEFAULT_PAGE_MAX_SIDE` / `MAX_PAGE_MAX_SIDE` | 1600 / 2400 | `services/policy.py` |
| `MAX_PAGE_DPI` | 200 | `services/policy.py` |
| `MAX_DOCUMENT_TITLE_CHARS` | core `MAX_TITLE_LENGTH` | `services/policy.py` |
| `MAX_DOCUMENT_ATTRS` / `MAX_DOCUMENT_ATTR_CHARS` | 32 / 64 | `services/policy.py` |
| `MAX_DOCUMENT_ORIGINS` | 4 | `services/policy.py` |
| `MAX_CORPUS_QUERY_CHARS` | 200 | `services/policy.py` |
| `MAX_FEEDBACK_COMMENT_CHARS` | 2000 | `services/policy.py` |
| `TITLE_CHARS` | 80 | `services/journal.py` |
| session id | `^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$` | `session-jsonl` |
| `MAX_JOBS` per domain | 100 | `jobs/model.py` |
| `MAX_PENDING_JOBS` | 32 | `jobs/admission.py` |
| `MAX_PENDING_TURNS` | 16 | `jobs/turns.py` |
| `MAX_ATTEMPTS` | 3 | `jobs/registry.py` |
| job lease / heartbeat | 30 s / 5 s | `jobs/cluster.py` |
| job stream poll | default 0.5 s, floor 0.25 s, max 30 s | `routes/jobs.py` |
| SSE heartbeat | 10 s turn / 15 s queue | `routes/common.py`, `routes/jobs.py` |
| `MAX_KEY_NAME` | 80 | `keys/model.py` |
| key default / max lifetime | 90 / 365 days | `keys/model.py` |
| rate limits | ask 30, ingest 10, read 300, admin 20, auth 10 per minute | `ratelimit.py` |
| `MAX_BUCKETS` | 4096 | `ratelimit.py` |
| feedback page | 1..100 | `routes/feedback.py` |
| audit page | 1..200, default 50 | `routes/audit.py` |
| `SEARCH_SNIPPET_CHARS` | 220 | `services/policy.py` |

---

## 12. Operability

### 12.1 Startup and readiness

- Startup fails loudly on config errors listed in §3.3; there is no silent fallback from a
  configured Postgres backend to a file backend.
- `/healthz` is liveness only.
- `/readyz` asks the pipeline for a non-existent document id with a 2 s timeout and caches
  the answer for 1 s. It answers 503 if the pipeline cannot answer, and deliberately
  reveals no namespace or plugin identity.
- `/info` is the operator-facing identity: corpus, version, namespace, index and pipeline
  hashes, stage list, escalation target, whether thorough OCR exists, key TTL policy. In
  token mode it needs a token.

### 12.2 Logging

- One redaction filter on the root logger and the log-record factory.
- Every record carries `request_id` from the request middleware.
- Request id is returned as `X-Request-ID`; audit rows carry it too.
- 5xx responses log `http_failure request_hash=<sha256 prefix> status=<code>`.
- A private proxy peer outside `OCRAG_TRUSTED_PROXIES` logs one warning per address.

### 12.3 Shutdown

The lifespan cancels the task group, then closes the jobs ledger, audit store, keys store
and pipeline. In-flight requests are ended by uvicorn. Durable jobs survive a crash and are
recovered by `reset_interrupted` (file) or lease expiry (pg).

### 12.4 Multi-node constraints

The Compose multi-replica profile requires all replicas to agree on every `*_BACKEND`
value:

- sessions: `pg`;
- keys: `pg` (a revocation on one node is a revocation everywhere);
- jobs: `pg`;
- blobs: `pg` or a shared `OCRAG_UPLOADS_ROOT`;
- audit: `pg` if a lost row must fail the request;
- one shared `tokens.txt`;
- page raster cache stays node-local;
- distributed rate limiting is not provided; the proxy owns the hard global limit.

The API is one uvicorn worker per container; scale by replicas or machines.

### 12.5 Database bootstrap

`scripts/db_roles.sql` provisions roles, schemas and the append-only audit grants. The
operator creates the `vector` extension/type as needed by the image. Backups should cover
`pgdata`, the uploads volume and the layouts/keys files; `scripts/backup.sh` and
`scripts/restore.sh` exist for the supported layouts. Backends are selected per deployment
and switching `fs`↔`pg` does not migrate bytes.

---

## 13. Known constraints of the documented production-colab deployment

These follow from the current code and spec; they are not aspirations:

1. **Auth is off** in the documented command. The API is loopback-only. Any exposure
   requires token mode plus a trusted proxy list.
2. **Sessions default to JSONL**, so feedback and error-report listing are unavailable
   (503 / `available: false`) unless `OCRAG_SESSIONS_BACKEND=pg`.
3. **Jobs default to the file backend**, so the separate `ocrrag-worker` cannot be used
   unless `OCRAG_JOBS_BACKEND=pg` and `OCRAG_PARSE_WORKER=on`.
4. **Tenancy defaults to `single`.** With `multi`, managed keys cannot be granted
   `corpus:admin` in this build, so only the local principal governs all documents.
5. **The store must already have the `vector` type**; table DDL is idempotent but does not
   install the extension.
6. **Rate limiting is per process.** A single process is exact; replicas multiply the
   ceiling.
7. **The page cache is node-local.** A multi-node deployment without a shared page cache
   re-renders images per node; that is a performance cost, not a correctness one.
8. **OCR is synchronous inside a job.** A 168-page scan is 168 sequential model calls; the
   API returns a job immediately and progress is observable, but there is no horizontal
   fan-out of pages within one job.
9. **The VLM and Paddle are local to the Mac.** If `labs/mlx_rig.sh ocr` is not running,
   ingest fails at the OCR stage while search over already-indexed documents still works.
10. **Colab is rented.** A stopped T4 makes embed/rerank/answer fail with 503; already
    stored chunks remain readable through `/documents` and `/documents/{id}/pages`, but
    `/search` and `/ask` need the models.

---

## 14. Source map

| concern | file |
|---|---|
| app factory, middleware, limits | `apps/api/src/ocrrag_api/app.py` |
| route table and versioning | `apps/api/src/ocrrag_api/wiring.py`, `versioning.py` |
| auth, token file, public paths | `apps/api/src/ocrrag_api/auth.py` |
| error mapping | `apps/api/src/ocrrag_api/routes/errors.py` |
| rate limiting | `apps/api/src/ocrrag_api/ratelimit.py`, `throttle.py` |
| proxy trust | `apps/api/src/ocrrag_api/edge.py` |
| log redaction | `apps/api/src/ocrrag_api/logging.py` |
| operations journal (HTTP half) | `apps/api/src/ocrrag_api/audit.py` |
| wire DTOs | `apps/api/src/ocrrag_api/{schemas,ask_schemas,job_schemas,batch_schemas,search_schemas}.py` |
| routes | `apps/api/src/ocrrag_api/routes/*.py` |
| service facade | `services/src/ocrrag_services/service.py` |
| policy and tenancy | `services/src/ocrrag_services/policy.py`, `use_cases/checks.py` |
| principal and scopes | `services/src/ocrrag_services/principal.py` |
| sessions and journal | `services/src/ocrrag_services/sessions.py`, `journal.py`, `session_views.py` |
| jobs | `services/src/ocrrag_services/jobs/` |
| keys | `services/src/ocrrag_services/keys/` |
| operations journal (backends) | `services/src/ocrrag_services/audit.py` |
| blobs | `services/src/ocrrag_services/blobs.py` |
| pipeline orchestration | `packages/core/src/ocrrag_core/pipeline*.py` |
| ports and spec | `packages/core/src/ocrrag_core/{ports,spec,stage_kinds,types}.py` |
| store schema | `packages/plugin-store-pgvector/src/ocrrag_plugin_store_pgvector/schema.py` |
| production spec | `configs/pipeline/production-colab.yaml` |
| Compose alternative | `docker-compose.yml`, `.env.example` |
| worker | `apps/worker/src/ocrrag_worker/__main__.py` |

Decisions referenced above live under `docs/adr/`; the human-facing endpoint guide is
`docs/API.md`; the security register is `docs/SECURITY.md`; architectural fitness rules are
in `docs/ARCHITECTURE.md`.
