"""The answer predictor: retrieval ids stay retrieval, the answerer supplies the answer."""

from __future__ import annotations

from ocrrag_core import Answer, Chunk, Citation, Hit, LlmFailed
from ocrrag_eval import AnswerRecord, Dataset, Question, predict_answers


class _StubPipeline:
    """Duck-typed stand-in: `predict_answers` only calls `retrieve` and `ask`."""

    def __init__(self) -> None:
        self.asked_hits: tuple[Hit, ...] | None = None
        self.hit = Hit(
            chunk=Chunk(
                id="c1",
                document_id="d1",
                text="срок оплаты 30 дней",
                order=0,
                page_from=1,
                page_to=1,
            ),
            score=0.9,
            score_kind="cosine",
        )
        self.answers = {
            "какой срок оплаты": Answer(
                text="30 дней [c1]",
                citations=(
                    Citation(
                        document_id="d1",
                        chunk_id="c1",
                        page_from=1,
                        page_to=1,
                        snippet="срок оплаты 30 дней",
                    ),
                ),
            ),
            "вопрос вне корпуса": Answer(
                text="В документах нет ответа.",
                refused=True,
            ),
        }

    async def retrieve(self, query: str, *, k: int | None = None) -> tuple[Hit, ...]:
        return (self.hit,)

    async def ask(self, query: str, *, hits: tuple[Hit, ...] | None = None) -> Answer:
        self.asked_hits = hits
        return self.answers[query]


DATASET = Dataset(
    name="answers",
    questions=(
        Question(
            id="q1",
            query="какой срок оплаты",
            relevant_chunk_ids=("c1",),
            reference_answer="30 дней",
        ),
        Question(id="r1", query="вопрос вне корпуса", must_refuse=True),
    ),
)


async def test_predict_answers_records_citations_and_explicit_refusal() -> None:
    pipeline = _StubPipeline()
    predictions = await predict_answers(pipeline, DATASET, k=40)

    assert pipeline.asked_hits == (pipeline.hit,), "ask reuses the scored retrieval"
    assert [prediction.id for prediction in predictions] == ["q1", "r1"]
    assert predictions[0].chunk_ids == ("c1",), "retrieval ids, not citation ids"
    assert predictions[0].answer == AnswerRecord(
        text="30 дней [c1]", citations=("c1",), refused=None
    )
    assert predictions[1].answer is not None
    assert predictions[1].answer.refused is True, "only the explicit field is trusted"


async def test_predict_answers_leaves_an_unflagged_answer_unrecorded() -> None:
    class _NoFlag(_StubPipeline):
        async def ask(self, query: str, *, hits: tuple[Hit, ...] | None = None) -> Answer:
            return Answer(text="30 дней", citations=())

    predictions = await predict_answers(_NoFlag(), DATASET, k=5)
    assert predictions[0].answer == AnswerRecord(text="30 дней", citations=(), refused=None)


async def test_predict_answers_records_a_transport_failure_and_keeps_going() -> None:
    """One slow turn must not abort a run of hours; permanent errors still abort."""

    class _Flaky(_StubPipeline):
        async def ask(self, query: str, *, hits: tuple[Hit, ...] | None = None) -> Answer:
            if query == "какой срок оплаты":
                raise LlmFailed("chat transport error: timeout")
            return Answer(text="ОТКАЗ", refused=True)

    predictions = await predict_answers(_Flaky(), DATASET, k=5)

    assert [prediction.id for prediction in predictions] == ["q1", "r1"]
    assert predictions[0].chunk_ids == ("c1",), "retrieval still describes the retrieval stage"
    assert predictions[0].answer == AnswerRecord(text="", citations=(), refused=None)
    assert predictions[1].answer == AnswerRecord(text="ОТКАЗ", citations=(), refused=True)


async def test_predict_answers_passes_escalate_and_records_escalation_info() -> None:
    from ocrrag_core import EscalationInfo

    class _EscalatingPipeline(_StubPipeline):
        def __init__(self) -> None:
            super().__init__()
            self.escalate_called: bool = False

        async def ask(
            self,
            query: str,
            *,
            hits: tuple[Hit, ...] | None = None,
            escalate: bool = False,
        ) -> Answer:
            self.escalate_called = escalate
            return Answer(
                text="30 дней [c1]",
                citations=(
                    Citation(
                        document_id="d1",
                        chunk_id="c1",
                        page_from=1,
                        page_to=1,
                        snippet="30 дней",
                    ),
                ),
                escalation=EscalationInfo(
                    answerer="rewrite",
                    outcome="answered",
                    first_refusal="нет данных",
                    prior_chunks=1,
                    seconds=1.23,
                ),
            )

    pipeline = _EscalatingPipeline()
    predictions = await predict_answers(pipeline, DATASET, k=5, escalate=True)

    assert pipeline.escalate_called is True
    assert predictions[0].answer is not None
    assert predictions[0].answer.escalation is not None
    assert predictions[0].answer.escalation.answerer == "rewrite"
    assert predictions[0].answer.escalation.outcome == "answered"
    assert predictions[0].answer.escalation.seconds == 1.23
