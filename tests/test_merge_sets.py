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


def search_tools(k: int = 6) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": "search_documents",
                "parameters": {
                    "properties": {
                        "queries": {"type": "array"},
                        "k": {"type": "integer", "maximum": k},
                    },
                    "required": ["queries"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "finish_search",
                "parameters": {
                    "properties": {"found": {"type": "boolean"}},
                    "required": ["found"],
                },
            },
        },
    ]


def search_row(
    *,
    row_id: str = "s1",
    variant: str = "stop",
    document: str = "doc1",
    split: str = "train",
    found: bool = True,
    index_hash: str = "a",
    chunk: str = "1111111111111111",
    reference: str = "пять рублей",
    block_text: str | None = None,
    visible_chunk: str | None = None,
    visible_document: str | None = None,
    top_level_id: bool = True,
) -> dict:
    shown = chunk if visible_chunk is None else visible_chunk
    shown_document = document if visible_document is None else visible_document
    body = reference if block_text is None else block_text
    block = "" if not shown else f"[{shown}] document={shown_document} pages=1-1\n{body}"
    row = {
        "prompt": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": f"Вопрос: сколько\n\n{block}"},
        ],
        "completion": [{"role": "assistant", "content": "{}"}],
        "tools": search_tools(),
        "meta": {
            "id": row_id,
            "variant": variant,
            "query": "сколько",
            "document_id": document,
            "source_chunk_id": chunk,
            "reference": reference,
            "split": split,
            "found_verbatim": found,
            "found_by_source_chunk": found,
            "unanswerable": variant == "give-up",
            "index_hash": index_hash,
            "template_sha256": "t",
        },
    }
    if top_level_id:
        # Only the fixtures carry this: the shipped rows keep their name in `meta.id`, and a gate
        # that reads the top-level key silently degrades to file order on real data.
        row["id"] = row_id
    return row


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


def test_a_question_in_two_splits_keeps_the_first() -> None:
    """The same wording asked of two documents measures memory of the question, not transfer."""
    question = "какой риск выше необнаружения существенного искажения"
    rows = [
        ("base", plain_row(row_id="a", split="train", question=question)),
        (
            "extra",
            plain_row(
                row_id="b",
                split="test",
                question=question,
                document="doc2",
                chunk="2222222222222222",
            ),
        ),
    ]
    dropped = __import__("collections").Counter()
    kept = merge_sets.check_splits(rows, dropped, shape="plain")
    assert [row["id"] for _, row in kept] == ["a"]
    assert dropped["question-in-two-splits"] == 1


def test_a_searcher_question_may_be_asked_in_two_worlds() -> None:
    """`search` asks one question with the document present and with it removed; both are rows."""
    question = "сколько рублей стоит контейнер для транспортировки"
    first = search_row(row_id="a", split="train", document="doc1")
    second = search_row(row_id="b", split="val", document="doc2", chunk="2222222222222222")
    first["meta"]["query"] = question
    second["meta"]["query"] = question
    kept = merge_sets.check_splits(
        [("base", first), ("extra", second)],
        __import__("collections").Counter(),
        shape="search",
    )
    assert len(kept) == 2


def test_a_give_up_row_that_found_the_fact_is_dropped() -> None:
    row = search_row(variant="give-up", found=True)
    assert merge_sets.search_shape(row) == "give-up-with-evidence"


def test_a_mid_trace_prompt_is_a_legal_state() -> None:
    row = search_row(variant="search")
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


def test_a_cap_picks_by_seed_and_not_by_file_order(tmp_path: pathlib.Path) -> None:
    """The shipped rows keep their name in `meta.id`; a cap that reads the top-level `id` sees

    the same key for every row and keeps a prefix of the file instead of a sample.
    """
    rows = [
        # The two halves of the family sit in file order, as the buckets do in a real delivery.
        (str(tmp_path), search_row(row_id=f"a{index}", top_level_id=False))
        for index in range(10)
    ] + [(str(tmp_path), search_row(row_id=f"b{index}", top_level_id=False)) for index in range(10)]
    kept = merge_sets.apply_caps(
        list(rows), {"stop": 10}, shape="search", dropped=__import__("collections").Counter()
    )
    ids = [merge_sets.row_id(row) for _, row in kept]
    prefix = [merge_sets.row_id(row) for _, row in rows][:10]
    assert len(ids) == 10
    assert ids != prefix, "the cap kept the head of the file, so the seed is not picking rows"
    assert (
        merge_sets.apply_caps(
            list(rows), {"stop": 10}, shape="search", dropped=__import__("collections").Counter()
        )
        == kept
    )


def test_a_stop_without_its_fact_on_screen_is_dropped() -> None:
    row = search_row(reference="1682 реки и ручьёв", block_text="климат области и осадки")
    dropped = __import__("collections").Counter()
    kept = merge_sets.merge([("base", row)], shape="search", dropped=dropped)
    assert kept == []
    assert dropped["stop-without-fact"] == 1


def test_a_stop_reads_the_fact_from_the_numbers_the_renderer_wrote() -> None:
    row = search_row(reference="1 682 реки", block_text="всего 1682 реки и ручьёв")
    assert merge_sets.search_shape(row) == ""


def test_a_stop_whose_source_chunk_is_not_on_screen_is_dropped() -> None:
    row = search_row(visible_chunk="2222222222222222")
    dropped = __import__("collections").Counter()
    merge_sets.merge([("base", row)], shape="search", dropped=dropped)
    assert dropped["stop-without-source-chunk"] == 1


def test_a_give_up_row_that_shows_its_own_document_is_dropped() -> None:
    row = search_row(variant="give-up", found=False, visible_document="doc1")
    assert merge_sets.search_shape(row) == "give-up-own-document"


def test_a_search_row_that_already_holds_the_reference_is_dropped() -> None:
    row = search_row(variant="search", reference="в конце года доля выросла до 70 процентов")
    assert merge_sets.search_shape(row) == "search-with-reference"


def test_a_tools_identity_is_read_from_the_schema_the_row_carries() -> None:
    row = search_row(top_level_id=False)
    identity = merge_sets.provenance([("base", row)], "search")
    assert list(identity["tools_sha256"]["values"]) == [f'"{merge_sets.tools_hash(row)}"']
    assert identity["search_k"]["values"] == {"6": 1}
    assert identity["tools_sha256"]["unique"]
    assert identity["search_k"]["unique"]


def test_a_row_whose_declared_schema_is_not_its_own_is_dropped() -> None:
    row = search_row()
    row["meta"]["tools_sha256"] = "deadbeef"
    assert merge_sets.search_shape(row) == "tools-mismatch"


def test_a_row_without_an_id_is_not_a_row() -> None:
    row = search_row()
    row["meta"].pop("id")
    row.pop("id")
    dropped = __import__("collections").Counter()
    kept = merge_sets.merge([("base", row)], shape="search", dropped=dropped)
    assert kept == []
    assert dropped["no-row-id"] == 1


def test_the_fact_in_prompt_flag_is_measured_on_the_delivered_prompt() -> None:
    row = search_row(variant="search", block_text="климат области", reference="пять рублей")
    row["meta"]["fact_in_prompt"] = True
    kept = merge_sets.merge(
        [("base", row)], shape="search", dropped=__import__("collections").Counter()
    )
    meta = kept[0][1]["meta"]
    assert meta["fact_in_prompt"] is False
    assert meta["fact_in_prompt_declared"] is True


def test_provenance_is_read_per_world() -> None:
    rows = [
        ("base", plain_row(row_id="a", world="v2", namespace="ns2")),
        ("extra", plain_row(row_id="b", world="v1", namespace="ns1", chunk="2222222222222222")),
    ]
    report = merge_sets.provenance(rows, "plain")
    assert report["namespace"]["unique"] is True
    assert report["v1.namespace"]["unique"] is True
