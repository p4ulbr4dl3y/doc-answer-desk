"""A merge is a gate, not a `cat`: each test pins one way a later batch could poison a set.

The two shapes travel through the same code, so the tests use small synthetic rows: what matters is
that a foreign world, a self-contradicting label, a duplicate prompt and a two-split document are
all refused, and that a cap trims a family inside every split instead of emptying val.
"""

from __future__ import annotations

import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

import merge_sets  # noqa: E402


def plain_row(
    *,
    row_id: str = "a",
    question: str = "сколько",
    chunk: str = "1111111111111111",
    refused: bool = False,
    document: str = "doc1",
    split: str = "train",
    world: str = "v2",
    namespace: str = "ns",
) -> dict:
    target = {"text": "5 рублей [1111111111111111]", "refused": refused, "citations": []}
    if not refused:
        target["citations"] = [chunk]
    if refused:
        target["text"] = "ОТКАЗ: нет сведений."
    return {
        "id": row_id,
        "question": question,
        "messages": [
            {"role": "system", "content": "sys"},
            {
                "role": "user",
                "content": f"Вопрос: {question}\n\n[{chunk}] document={document} pages=1-1\nтекст",
            },
        ],
        "target": target,
        "meta": {
            "variant": "refusal" if refused else "positive",
            "source": "cell" if world == "v2" else "legacy-v1",
            "document_id": document,
            "split": split,
            "world": world,
            "namespace": namespace,
        },
    }


def search_row(
    *,
    row_id: str = "s1",
    variant: str = "stop",
    document: str = "doc1",
    split: str = "train",
    found: bool = True,
    index_hash: str = "a",
) -> dict:
    return {
        "id": row_id,
        "prompt": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "Вопрос: сколько"},
        ],
        "completion": [{"role": "assistant", "content": "{}"}],
        "tools": [{"type": "function"}],
        "meta": {
            "id": row_id,
            "variant": variant,
            "query": "сколько",
            "document_id": document,
            "split": split,
            "found_verbatim": found,
            "found_by_source_chunk": found,
            "index_hash": index_hash,
            "template_sha256": "t",
            "tools_sha256": "x",
            "search_k": 6,
        },
    }


def write(directory: pathlib.Path, rows: list[dict]) -> pathlib.Path:
    directory.mkdir(parents=True, exist_ok=True)
    for split in ("train", "val", "test"):
        part = [row for row in rows if row["meta"]["split"] == split]
        (directory / f"{split}.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in part)
        )
    return directory


def test_a_foreign_world_is_refused() -> None:
    rows = [(("base"), plain_row(row_id="v2")), ("extra", plain_row(row_id="v1", world="v1"))]
    dropped = __import__("collections").Counter()
    kept = merge_sets.merge(rows, shape="plain", dropped=dropped, allow_worlds={"v2"})
    assert [row["id"] for _, row in kept] == ["v2"]
    assert dropped["world-not-allowed"] == 1


def test_a_declared_world_is_admitted() -> None:
    rows = [
        ("base", plain_row(row_id="v2")),
        ("extra", plain_row(row_id="v1", world="v1", chunk="2222222222222222", namespace="ns1")),
    ]
    kept = merge_sets.merge(
        rows, shape="plain", dropped=__import__("collections").Counter(), allow_worlds={"v2", "v1"}
    )
    assert len(kept) == 2


def test_a_refusal_that_cites_is_not_a_row() -> None:
    row = plain_row(refused=True)
    row["target"]["citations"] = ["1111111111111111"]
    assert merge_sets.plain_shape(row) == "shape-refusal-cites"


def test_a_positive_without_citation_is_not_a_row() -> None:
    row = plain_row()
    row["target"]["citations"] = []
    assert merge_sets.plain_shape(row) == "shape-positive-without-citation"


def test_the_same_question_and_window_twice_keeps_one() -> None:
    rows = [("base", plain_row(row_id="a")), ("extra", plain_row(row_id="b"))]
    dropped = __import__("collections").Counter()
    kept = merge_sets.merge(rows, shape="plain", dropped=dropped)
    assert len(kept) == 1
    assert dropped["duplicate-question-and-window"] == 1


def test_one_prompt_with_two_labels_loses_both() -> None:
    answer = plain_row(row_id="a")
    deny = plain_row(row_id="b", refused=True)
    deny["messages"] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": answer["messages"][1]["content"]},
    ]
    dropped = __import__("collections").Counter()
    kept = merge_sets.merge([("base", answer), ("extra", deny)], shape="plain", dropped=dropped)
    assert kept == []
    assert dropped["prompt-with-two-labels"] == 2


def test_a_document_never_lands_in_two_splits() -> None:
    rows = [
        ("base", plain_row(row_id="a", split="train", question="a")),
        ("extra", plain_row(row_id="b", split="val", question="b")),
    ]
    dropped = __import__("collections").Counter()
    kept = merge_sets.check_splits(rows, dropped)
    assert [row["id"] for _, row in kept] == ["a"]
    assert dropped["document-split-clash"] == 1


def test_a_give_up_row_that_found_the_fact_is_dropped() -> None:
    row = search_row(variant="give-up", found=True)
    assert merge_sets.search_shape(row) == "give-up-with-evidence"


def test_a_mid_trace_prompt_is_a_legal_state() -> None:
    row = search_row()
    row["prompt"] = [
        {"role": "system", "content": "sys"},
        {"role": "assistant", "content": "call"},
        {"role": "tool", "content": None},
        {"role": "user", "content": "Вопрос: сколько"},
    ]
    assert merge_sets.search_shape(row) == ""


def test_a_cap_trims_a_family_inside_every_split(tmp_path: pathlib.Path) -> None:
    rows = []
    for index in range(30):
        split = ("train", "val", "test")[index % 3]
        rows.append((str(tmp_path), search_row(row_id=f"s{index}", split=split)))
    dropped = __import__("collections").Counter()
    kept = merge_sets.apply_caps(rows, {"stop": 15}, shape="search", dropped=dropped, seed=0)
    counts = merge_sets.collections.Counter(row["meta"]["split"] for _, row in kept)
    assert len(kept) == 15
    assert counts["train"] == 5
    assert counts["val"] == 5
    assert counts["test"] == 5
    assert dropped["cap-stop"] == 15


def test_provenance_is_read_per_world() -> None:
    rows = [
        ("base", plain_row(row_id="a", world="v2", namespace="ns2")),
        ("extra", plain_row(row_id="b", world="v1", namespace="ns1", chunk="2222222222222222")),
    ]
    report = merge_sets.provenance(rows, "plain")
    assert report["namespace"]["unique"] is True
    assert report["v1.namespace"]["unique"] is True
