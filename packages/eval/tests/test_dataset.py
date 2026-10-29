"""Dataset schema, JSONL round-trip and the label-free span builder."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ocrrag_core import Block, Chunk, ConfigError, Document, Page
from ocrrag_eval import (
    Dataset,
    Question,
    build_span_dataset,
    load_dataset,
    queries_fingerprint,
    write_dataset,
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
    with pytest.raises(ValidationError, match="needs relevant_chunk_ids or relevant_doc_ids"):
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
