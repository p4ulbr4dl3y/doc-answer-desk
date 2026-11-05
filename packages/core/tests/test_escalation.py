"""Escalation: a second answerer runs only on demand, only after a typed refusal."""

from __future__ import annotations

import anyio
import pytest
from helpers import default_options, make_registry
from ocrrag_core import (
    Answer,
    AnswerOptions,
    Citation,
    ConfigError,
    HitsFound,
    OcrRagError,
    Pipeline,
    PipelineSpec,
    PriorAttempt,
    StageRef,
    StepStarted,
    validate_structure,
)
from ocrrag_core.testing import FakeAnswerer
from ocrrag_core.types import Chunk, Hit


class _RecordingAnswerer(FakeAnswerer):
    """An answerer whose verdict and observed options are test-controlled."""

    def __init__(
        self,
        *,
        refused: bool | None = False,
        text: str = "ответ",
        fail: bool = False,
    ) -> None:
        super().__init__()
        self.calls: list[AnswerOptions] = []
        self.refused = refused
        self.text = text
        self.fail = fail

    async def answer(self, query: str, hits: list[Hit], opts: AnswerOptions) -> Answer:  # type: ignore[override]
        self.calls.append(opts)
        if self.fail:
            raise OcrRagError("deep answerer is down")
        return Answer(text=self.text, refused=self.refused)


class _SearchingRefusal(_RecordingAnswerer):
    """Refuses after two tool searches, the way the agent plugin reports them."""

    def __init__(self) -> None:
        super().__init__(refused=True, text="ОТКАЗ: нет данных")

    async def answer(self, query: str, hits: list[Hit], opts: AnswerOptions) -> Answer:  # type: ignore[override]
        answer = await super().answer(query, hits, opts)
        sink = opts.progress
        assert sink is not None, "the pipeline must always install a collector"
        for step, (term, found) in enumerate(
            (("штраф", ("tool-1",)), ("оплата", ("tool-2", "a"))), 1
        ):
            sink(StepStarted(step=step, kind="tool_search", query=term))
            sink(
                HitsFound(
                    step=step,
                    kind="tool_search",
                    query=term,
                    hits=_citations(*found),
                )
            )
        return answer


class _SearchingDeep(_RecordingAnswerer):
    """Answers after one tool search, with its own step numbering starting at 1."""

    def __init__(self) -> None:
        super().__init__(refused=False, text="нашёл")

    async def answer(self, query: str, hits: list[Hit], opts: AnswerOptions) -> Answer:  # type: ignore[override]
        answer = await super().answer(query, hits, opts)
        sink = opts.progress
        assert sink is not None, "the pipeline must always install a collector"
        sink(StepStarted(step=1, kind="tool_search", query="синоним"))
        sink(
            HitsFound(
                step=1,
                kind="tool_search",
                query="синоним",
                hits=_citations("deep-1"),
            )
        )
        return answer


def _hits(*ids: str) -> list[Hit]:
    return [
        Hit(
            chunk=Chunk(
                id=chunk_id,
                document_id="d",
                text=f"текст {chunk_id}",
                order=index,
                page_from=0,
                page_to=0,
            ),
            score=1.0,
            score_kind="cosine",
        )
        for index, chunk_id in enumerate(ids)
    ]


def _citations(*ids: str) -> tuple[Citation, ...]:
    return tuple(
        Citation(
            document_id="d",
            chunk_id=chunk_id,
            page_from=0,
            page_to=0,
            snippet=f"фрагмент {chunk_id}",
        )
        for chunk_id in ids
    )


def _spec(*, escalate_to: str = "deep", target_id: str = "deep") -> PipelineSpec:
    stages = (
        StageRef(port="connector", plugin="fake"),
        StageRef(port="ocr", plugin="fake"),
        StageRef(port="chunker", plugin="fake"),
        StageRef(port="embedder", plugin="fake"),
        StageRef(port="store", plugin="fake"),
        StageRef(port="answerer", plugin="primary", escalate_to=escalate_to),
        StageRef(port="answerer", plugin="deep", id=target_id),
    )
    return PipelineSpec(
        corpus="test",
        corpus_version="v1",
        options=default_options(),
        stages=stages,
    )


def test_two_answerers_need_an_escalation_target() -> None:
    stages = (
        StageRef(port="answerer", plugin="primary"),
        StageRef(port="answerer", plugin="deep", id="deep"),
    )
    spec = PipelineSpec(options=default_options(), stages=stages)
    with pytest.raises(ConfigError, match="escalate_to"):
        validate_structure(spec)


def test_escalation_target_must_exist() -> None:
    with pytest.raises(ConfigError, match="escalate_to"):
        validate_structure(_spec(escalate_to="nowhere"))


def test_chain_is_one_step_deep() -> None:
    stages = (
        StageRef(port="answerer", plugin="primary", escalate_to="middle"),
        StageRef(port="answerer", plugin="middle", id="middle", escalate_to="deep"),
        StageRef(port="answerer", plugin="deep", id="deep"),
    )
    spec = PipelineSpec(options=default_options(), stages=stages)
    with pytest.raises(ConfigError, match="at most two answerer stages"):
        validate_structure(spec)


def test_single_answerer_cannot_escalate() -> None:
    stages = (StageRef(port="answerer", plugin="primary", escalate_to="deep"),)
    spec = PipelineSpec(options=default_options(), stages=stages)
    with pytest.raises(ConfigError, match="no other answerer stage"):
        validate_structure(spec)


async def _build(
    primary: _RecordingAnswerer, deep: _RecordingAnswerer, *, spec: PipelineSpec | None = None
) -> Pipeline:
    registry = make_registry(answerer={"primary": lambda: primary, "deep": lambda: deep})
    return await Pipeline.build(spec or _spec(), registry)


async def test_escalation_runs_only_when_asked_and_refused() -> None:
    primary = _RecordingAnswerer(refused=True, text="ОТКАЗ: нет данных")
    deep = _RecordingAnswerer(refused=False, text="нашёл")
    pipeline = await _build(primary, deep)
    try:
        hits = _hits("a", "b")
        lazy = await pipeline.ask("аренда", hits=hits)
        assert lazy.escalated is False
        assert lazy.escalation is None, "the first answerer never fills escalation"
        assert deep.calls == [], "escalation must be off by default"

        deep_answer = await pipeline.ask("аренда", hits=hits, escalate=True)
    finally:
        await pipeline.aclose()

    assert deep_answer.escalated is True
    assert deep_answer.escalation is not None
    assert deep_answer.escalation.answerer == "deep"
    assert deep_answer.escalation.outcome == "answered"
    assert deep_answer.text == "нашёл"
    assert len(deep.calls) == 1
    prior = deep.calls[0].prior
    assert isinstance(prior, PriorAttempt)
    assert prior.refusal_text == "ОТКАЗ: нет данных"
    assert prior.chunk_ids == ("a", "b"), "the deeper answerer must know what was read"
    assert PriorAttempt.model_validate(prior.model_dump()) == prior, (
        "prior crosses the port as plain data"
    )
    assert deep.calls[0].history[-1].role == "assistant"
    assert deep.calls[0].history[-1].text == "ОТКАЗ: нет данных"
    kinds = [step.kind for step in deep_answer.steps]
    assert "escalate" in kinds


async def test_the_deep_pass_gets_the_queries_and_chunks_of_the_first_one() -> None:
    """A deeper model told what was searched and read does not repeat it blind."""
    primary = _SearchingRefusal()
    deep = _RecordingAnswerer(refused=False, text="нашёл")
    pipeline = await _build(primary, deep)
    try:
        answer = await pipeline.ask("аренда", hits=_hits("a", "b"), escalate=True)
    finally:
        await pipeline.aclose()

    assert answer.escalated is True
    prior = deep.calls[0].prior
    assert prior is not None
    assert prior.queries == ("штраф", "оплата"), (
        "the second pass must know which queries the first one already ran"
    )
    assert prior.chunk_ids == ("a", "b", "tool-1", "tool-2"), (
        "retrieved chunks first, then the tool hits, without duplicates"
    )


async def test_the_escalate_step_survives_the_deep_pass() -> None:
    """The hand-off is a step of the answer, not a placeholder the next step overwrites."""
    primary = _SearchingRefusal()
    deep = _SearchingDeep()
    pipeline = await _build(primary, deep)
    try:
        answer = await pipeline.ask("аренда", hits=_hits("a", "b"), escalate=True)
    finally:
        await pipeline.aclose()

    assert [(step.step, step.kind) for step in answer.steps] == [
        (1, "tool_search"),
        (2, "tool_search"),
        (3, "escalate"),
        (4, "tool_search"),
    ]
    assert answer.steps[2].query == "аренда", "the hand-off names the question it deepens"
    assert answer.steps[3].query == "синоним", "the deeper pass starts after the hand-off"


async def test_an_answer_without_refusal_is_not_escalated() -> None:
    primary = _RecordingAnswerer(refused=False, text="ответ")
    deep = _RecordingAnswerer(refused=False)
    pipeline = await _build(primary, deep)
    try:
        answer = await pipeline.ask("аренда", escalate=True)
    finally:
        await pipeline.aclose()
    assert answer.escalated is False
    assert deep.calls == []


async def test_an_absent_verdict_is_not_a_refusal() -> None:
    primary = _RecordingAnswerer(refused=None, text="не знаю")
    deep = _RecordingAnswerer(refused=False)
    pipeline = await _build(primary, deep)
    try:
        answer = await pipeline.ask("аренда", escalate=True)
    finally:
        await pipeline.aclose()
    assert answer.escalated is False
    assert deep.calls == []


async def test_a_failing_deep_answerer_keeps_the_first_answer() -> None:
    primary = _RecordingAnswerer(refused=True, text="ОТКАЗ: нет данных")
    deep = _RecordingAnswerer(fail=True)
    pipeline = await _build(primary, deep)
    try:
        answer = await pipeline.ask("аренда", escalate=True)
    finally:
        await pipeline.aclose()
    assert answer.text == "ОТКАЗ: нет данных"
    assert answer.escalated is False
    assert answer.escalation is not None
    assert answer.escalation.outcome == "failed"
    assert "deep answerer is down" in answer.escalation.error


async def test_a_deep_refusal_replaces_the_first_one() -> None:
    primary = _RecordingAnswerer(refused=True, text="ОТКАЗ: нет данных")
    deep = _RecordingAnswerer(refused=True, text="ОТКАЗ: искал синонимы, нет")
    pipeline = await _build(primary, deep)
    try:
        answer = await pipeline.ask("аренда", escalate=True)
    finally:
        await pipeline.aclose()
    assert answer.escalated is True
    assert answer.refused is True
    assert answer.text == "ОТКАЗ: искал синонимы, нет"
    assert answer.escalation is not None
    assert answer.escalation.outcome == "refused"
    assert answer.escalation.first_refusal == "ОТКАЗ: нет данных"


async def test_escalation_budget_is_its_own_slice() -> None:
    primary = _RecordingAnswerer(refused=True, text="ОТКАЗ")

    class SlowDeep(_RecordingAnswerer):
        async def answer(self, query: str, hits: list[Hit], opts: AnswerOptions) -> Answer:
            await anyio.sleep(5)
            return Answer(text="поздно")

    spec = _spec().model_copy(
        update={
            "options": _spec().options.model_copy(
                update={"budget": _spec().options.budget.model_copy(update={"escalation_s": 0.05})}
            )
        }
    )
    pipeline = await _build(primary, SlowDeep(), spec=spec)
    try:
        answer = await pipeline.ask("аренда", escalate=True)
    finally:
        await pipeline.aclose()
    assert answer.text == "ОТКАЗ"
    assert answer.escalation is not None
    assert answer.escalation.outcome == "failed"
    assert "TimeoutError after 0.05s" in answer.escalation.error, (
        "a bare TimeoutError has no message; the slice and the class must be named"
    )
    assert answer.escalation.seconds < 1.0


async def test_description_publishes_the_deep_answerer() -> None:
    """A client learns "there is a second pass" from the built pipeline, not from the API."""
    primary = _RecordingAnswerer()
    deep = _RecordingAnswerer()
    pipeline = await _build(primary, deep)
    try:
        assert pipeline.description().escalation == "deep"
    finally:
        await pipeline.aclose()

    spec = _spec()
    single_stages = (
        *(stage for stage in spec.stages if stage.port != "answerer"),
        StageRef(port="answerer", plugin="primary"),
    )
    registry = make_registry(answerer={"primary": lambda: primary})
    single = await Pipeline.build(
        PipelineSpec(
            corpus="test", corpus_version="v1", options=default_options(), stages=single_stages
        ),
        registry,
    )
    try:
        assert single.description().escalation == "", (
            "a one-answerer pipeline must not advertise a deeper search it cannot run"
        )
    finally:
        await single.aclose()
