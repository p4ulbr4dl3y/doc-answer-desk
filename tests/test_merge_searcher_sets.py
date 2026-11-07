"""Gates of the merge: each one exists because a merged set without it lied."""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

import merge_searcher_sets as merge
from ocrrag_plugin_answerer_agent.settings import SEARCHER_SYSTEM_PROMPT

PROVENANCE = {
    "index_hash": "idx",
    "template_sha256": "tpl",
    "tools_sha256": "tools",
    "search_k": 6,
}


def row(
    *,
    document: str = "doc-a",
    variant: str = "search",
    split: str = "train",
    user: str = "Вопрос: сколько?",
    found: bool | None = None,
    prompt: str | None = None,
) -> dict:
    name = "finish_search" if found is not None else "search_documents"
    arguments = {"found": found} if found is not None else {"queries": ["q"]}
    return {
        "prompt": [
            {"role": "system", "content": prompt or SEARCHER_SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ],
        "completion": [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": name, "arguments": arguments},
                    }
                ],
            }
        ],
        "tools": [],
        "meta": {
            "id": f"{document}:{variant}:{split}-{user}",
            "document_id": document,
            "variant": variant,
            "split": split,
        },
    }


def build(
    directory: pathlib.Path, rows: dict[str, list[dict]], **overrides: object
) -> pathlib.Path:
    directory.mkdir(parents=True, exist_ok=True)
    for split, items in rows.items():
        body = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items)
        (directory / f"{split}.jsonl").write_text(body, encoding="utf-8")
    report = {
        "rows": sum(len(items) for items in rows.values()),
        "index_hashes": [overrides.get("index_hash", PROVENANCE["index_hash"])],
        "templates": [overrides.get("template_sha256", PROVENANCE["template_sha256"])],
        "tools_sha256": overrides.get("tools_sha256", PROVENANCE["tools_sha256"]),
        "search_k": overrides.get("search_k", PROVENANCE["search_k"]),
    }
    (directory / "report.json").write_text(json.dumps(report), encoding="utf-8")
    return directory


def read(path: pathlib.Path) -> list[dict]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def run(tmp_path: pathlib.Path, *sets: pathlib.Path, **kwargs: Any) -> dict:
    options = {"source_cap": {}, "variant_cap": {}, "seed": 0}
    options.update(kwargs)
    return merge.merge(list(sets), tmp_path / "out", **options)


def test_a_different_tool_schema_is_not_more_data(tmp_path):
    one = build(tmp_path / "a", {"train": [row()]})
    two = build(tmp_path / "b", {"train": [row(document="doc-b")]}, tools_sha256="other")
    with pytest.raises(SystemExit, match="tools_sha256"):
        run(tmp_path, one, two)


def test_provenance_must_be_single_inside_one_set(tmp_path):
    one = build(tmp_path / "a", {"train": [row()]})
    report = json.loads((one / "report.json").read_text(encoding="utf-8"))
    report["index_hashes"] = ["one", "two"]
    (one / "report.json").write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(SystemExit, match="не един внутри набора"):
        run(tmp_path, one)


def test_a_set_without_a_report_cannot_be_merged(tmp_path):
    one = build(tmp_path / "a", {"train": [row()]})
    (one / "report.json").unlink()
    with pytest.raises(SystemExit, match="провенанс неизвестен"):
        run(tmp_path, one)


def test_a_prompt_from_another_render_is_dropped(tmp_path):
    stale = {**row(document="doc-b"), "prompt": [{"role": "system", "content": "Ты - ассистент."}]}
    one = build(tmp_path / "a", {"train": [row()]})
    two = build(tmp_path / "b", {"train": [stale]})
    report = run(tmp_path, one, two)
    assert report["rows"] == 1
    assert report["dropped"] == {"not_searcher_prompt": 1}


def test_a_target_that_is_not_a_decision_is_dropped(tmp_path):
    prose = row(document="doc-b")
    prose["completion"] = [{"role": "assistant", "content": "Факт в третьем фрагменте."}]
    one = build(tmp_path / "a", {"train": [row()]})
    two = build(tmp_path / "b", {"train": [prose]})
    report = run(tmp_path, one, two)
    assert report["dropped"] == {"not_a_decision": 1}


def test_the_same_lesson_twice_is_one_lesson(tmp_path):
    one = build(tmp_path / "a", {"train": [row(found=True)]})
    two = build(tmp_path / "b", {"train": [row(found=True)]})
    report = run(tmp_path, one, two)
    assert report["rows"] == 1
    assert report["dropped"] == {"duplicate": 1}


def test_two_labels_on_one_prompt_both_leave(tmp_path):
    """No merge can tell which of the two the environment would have paid."""
    one = build(tmp_path / "a", {"train": [row(found=True, document="doc-a")]})
    two = build(tmp_path / "b", {"train": [row(found=False, document="doc-a")]})
    report = run(tmp_path, one, two)
    assert report["rows"] == 0
    assert report["dropped"] == {"label_conflict": 2}


def test_a_document_in_two_splits_stops_the_merge(tmp_path):
    one = build(
        tmp_path / "a",
        {"train": [row(document="doc-a")], "val": [row(document="doc-a", split="val")]},
    )
    with pytest.raises(SystemExit, match="документ в двух сплитах"):
        run(tmp_path, one)


def test_a_row_whose_file_contradicts_its_meta_split_is_dropped(tmp_path):
    """The file name is not the split; a row is in val because its document is."""
    one = build(tmp_path / "a", {"train": [row(split="val")]})
    report = run(tmp_path, one)
    assert report["rows"] == 0
    assert report["dropped"] == {"file_contradicts_meta_split": 1}


def test_a_source_cap_thins_only_the_named_source(tmp_path):
    one = build(tmp_path / "a", {"train": [row(document="doc-a", user=f"a{i}") for i in range(4)]})
    two = build(tmp_path / "b", {"train": [row(document="doc-b", user=f"b{i}") for i in range(4)]})
    report = run(tmp_path, one, two, source_cap={"b": 0.5})
    assert report["train"] == 6
    assert report["caps"]["source"]["b"] == {"had": 4, "kept": 2, "share": 0.5}
    assert report["by_source_split"]["a:train"] == 4


def test_a_variant_cap_is_seeded_and_reported(tmp_path):
    rows = [row(document="doc-a", user=f"q{i}", variant="stop", found=True) for i in range(6)]
    one = build(tmp_path / "a", {"train": rows})
    first = run(tmp_path, one, variant_cap={"stop": 2}, seed=7)
    kept = {item["id"] for item in read(tmp_path / "out" / "mix.jsonl")}
    again = run(tmp_path, one, variant_cap={"stop": 2}, seed=7)
    assert first["caps"]["variant"]["stop"] == {"had": 6, "kept": 2, "cap": 2}
    assert again["rows"] == 2
    assert {item["id"] for item in read(tmp_path / "out" / "mix.jsonl")} == kept


def test_validation_is_copied_not_capped_and_the_source_is_a_sidecar(tmp_path):
    one = build(
        tmp_path / "a", {"train": [row(found=True)], "val": [row(document="doc-b", split="val")]}
    )
    report = run(tmp_path, one, source_cap={"a": 0.0})
    assert report["train"] == 0
    assert report["val"] == 1
    assert read(tmp_path / "out" / "val.jsonl")[0]["meta"]["split"] == "val"
    assert "_source" not in json.dumps(read(tmp_path / "out" / "val.jsonl")[0])
    assert read(tmp_path / "out" / "mix.jsonl")[0]["source"] == "a"
    assert (
        read(tmp_path / "out" / "mix.jsonl")[0]["id"]
        == read(tmp_path / "out" / "val.jsonl")[0]["meta"]["id"]
    )
    assert read(tmp_path / "out" / "mix.jsonl")[0]["id"] is not None
    assert not (tmp_path / "out" / "test.jsonl").exists()


def test_pairs_are_parsed_and_a_nameless_cap_is_refused():
    assert merge.parse_pairs(["stop=200"], int) == {"stop": 200}
    with pytest.raises(SystemExit, match="ИМЯ=ЗНАЧЕНИЕ"):
        merge.parse_pairs(["stop"], int)
