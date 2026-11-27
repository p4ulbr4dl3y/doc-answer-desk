"""A "there is nothing here" row needs a world where that is true.

The stand used to read `fact_elsewhere=False` as "the corpus has nothing", and every question in
these sets was generated from a chunk, so the reference is in the index by construction. The
builder here makes the world actually empty by naming the document to drop, and the flag that
licences a give-up verdict is one only this builder sets.
"""

from __future__ import annotations

import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from deep_negative_rows import build, one_per_question  # noqa: E402


def row(query: str, *, elsewhere: bool, document: str = "doc1", body: int = 0) -> dict:
    return {
        "prompt": [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "Вопрос: " + query + "x" * body},
        ],
        "tools": [{"type": "function", "function": {"name": "search_documents"}}],
        "meta": {
            "id": f"{document}:search:ab",
            "query": query,
            "document_id": document,
            "source_chunk_id": "chunk1",
            "reference": "38,7",
            "fact_elsewhere": elsewhere,
        },
    }


def test_a_question_weighs_once_and_the_shortest_cut_wins() -> None:
    rows = [
        row("q1", elsewhere=True, body=100),
        row("q1", elsewhere=True),
        row("q2", elsewhere=True),
    ]
    picked = one_per_question(rows)
    assert [item["meta"]["query"] for item in picked] == ["q1", "q2"]
    assert len(picked[0]["prompt"][1]["content"]) < 30


def test_only_answerable_questions_become_negatives() -> None:
    """A control row is not evidence that the corpus lacks anything."""
    built, documents = build([row("q1", elsewhere=False), row("q2", elsewhere=True)])
    assert [item["meta"]["query"] for item in built] == ["q2"]
    assert documents == ["doc1"]


def test_the_row_says_which_document_makes_it_unanswerable() -> None:
    built, _ = build([row("q1", elsewhere=True, document="doc7")])
    meta = built[0]["meta"]
    assert meta["unanswerable"] is True
    assert meta["excluded_document"] == "doc7"
    # `fact_elsewhere` describes the plain pass's window; the negative world is a different claim.
    assert meta["fact_elsewhere"] is False
    # The id has to move too: two rows with one id collapse into one in `first_rows`.
    assert meta["id"].endswith(":unanswerable")


def test_the_question_and_the_tools_are_untouched() -> None:
    """The pair (asked with the document, asked without it) is the same question."""
    source = row("q1", elsewhere=True)
    built, _ = build([source])
    assert built[0]["prompt"] == source["prompt"]
    assert built[0]["tools"] == source["tools"]
