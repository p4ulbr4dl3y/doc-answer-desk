"""Numeric grounding is structural: no domain words, only cited text."""

from __future__ import annotations

from dataclasses import dataclass

from ocrrag_lib_answer import (
    VERIFICATION_REFUSAL,
    Grounding,
    citation_texts,
    ground_answer,
    number_set,
    verify_entities,
    verify_numbers,
)


def test_number_set_normalises_russian_and_spaces() -> None:
    assert number_set("30,29 тыс. руб. и 1 234 [abcdef0123456789]") == {"30.29", "1234"}


def test_supported_numbers_keep_the_answer() -> None:
    checked = verify_numbers("Расход 17,64 тыс. руб. [a].", ["<td>17,64</td>"])
    assert not checked.changed
    assert checked.text == "Расход 17,64 тыс. руб. [a]."


def test_unsupported_sentence_is_dropped() -> None:
    checked = verify_numbers(
        "Расход 17,64 тыс. руб. [a]. В 2019 году было 3,1 [b].",
        ["<td>17,64</td>", "<td>2024</td>"],
    )
    assert checked.changed
    assert checked.unsupported == ("2019", "3.1")
    assert checked.text == "Расход 17,64 тыс. руб. [a]."


def test_all_unsupported_leaves_an_empty_answer() -> None:
    checked = verify_numbers("Площадь 42,3 га [a].", ["<td>17,64</td>"])
    assert checked.empty


def test_marker_digits_are_not_numbers() -> None:
    checked = verify_numbers("Ответ [abcdef0123456789].", [])
    assert not checked.changed


@dataclass(frozen=True)
class _Chunk:
    text: str


@dataclass(frozen=True)
class _Hit:
    chunk: _Chunk


def test_citation_texts_reads_this_turn() -> None:
    @dataclass(frozen=True)
    class _Citation:
        chunk_id: str

    assert citation_texts([_Citation("a")], {"a": _Hit(_Chunk("text"))}, {}) == ["text"]


def test_new_name_must_be_in_cited_text() -> None:
    checked = verify_entities(
        "Столица Австралии — Сидней [a].", ["<td>Австралия, тариф</td>"], query="Столица Австралии?"
    )
    assert checked.empty
    assert "Сидней" in checked.unsupported


def test_question_name_may_be_echoed() -> None:
    checked = verify_entities(
        "Минтруда России издал приказ [a].",
        ["Минтруда России, приказ от 10 июня"],
        query="приказ Минтруда?",
    )
    assert not checked.changed


def test_quoted_title_is_checked() -> None:
    checked = verify_entities(
        "Роман «Сто лет одиночества» написан [a].", ["тариф на воду"], query="Кто написал?"
    )
    assert checked.empty


def _hit(chunk_id: str, text: str) -> object:
    from types import SimpleNamespace

    return SimpleNamespace(
        chunk=SimpleNamespace(
            id=chunk_id,
            document_id="d",
            text=text,
            page_from=1,
            page_to=1,
            block_ids=(),
        ),
        document_id="d",
        source="s",
        score=0.0,
    )


def test_ground_answer_turns_an_empty_answer_into_a_refusal() -> None:
    out = ground_answer(
        "   ",
        [],
        {},
        {},
        query="какие расходы?",
        max_citations=4,
    )
    assert out.refused
    assert out.text == VERIFICATION_REFUSAL
    assert not out.citations


def test_ground_answer_cites_a_shown_chunk_that_proves_the_number() -> None:
    seen = {"a": _hit("a", "расходы 17,64 тыс. руб.")}
    out = ground_answer(
        "Расходы составили 17,64 тыс. руб. [a].",
        [],
        seen,
        {},
        query="какие расходы?",
        max_citations=4,
    )
    assert out.text.startswith("Расходы")
    assert [c.chunk_id for c in out.citations] == ["a"]
    assert out.repaired


def test_ground_answer_refuses_an_answer_whose_cited_chunks_ignore_the_question() -> None:
    seen = {"a": _hit("a", "выручка от продаж за 2026 год: 10 340")}
    out = ground_answer(
        "Генеральным секретарём ООН в 2026 году является Галактионова И. [a].",
        [],
        seen,
        {},
        query="Кто генеральный секретарь ООН в 2026 году?",
        max_citations=4,
    )
    assert out.refused
    assert "coverage:" in out.status
    assert out.text == VERIFICATION_REFUSAL


def test_ground_answer_turns_a_prose_no_data_sentence_into_a_refusal() -> None:
    seen = {"a": _hit("a", "фрагмент о виде спорта")}
    out = ground_answer(
        "В фрагментах не найдено информации о виде спорта «игрой миллионов» [a].",
        [],
        seen,
        {},
        query="Какой вид спорта называется «игрой миллионов»?",
        max_citations=4,
    )
    assert out.refused
    assert out.status == "no_data"
    assert out.text == VERIFICATION_REFUSAL


def test_ground_answer_drops_an_invented_number_and_refuses_when_empty() -> None:
    seen = {"a": _hit("a", "расходы 17,64 тыс. руб.")}
    out = ground_answer(
        "Расходы составили 99,99 тыс. руб. [a].",
        [],
        seen,
        {},
        query="какие расходы?",
        max_citations=4,
    )
    assert out.refused
    assert out.text == VERIFICATION_REFUSAL
    assert not out.citations
    assert isinstance(out, Grounding)


# --- evidence contract: year, row and unit meet in one row ------------------


def _table(*rows: str) -> str:
    return (
        "<table><thead><tr><th>Показатель</th><th>Год</th><th>Сумма</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


def test_evidence_rejects_a_number_from_a_neighbouring_year() -> None:
    from ocrrag_lib_answer.evidence import verify_evidence

    cited = _table(
        "<tr><td>Ремонт</td><td>2023</td><td>10</td></tr>",
        "<tr><td>Ремонт</td><td>2027</td><td>20</td></tr>",
    )
    checked = verify_evidence(
        "Ремонт в 2027 году — 10 [a].", [cited], query="Сколько ремонт на 2027 год?"
    )
    assert checked.empty
    assert checked.dropped_sentences == 1


def test_evidence_keeps_the_number_in_the_asked_row() -> None:
    from ocrrag_lib_answer.evidence import verify_evidence

    cited = _table("<tr><td>Ремонт</td><td>2027</td><td>20</td></tr>")
    checked = verify_evidence(
        "Ремонт в 2027 году — 20 [a].", [cited], query="Сколько ремонт на 2027 год?"
    )
    assert not checked.changed


def test_evidence_rejects_a_number_from_another_row_of_the_same_year() -> None:
    from ocrrag_lib_answer.evidence import verify_evidence

    cited = _table(
        "<tr><td>Подвоз воды</td><td>2027</td><td>20</td></tr>",
        "<tr><td>Водоотведение</td><td>2027</td><td>30</td></tr>",
    )
    checked = verify_evidence(
        "Подвоз воды в 2027 году — 30 [a].",
        [cited],
        query="Сколько составит «подвоз воды» в 2027 году?",
    )
    assert checked.empty


def test_evidence_checks_a_date_not_only_its_year() -> None:
    from ocrrag_lib_answer.evidence import verify_evidence

    cited = _table("<tr><td>Активы</td><td>01.05.2028</td><td>20</td></tr>")
    checked = verify_evidence(
        "Активы на 01.04.2028 — 20 [a].",
        [cited],
        query="Активы на 01.04.2028?",
    )
    assert checked.empty


def test_evidence_checks_the_unit_in_the_same_row() -> None:
    from ocrrag_lib_answer.evidence import verify_evidence

    wrong = _table("<tr><td>Площадь</td><td>2027</td><td>20 км</td></tr>")
    checked = verify_evidence(
        "Площадь в 2027 году — 20 га [a].",
        [wrong],
        query="Сколько гектаров площадь в 2027 году?",
    )
    assert checked.empty
    right = _table("<tr><td>Площадь</td><td>2027</td><td>20 га</td></tr>")
    assert not verify_evidence(
        "Площадь в 2027 году — 20 га [a].",
        [right],
        query="Сколько гектаров площадь в 2027 году?",
    ).changed


def test_evidence_does_not_split_an_abbreviation_into_a_sentence() -> None:
    from ocrrag_lib_answer.evidence import verify_evidence

    cited = _table("<tr><td>Финансовые потребности</td><td>2027</td><td>12 264,26</td></tr>")
    checked = verify_evidence(
        "Финансовые потребности на 2027 год — 12 264,26 тыс. руб. [a].",
        [cited],
        query="Финансовые потребности на 2027 год?",
    )
    assert not checked.changed
    assert "12 264,26" in checked.text


def test_evidence_reads_the_year_from_a_wide_table_header() -> None:
    from ocrrag_lib_answer.evidence import verify_evidence

    cited = (
        "<table><thead><tr><th>Показатель</th><th>2023</th><th>2024</th></tr></thead>"
        "<tbody><tr><td>Ремонт</td><td>10</td><td>20</td></tr></tbody></table>"
    )
    assert not verify_evidence(
        "Ремонт в 2024 году — 20 [a].",
        [cited],
        query="Сколько ремонт на 2024 год?",
    ).changed
    assert verify_evidence(
        "Ремонт в 2024 году — 10 [a].",
        [cited],
        query="Сколько ремонт на 2024 год?",
    ).empty


def test_evidence_reads_the_year_from_a_caption_row() -> None:
    from ocrrag_lib_answer.evidence import verify_evidence

    cited = (
        "<table><tr><td>За 2023 год:</td><td>Финтех</td><td>Прочее</td></tr>"
        "<tr><td>Прочие услуги</td><td>839</td></tr></table>"
    )
    checked = verify_evidence(
        "«Прочие услуги» за 2023 год — 839 [a].",
        [cited],
        query="Сколько составили «прочие услуги» за 2023 год?",
    )
    assert not checked.changed
    assert "839" in checked.text


def test_evidence_aligns_a_malformed_row_with_its_header() -> None:
    from ocrrag_lib_answer.evidence import verify_evidence

    cited = (
        "<table><tr><th>Регион</th><th>Количество, чел.</th></tr>"
        "<tr><th>Ульяновская область</th><td>601</td><td>0,5</td></tr></table>"
    )
    checked = verify_evidence(
        "«Количество, чел.» для Ульяновской области — 601 [a].",
        [cited],
        query="Какова величина показателя «Количество, чел.» для Ульяновской области?",
    )
    assert not checked.changed


def test_evidence_still_rejects_a_neighbouring_year_in_a_multi_year_table() -> None:
    from ocrrag_lib_answer.evidence import verify_evidence

    cited = (
        "<table><tr><td>Показатель</td><td>2023</td><td>2024</td></tr>"
        "<tr><td>Прочие услуги</td><td>839</td><td>1 026</td></tr></table>"
    )
    checked = verify_evidence(
        "«Прочие услуги» за 2024 год — 839 [a].",
        [cited],
        query="Сколько составили «прочие услуги» за 2024 год?",
    )
    assert checked.empty


def test_evidence_repairs_the_citation_from_a_shown_row() -> None:
    from ocrrag_lib_answer.evidence import verify_evidence

    seen = {"a": _hit("a", _table("<tr><td>Ремонт</td><td>2023</td><td>10</td></tr>"))}
    candidate = _hit("b", _table("<tr><td>Ремонт</td><td>2027</td><td>20</td></tr>"))
    out = ground_answer(
        "Ремонт в 2027 году — 20 [a].",
        [],
        {**seen, "b": candidate},
        {},
        query="Сколько ремонт на 2027 год?",
        max_citations=4,
    )
    assert not out.refused
    assert [citation.chunk_id for citation in out.citations] == ["b"]
    assert out.repaired
    # Direct use keeps the API testable without a Hit object.
    direct = verify_evidence(
        "Ремонт в 2027 году — 20 [a].",
        [seen["a"].chunk.text],
        query="Сколько ремонт на 2027 год?",
        candidates={"b": candidate.chunk.text},
    )
    assert direct.added_citations == ("b",)
