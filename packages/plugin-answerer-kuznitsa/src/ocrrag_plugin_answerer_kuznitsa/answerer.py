"""Conversational 3-way corporate QA answerer (`answer | clarify | escalate`)."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

import httpx
from ocrrag_core import (
    AgentStep,
    Answer,
    AnswerOptions,
    Capabilities,
    Hit,
    MultiSearchFn,
    PermanentError,
    PluginDeps,
    SearchFn,
)
from ocrrag_lib_answer import (
    append_history,
    canonicalize_citation_markers,
    history_citations,
    marker_groups,
    normalize_citations_in_text,
    resolve_citations_lenient,
    select_hits,
    selection_attrs,
    strip_citation_markers,
    strip_tool_markup,
    user_message,
)
from ocrrag_lib_llm import ChatClient
from pydantic import BaseModel

from ._chat import EMPTY_ANSWER, TRUNCATED_MARKER, _Stats, chat_fitted, emit_typewriter
from .checks import (
    evidence_texts,
    make_judge_client,
    prune_weak_citations,
    unsupported_numbers,
    verify_answer,
)
from .condense import condense_and_search
from .junction import (
    clarify_options,
    clarify_question,
    focus_documents,
    is_definition_question,
    named_units,
)
from .records import answer_attrs, trace_record
from .repair import repair_citations, repair_followup_clarify
from .settings import KuznitsaSettings
from .smalltalk import (
    OVERRIDE_REPLY,
    SMALLTALK_REPLY,
    UNDECIDED_REPLY,
    is_instruction_override,
    is_smalltalk,
    is_undecided_reply,
    last_decision,
)
from .verdict import (
    CLARIFY_FALLBACK,
    ESCALATE_FALLBACK,
    DecisionKind,
    append_private_trace,
    chain_user_words,
    count_prior_clarifications,
    parse_kuznitsa_verdict,
)

log = logging.getLogger(__name__)


class KuznitsaAnswerer:
    """Conversational corporate regulation answerer with 3-way decision & loop/grounding guards."""

    name = "kuznitsa"
    protocol_version = "answerer@2"
    settings_model = KuznitsaSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        extra={
            "context_window": "32768",
            "agentic": "false",
            "tools": "0",
            "rewrite": "true",
            "clarify": "true",
        },
    )

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        condense_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = KuznitsaSettings()
        self._transport = transport
        self._condense_transport = condense_transport or transport
        self._client: ChatClient | None = None
        self._condense_client: ChatClient | None = None
        self._judge_client: ChatClient | None = None
        self._search: SearchFn | None = None
        self._search_many: MultiSearchFn | None = None

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self._settings = KuznitsaSettings.model_validate(config)
        self._search = deps.search
        self._search_many = deps.search_many

        body = {**self._settings.extra_body, **self._settings.response_format}
        if "chat_template_kwargs" not in body:
            body["chat_template_kwargs"] = {"enable_thinking": False}
        self._client = ChatClient(
            self._settings.base_url,
            model=self._settings.model,
            api_key=self._settings.api_key,
            headers=self._settings.headers,
            extra_body=body,
            timeout_s=self._settings.timeout_s,
            retry_attempts=self._settings.retry_attempts,
            retry_backoff_s=self._settings.retry_backoff_s,
            transport=self._transport,
        )

        condense_url = self._settings.condense_base_url or self._settings.base_url
        condense_model = self._settings.condense_model or self._settings.model
        condense_body = {**self._settings.extra_body, **self._settings.condense_response_format}
        if "chat_template_kwargs" not in condense_body:
            condense_body["chat_template_kwargs"] = {"enable_thinking": False}
        self._condense_client = ChatClient(
            condense_url,
            model=condense_model,
            api_key=self._settings.api_key,
            headers=self._settings.headers,
            extra_body=condense_body,
            timeout_s=self._settings.timeout_s,
            retry_attempts=self._settings.retry_attempts,
            retry_backoff_s=self._settings.retry_backoff_s,
            transport=self._condense_transport,
        )

        self._judge_client = make_judge_client(self._settings, self._transport)

    async def aclose(self) -> None:
        for client in (self._client, self._condense_client, self._judge_client):
            if client is not None:
                await client.aclose()
        self._client = None
        self._condense_client = None
        self._judge_client = None

    def with_trace_meta(self, meta: Mapping[str, Any]) -> None:
        self._settings = self._settings.model_copy(update={"trace_meta": dict(meta)})

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        if self._client is None or self._condense_client is None:
            raise PermanentError(f"{self.name}: answer() called before setup()")

        if is_smalltalk(query, opts.history):
            return await self._smalltalk(query, opts)
        if is_undecided_reply(query, opts.history):
            return await self._undecided(query, opts)
        if is_instruction_override(query):
            return await self._smalltalk(
                query, opts, reply=OVERRIDE_REPLY, guard="instruction_override_guard"
            )

        steps: list[AgentStep] = []
        effective_hits = list(hits)
        stats = _Stats()

        needs_condense = (
            bool(opts.history)
            or opts.prior is not None
            or not effective_hits
            or (
                self._settings.min_score > 0
                and all(h.score < self._settings.min_score for h in effective_hits)
            )
        )
        can_search = self._search_many is not None or self._search is not None
        rewritten_queries: list[str] = []
        effective_query = query

        if needs_condense and can_search:
            found, step, effective_query, rewritten_queries = await condense_and_search(
                self.name,
                self._condense_client,
                self._settings,
                self._search_many,
                self._search,
                query,
                opts,
                stats=stats,
            )
            if step is not None:
                steps.append(step)
            if found:
                seen_ids = {h.chunk.id for h in found}
                effective_hits = list(found) + [h for h in hits if h.chunk.id not in seen_ids]

        focus: frozenset[str] | None = None
        if self._settings.document_focus and effective_hits:
            focus = focus_documents(
                f"{query} {effective_query}",
                effective_hits,
                prefixes=self._settings.focus_unit_prefixes,
            )
            if focus:
                effective_hits = [h for h in effective_hits if h.chunk.document_id in focus]

        return await self._synthesize(
            query=query,
            effective_query=effective_query,
            hits=effective_hits,
            opts=opts,
            steps=tuple(steps),
            rewritten_queries=rewritten_queries,
            stats=stats,
            focus=focus,
        )

    async def _smalltalk(
        self,
        query: str,
        opts: AnswerOptions,
        *,
        reply: str = SMALLTALK_REPLY,
        guard: str = "smalltalk_guard",
    ) -> Answer:
        """A greeting or a lone number: say what the assistant is for, open no ticket."""
        await append_private_trace(
            self._settings.trace_dir,
            {
                **self._settings.trace_meta,
                "query": query,
                "decision": "clarify",
                "guard": guard,
            },
        )
        return Answer(
            text=reply,
            citations=(),
            grounding="answerer",
            refused=False,
            steps=(),
            attrs={
                "llm_calls": "0",
                "decision": "clarify",
                "clarify_rounds": str(count_prior_clarifications(opts.history)),
                "citations": "none",
                "verdict": guard,
                "model": self._settings.model,
            },
        )

    async def _undecided(self, query: str, opts: AnswerOptions) -> Answer:
        """«Затрудняюсь ответить» to our clarifying question: say so, and hand it to the Service.

        The case asks exactly this: when the question cannot be matched to one rule, the
        assistant says it cannot give one answer and involves the Quality Service. Asking
        the same question again (the live run did it word for word) or guessing one variant
        are the two wrong moves; the ticket carries the question that opened the chain.
        """
        await append_private_trace(
            self._settings.trace_dir,
            {
                **self._settings.trace_meta,
                "query": query,
                "decision": "escalate",
                "guard": "undecided",
            },
        )
        return Answer(
            text=UNDECIDED_REPLY,
            citations=(),
            grounding="answerer",
            refused=True,
            steps=(),
            attrs={
                "llm_calls": "0",
                "decision": "escalate",
                "missing_topic": chain_user_words(opts.history, query)[:140],
                "clarify_rounds": str(count_prior_clarifications(opts.history)),
                "citations": "none",
                "verdict": "undecided_guard",
                "model": self._settings.model,
                # A second «не знаю» after the hand-off continues it: the ticket that carries
                # the employee's question is already open, and a new one would be titled
                # «Затрудняюсь ответить».
                **({"escalation": "repeat"} if last_decision(opts.history) == "escalate" else {}),
            },
        )

    async def _synthesize(
        self,
        *,
        query: str,
        effective_query: str,
        hits: Sequence[Hit],
        opts: AnswerOptions,
        steps: tuple[AgentStep, ...],
        rewritten_queries: Sequence[str],
        stats: _Stats,
        focus: frozenset[str] | None = None,
    ) -> Answer:
        selection = select_hits(
            hits,
            max_hits=self._settings.max_hits,
            max_hit_chars=self._settings.max_hit_chars,
            max_chars=self._settings.max_context_chars,
        )
        seen = {hit.chunk.id: hit for hit in selection.hits}
        history_cits = history_citations(opts.history)
        prior_clarifies = count_prior_clarifications(opts.history)
        clarify_exhausted = prior_clarifies >= self._settings.max_clarify_rounds

        # Zero evidence in corpus -> deterministic escalation without risking hallucination.
        if not selection.hits and not history_cits:
            ans = Answer(
                text=ESCALATE_FALLBACK,
                citations=(),
                grounding="answerer",
                refused=True,
                steps=steps,
                attrs={
                    "llm_calls": str(stats.llm_calls),
                    **selection_attrs(selection),
                    "decision": "escalate",
                    "missing_topic": effective_query[:140],
                    "clarify_rounds": str(prior_clarifies),
                    "citations": "none",
                    "verdict": "empty_corpus_guard",
                    "model": self._settings.model,
                    "rewritten_queries": str(len(rewritten_queries)),
                },
            )
            await append_private_trace(
                self._settings.trace_dir,
                {
                    **self._settings.trace_meta,
                    "query": query,
                    "effective_query": effective_query,
                    "decision": "escalate",
                    "guard": "empty_corpus_guard",
                },
            )
            return ans

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self._settings.system_prompt}
        ]
        append_history(messages, opts.history, max_tokens=self._settings.max_history_tokens)
        history_count = len(messages) - 1

        prompt_q = (
            f"{query}\n(Контекст диалога: {effective_query})"
            if effective_query != " ".join(query.split()) and opts.history
            else query
        )
        turn_content = user_message(prompt_q, selection.text, prior=opts.prior)
        if clarify_exhausted:
            turn_content += (
                "\n\nВнимание: лимит уточняющих вопросов уже исчерпан. "
                "Решение 'clarify' ЗАПРЕЩЕНО — выбери 'answer' (если фрагментов достаточно) "
                "или 'escalate' (для передачи вопроса в Службу качества)."
            )
        messages.append({"role": "user", "content": turn_content})

        progress = None if self._settings.json_verdict else opts.progress
        on_token = getattr(opts, "on_token", None)
        reply = await chat_fitted(
            self._client,
            self._settings,
            messages,
            history_count=history_count,
            stats=stats,
            progress=progress,
            on_token=on_token,
        )

        raw_clean, stripped_markup = strip_tool_markup(reply.content.strip())
        verdict = parse_kuznitsa_verdict(raw_clean)
        guard_tripped = ""
        # A `clarify` after the employee named the unit (in their own words, not the
        # condensed query, which copies units from our own options), or when the question
        # pins one document, is a decision error: repeat once with `clarify` forbidden.
        # A vague reply («любое подразделение») keeps clarifying until the loop guard.
        if (
            verdict.decision == "clarify"
            and (prior_clarifies >= 1 or (focus is not None and len(focus) == 1))
            and not clarify_exhausted
            and self._settings.repair_followup_clarify
            and self._client is not None
            and named_units(
                chain_user_words(opts.history, query),
                prefixes=(
                    *self._settings.junction_unit_prefixes,
                    *self._settings.focus_unit_prefixes,
                ),
            )
        ):
            repaired_verdict = await repair_followup_clarify(
                self._client,
                messages,
                stats=stats,
                max_tokens=min(self._settings.max_tokens, 600),
            )
            if repaired_verdict is not None:
                verdict = repaired_verdict
                guard_tripped = (
                    "followup_clarify_repair" if prior_clarifies >= 1 else "focused_clarify_repair"
                )
        decision: DecisionKind = verdict.decision
        text = verdict.text
        options = verdict.clarify_options
        missing_topic = verdict.missing_topic

        # An answer that names no unit while the fragments span several documents is not
        # decidable: ask instead. An answer with figures no fragment holds is an invention,
        # not a junction - the number check below escalates it.
        own_words = chain_user_words(opts.history, query)
        invented = self._settings.number_check and unsupported_numbers(
            text, [h.chunk.text for h in selection.hits], own_words
        )
        # The question already pinned one regulation by its title words («в ИБ-пресейле»,
        # «в ДБРЦТ»): the other documents in the fragments are noise, not alternatives.
        pinned = focus is not None and len(focus) == 1
        if decision == "answer" and self._settings.junction_check and not invented and not pinned:
            junction = clarify_options(
                f"{own_words} {effective_query}",
                selection.hits,
                prefixes=self._settings.junction_unit_prefixes,
                exempt_markers=self._settings.junction_exempt_markers,
            )
            if junction:
                decision = "clarify"
                options = junction
                text = clarify_question(junction)
                guard_tripped = "junction_guard"

        # Budget spent and the employee's own words never named a unit: every round asked for
        # one and got none, so any answer is a guess - even when the condensed query already
        # pinned one document (it took the unit from our own options). Hand off instead.
        if (
            decision == "answer"
            and clarify_exhausted
            and self._settings.junction_check
            and not named_units(
                own_words,
                prefixes=(
                    *self._settings.junction_unit_prefixes,
                    *self._settings.focus_unit_prefixes,
                ),
            )
            and not is_definition_question(own_words)
        ):
            decision = "clarify"

        # Hard loop-guard: never exceed `max_clarify_rounds` consecutive clarifications.
        if decision == "clarify" and clarify_exhausted:
            decision = "escalate"
            options = ()
            missing_topic = missing_topic or effective_query[:140]
            text = (
                "После уточнения деталей в действующих регламентах не нашлось однозначного "
                "ответа на ваш запрос. Обращение передаётся в Службу качества."
            )
            guard_tripped = "clarify_loop_guard"

        markers = marker_groups(text)
        citations, marker_map = resolve_citations_lenient(
            [*verdict.citations, *markers], seen, history=history_cits, text=text
        )
        citations = citations[: opts.max_citations]
        repair_used = False

        # A correct answer that lost its address: one short repeat may recover the chunk id
        # from the fragments the model read. The repair may only pick ids from `seen`, so a
        # hallucinated citation is impossible; a still-empty verdict falls through to the
        # hard grounding guard below.
        if (
            decision == "answer"
            and self._settings.enforce_citations
            and not citations
            and self._settings.repair_citations
            and seen
        ):
            repair_used = True
            repaired = await repair_citations(
                self._client,
                messages,
                text,
                stats=stats,
                max_tokens=min(self._settings.max_tokens, 600),
            )
            if repaired:
                citations, marker_map = resolve_citations_lenient(
                    [*repaired, *markers], seen, history=history_cits, text=text
                )
                citations = citations[: opts.max_citations]

        if decision == "answer":
            citations = prune_weak_citations(text, citations, seen)

        if decision == "answer" and citations and (s := self._settings).verify_answer:
            check = await verify_answer(
                client=self._client,
                judge_client=self._judge_client,
                messages=messages,
                question=own_words,
                text=text,
                evidence=evidence_texts(citations, seen),
                shown=[h.chunk.text for h in selection.hits],
                check_numbers=s.number_check,
                check_relevance=s.relevance_check,
                stats=stats,
                max_tokens=min(s.max_tokens, 600),
                check_roles=s.role_check,
                evidence_ids=[c.chunk_id for c in citations],
            )
            guard_tripped = check.guard or guard_tripped
            if check.action == "replace" and check.verdict is not None:
                text, rv = check.verdict.text, check.verdict.citations
                citations, marker_map = resolve_citations_lenient(
                    [*rv, *marker_groups(text)], seen, history=history_cits, text=text
                )
                citations = citations[: opts.max_citations]
            elif check.action == "escalate":
                decision, options = "escalate", ()
                text = check.verdict.text if check.verdict else ESCALATE_FALLBACK

        # Hard grounding guard: an `answer` with zero verified citations cannot pass.
        if decision == "answer" and self._settings.enforce_citations and not citations:
            decision = "escalate"
            options = ()
            missing_topic = missing_topic or effective_query[:140]
            text = ESCALATE_FALLBACK
            guard_tripped = "ungrounded_guard"

        refused = decision == "escalate"
        if decision == "escalate":
            citations = []
            text = strip_citation_markers(text).strip() or ESCALATE_FALLBACK
            missing_topic = missing_topic or effective_query[:140]
        elif decision == "clarify":
            citations = []
            text = strip_citation_markers(text).strip() or CLARIFY_FALLBACK
            if "?" not in text:
                text = f"{text.rstrip('.!')}?"
        else:
            text = canonicalize_citation_markers(text, marker_map)
            text = normalize_citations_in_text(text, citations)

        if not text:
            text = EMPTY_ANSWER
        elif reply.finish_reason == "length" and decision == "answer":
            text += TRUNCATED_MARKER

        attrs = answer_attrs(
            stats=stats,
            selection=selection,
            history_citations=len(history_cits),
            citations=citations,
            stripped_markup=stripped_markup,
            json_verdict=self._settings.json_verdict,
            decision=decision,
            clarify_rounds=prior_clarifies,
            model=self._settings.model,
            rewritten_queries=len(rewritten_queries),
            focus_documents=len(focus or ()),
            options=options,
            missing_topic=missing_topic,
            guard_tripped=guard_tripped,
            verdict_citations=len(verdict.citations),
            repair_used=repair_used,
        )

        await append_private_trace(
            self._settings.trace_dir,
            trace_record(
                trace_meta=self._settings.trace_meta,
                query=query,
                effective_query=effective_query,
                decision=decision,
                options=options,
                missing_topic=missing_topic,
                guard_tripped=guard_tripped,
                citations=citations,
            ),
        )

        # The verdict JSON never streams, so without this the screen prints the whole
        # answer at once. Replay the finished text as paced deltas; a no-op unless the
        # stand enables `typewriter_cps`, production never sets it.
        await emit_typewriter(opts.progress, text, self._settings.typewriter_cps)

        return Answer(
            text=text,
            citations=tuple(citations),
            grounding="answerer",
            refused=refused,
            steps=steps,
            attrs=attrs,
        )
