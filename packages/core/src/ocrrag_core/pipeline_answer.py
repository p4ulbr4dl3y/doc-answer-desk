"""Answer use cases: run the answerer, collect its steps, escalate a refusal.

The pipeline never branches on a plugin's name. Escalation is a second answerer declared
in the spec and run only when the first one refused and the caller asked for it.
"""

# These modules are one implementation of `Pipeline`: private members are package-internal.
# pyright: reportPrivateUsage=false, reportUnusedFunction=false

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Collection, Sequence
from contextvars import ContextVar
from typing import TYPE_CHECKING

import anyio

from .errors import DeadlineExceeded, OcrRagError
from .packing import pack
from .pipeline_retrieval import _window
from .ports import MultiSearchFn, SearchFn
from .snippet import citation_snippet, table_row_window
from .types import (
    AgentStep,
    Answer,
    AnswerCompleted,
    AnswerOptions,
    Citation,
    EscalationInfo,
    Hit,
    HitsFound,
    PriorAttempt,
    ProgressEvent,
    ProgressSink,
    StepStarted,
    StoreFilter,
    Turn,
)

if TYPE_CHECKING:
    from .pipeline import Pipeline
    from .spec import StageRef

log = logging.getLogger(__name__)

# The filter one `ask()` must obey, visible to the search facades for the duration of the
# turn. A plugin can narrow it in a tool call, never widen it; a ContextVar keeps
# concurrent turns apart without threading the filter through every facade signature.
_REQUEST_FILTER: ContextVar[StoreFilter | None] = ContextVar("ocrrag_request_filter", default=None)
_TURN_HITS: ContextVar[dict[str, Hit] | None] = ContextVar("ocrrag_turn_hits", default=None)


def request_filter() -> StoreFilter | None:
    """The filter the current answer turn must obey, or `None` outside a turn."""
    return _REQUEST_FILTER.get()


def intersect_filters(left: StoreFilter, right: StoreFilter) -> StoreFilter | None:
    """The filter that satisfies both, or `None` when no chunk can satisfy both.

    A caller-wide filter can only be narrowed inside the turn, never widened. Document
    ids are intersected - an empty intersection means nothing is visible - and attribute
    constraints are merged; one key with two values is a contradiction, not a choice.
    """
    ids = left.document_ids
    if ids and right.document_ids:
        allowed = set(right.document_ids)
        ids = tuple(doc for doc in ids if doc in allowed)
        if not ids:
            return None
    elif not ids:
        ids = right.document_ids
    attrs = dict(left.attrs)
    for key, value in right.attrs.items():
        if key in attrs and attrs[key] != value:
            return None
        attrs[key] = value
    return StoreFilter(document_ids=ids, attrs=attrs)


def _narrow_filter(requested: StoreFilter | None) -> tuple[StoreFilter | None, bool]:
    """Apply the turn-wide filter to what a plugin asked for.

    Returns `(effective, allowed)`. `allowed=False` means the two filters contradict,
    so no chunk can match and the facade answers `[]` without paying for an embedding.
    A plugin that passes no filter inherits the turn's filter, never the whole corpus.
    """
    base = request_filter()
    if base is None:
        return requested, True
    if requested is None:
        return base, True
    merged = intersect_filters(base, requested)
    return merged, merged is not None


def _scoped_search(pipeline: Pipeline) -> SearchFn:
    """Retrieval facade that cannot leave the filter of the turn it runs in."""

    async def search(query: str, k: int | None = None, flt: StoreFilter | None = None) -> list[Hit]:
        effective, allowed = _narrow_filter(flt)
        if not allowed:
            return []
        hits = await pipeline.retrieve(query, k=k, flt=effective)
        pool = _TURN_HITS.get()
        if pool is not None:
            for h in hits:
                pool.setdefault(h.chunk.id, h)
        return hits

    return search


def _scoped_multi_search(pipeline: Pipeline) -> MultiSearchFn:
    """Fused facade with the same bound: a reformulation cannot widen the filter."""

    async def search_many(
        queries: Sequence[str],
        k: int | None = None,
        flt: StoreFilter | None = None,
        *,
        anchor: str | None = None,
        exclude: Collection[str] = (),
    ) -> list[Hit]:
        effective, allowed = _narrow_filter(flt)
        if not allowed:
            return []
        hits = await pipeline.retrieve_many(
            queries, k=k, flt=effective, anchor=anchor, exclude=exclude
        )
        pool = _TURN_HITS.get()
        if pool is not None:
            for h in hits:
                pool.setdefault(h.chunk.id, h)
        return hits

    return search_many


def _declared_turn_budget(stage: StageRef | None) -> float | None:
    """The wall-clock budget a stage declares for its own loop, when it declares one.

    A plugin that owns a loop (the agent answerer) states it in `turn_budget_s`. The core
    does not import plugin settings, so it reads the key from the stage config as part of
    the answerer contract. Non-numeric and non-positive values are ignored here: the
    plugin's own settings model owns that validation error.
    """
    if stage is None:
        return None
    raw = stage.config.get("turn_budget_s")
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    value = float(raw)
    return value if value > 0 else None


def _effective_budget(budget: float, stage: StageRef | None, field: str) -> float:
    """A core wall-clock limit is a floor, never a shorter ceiling than the stage's budget.

    `options.budget.deadline_s` is global, but an answerer that declares `turn_budget_s`
    cannot finish inside a smaller deadline: the core would cut the turn before the
    plugin reached its final reserve and wrote an answer. Rejecting the config would make
    an existing agent pipeline unbuildable, so the core honours the declared budget and
    logs the mismatch once per turn.
    """
    declared = _declared_turn_budget(stage)
    if declared is None or declared <= budget:
        return budget
    name = stage.id or stage.plugin if stage is not None else "answerer"
    log.warning(
        "answerer:%s turn_budget_s=%gs exceeds %s=%gs; using %gs so it can finish",
        name,
        declared,
        field,
        budget,
        declared,
    )
    return declared


async def ask(
    pipeline: Pipeline,
    query: str,
    flt: StoreFilter | None = None,
    *,
    k: int | None = None,
    candidates: int | None = None,
    max_per_document: int | None = None,
    history: Sequence[Turn] = (),
    hits: Sequence[Hit] | None = None,
    escalate: bool = False,
    progress: ProgressSink | None = None,
) -> Answer:
    """One question. `history` is earlier dialogue, passed through to the answerer.

    `k` is the retrieval window the answerer sees; the spec's `rerank.top_n` is the
    default when a reranker is configured, otherwise `retrieve.k`. `candidates`
    overrides the pre-rerank pool, the same split `/search` exposes: a chunk dense
    retrieval ranks below `k` can still reach the reranker. Without `candidates` the
    pool is the spec's `retrieve.k`, independent of `k`. Both are per-request because
    they change cost, not stored bytes.

    `hits` reuses a retrieval the caller already did, so a harness that scores
    retrieval ids does not pay for the same search twice; when it is given, `k` and
    `candidates` describe nothing and are ignored. The caller owns the namespace: hits
    from another pipeline would answer from another index.

    `escalate=True` allows the second answerer to run, and only when the spec declares
    one and the first answer said `refused=True`. Escalation is off by default: it is
    an on-demand deep search, not a silent second bill on every question.

    `progress` observes the turn while it runs. The pipeline always installs its own
    collector, so `Answer.steps` is filled even when no app is watching; a listener
    receives the same events, ending with `AnswerCompleted`.
    """
    with pipeline._tracer.span("pipeline.ask", {"namespace": pipeline.namespace}):
        opts = pipeline.spec.options
        steps: dict[int, AgentStep] = {}
        # Chunks the answerer's own searches surfaced. `Answer.steps` keeps only their
        # count, so the ids a deeper answerer needs must be collected while the turn is
        # live: without them the second pass re-reads fragments the first one already saw.
        searched: list[str] = []

        def collect(event: ProgressEvent) -> None:
            # Events are the source of truth: a plugin announces a step, then fills
            # in its hit count and duration. The turn ends with the collected list on
            # the answer, so the field is never a dead copy. A text delta is not a
            # step: it is forwarded untouched and never enters `Answer.steps`.
            if isinstance(event, StepStarted):
                steps[event.step] = AgentStep(step=event.step, kind=event.kind, query=event.query)
            elif isinstance(event, HitsFound):
                steps[event.step] = AgentStep(
                    step=event.step,
                    kind=event.kind,
                    query=event.query,
                    hits=len(event.hits),
                    duration_ms=event.duration_ms,
                )
                for citation in event.hits:
                    if citation.chunk_id not in searched:
                        searched.append(citation.chunk_id)
            if progress is not None:
                progress(event)

        # History and the filter come from the request only; anything in the spec is
        # ignored. `flt` travels with the options so a plugin that searches on its own
        # can narrow its tool calls to the same documents, and the core facades enforce
        # it regardless.
        answer_opts = opts.answer.model_copy(
            update={"history": tuple(history), "progress": collect, "flt": flt}
        )
        wanted = _window(pipeline, k)
        if hits is not None:
            found = list(hits)
        else:
            # The pool is the configured retrieval window, not `k`: a narrow answer
            # window must not shrink what the reranker can promote. `candidates` is
            # the caller's explicit override, never narrower than the window.
            found = (await pipeline.retrieve(query, k=wanted, candidates=candidates, flt=flt))[
                :wanted
            ]
        found = pack(
            found,
            max_per_document=(
                opts.answer.context.max_per_document
                if max_per_document is None
                else max_per_document
            ),
            reorder=opts.answer.context.reorder,
        )

        answerer = pipeline._need("answerer")
        deadline = _effective_budget(
            opts.budget.deadline_s,
            pipeline.spec.primary_answerer(),
            "options.budget.deadline_s",
        )
        # The filter outlives the initial retrieval: every tool search an agentic answerer
        # runs inside this turn must stay inside the same documents (ADR-0010). The facade
        # reads it from the context, so a plugin that forgets `opts.flt` cannot widen it.
        token = _REQUEST_FILTER.set(answer_opts.flt)
        hit_pool: dict[str, Hit] = {h.chunk.id: h for h in found}
        pool_token = _TURN_HITS.set(hit_pool)
        try:
            with pipeline._tracer.span("stage.answerer.answer", {"plugin": answerer.name}):
                try:
                    with anyio.fail_after(deadline):
                        answer = await answerer.answer(query, found, answer_opts)
                except TimeoutError as exc:
                    raise DeadlineExceeded(
                        f"answerer:{answerer.name} exceeded {deadline}s"
                    ) from exc
            answer = pipeline._finalize(answer, found)
            if escalate and answer.refused is True:
                answer = await pipeline._escalate(
                    query, answer, found, answer_opts, collect, searched, steps=steps
                )
        finally:
            _TURN_HITS.reset(pool_token)
            _REQUEST_FILTER.reset(token)
        collected = tuple(steps[key] for key in sorted(steps))
        if collected:
            answer = answer.model_copy(update={"steps": collected})
        if progress is not None:
            progress(AnswerCompleted(answer=answer))
        return answer


async def _escalate(
    pipeline: Pipeline,
    query: str,
    first: Answer,
    found: list[Hit],
    answer_opts: AnswerOptions,
    collect: Callable[[ProgressEvent], None],
    searched: Sequence[str],
    steps: dict[int, AgentStep],
) -> Answer:
    """Run the deeper answerer with what the first one already saw.

    `prior` carries the refusal, every chunk the first pass saw - the retrieved `found`
    plus what its own tool searches surfaced (`searched`) - and the queries it already
    ran. Without the queries a deeper model repeats them blind; without the tool hits it
    re-reads fragments the first pass paid for.

    The first answer stays the fallback: a deeper answerer that fails, times out or
    exceeds its slice of the budget must not turn an honest refusal into an error. Its
    refusal, when it refuses too, is returned instead of the first one - it knows what
    it searched and that is the useful text.
    """
    target = pipeline.spec.escalation_target()
    if target is None:
        return first
    deeper = pipeline._escalations.get(target.id)
    if deeper is None:
        return first

    ordered = tuple(steps[key] for key in sorted(steps))
    prior = PriorAttempt(
        refusal_text=first.text,
        chunk_ids=tuple(dict.fromkeys([*(hit.chunk.id for hit in found), *searched])),
        queries=tuple(step.query for step in ordered if step.query),
    )
    # The deeper plugin receives opts.prior with refusal_text, chunk_ids, and queries.
    # Refusal text is not duplicated as an assistant turn in history.
    history = answer_opts.history
    offset = max(steps, default=0)

    def shifted(event: ProgressEvent) -> None:
        # Both phases share one step list, so the second phase restarts after the
        # hand-off step instead of overwriting it: `offset + 1` is the escalate step,
        # and the deeper answerer's first move is `offset + 2`.
        moved = (
            event.model_copy(update={"step": event.step + offset + 1})
            if isinstance(event, (StepStarted, HitsFound))
            else event
        )
        collect(moved)

    collect(StepStarted(step=offset + 1, kind="escalate", query=query))
    deep_opts = answer_opts.model_copy(
        update={"prior": prior, "history": history, "progress": shifted}
    )
    budget = min(pipeline.spec.options.budget.escalation_s, pipeline.spec.options.budget.deadline_s)
    budget = _effective_budget(budget, target, "options.budget.escalation_s")
    started = time.monotonic()
    name = target.id or target.plugin
    try:
        with anyio.fail_after(budget):
            deep = await deeper.answer(query, found, deep_opts)
    except (OcrRagError, TimeoutError) as exc:
        # A timeout carries no message of its own, and "failed:" with nothing after it
        # is not a diagnostic: name the slice and the class instead.
        reason = str(exc).strip() or (
            f"{type(exc).__name__} after {budget:g}s"
            if isinstance(exc, TimeoutError)
            else type(exc).__name__
        )
        log.warning("escalation to answerer:%s failed: %s", name, reason)
        failed = EscalationInfo(
            answerer=name,
            outcome="failed",
            first_refusal=first.text[:400],
            prior_chunks=len(prior.chunk_ids),
            seconds=round(time.monotonic() - started, 1),
            error=reason[:200],
        )
        return first.model_copy(update={"escalation": failed})
    pool = _TURN_HITS.get()
    if pool is not None:
        effective_hits = [pool[cid] for cid in searched if cid in pool] + [
            h for h in found if h.chunk.id not in searched
        ]
    else:
        effective_hits = found
    deep = pipeline._finalize(deep, effective_hits)
    info = EscalationInfo(
        answerer=name,
        outcome="refused" if deep.refused else "answered",
        first_refusal=first.text[:400],
        prior_chunks=len(prior.chunk_ids),
        seconds=round(time.monotonic() - started, 1),
    )
    return deep.model_copy(update={"escalation": info})


def _finalize(pipeline: Pipeline, answer: Answer, hits: list[Hit]) -> Answer:
    if answer.citations or answer.refused:
        return answer
    if not pipeline.spec.options.answer.auto_citations:
        return answer

    def cite(hit: Hit) -> Citation:
        snippet = citation_snippet(hit.chunk.text, claim=answer.text)
        return Citation(
            document_id=hit.chunk.document_id,
            chunk_id=hit.chunk.id,
            page_from=hit.chunk.page_from,
            page_to=hit.chunk.page_to,
            snippet=snippet,
            # The same cut, printed as lines: a dock that has only `snippet` re-cuts markup
            # and glues the rows of a table into one paragraph (ADR-0031, ADR-0118).
            snippet_plain=snippet,
            source=hit.source,
            block_ids=hit.chunk.block_ids,
            # The rows the snippet shows travel with their headings when the answer's words
            # landed in a table. A citation a plugin answerer built fills neither field:
            # the plugin never cut this window, and the client prints the text.
            table_row=table_row_window(hit.chunk.text, window=snippet),
            # An auto-citation exists because the answer marked no evidence of its own, so
            # there is no sentence to quote: the claim stays empty and the dock shows the
            # snippet alone, as it did before.
        )

    citations = tuple(cite(hit) for hit in hits[: pipeline.spec.options.answer.max_citations])
    return answer.model_copy(update={"citations": citations, "grounding": "auto"})
