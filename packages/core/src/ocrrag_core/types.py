"""Typed IR shared by every port.

Rule: no third-party types (PIL, numpy, torch, ORM models) cross these boundaries.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

BlockType = Literal[
    "text",
    "title",
    "table",
    "figure",
    "formula",
    "list",
    "header",
    "footer",
    "page_number",
    "footnote",
    "caption",
    "other",
]
Embedding = tuple[float, ...]
# Asymmetric embedding: a passage and a question do not live in the same space.
# `document` = indexed chunk text, `query` = user question (instruction-prefixed by the plugin).
EmbedKind = Literal["document", "query"]
# Whose name is on the document: the uploader typed it, or the OCR emitted a `title` block.
# Empty means neither, and a client falls back to the file name or the id (ADR-0033).
TitleSource = Literal["", "uploader", "ocr"]
# How the document entered the index. Provenance, not a guess: a connector scan must not
# treat an uploaded file as a source that disappeared (ADR-0033).
SourceKind = Literal["", "connector", "upload", "path"]


class IngestStage(StrEnum):
    """The step an ingest is about to run. A token, not a sentence (ADR-0056)."""

    OCR = "ocr"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    INDEXING = "indexing"


class IngestNoticeKind(StrEnum):
    """Why an ingest departed from the plain path; the adapter words it."""

    KEPT_CORRECTED = "kept_corrected"
    APPLIED_CORRECTIONS = "applied_corrections"
    STALE_CORRECTIONS = "stale_corrections"


class Spec(BaseModel):
    """Base for all IR/config models: frozen and closed to unknown fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ConnectorInfo(Spec):
    """What a connector calls the place it reads, in its own words: no config scraping."""

    name: str = ""
    location: str = ""


class StageDescription(Spec):
    """One enabled stage as the outside world may see it: port and plugin, no config."""

    port: str
    plugin: str


class PipelineDescription(Spec):
    """Public identity of a built pipeline (ADR-0056)."""

    corpus: str
    corpus_version: str
    namespace: str
    index_hash: str
    pipeline_hash: str
    stages: tuple[StageDescription, ...] = ()
    connector: ConnectorInfo = ConnectorInfo()
    # The deeper answerer, "" when the pipeline holds only one: a client offers what exists.
    escalation: str = ""
    # Whether the OCR stage has a thorough reading to offer (ADR-0094); same reason.
    ocr_thorough: bool = False


class IngestNotice(Spec):
    kind: IngestNoticeKind
    count: int


class IngestEvent(Spec):
    """What the pipeline reports before a step; `notice` carries the rare correction news."""

    stage: IngestStage
    notice: IngestNotice | None = None


class BBox(Spec):
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0


class TableCell(Spec):
    """One cell of a table: text, its span, and whether it is a header.

    `rowspan`/`colspan` are kept as declared, not expanded into a matrix: the renderer
    decides how to draw a merged cell, and the stored data stays what OCR saw (ADR-0031).
    """

    text: str = ""
    rowspan: int = Field(default=1, ge=1)
    colspan: int = Field(default=1, ge=1)
    header: bool = False


class TableRow(Spec):
    cells: tuple[TableCell, ...] = ()


class TableData(Spec):
    """A table as data: rows of cells, no markup.

    `TableData` is immutable and complete, so a consumer never has to look at the raw
    `<table>` string to know the geometry, and a cell can be read, filtered or quoted on
    its own.
    """

    rows: tuple[TableRow, ...] = ()

    @property
    def n_rows(self) -> int:
        return len(self.rows)

    @property
    def n_cols(self) -> int:
        return max((sum(cell.colspan for cell in row.cells) for row in self.rows), default=0)

    def text(self) -> str:
        """Plain-text rendering: one row per line, cells separated by tabs."""
        return "\n".join("\t".join(cell.text for cell in row.cells) for row in self.rows)


class TableRowWindow(Spec):
    """The rows of a table a fragment prints, with the headings above them (ADR-0118).

    A fragment is a window, not a line: the text it replaces shows up to five rows, and a
    single row on the wire would hand the reader **less** than the paragraph it replaced.
    So the window carries every body row the text shows, in order.

    `header` is the row that names the columns - empty when the table has none, because a
    table without headings has to say so rather than borrow the first row as one. `index` is
    the 0-based position of the first shown row among the body rows (`-1` when unknown), and
    `total` is how many body rows the table has (`0` when unknown): together they are what
    «строка 2 из 12» is printed from, and without them a window from the middle of a table
    is indistinguishable from its beginning.

    A cell that says nothing is dropped, exactly as the printed line drops it, so `rows` and
    the text cannot disagree about how many values a record had. `None` on a record means
    "print the text": prose, a table the parser could not resolve, or a record written
    before this field existed (ADR-0035).
    """

    header: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    index: int = -1
    total: int = 0


class Block(Spec):
    """Atomic unit produced by OCR: text plus optional geometry and table structure."""

    id: str
    type: BlockType = "text"
    text: str
    bbox: BBox | None = None
    confidence: float = 1.0
    tables: tuple[TableData, ...] = ()


class Page(Spec):
    index: int
    width: int = 0
    height: int = 0
    blocks: tuple[Block, ...] = ()
    # Whether `blocks` is already the reading order. The machine emits blocks in whatever
    # order its model produced them, so a chunker has to rebuild the order from geometry;
    # a page a person read is not a guess to be rebuilt (ADR-0044). A page that says
    # `ordered=True` is read as it stands, and moving a line up actually moves it.
    ordered: bool = False

    @property
    def text(self) -> str:
        return "\n".join(b.text for b in self.blocks if b.text)


class Document(Spec):
    id: str
    source: str
    content_hash: str
    # The human-facing name of the source (basename), kept apart from `source` (the
    # connector uri): a uri is an address, not a title, and a client that shows the uri
    # shows a path. `media_type` makes "this is a scan" a document property (ADR-0031).
    source_name: str = ""
    media_type: str = ""
    # What the document calls itself. `title` is what a client shows; `heading` is always
    # the OCR `type="title"` block, even when the uploader supplied a better name, so a
    # future heading index does not depend on presentation (ADR-0033).
    title: str = ""
    title_source: TitleSource = ""
    heading: str = ""
    # Where the bytes came from: a connector scan, an upload, or an explicit path. Empty
    # for rows written before store@6.
    origin: SourceKind = ""
    pages: tuple[Page, ...] = ()
    attrs: dict[str, str] = Field(default_factory=dict)

    @property
    def text(self) -> str:
        return "\n\n".join(p.text for p in self.pages if p.blocks)


# How hard the OCR stage should look (ADR-0094). `auto` is the engine's own judgement.
# `thorough` is a person saying "your judgement was wrong here": read the picture with the
# best model there is, whatever the cheap paths would have answered.
OcrEffort = Literal["auto", "thorough"]


class RawDoc(Spec):
    """Bytes as delivered by a connector, before OCR."""

    uri: str
    data: bytes
    media_type: str
    content_hash: str = ""
    # Only an engine that declares `Capabilities.thorough` is ever handed `thorough`: the
    # pipeline refuses the request otherwise, so an engine that ignores the field is honest.
    effort: OcrEffort = "auto"


class SourceRef(Spec):
    uri: str
    attrs: dict[str, str] = Field(default_factory=dict)


class IngestResult(Spec):
    """What `ingest` produced, for callers that need chunk ids (eval, debugging)."""

    document: Document
    chunks: tuple[Chunk, ...] = ()
    namespace: str = ""
    # Pages a re-read left as they were because a person corrected them (ADR-0044). The
    # caller counts them out loud: a re-read that quietly kept work is indistinguishable
    # from one that quietly overwrote it.
    kept_pages: tuple[int, ...] = ()


class Chunk(Spec):
    id: str
    document_id: str
    text: str
    order: int
    page_from: int
    page_to: int
    block_ids: tuple[str, ...] = ()
    attrs: dict[str, str] = Field(default_factory=dict)


class ChunkVec(Spec):
    chunk: Chunk
    embedding: Embedding


class DocumentStat(Spec):
    """Per-document aggregate of what the store actually holds.

    The store is the only component that knows which documents survived the last ingest,
    so listing them is a store capability and not a manifest kept by an app (ADR-0024).
    `page_from`/`page_to` are the covered range in the IR's zero-based page indexes.
    `source` is the uri the connector gave the document; rows written before store@3 have
    none, which is why the default is empty rather than required (ADR-0029).
    `source_name` and `content_hash` are canonical document metadata (store@4): the first
    is what a human reads in a list, the second is what proves two ingests saw the same
    bytes (ADR-0031). `title` is the document's own heading (store@5, ADR-0032); it stays
    empty when the OCR found none, and a client must not derive it from `source_name`.
    `title_source` says whether the name came from an uploader or from OCR, and `heading`
    keeps the OCR heading even when the uploader overrode the display name (store@6,
    ADR-0033). `origin` separates uploaded documents from connector entries so a scan can
    tell a deleted file from a file that never belonged to the connector. `attrs` is what
    `update_document_meta` can change after ingest: tags a reader puts on a document
    without re-reading its bytes (store@7, ADR-0036). `added_at` is when the document first
    entered the namespace (store@10, ADR-0095): a re-read, a re-chunk, a rename and a tag keep
    it, and only a delete ends it. `None` is a row nobody stored, never a stored document.
    """

    document_id: str
    chunks: int
    page_from: int
    page_to: int
    # Canonical page count when the store has the document's pages; `0` for a
    # chunk-only row. Lets a windowed read keep the total the reader navigates (PERF-12).
    page_count: int = 0
    source: str = ""
    source_name: str = ""
    content_hash: str = ""
    title: str = ""
    title_source: TitleSource = ""
    heading: str = ""
    origin: SourceKind = ""
    attrs: dict[str, str] = Field(default_factory=dict)
    added_at: AwareDatetime | None = None


class DocumentChunks(Spec):
    """A window of one document's chunks: exactly what a citation points at.

    `source` travels with the window because a client opening a citation needs the name
    and the text in one round trip (ADR-0029). An unknown document yields an empty window
    and an empty source, not an error: a stale citation is not a server fault.
    """

    document_id: str
    source: str = ""
    chunks: tuple[Chunk, ...] = ()


# `lexical` is any lexical (non-vector) score; `bm25` is reserved for an implementation with
# corpus IDF and term-frequency saturation. None of these are comparable with `cosine`.
ScoreKind = Literal["cosine", "lexical", "bm25", "rrf", "rerank", "other"]


class Hit(Spec):
    """A ranked chunk. `score_kind` makes scores non-comparable across stages explicit."""

    chunk: Chunk
    score: float
    score_kind: ScoreKind = "other"
    source: str = ""


class Citation(Spec):
    document_id: str
    chunk_id: str
    page_from: int
    page_to: int
    # A window of the chunk around the sentence that cited it, not its head and not the
    # page: the reader checks one statement against one passage. Cut at sentence bounds and
    # bounded by `SNIPPET_CHARS`; an ellipsis on either side says the window was trimmed.
    snippet: str
    # The same window cut from plain text, so a screen prints lines instead of re-cutting
    # markup: a table row is `<td>` soup in `snippet`, and a client that glues it back
    # together loses which value stood under which heading (ADR-0031, ADR-0118). Empty on
    # every citation recorded before the field existed - those still read through the
    # client's compatibility path, which is why the default is "" and not the snippet.
    snippet_plain: str = ""
    source: str = ""
    # The blocks of the cited chunk: the link between a citation and the scan it came
    # from. Empty for records written before the field existed (ADR-0035), or for a
    # plugin that does not fill it; a client shows those citations without a highlight.
    block_ids: tuple[str, ...] = ()
    # The sentence of the answer that leaned on this chunk, as it stood in the prose. The
    # server already computes it (`citing_sentence`); a client re-cutting the answer with
    # its own sentence rules produced a claim that had drifted from the text.
    claim: str = ""
    # The name to print and the page count: a dialogue with twelve sources used to ask for
    # a name twelve times (`GET /pages` per document) for two values the server had.
    document_title: str = ""
    page_count: int = 0
    # The table row the snippet shows, as structure rather than as text (ADR-0118): the
    # window prints one row, and a row without its headings is a number under nothing.
    # `None` for prose and for a table that did not resolve into a row - the client then
    # prints the snippet exactly as it did before the field existed.
    table_row: TableRowWindow | None = None


# What an answerer did, in the vocabulary a reader can follow: retrieval, the agent's own
# search, reranking, generation, and the hand-off to a deeper answerer. Closed, so a client
# maps every step to a phrase instead of printing a token it does not know.
StepKind = Literal["retrieve", "tool_search", "rerank", "generate", "escalate"]


class AgentStep(Spec):
    """One observable move an answerer made, in the order the turn made it.

    `hits` is how many fragments the step produced; the fragments themselves travel in
    `HitsFound` while the turn is live and are not duplicated in the stored answer.
    `duration_ms` is wall-clock time and may be zero when a plugin does not measure it.
    """

    step: int
    kind: StepKind
    query: str = ""
    hits: int = 0
    duration_ms: int = 0


class EscalationInfo(Spec):
    """How the second answerer's attempt ended, when the first one refused.

    A field, not `attrs["escalation.*"]`: a client shows a "deep search" chip and an
    operator reads why it cost 40 seconds, and neither should parse a free-form dict
    (ADR-0035 names untyped attrs as the debt this replaces).

    `outcome="failed"` means it raised or ran out of budget: `text` is then the first
    refusal, not a deeper answer, and `error` says what went wrong.
    """

    answerer: str
    outcome: Literal["answered", "refused", "failed"] = "answered"
    # What the first answerer said, trimmed. Kept because "the deep pass refused too" reads
    # differently when the first refusal was itself vague.
    first_refusal: str = ""
    prior_chunks: int = 0
    seconds: float = 0.0
    error: str = ""

    @property
    def produced(self) -> bool:
        """Did a deeper answerer actually answer or refuse, rather than fail?"""
        return self.outcome != "failed"


class AnswerPart(Spec):
    """One piece of the answer as a reader sees it: prose, or a source marker.

    `text` is what to print for `kind="text"`; `number` is the position of the citation in
    `Answer.citations`, starting at 1, for `kind="citation"`. The order is the order of the
    answer, so a client renders the tuple and decides nothing.
    """

    kind: Literal["text", "citation"]
    text: str = ""
    number: int = 0


class Answer(Spec):
    """An answer as the pipeline produced it.

    `text` is the log: it is what `apps/cli` prints and what `packages/eval` scores, and its
    `[chunk_id]` markers are addresses rather than decoration. `body` is the same answer laid
    out for a person — prose split around resolved source numbers — so a screen shows a
    number where the model wrote a hash and never parses one itself (ADR-0078). A client
    that has no `body` (a dialogue recorded before the field existed) falls back to `text`.
    """

    text: str
    citations: tuple[Citation, ...] = ()
    body: tuple[AnswerPart, ...] = ()
    grounding: Literal["answerer", "auto"] = "answerer"
    # Explicit assertion from the answerer, not something a client guesses from wording:
    # a refusal is a claim about the corpus. `refused=None` keeps the signal absent for an
    # answerer that does not say.
    refused: bool | None = None
    steps: tuple[AgentStep, ...] = ()
    # Set by the core when a second answerer ran after the first one refused: who it was,
    # how it ended, what it cost. `None` on every answer the first answerer produced.
    escalation: EscalationInfo | None = None
    # Free-form diagnostics only. Anything a consumer branches on belongs in a typed field
    # above; `attrs` is for traces and operators.
    attrs: dict[str, str] = Field(default_factory=dict)

    @property
    def escalated(self) -> bool:
        """Did the text come from the second answerer? A failed attempt did not."""
        return self.escalation is not None and self.escalation.produced


class PriorAttempt(Spec):
    """What the first answerer already did, so the second one does not repeat it.

    Additive by ADR-0035: an answerer that ignores `prior` stays valid, and one that
    reads it learns which fragments were already shown (`chunk_ids`) and what the model
    concluded (`refusal_text`). Without that list a deeper answerer re-finds the same
    chunks and spends its budget re-reading them.
    """

    kind: Literal["refused"] = "refused"
    refusal_text: str = ""
    chunk_ids: tuple[str, ...] = ()
    queries: tuple[str, ...] = ()


class StepStarted(Spec):
    """An answerer is about to retrieve, search, rerank or generate."""

    step: int
    kind: StepKind
    query: str = ""


class HitsFound(Spec):
    """The fragments a step produced, so a live screen can show them before the answer."""

    step: int
    kind: StepKind = "tool_search"
    query: str = ""
    hits: tuple[Citation, ...] = ()
    duration_ms: int = 0


class AnswerDelta(Spec):
    """A piece of answer text, emitted while the model is still writing.

    Only the new fragment, never the accumulated answer: a listener appends. A turn that
    cannot stream (an agent still choosing tools) simply emits none; the final
    `AnswerCompleted` is always the whole answer, so a client that missed every delta
    still ends up with the same text.
    """

    text: str


class AnswerCompleted(Spec):
    """The final answer, after the pipeline attached steps and fallback citations."""

    answer: Answer


ProgressEvent = StepStarted | HitsFound | AnswerDelta | AnswerCompleted
ProgressSink = Callable[[ProgressEvent], None]


class Capabilities(Spec):
    """Declared, validated before the pipeline starts. Never inferred at runtime."""

    languages: tuple[str, ...] = ("*",)
    bbox: bool = False
    tables: bool = False
    layout: bool = False
    incremental: bool = False
    max_batch: int = 1
    needs_gpu: bool = False
    # An OCR engine that has a slower, better reading to give when asked (`RawDoc.effort`).
    thorough: bool = False
    extra: dict[str, str] = Field(default_factory=dict)


class OcrOptions(Spec):
    languages: tuple[str, ...] = ("*",)
    bbox: bool = True
    tables: bool = False


class ChunkOptions(Spec):
    max_tokens: int = 800
    overlap: int = 120
    min_tokens: int = 24
    respect_layout: bool = True


class EmbedOptions(Spec):
    batch: int = 32


class RetrieveOptions(Spec):
    k: int = 40
    mode: Literal["dense", "hybrid"] = "dense"
    rrf_k: int = Field(ge=1)  # no default: a quality knob, the spec states it


class RerankOptions(Spec):
    top_n: int = Field(ge=0)  # no default: the evidence window, a quality knob


class ContextOptions(Spec):
    """How hits are assembled into the prompt. Pure policy, no model involved."""

    max_per_document: int = 3
    reorder: bool = True


class BudgetOptions(Spec):
    """Hard limits enforced by the core, so a buggy plugin cannot spin forever.

    The loop budget (steps, tool calls, tokens) belongs to the plugin that runs the loop;
    the core only bounds wall-clock time. `escalation_s` bounds the optional second
    answerer separately: a deep search must not be able to eat the whole turn budget of a
    question that already has an answer.
    """

    deadline_s: float = 120.0
    stage_deadline_s: float = 300.0
    escalation_s: float = 60.0


class RetryOptions(Spec):
    """Core-level retries. Only TransientError is retried, never a deadline."""

    transient: int = 2
    backoff_s: float = 0.2
    max_backoff_s: float = 5.0


class Turn(Spec):
    """One earlier message. History is per-request input, not pipeline configuration.

    `citations` carry the evidence of an earlier assistant turn, so an agent can keep
    citing a chunk it saw two turns ago even though that chunk is not in the current hits.
    """

    role: Literal["user", "assistant"]
    text: str
    citations: tuple[Citation, ...] = ()
    # What an assistant turn decided (`answer` | `clarify` | `escalate`), when the answerer
    # recorded it. An agent counts its clarification rounds by this, not by guessing from
    # the prose; empty for user turns and for journals written before the field existed.
    decision: str = ""


class StoreFilter(Spec):
    document_ids: tuple[str, ...] = ()
    attrs: dict[str, str] = Field(default_factory=dict)


class AnswerOptions(Spec):
    max_citations: int = 5
    prompt: str = "cite_v1"
    context: ContextOptions = ContextOptions()
    auto_citations: bool = True
    history: tuple[Turn, ...] = ()
    # The caller's filter for this question: a tool search may narrow it, never widen it.
    flt: StoreFilter | None = Field(default=None, exclude=True)
    # Set by the core for an escalation: what the first answerer saw and why it gave up.
    prior: PriorAttempt | None = None
    # An observer, not a port method: `Answerer.answer` keeps its signature (ADR-0035),
    # and a plugin that has nothing to report simply ignores the callback. The pipeline
    # always installs one to collect `Answer.steps`; an app may wrap it to stream events.
    # Excluded from dumps: runtime machinery has no JSON form and no pipeline identity.
    progress: ProgressSink | None = Field(default=None, exclude=True)


class StageOptions(Spec):
    """Global pipeline knobs. Stage-specific plugins read their own `config`."""

    budget: BudgetOptions = BudgetOptions()
    retry: RetryOptions = RetryOptions()
    ocr: OcrOptions = OcrOptions()
    chunk: ChunkOptions = ChunkOptions()
    embed: EmbedOptions = EmbedOptions()
    retrieve: RetrieveOptions = Field(default_factory=lambda: RetrieveOptions(k=40, rrf_k=60))
    rerank: RerankOptions = Field(default_factory=lambda: RerankOptions(top_n=8))
    answer: AnswerOptions = AnswerOptions()


class RetrievalRequest(Spec):
    query: str
    embedding: Embedding
    k: int = 40
    mode: Literal["dense", "hybrid"] = "dense"
    ns: str = "default"
    filter: StoreFilter | None = None
