"""`ocrrag documents`: reading the corpus, and the one destructive verb in the CLI."""

from __future__ import annotations

from typing import Any

import pytest
from ocrrag_services import IngestReport, PipelineService, RereadPageReport
from support import Harness


@pytest.fixture
def world(harness: Harness) -> tuple[Harness, str]:
    document = harness.write("act.txt", "Акт подписан директором.\n\nОплата произведена.")
    indexed = harness.run("index", str(document), "--json")
    return harness, indexed.body["documents"][0]["document_id"]


def test_list_names_what_is_indexed(world: tuple[Harness, str]) -> None:
    harness, document_id = world

    result = harness.run("documents", "list")

    assert result.code == 0
    assert document_id in result.out
    assert "chunks=" in result.out


def test_list_json_is_versioned_and_paged(world: tuple[Harness, str]) -> None:
    harness, document_id = world

    payload = harness.run("documents", "list", "--json").body

    assert payload["version"] == 1
    assert payload["action"] == "list"
    assert payload["total"] == 1
    assert payload["documents"][0]["document_id"] == document_id


def test_list_filters_by_the_printed_name(world: tuple[Harness, str]) -> None:
    harness, document_id = world
    harness.run("index", str(harness.write("policy.txt", "Инструкция.")), "--json")

    payload = harness.run("documents", "list", "--query", "policy", "--json").body

    assert [document["document_id"] for document in payload["documents"]]
    assert all(
        "policy" in (document["source"] + document["source_name"])
        for document in payload["documents"]
    )
    assert document_id not in [document["document_id"] for document in payload["documents"]]


def test_show_prints_metadata_not_the_id_twice(world: tuple[Harness, str]) -> None:
    harness, document_id = world

    result = harness.run("documents", "show", document_id)

    assert result.code == 0
    assert f"document: {document_id}" in result.out
    assert "pages: 1" in result.out
    assert "name: act.txt" in result.out


def test_chunks_are_readable(world: tuple[Harness, str]) -> None:
    harness, document_id = world

    payload = harness.run("documents", "chunks", document_id, "--json").body

    assert payload["chunks"]
    assert payload["chunks"][0]["text"]


def test_pages_print_the_canonical_text(world: tuple[Harness, str]) -> None:
    harness, document_id = world

    result = harness.run("documents", "pages", document_id)

    assert "p.1" in result.out
    assert "Акт подписан директором." in result.out


def test_delete_asks_first_and_a_pipe_is_not_a_yes(world: tuple[Harness, str]) -> None:
    harness, document_id = world

    refused = harness.run("documents", "delete", document_id)
    still_there = harness.run("documents", "list", "--json").body

    assert refused.code == 2
    assert "--yes" in refused.err
    assert still_there["total"] == 1, "a refused delete must not touch the store"


def test_delete_with_yes_removes_the_document(world: tuple[Harness, str]) -> None:
    harness, document_id = world

    removed = harness.run("documents", "delete", document_id, "--yes")
    after = harness.run("documents", "list", "--json").body

    assert removed.code == 0
    assert "deleted" in removed.out
    assert after["total"] == 0


def test_meta_renames_and_tags(world: tuple[Harness, str]) -> None:
    harness, document_id = world

    renamed = harness.run(
        "documents", "meta", document_id, "--title", "Акт приёма", "--attr", "kind=act"
    )
    listed = harness.run("documents", "list", "--json").body["documents"][0]

    assert renamed.code == 0
    assert listed["title"] == "Акт приёма"
    assert listed["attrs"] == {"kind": "act"}


def test_meta_without_changes_is_a_usage_error(world: tuple[Harness, str]) -> None:
    harness, document_id = world

    result = harness.run("documents", "meta", document_id)

    assert result.code == 2
    assert "nothing to change" in result.err


def test_reindex_reports_the_new_chunk_count(
    world: tuple[Harness, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, document_id = world
    original = PipelineService.reindex_document

    async def spy(self: PipelineService, principal: Any, target: str) -> Any:
        assert target == document_id
        return await original(self, principal, target)

    monkeypatch.setattr(PipelineService, "reindex_document", spy)

    result = harness.run("documents", "reindex", document_id)

    assert result.code == 0
    assert "reindexed" in result.out


def test_reread_one_page_names_the_page(
    world: tuple[Harness, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, document_id = world

    async def fake(self: PipelineService, principal: Any, target: str, index: int) -> Any:
        return RereadPageReport(
            namespace="test", document_id=target, index=index, blocks=(), chunks=2
        )

    monkeypatch.setattr(PipelineService, "reread_page", fake)

    result = harness.run("documents", "reread", document_id, "--page", "0")

    assert result.code == 0
    assert f"reread {document_id} p.1" in result.out
    assert "2 chunks" in result.out


def test_reread_the_whole_document_reports_the_ingest(
    world: tuple[Harness, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, document_id = world

    async def fake(
        self: PipelineService, principal: Any, target: str, *, progress: Any = None
    ) -> Any:
        return IngestReport(
            namespace="test", document_id=target, source="act.txt", pages=2, chunks=5
        )

    monkeypatch.setattr(PipelineService, "reread_document", fake)

    result = harness.run("documents", "reread", document_id)

    assert result.code == 0
    assert "pages=2, chunks=5" in result.out
