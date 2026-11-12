"""No flag may be parsed and then dropped: every knob has to reach the use case.

The regression this file exists for: `ask --session` used to parse `--limit` and
`--candidates` and pass neither, so the window silently stayed the pipeline default while
the command looked like it had narrowed it.
"""

from __future__ import annotations

from typing import Any

import pytest
from ocrrag_services import ChatService, PipelineService
from support import Harness


@pytest.fixture
def harness_indexed(harness: Harness) -> Harness:
    document = harness.write("act.txt", "Акт подписан директором. Оплата произведена.")
    assert harness.run("index", str(document)).code == 0
    return harness


def test_stateless_ask_forwards_the_window_and_the_filter(
    harness_indexed: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    original = PipelineService.ask

    async def spy(self: PipelineService, principal: Any, query: str, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return await original(self, principal, query, **kwargs)

    monkeypatch.setattr(PipelineService, "ask", spy)

    harness_indexed.run(
        "ask",
        "акт",
        "--limit",
        "3",
        "--candidates",
        "7",
        "--max-per-document",
        "2",
        "--document",
        "doc-1",
        "--attr",
        "kind=act",
    )

    assert seen["k"] == 3
    assert seen["candidates"] == 7
    assert seen["max_per_document"] == 2
    assert seen["flt"].document_ids == ("doc-1",)
    assert seen["flt"].attrs == {"kind": "act"}


def test_session_ask_forwards_the_same_window(
    harness_indexed: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    original = ChatService.ask

    async def spy(
        self: ChatService, principal: Any, session_id: str, query: str, **kwargs: Any
    ) -> Any:
        seen.update(kwargs)
        return await original(self, principal, session_id, query, **kwargs)

    monkeypatch.setattr(ChatService, "ask", spy)

    harness_indexed.run(
        "ask",
        "акт",
        "--session",
        "s1",
        "--sessions",
        str(harness_indexed.sessions),
        "--limit",
        "2",
        "--candidates",
        "5",
        "--max-per-document",
        "1",
    )

    assert seen["k"] == 2, "`ask --session --limit` must not be a no-op"
    assert seen["candidates"] == 5
    assert seen["max_per_document"] == 1


def test_search_forwards_every_retrieval_knob(
    harness_indexed: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    # The command asks for the window and the count; the spy sits on the call it makes, so
    # it sees the same knobs the reader typed.
    original = PipelineService.search_result

    async def spy(self: PipelineService, principal: Any, query: str, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return await original(self, principal, query, **kwargs)

    monkeypatch.setattr(PipelineService, "search_result", spy)

    harness_indexed.run(
        "search",
        "акт",
        "-k",
        "4",
        "--candidates",
        "9",
        "--max-per-document",
        "2",
        "--document",
        "doc-2",
    )

    assert seen["k"] == 4
    assert seen["candidates"] == 9
    assert seen["max_per_document"] == 2
    assert seen["flt"].document_ids == ("doc-2",)


def test_documents_list_forwards_the_corpus_filters(
    harness_indexed: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    original = PipelineService.document_page

    async def spy(self: PipelineService, principal: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return await original(self, principal, **kwargs)

    monkeypatch.setattr(PipelineService, "document_page", spy)

    harness_indexed.run(
        "documents",
        "list",
        "--limit",
        "7",
        "--after",
        "abc",
        "--query",
        "акт",
        "--sort",
        "title",
        "--origin",
        "upload",
        "--attr",
        "kind=act",
    )

    assert seen["limit"] == 7
    assert seen["after"] == "abc"
    assert seen["q"] == "акт"
    assert seen["sort"] == "title"
    assert seen["origins"] == ("upload",)
    assert seen["attrs"] == (("kind", "act"),)


def test_index_passes_a_progress_sink_to_each_file(
    harness_indexed: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    sinks: list[Any] = []
    original = PipelineService.ingest_file

    async def spy(self: PipelineService, principal: Any, path: Any, *, progress: Any = None) -> Any:
        sinks.append(progress)
        return await original(self, principal, path, progress=progress)

    monkeypatch.setattr(PipelineService, "ingest_file", spy)

    harness_indexed.run("index", str(harness_indexed.tmp / "act.txt"))

    assert sinks, "index must call the single-file use case"
    assert sinks[0] is not None, "index must be able to show a stage"
