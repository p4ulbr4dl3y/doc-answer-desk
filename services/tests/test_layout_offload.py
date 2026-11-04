"""Layout-store I/O is blocking file I/O, so it must not run on the event loop.

The protocol stays synchronous on purpose (it is a contract), which means every async
caller has to hand it to a worker thread. A store that records the thread it ran on is
the cheapest proof: a direct call would carry the event loop's id, `anyio.to_thread`
never does.
"""

from __future__ import annotations

import threading
from pathlib import Path

from ocrrag_core import Page, PageVersion, Registry, registry_with
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_lib_layout import AuditEvent
from ocrrag_services import LOCAL_PRINCIPAL, PageView, PipelineService

SPEC = """
version: "2"
corpus: test
corpus_version: v1
options:
  chunk: {min_tokens: 1}
stages:
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""


class ThreadRecordingLayouts:
    """A LayoutStore that remembers which thread every call ran on."""

    def __init__(self) -> None:
        self.calls: dict[str, list[int]] = {}

    def _record(self, name: str) -> None:
        self.calls.setdefault(name, []).append(threading.get_ident())

    def versions(self, document_id: str) -> tuple[PageVersion, ...]:
        self._record("versions")
        return ()

    def revision(self, document_id: str, page_index: int) -> int:
        self._record("revision")
        return 0

    def history(self, limit: int = 50) -> tuple[AuditEvent, ...]:
        self._record("history")
        return ()

    def put(
        self,
        document_id: str,
        page: Page,
        *,
        expected_revision: int,
        author: str,
        machine_hash: str = "",
        provenance: str = "human",
    ) -> PageVersion:
        self._record("put")
        return PageVersion(
            document_id=document_id,
            page=page,
            revision=expected_revision + 1,
            author=author,
            machine_hash=machine_hash,
        )

    def delete(self, document_id: str, page_index: int, *, expected_revision: int) -> int:
        self._record("delete")
        return expected_revision

    def forget(self, document_id: str) -> int:
        self._record("forget")
        return 0


def registry() -> Registry:
    return registry_with(
        {
            "ocr": {"fake": FakeOcr},
            "chunker": {"fake": FakeChunker},
            "embedder": {"fake": FakeEmbedder},
            "store": {"fake": FakeStore},
            "answerer": {"fake": FakeAnswerer},
        }
    )


def corrected(index: int, text: str) -> PageView:
    return PageView(
        index=index,
        width=100,
        height=100,
        blocks=(
            {
                "block_id": f"{index}:human",
                "type": "text",
                "text": text,
                "bbox": None,
                "tables": (),
            },
        ),
    )


async def test_every_layout_call_leaves_the_event_loop(tmp_path: Path) -> None:
    layouts = ThreadRecordingLayouts()
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    source = tmp_path / "act.txt"
    source.write_text("Акт подписан директором.", encoding="utf-8")

    async with await PipelineService.open(
        spec,
        registry=registry(),
        uploads_root=tmp_path / "uploads",
        page_cache_root=tmp_path / "pages",
        layouts=layouts,
    ) as service:
        loop_thread = threading.get_ident()
        report = (await service.ingest_paths(LOCAL_PRINCIPAL, [source]))[0]
        await service.document_review(LOCAL_PRINCIPAL, report.document_id)
        await service.document_pages(LOCAL_PRINCIPAL, report.document_id)
        await service.put_page_layout(
            LOCAL_PRINCIPAL,
            report.document_id,
            0,
            corrected(0, "исправлено человеком"),
            expected_revision=0,
        )
        await service.delete_page_layout(
            LOCAL_PRINCIPAL, report.document_id, 0, expected_revision=1
        )
        await service.delete_document(LOCAL_PRINCIPAL, report.document_id)

    assert {"versions", "put", "delete", "forget"} <= layouts.calls.keys()
    on_loop = {name: ids for name, ids in layouts.calls.items() if loop_thread in ids}
    assert on_loop == {}, f"layout store ran on the event loop: {on_loop}"
