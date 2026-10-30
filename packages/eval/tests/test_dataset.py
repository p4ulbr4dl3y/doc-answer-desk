"""Dataset schema, JSONL round-trip and the label-free span builder."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ocrrag_core import Block, Chunk, ConfigError, Document, Page
from ocrrag_eval import (
    AnswerRecord,
    Dataset,
    Evidence,
    Prediction,
    Question,
    build_span_dataset,
    load_dataset,
    load_predictions,
    queries_fingerprint,
    resolve_evidence,
    select_split,
    write_dataset,
    write_predictions,
)
from pydantic import ValidationError


def _document(*texts: str, kind: str = "text", document_id: str = "doc-1") -> Document:
    return Document(
        id=document_id,
        source="synthetic",
        content_hash="0",
        pages=(
            Page(
                index=0,
                blocks=tuple(
                    Block(id=f"p0-b{index}", type=kind, text=text)
                    for index, text in enumerate(texts)
                ),
            ),
        ),
    )


def _chunks(*texts: str, document_id: str = "doc-1") -> tuple[Chunk, ...]:
    return tuple(
        Chunk(
            id=f"c{index}",
            document_id=document_id,
            text=text,
            order=index,
            page_from=0,
            page_to=0,
        )
        for index, text in enumerate(texts)
    )


def _question(
    identifier: str = "q1", *, query: str = "сколько страниц", relevant: bool = True
) -> Question:
    return Question(
        id=identifier,
        query=query,
        relevant_chunk_ids=("c1",) if relevant else (),
        relevant_doc_ids=("doc-1",),
    )


def test_dataset_round_trips_through_jsonl(tmp_path: Path) -> None:
    dataset = Dataset(name="golden", questions=(_question("q1"), _question("q2")))
    target = tmp_path / "golden.jsonl"
    write_dataset(target, dataset)

    loaded = load_dataset(target)

    assert loaded.name == "golden"
    assert loaded.questions == dataset.questions


def test_blank_lines_are_ignored(tmp_path: Path) -> None:
    target = tmp_path / "golden.jsonl"
    target.write_text(
        json.dumps(_question().model_dump(mode="json"), ensure_ascii=False) + "\n\n",
        encoding="utf-8",
    )

    assert len(load_dataset(target).questions) == 1


def test_duplicate_question_ids_are_refused() -> None:
    with pytest.raises(ValidationError, match="duplicate question id"):
        Dataset(name="x", questions=(_question("q1"), _question("q1")))


def test_an_answerable_question_needs_relevance() -> None:
    with pytest.raises(ValidationError, match="needs evidence, relevant_chunk_ids"):
        Question(id="q", query="вопрос", must_refuse=False)


def test_a_refusal_question_cannot_carry_relevance() -> None:
    with pytest.raises(ValidationError, match="cannot carry relevant ids"):
        Question(id="q", query="вопрос", relevant_chunk_ids=("c",), must_refuse=True)


def test_a_malformed_line_names_its_number(tmp_path: Path) -> None:
    target = tmp_path / "broken.jsonl"
    valid = json.dumps(_question().model_dump(mode="json"), ensure_ascii=False)
    target.write_text(f"{valid}\nnot json\n", encoding="utf-8")

    with pytest.raises(ConfigError, match=r"broken\.jsonl:2: not JSON"):
        load_dataset(target)


def test_an_empty_dataset_is_an_error(tmp_path: Path) -> None:
    target = tmp_path / "empty.jsonl"
    target.write_text("\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="no questions"):
        load_dataset(target)


def test_fingerprint_follows_queries_not_labels() -> None:
    first = Dataset(name="x", questions=(_question("q1"),))
    relabelled = Dataset(
        name="x",
        questions=(Question(id="q1", query="сколько страниц", relevant_chunk_ids=("other",)),),
    )
    changed = Dataset(name="x", questions=(_question("q1", query="другой вопрос"),))

    assert queries_fingerprint(first) == queries_fingerprint(relabelled)
    assert queries_fingerprint(first) != queries_fingerprint(changed)


def test_spans_become_questions_that_point_at_their_chunk() -> None:
    text = (
        "Документ описывает порядок подачи заявления и сроки его рассмотрения, "
        "а также перечень прилагаемых документов."
    )
    document = _document(text)
    dataset = build_span_dataset("spans", [document], _chunks(text), per_document=1)

    (question,) = dataset.questions
    assert question.query == text
    assert question.relevant_chunk_ids == ("c0",)
    assert question.relevant_doc_ids == ("doc-1",)
    assert question.query in _chunks(text)[0].text


def test_every_span_lands_inside_every_labelled_chunk() -> None:
    first = (
        "Первый раздел описывает порядок подачи заявления и сроки его рассмотрения "
        "уполномоченным органом."
    )
    second = (
        "Второй раздел перечисляет документы, которые заявитель прикладывает "
        "к заявлению вместе с описью."
    )
    document = _document(first, second)
    chunks = _chunks(f"{first}\n{second}")
    dataset = build_span_dataset("spans", [document], chunks, per_document=10)

    assert len(dataset.questions) == 2
    for question in dataset.questions:
        assert question.relevant_chunk_ids == ("c0",)
        assert question.query in chunks[0].text


def test_a_span_repeated_in_a_document_is_one_question() -> None:
    text = "Повторяющийся заголовок раздела присутствует на каждой странице документа подряд."
    document = _document(text, text)
    chunks = _chunks(text, text)

    dataset = build_span_dataset("spans", [document], chunks, per_document=10)

    (question,) = dataset.questions
    assert question.relevant_chunk_ids == ("c0", "c1")


def test_short_and_markup_blocks_are_skipped() -> None:
    short = "коротко"
    markup = "<table><tr><td>ячейка</td></tr></table>" + " " * 100
    document = _document(short, markup)
    chunks = _chunks(short, markup)

    with pytest.raises(ConfigError, match="no span survived"):
        build_span_dataset("spans", [document], chunks, per_document=1)


def test_a_dropped_block_produces_no_question() -> None:
    kept = "Этот блок остался в чанке и содержит достаточно символов для запроса к индексу поиска."
    dropped = (
        "Этот блок был выброшен как колонтитул и в чанк не попал вовсе, хотя он достаточно длинный."
    )
    document = _document(kept, dropped)
    chunks = _chunks(kept)

    dataset = build_span_dataset("spans", [document], chunks, per_document=5)

    assert [question.query for question in dataset.questions] == [kept]


def test_sampling_is_even_deterministic_and_bounded() -> None:
    texts = [f"Раздел {index}: " + "текст " * 20 for index in range(10)]
    document = _document(*texts)

    first = build_span_dataset("spans", [document], _chunks(*texts), per_document=3)
    again = build_span_dataset("spans", [document], _chunks(*texts), per_document=3)

    assert first == again
    assert len(first.questions) == 3
    assert [question.query for question in first.questions] == [
        question.query for question in again.questions
    ]


def test_long_blocks_are_cut_at_a_word_boundary() -> None:
    text = "слово " * 100
    document = _document(text)
    (question,) = build_span_dataset("spans", [document], _chunks(text), per_document=1).questions

    assert len(question.query) <= 240
    assert question.query == question.query.rstrip()
    assert question.query in text


def test_per_document_must_be_positive() -> None:
    with pytest.raises(ConfigError, match="per_document"):
        build_span_dataset("spans", [], (), per_document=0)


def _golden(quote: str, document_id: str = "doc-1", page: int = 1) -> Question:
    return Question(
        id="g1",
        query="какой срок рассмотрения заявления",
        type="fact",
        evidence=(Evidence(document_id=document_id, page=page, quote=quote),),
    )


def test_evidence_resolves_to_the_chunk_that_contains_the_quote() -> None:
    quote = "срок рассмотрения заявления не превышает тридцати рабочих дней"
    chunks = _chunks("преамбула документа без нужных слов", quote + " с даты регистрации")

    (question,) = resolve_evidence(
        Dataset(name="golden", questions=(_golden(quote),)), chunks
    ).questions

    assert question.relevant_chunk_ids == ("c1",)
    assert question.relevant_doc_ids == ("doc-1",)


def test_a_quote_that_spans_two_chunks_labels_both() -> None:
    first = "заявление рассматривается уполномоченным органом в течение тридцати"
    second = "рабочих дней со дня его регистрации в установленном порядке"
    chunks = _chunks(first, second)

    (question,) = resolve_evidence(
        Dataset(name="golden", questions=(_golden(f"{first} {second}"),)), chunks
    ).questions

    assert question.relevant_chunk_ids == ("c0", "c1")


def test_evidence_matching_ignores_whitespace_and_layout() -> None:
    quote = "приём документов ведётся по адресу указанному на сайте"
    chunks = _chunks("Преамбула.\nприём   документов ведётся по адресу\nуказанному на сайте.")

    (question,) = resolve_evidence(
        Dataset(name="golden", questions=(_golden(quote, page=7),)), chunks
    ).questions

    assert question.relevant_chunk_ids == ("c0",)


def test_a_quote_that_matches_nothing_names_the_question() -> None:
    chunks = _chunks("совершенно другой текст про порядок обжалования решений органа")

    with pytest.raises(ConfigError, match=r"g1: quote not found in doc-1 page 3"):
        resolve_evidence(
            Dataset(name="golden", questions=(_golden("текст которого нет в документе", page=3),)),
            chunks,
        )


def test_evidence_for_an_unknown_document_is_an_error() -> None:
    with pytest.raises(ConfigError, match="evidence document 'doc-x' is not in the corpus"):
        resolve_evidence(
            Dataset(name="golden", questions=(_golden("любой достаточно длинный текст", "doc-x"),)),
            _chunks("любой достаточно длинный текст про порядок работы органа"),
        )


def test_evidence_names_the_corpus_file_not_the_document_hash() -> None:
    """Annotators see file names; the pipeline uses content hashes. `documents` bridges them."""
    quote = "срок рассмотрения заявления не превышает тридцати рабочих дней"
    document = _document(quote + " с даты регистрации", document_id="c4ba0dbc").model_copy(
        update={"source": "corpus/procurement__site__doc-1.jsonl"}
    )

    (question,) = resolve_evidence(
        Dataset(name="golden", questions=(_golden(quote, "procurement__site__doc-1"),)),
        _chunks(quote + " с даты регистрации", document_id="c4ba0dbc"),
        (document,),
    ).questions

    assert question.relevant_chunk_ids == ("c0",)
    assert question.relevant_doc_ids == ("c4ba0dbc",)


def test_span_rows_pass_through_the_resolver_unchanged() -> None:
    dataset = Dataset(name="spans", questions=(_question("q1"),))

    assert resolve_evidence(dataset, _chunks("текст")) == dataset


def test_a_refusal_row_must_not_carry_evidence() -> None:
    with pytest.raises(ValidationError, match="cannot carry relevant ids"):
        Question(
            id="q",
            query="вопрос вне корпуса",
            must_refuse=True,
            evidence=(
                Evidence(document_id="doc-1", quote="достаточно длинная цитата для проверки"),
            ),
        )


def test_a_short_evidence_quote_is_refused() -> None:
    with pytest.raises(ValidationError, match="shorter than"):
        Evidence(document_id="doc-1", quote="коротко")


def _split_question(identifier: str, split: str) -> Question:
    return Question.model_validate(
        {
            "id": identifier,
            "query": "сколько страниц",
            "relevant_chunk_ids": ["c1"],
            "split": split,
        }
    )


def test_select_split_keeps_one_side_and_names_it() -> None:
    dataset = Dataset(
        name="golden",
        questions=(_split_question("q1", "dev"), _split_question("q2", "heldout")),
    )

    dev = select_split(dataset, "dev")

    assert [question.id for question in dev.questions] == ["q1"]
    assert dev.name == "golden:dev", "a snapshot must say which side produced it"
    assert select_split(dataset, "") is dataset


def test_a_split_without_rows_is_an_error() -> None:
    dataset = Dataset(name="golden", questions=(_split_question("q1", "dev"),))

    with pytest.raises(ConfigError, match="no question carries split='heldout'"):
        select_split(dataset, "heldout")


def test_an_unknown_split_label_is_refused() -> None:
    with pytest.raises(ValidationError):
        _split_question("q1", "test")


# --- recorded predictions ---------------------------------------------------


def test_predictions_round_trip_and_a_retrieval_row_stays_unchanged(tmp_path: Path) -> None:
    predictions = (
        Prediction(
            id="q1",
            chunk_ids=("c1",),
            document_ids=("d1",),
            answer=AnswerRecord(text="ответ", citations=("c1",), refused=False),
        ),
        Prediction(id="q2", chunk_ids=("c2",)),
    )
    target = tmp_path / "predictions.jsonl"

    write_predictions(target, predictions)

    assert load_predictions(target) == predictions
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert "answer" not in rows[1], "a retrieval-only row serialises as it did before"


def test_a_malformed_prediction_names_its_line(tmp_path: Path) -> None:
    target = tmp_path / "bad.jsonl"
    target.write_text('{"id": "q1"}\n', encoding="utf-8")

    with pytest.raises(ConfigError, match=r"bad\.jsonl:1: Field required"):
        load_predictions(target)


def test_a_prediction_with_a_blank_citation_is_refused() -> None:
    with pytest.raises(ValidationError, match="citations must not be empty"):
        AnswerRecord(text="ответ", citations=("c1", " "))
