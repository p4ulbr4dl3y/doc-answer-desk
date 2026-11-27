"""HTTP adapter: routes, async ingest jobs, sessions and error mapping."""

from __future__ import annotations

import hashlib
import io
import json
import time
from datetime import datetime
from pathlib import Path
from typing import cast

import anyio
import pytest
from litestar.datastructures import State
from litestar.testing import TestClient
from ocrrag_api import create_app
from ocrrag_api.app import _stream_jobs, _stream_turn, readyz
from ocrrag_core import (
    Answer,
    AnswerDelta,
    BBox,
    Block,
    Citation,
    DeadlineExceeded,
    Document,
    HitsFound,
    Page,
    PermanentError,
    RawDoc,
    Registry,
    StepStarted,
)
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeReranker,
    FakeStore,
)
from ocrrag_services import LOCAL_PRINCIPAL
from ocrrag_services.jobs import JOURNAL_VERSION, Job, JobRegistry, JobState
from ocrrag_services.jobs.journal import _load
from PIL import Image

SPEC = """
version: "2"
corpus: test
corpus_version: v1
options:
  chunk: {min_tokens: 1}
stages:
  - {port: connector, plugin: fake}
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""

RERANK_SPEC = """
version: "2"
corpus: test
corpus_version: v1
options:
  chunk: {max_tokens: 2, overlap: 0, min_tokens: 1}
stages:
  - {port: connector, plugin: fake}
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: reranker, plugin: fake}
  - {port: answerer, plugin: fake}
"""

DOCS = {
    "act.txt": "Акт подписан директором Ивановым.\nОплата произведена.".encode(),
    "policy.txt": "Инструкция по охране труда.".encode(),
}


class _TitledOcr(FakeOcr):
    """OCR that types a heading, so the endpoints can be checked for the title field."""

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        doc = await super().to_document(raw)
        page = doc.pages[0]
        heading = Block(id="title-1", type="title", text="Договор аренды")
        page = page.model_copy(update={"blocks": (heading, *page.blocks)})
        return doc.model_copy(update={"pages": (page, *doc.pages[1:])})


class _ScanOcr(FakeOcr):
    """A one-page scan: the bytes are a real PDF, so the image route has something to draw."""

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        return Document(
            id="",
            source=raw.uri,
            content_hash=raw.content_hash,
            media_type=raw.media_type,
            pages=(
                Page(
                    index=0,
                    width=240,
                    height=160,
                    blocks=(
                        Block(
                            id="p0-b0",
                            text="скан страницы",
                            bbox=BBox(x0=0, y0=0, x1=10, y1=10),
                        ),
                    ),
                ),
            ),
        )


class _ExpiredEmbedder(FakeEmbedder):
    """A stage that blew its budget: the adapter must answer 503, not 500."""

    async def embed(self, texts, opts, *, kind="document"):
        raise DeadlineExceeded("embedder blew its budget")


class _SlowOcr(FakeOcr):
    """A stage that takes long enough for a cancel to arrive mid-document."""

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        await anyio.sleep(30)
        return await super().to_document(raw)


class _BrokenOcr(FakeOcr):
    """One corrupt scan among good files: the batch must keep going."""

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        if raw.uri == "bad.txt":
            raise PermanentError("scan is corrupt")
        return await super().to_document(raw)


class _FlakyOcr(FakeOcr):
    """Fails a named file once, then recognizes it on a later job."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.failed: set[str] = set()

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        self.calls.append(raw.uri)
        if raw.uri == "bad.txt" and raw.uri not in self.failed:
            self.failed.add(raw.uri)
            raise PermanentError("scan is corrupt")
        return await super().to_document(raw)


class _RetryRaceOcr(_FlakyOcr):
    """The retried file stays in OCR long enough for a second click to arrive."""

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        if raw.uri == "bad.txt" and raw.uri in self.failed:
            self.calls.append(raw.uri)
            await anyio.sleep(30)
        return await super().to_document(raw)


def _registry(
    docs: dict[str, bytes] | None = None,
    *,
    reranker: bool = False,
    embedder: FakeEmbedder | None = None,
    ocr: FakeOcr | None = None,
    answerer: FakeAnswerer | None = None,
) -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector(DOCS if docs is None else docs))
    registry.register_instance("ocr", ocr or FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", embedder or FakeEmbedder())
    registry.register_instance("store", FakeStore())
    if reranker:
        registry.register_instance("reranker", FakeReranker())
    registry.register_instance("answerer", answerer or FakeAnswerer())
    return registry


def _client(
    tmp_path: Path,
    docs: dict[str, bytes] | None = None,
    *,
    spec: str = SPEC,
    reranker: bool = False,
    embedder: FakeEmbedder | None = None,
    ocr: FakeOcr | None = None,
    uploads_root: Path | None = None,
    page_cache_root: Path | None = None,
    jobs_root: Path | None = None,
    answerer: FakeAnswerer | None = None,
    layouts_path: Path | None = None,
) -> TestClient:
    path = tmp_path / "pipeline.yaml"
    path.write_text(spec, encoding="utf-8")
    return TestClient(
        create_app(
            spec_path=path,
            sessions_root=tmp_path / "sessions",
            uploads_root=uploads_root or tmp_path / "uploads",
            page_cache_root=page_cache_root or tmp_path / "pages",
            jobs_root=jobs_root or tmp_path / "jobs",
            layouts_path=layouts_path or tmp_path / "layouts.json",
            registry=_registry(
                docs, reranker=reranker, embedder=embedder, ocr=ocr, answerer=answerer
            ),
        )
    )


SCAN_PDF = Path(__file__).resolve().parents[3] / "packages/lib-pdf/tests/fixtures/single.pdf"


def _upload_scan(client: TestClient) -> str:
    response = client.post(
        "/documents",
        files={"file": ("scan.pdf", SCAN_PDF.read_bytes(), "application/pdf")},
    )
    assert response.status_code == 202, response.text
    status = _wait_for_job(client, response.json()["job_id"])
    assert status["state"] == "done", status["error"]
    return status["documents"][0]["document_id"]


def _wait_for_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = client.get(f"/jobs/{job_id}").json()
        if status["state"] in {"done", "partial", "failed", "cancelled"}:
            return status
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish: {status}")


def _wait_for_state(
    client: TestClient,
    job_id: str,
    wanted: str,
    timeout: float = 10.0,
    *,
    current: str | None = None,
    stage: str | None = None,
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = client.get(f"/jobs/{job_id}").json()
        if (
            status["state"] == wanted
            and (current is None or status["current"] == current)
            and (stage is None or status["stage"] == stage)
        ):
            return status
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} never reached {wanted}: {status}")


def _ingest_all(client: TestClient) -> dict:
    """`POST /ingest` and wait: reading the corpus without waiting is a race, not a test."""
    accepted = client.post("/ingest")
    assert accepted.status_code == 202
    status = _wait_for_job(client, accepted.json()["job_id"])
    assert status["state"] == "done", status["error"]
    return status


def test_health_and_info(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/readyz").json()["status"] == "ready"

        info = client.get("/info").json()
        assert info["corpus"] == "test"
        assert [stage["port"] for stage in info["stages"]] == [
            "connector",
            "ocr",
            "chunker",
            "embedder",
            "store",
            "answerer",
        ]
        assert info["escalation"] == "", (
            "the test pipeline holds one answerer: a screen must not offer a second pass"
        )


def test_ingest_job_feeds_ask(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        accepted = client.post("/ingest")
        assert accepted.status_code == 202
        payload = accepted.json()
        assert payload["state"] == "queued"

        status = _wait_for_job(client, payload["job_id"])
        assert status["state"] == "done", status["error"]
        assert status["total"] == 2
        assert status["processed"] == 2

        answer = client.post("/ask", json={"query": "кто подписал акт"}).json()
        assert answer["answer"]["citations"]
        assert answer["session"] is None


def test_documents_lists_what_ingest_indexed(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        job_id = client.post("/ingest").json()["job_id"]
        status = _wait_for_job(client, job_id)
        response = client.get("/documents")

    assert response.status_code == 200
    payload = response.json()
    assert payload["namespace"]
    indexed = {document["document_id"] for document in status["documents"]}
    listed = {document["document_id"] for document in payload["documents"]}
    assert listed == indexed
    assert all(document["chunks"] >= 1 for document in payload["documents"])
    assert payload["total"] == len(indexed)
    assert payload["next_after"] is None


def test_documents_filter_by_origin_and_tag_and_carry_facets(tmp_path: Path) -> None:
    """A chip is server-side: repeated `origin`, `key=value` tags, and counts in the answer."""
    with _client(tmp_path, docs={"act.txt": "Акт подписан.".encode()}) as client:
        _ingest_all(client)
        document = client.get("/documents").json()["documents"][0]["document_id"]
        client.patch(f"/documents/{document}", json={"attrs": {"collection": "2026"}})

        everything = client.get("/documents")
        tagged = client.get("/documents", params=[("attrs", "collection=2026")])
        untagged = client.get("/documents", params=[("attrs", "collection=2025")])
        by_origin = client.get("/documents", params=[("origin", "connector")])
        uploaded = client.get("/documents", params=[("origin", "upload")])
        unknown_origin = client.get("/documents", params=[("origin", "cloud")])
        malformed = client.get("/documents", params=[("attrs", "collection")])
        provenance = client.get("/documents", params=[("attrs", "dpi=300")])

    assert everything.status_code == 200
    payload = everything.json()
    assert payload["facets"]["origins"] == [{"origin": "connector", "count": 1}]
    assert payload["facets"]["attrs"] == [
        {"key": "collection", "value": "2026", "count": 1},
    ]
    assert (tagged.status_code, tagged.json()["total"]) == (200, 1)
    assert tagged.json()["facets"] == payload["facets"]
    assert (untagged.json()["total"], untagged.json()["documents"]) == (0, [])
    assert (by_origin.json()["total"], uploaded.json()["total"]) == (1, 0)
    # A filter nobody can explain is a refusal, not the whole corpus.
    for response in (unknown_origin, malformed, provenance):
        assert response.status_code == 400, response.text


def test_the_schema_publishes_the_corpus_filters_and_the_facets(tmp_path: Path) -> None:
    """A generated client has to see `origin`/`attrs` and `facets`, not learn them from a bug."""
    with _client(tmp_path) as client:
        schema = client.get("/schema/openapi.json").json()

    listing = schema["paths"]["/v1/documents"]["get"]
    parameters = {item["name"]: item for item in listing["parameters"]}
    assert parameters["origin"]["schema"]["type"] == "array"
    assert parameters["attrs"]["schema"]["type"] == "array"
    props = schema["components"]["schemas"]["DocumentsResponse"]["properties"]
    assert "facets" in props


def test_a_document_is_renamed_and_tagged_without_a_reingest(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        document = client.get("/documents").json()["documents"][0]["document_id"]

        renamed = client.patch(f"/documents/{document}", json={"title": "  Договор   аренды "})
        tagged = client.patch(
            f"/documents/{document}",
            json={"attrs": {"collection": "2026", "source": "архив"}},
        )
        cleared = client.patch(f"/documents/{document}", json={"attrs": {"source": ""}})
        listed = next(
            item
            for item in client.get("/documents").json()["documents"]
            if item["document_id"] == document
        )

    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Договор аренды", "a name is one visible line"
    assert renamed.json()["title_source"] == "uploader"
    assert tagged.status_code == 200
    assert tagged.json()["attrs"] == {"collection": "2026", "source": "архив"}
    assert cleared.status_code == 200
    assert cleared.json()["attrs"] == {"collection": "2026"}
    assert (listed["title"], listed["title_source"], listed["attrs"]) == (
        "Договор аренды",
        "uploader",
        {"collection": "2026"},
    )


def test_document_metadata_inputs_are_bounded(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        before = client.get("/documents").json()["documents"][0]
        route = f"/documents/{before['document_id']}"

        blank = client.patch(route, json={"title": "   "})
        too_many = client.patch(route, json={"attrs": {f"tag{i}": "v" for i in range(33)}})
        long_key = client.patch(route, json={"attrs": {"k" * 65: "v"}})
        long_value = client.patch(route, json={"attrs": {"tag": "v" * 65}})
        unknown = client.patch("/documents/missing", json={"title": "Нет"})
        after = client.get("/documents").json()["documents"][0]

    assert blank.status_code == 400
    assert blank.json()["error"]["code"] == "ConfigError"
    for response in (too_many, long_key, long_value):
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "ValidationError"
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "NotFound"
    assert after["title"] == before["title"], "a rejected edit must not rename"
    assert after["attrs"] == {}, "a rejected edit must not tag"


def test_sources_lists_what_the_connector_can_ingest(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        before = client.get("/sources").json()
        _ingest_all(client)
        after = client.get("/sources").json()

    assert before["namespace"]
    assert before["connector"] == "fake"
    assert before["location"] == ""
    assert [source["uri"] for source in before["sources"]] == ["act.txt", "policy.txt"]
    assert {source["document_id"] for source in before["sources"]} == {""}
    assert {source["size"] for source in before["sources"]} == {0}
    assert all(source["document_id"] for source in after["sources"]), (
        "a list joins on the address: an indexed uri names its document without a scan"
    )
    assert all(source["pages"] == 1 for source in after["sources"])
    assert all(source["chunks"] > 0 for source in after["sources"])


def test_me_reports_the_actions_the_caller_may_take(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        me = client.get("/me").json()

    assert me == {"kind": "local", "scopes": ["*"], "name": None}


def test_documents_paginate_with_a_keyset_cursor(tmp_path: Path) -> None:
    docs = {"a.txt": b"alpha", "b.txt": b"beta", "c.txt": b"gamma"}

    def _ids(payload: dict) -> list[str]:
        return [document["document_id"] for document in payload["documents"]]

    with _client(tmp_path, docs) as client:
        job_id = client.post("/ingest").json()["job_id"]
        _wait_for_job(client, job_id)
        everything = client.get("/documents").json()
        first = client.get("/documents", params={"limit": 2}).json()
        second = client.get("/documents", params={"limit": 2, "after": first["next_after"]}).json()

    ordered = _ids(everything)
    assert len(ordered) == 3
    assert _ids(first) == ordered[:2]
    assert first["total"] == 3
    assert first["next_after"] == ordered[1]
    assert _ids(second) == ordered[2:]
    assert second["total"] == 3
    assert second["next_after"] is None


def test_documents_search_the_whole_corpus_before_the_cursor(tmp_path: Path) -> None:
    docs = {"a.txt": b"alpha", "b.txt": b"beta", "c.txt": b"gamma"}

    with _client(tmp_path, docs) as client:
        _ingest_all(client)
        found = client.get("/documents", params={"q": "b.txt", "sort": "title"}).json()
        first = client.get("/documents", params={"limit": 1, "sort": "title"}).json()
        second = client.get(
            "/documents",
            params={"limit": 2, "after": first["next_after"], "sort": "title"},
        ).json()

    assert (found["total"], len(found["documents"]), found["next_after"]) == (1, 1, None)
    assert found["documents"][0]["source"].endswith("b.txt")
    assert [item["source"].rsplit("/", 1)[-1] for item in first["documents"]] == ["a.txt"]
    assert [item["source"].rsplit("/", 1)[-1] for item in second["documents"]] == [
        "b.txt",
        "c.txt",
    ]


def test_documents_can_be_listed_newest_first_with_their_arrival(tmp_path: Path) -> None:
    """`sort=added` orders by `added_at`, and the row says the date it was ordered by."""
    docs = {"a.txt": b"alpha", "b.txt": b"beta", "c.txt": b"gamma"}

    with _client(tmp_path, docs) as client:
        _ingest_all(client)
        response = client.get("/documents", params={"sort": "added"})

    assert response.status_code == 200
    arrivals = [datetime.fromisoformat(item["added_at"]) for item in response.json()["documents"]]
    assert len(arrivals) == 3
    assert all(arrival.utcoffset() is not None for arrival in arrivals), "a date needs its zone"
    assert arrivals == sorted(arrivals, reverse=True)


def test_document_paging_inputs_are_validated(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        too_small = client.get("/documents", params={"limit": 0})
        too_large = client.get("/documents", params={"limit": 201})
        unknown_cursor = client.get("/documents", params={"after": "missing"})
        unknown_sort = client.get("/documents", params={"sort": "size"})
        too_long_q = client.get("/documents", params={"q": "x" * 201})

    assert too_small.status_code == 400
    assert too_small.json()["error"]["code"] == "ValidationError"
    assert too_large.status_code == 400
    assert too_large.json()["error"]["code"] == "ValidationError"
    assert unknown_cursor.status_code == 400
    assert unknown_sort.status_code == 400
    assert too_long_q.status_code == 400
    assert unknown_cursor.json()["error"]["code"] == "ConfigError"


def test_documents_report_where_they_came_from(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        documents = client.get("/documents").json()["documents"]

    assert sorted(document["source"] for document in documents) == ["act.txt", "policy.txt"]


def test_chunks_expose_the_text_behind_a_citation(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        document = client.get("/documents").json()["documents"][0]
        window = client.get(f"/documents/{document['document_id']}/chunks").json()

    assert window["document_id"] == document["document_id"]
    assert window["source"] == document["source"]
    assert window["chunks"], "a cited document must expose its text"
    assert all(chunk["document_id"] == document["document_id"] for chunk in window["chunks"])
    assert all(chunk["text"] for chunk in window["chunks"])


def test_pages_expose_the_canonical_document(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        document = client.get("/documents").json()["documents"][0]
        whole = client.get(f"/documents/{document['document_id']}/pages").json()
        window = client.get(
            f"/documents/{document['document_id']}/pages",
            params={"page_from": 0, "page_to": 0},
        ).json()
        unknown = client.get("/documents/missing/pages")
        negative = client.get("/documents/x/pages", params={"page_from": -1})
        inverted = client.get("/documents/x/pages", params={"page_from": 2, "page_to": 1})

    assert whole["document_id"] == document["document_id"]
    assert whole["source_name"] == document["source_name"]
    assert whole["title"] == document["title"]
    assert whole["page_count"] >= 1
    assert whole["pages"], "a canonical document must expose its pages"
    assert whole["pages"][0]["index"] == 0
    assert whole["pages"][0]["blocks"], "a page must expose its typed blocks"
    assert all(isinstance(block["tables"], list) for block in whole["pages"][0]["blocks"])
    assert [page["index"] for page in window["pages"]] == [0]

    # A stale citation is an empty document, not a server error; a bad window is a 400.
    assert unknown.status_code == 200
    assert (unknown.json()["page_count"], unknown.json()["pages"]) == (0, [])
    assert negative.status_code == 400
    assert negative.json()["error"]["code"] == "ValidationError"
    assert inverted.status_code == 400
    assert inverted.json()["error"]["code"] == "ConfigError"


def test_the_title_is_on_the_wire_for_the_list_and_the_reader(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_TitledOcr()) as client:
        _ingest_all(client)
        document = client.get("/documents").json()["documents"][0]
        pages = client.get(f"/documents/{document['document_id']}/pages").json()

    assert document["title"] == "Договор аренды"
    assert pages["title"] == "Договор аренды"


def test_a_page_block_carries_its_plain_text(tmp_path: Path) -> None:
    """A block's `text` is the markup the editor saves back; `text_plain` is what is read.

    A client that rendered `text` printed `<td>` where the numbers were and stripped the
    tags itself, each screen with its own regex.
    """
    markup = "<table><tr><td>Долг</td><td>307</td></tr></table>"
    with _client(tmp_path, docs={"act.txt": markup.encode()}) as client:
        _ingest_all(client)
        document = client.get("/documents").json()["documents"][0]["document_id"]
        pages = client.get(f"/documents/{document}/pages").json()

    block = next(
        block for page in pages["pages"] for block in page["blocks"] if "<td>" in block["text"]
    )
    # A row says it is a row of a table: four values of two columns read as one sentence
    # without the mark (ADR-0098).
    assert block["text_plain"] == "| Долг\u00a0\u00b7\u00a0307"


def test_chunk_window_inputs_are_validated(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        unknown = client.get("/documents/missing/chunks")
        negative = client.get("/documents/x/chunks", params={"page_from": -1})
        inverted = client.get("/documents/x/chunks", params={"page_from": 2, "page_to": 1})

    # A stale citation is an empty window, not a server error.
    assert unknown.status_code == 200
    assert unknown.json()["chunks"] == []
    assert negative.status_code == 400
    assert negative.json()["error"]["code"] == "ValidationError"
    assert inverted.status_code == 400
    assert inverted.json()["error"]["code"] == "ConfigError"


def test_ingest_accepts_paths(tmp_path: Path) -> None:
    document = tmp_path / "extra.txt"
    document.write_text("Дополнительный акт подписан.", encoding="utf-8")
    with _client(tmp_path) as client:
        accepted = client.post("/ingest", json={"paths": [str(document)]})
        status = _wait_for_job(client, accepted.json()["job_id"])
        listed = client.get("/documents").json()["documents"]

    assert status["state"] == "done", status["error"]
    assert (status["total"], status["processed"]) == (1, 1)
    assert status["documents"][0]["source"] == str(document)
    assert [item["document_id"] for item in listed] == [status["documents"][0]["document_id"]]


def test_ingest_accepts_named_sources(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        accepted = client.post("/ingest", json={"sources": ["act.txt"]})
        status = _wait_for_job(client, accepted.json()["job_id"])

    assert status["state"] == "done", status["error"]
    assert (status["total"], status["processed"]) == (1, 1)
    assert status["documents"][0]["source"] == "act.txt"


def test_a_named_source_is_listed_under_the_typed_name(tmp_path: Path) -> None:
    """A connector entry takes a name the way an upload does: before the job, not after."""
    with _client(tmp_path) as client:
        accepted = client.post(
            "/ingest",
            json={"sources": ["act.txt", "policy.txt"], "titles": {"act.txt": "  Акт  сверки "}},
        )
        status = _wait_for_job(client, accepted.json()["job_id"])
        listed = {item["source"]: item for item in client.get("/documents").json()["documents"]}

    assert status["state"] == "done", status["error"]
    assert (listed["act.txt"]["title"], listed["act.txt"]["title_source"]) == (
        "Акт сверки",
        "uploader",
    )
    assert listed["policy.txt"]["title_source"] != "uploader", "an unnamed file took a name"


def test_a_retry_keeps_the_name_typed_for_a_source(tmp_path: Path) -> None:
    docs = {"bad.txt": b"corrupt", "act.txt": DOCS["act.txt"]}
    with _client(tmp_path, docs=docs, ocr=_FlakyOcr()) as client:
        parent = client.post(
            "/ingest",
            json={"sources": ["bad.txt", "act.txt"], "titles": {"bad.txt": "Битый скан"}},
        ).json()
        _wait_for_job(client, parent["job_id"])
        child = client.post(f"/jobs/{parent['job_id']}/retry").json()
        finished = _wait_for_job(client, child["job_id"])
        listed = {item["source"]: item for item in client.get("/documents").json()["documents"]}

    assert finished["state"] == "done", finished["error"]
    assert listed["bad.txt"]["title"] == "Битый скан"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ({"sources": ["act.txt"], "titles": {"policy.txt": "Чужой"}}, "does not list"),
        ({"titles": {"act.txt": "Без списка"}}, "does not list"),
        ({"sources": ["act.txt"], "titles": {"act.txt": "<b>2024</b>"}}, "visible line"),
        ({"sources": ["act.txt"], "titles": {"act.txt": "2024"}}, "visible line"),
        ({"sources": ["act.txt"], "titles": {"act.txt": "я" * 301}}, "300"),
    ],
)
def test_a_title_that_names_nothing_is_refused_before_a_job_exists(
    tmp_path: Path, body: dict[str, object], reason: str
) -> None:
    with _client(tmp_path) as client:
        response = client.post("/ingest", json=body)
        jobs = client.get("/jobs").json()["jobs"]

    assert response.status_code == 400, response.text
    assert reason in response.text
    assert jobs == []


def test_a_blank_title_is_not_a_name(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        accepted = client.post("/ingest", json={"sources": ["act.txt"], "titles": {"act.txt": " "}})
        status = _wait_for_job(client, accepted.json()["job_id"])
        listed = client.get("/documents").json()["documents"]

    assert status["state"] == "done", status["error"]
    assert listed[0]["title_source"] != "uploader"


def test_ingest_inputs_are_mutually_exclusive(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/ingest", json={"paths": ["/tmp/a.txt"], "sources": ["act.txt"]})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ValidationError"
    assert "mutually exclusive" in response.text


def test_ingest_inputs_are_bounded(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post(
            "/ingest", json={"paths": [f"/tmp/{number}.txt" for number in range(101)]}
        )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ValidationError"


def test_a_directory_that_expands_past_the_limit_fails_the_job(tmp_path: Path) -> None:
    """One argument can name a thousand files: the bound is checked after expansion."""
    many = tmp_path / "many"
    many.mkdir()
    for number in range(1000):
        (many / f"{number}.txt").write_text("x", encoding="utf-8")

    with _client(tmp_path) as client:
        accepted = client.post("/ingest", json={"paths": [str(many)]})
        status = _wait_for_job(client, accepted.json()["job_id"])

    assert accepted.status_code == 202
    assert status["state"] == "failed"
    assert "at most 100 paths" in status["error"]


def test_ingest_rejects_blank_entries(tmp_path: Path) -> None:
    """Blank items are a schema error, not a background job that dies later."""
    with _client(tmp_path) as client:
        paths = client.post("/ingest", json={"paths": ["  "]})
        sources = client.post("/ingest", json={"sources": ["\t"]})
        asked = client.post("/ask", json={"query": "x", "document_ids": [" "]})
        searched = client.post("/search", json={"query": "x", "document_ids": [""]})

    for response in (paths, sources, asked, searched):
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "ValidationError"


def test_a_job_reports_its_documents_and_timestamps(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        job_id = client.post("/ingest").json()["job_id"]
        status = _wait_for_job(client, job_id)
        listed = client.get("/jobs").json()["jobs"]

    assert status["created_at"] <= status["started_at"] <= status["finished_at"]
    assert len(status["documents"]) == status["processed"] == 2
    assert status["kind"] == "corpus"
    assert status["targets"] == []
    assert status["current"] == ""
    assert status["stage"] == "", "a finished job has no stage left to report"
    assert [job["job_id"] for job in listed] == [job_id]
    assert listed[0]["documents"] == status["documents"]


def test_a_job_names_its_goal_and_the_file_it_is_reading(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_SlowOcr()) as client:
        accepted = client.post("/ingest", json={"sources": ["act.txt"]})
        job_id = accepted.json()["job_id"]
        running = _wait_for_state(client, job_id, "running", current="act.txt", stage="ocr")
        client.post(f"/jobs/{job_id}/cancel")
        final = _wait_for_job(client, job_id)

    assert running["kind"] == "sources"
    assert running["targets"] == ["act.txt"]
    assert running["current"] == "act.txt"
    assert running["stage"] == "ocr"
    assert final["state"] == "cancelled"
    assert final["current"] == ""


def test_cancelling_a_running_job_stops_it(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_SlowOcr()) as client:
        job_id = client.post("/ingest", json={"sources": ["act.txt"]}).json()["job_id"]
        _wait_for_state(client, job_id, "running")
        first = client.post(f"/jobs/{job_id}/cancel")
        second = client.post(f"/jobs/{job_id}/cancel")
        final = _wait_for_job(client, job_id)

    assert first.status_code == 202
    assert first.json()["state"] in {"running", "cancelled"}
    assert second.status_code == 202
    assert final["state"] == "cancelled"
    assert final["documents"] == []


def test_a_finished_job_cannot_be_cancelled(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        job_id = client.post("/ingest").json()["job_id"]
        _wait_for_job(client, job_id)
        response = client.post(f"/jobs/{job_id}/cancel")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "JobConflict"


def test_session_history_survives_requests(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)

        first = client.post("/ask", json={"query": "кто подписал", "session": "s1"}).json()
        assert first["session"] == "s1"
        second = client.post("/ask", json={"query": "а оплата?", "session": "s1"}).json()
        assert second["answer"]["text"]

        sessions = client.get("/sessions").json()["sessions"]
        assert [item["session_id"] for item in sessions] == ["s1"]
        assert sessions[0]["title"] == "кто подписал"


def test_session_detail_returns_the_dialogue(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        first = client.post("/ask", json={"query": "кто подписал", "session": "s1"}).json()
        client.post("/ask", json={"query": "а оплата?", "session": "s1"})
        detail = client.get("/sessions/s1")

    assert detail.status_code == 200
    payload = detail.json()
    assert payload["session"]["session_id"] == "s1"
    assert [message["role"] for message in payload["messages"]] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert payload["messages"][0]["text"] == "кто подписал"
    assert payload["messages"][1]["text"] == first["answer"]["text"]
    assert payload["messages"][1]["citations"] == first["answer"]["citations"]
    assert payload["next_before"] is None


def test_session_messages_page_towards_the_start(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        for query in ("первый", "второй", "третий"):
            client.post("/ask", json={"query": query, "session": "s1"})

        newest = client.get("/sessions/s1", params={"limit": 2}).json()
        older = client.get(
            "/sessions/s1", params={"limit": 2, "before": newest["next_before"]}
        ).json()
        start = client.get(
            "/sessions/s1", params={"limit": 2, "before": older["next_before"]}
        ).json()

    assert newest["messages"][0]["text"] == "третий"
    assert newest["next_before"] is not None
    assert older["messages"][0]["text"] == "второй"
    assert start["messages"][0]["text"] == "первый"
    assert start["next_before"] is None


def test_session_list_paginates(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        for session_id in ("s1", "s2", "s3"):
            client.post("/ask", json={"query": "вопрос", "session": session_id})

        first = client.get("/sessions", params={"limit": 2}).json()
        second = client.get("/sessions", params={"limit": 2, "before": first["next_before"]}).json()

    assert [item["session_id"] for item in first["sessions"]] == ["s3", "s2"]
    assert first["next_before"] == "s2"
    assert [item["session_id"] for item in second["sessions"]] == ["s1"]
    assert second["next_before"] is None


def test_session_list_can_be_searched_by_name(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        for session_id, query in (
            ("s1", "приказ о премии"),
            ("s2", "сроки оплаты"),
            ("s3", "приказ об отпуске"),
        ):
            client.post("/ask", json={"query": query, "session": session_id})

        found = client.get("/sessions", params={"q": "ПРИКАЗ"}).json()
        none = client.get("/sessions", params={"q": "газпром"}).json()
        everything = client.get("/sessions").json()

    assert [item["session_id"] for item in found["sessions"]] == ["s3", "s1"]
    assert found["next_before"] is None
    assert none["sessions"] == []
    assert len(everything["sessions"]) == 3


def test_an_oversized_session_search_is_a_validation_error(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.get("/sessions", params={"q": "я" * 201})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ValidationError"


def test_session_paging_inputs_are_validated(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        too_small = client.get("/sessions", params={"limit": 0})
        too_large = client.get("/sessions/s1", params={"limit": 201})
        bad_cursor = client.get("/sessions/s1", params={"before": "soon"})
        unknown_cursor = client.get("/sessions", params={"before": "missing"})
        missing = client.get("/sessions/nope")

    assert too_small.status_code == 400
    assert too_small.json()["error"]["code"] == "ValidationError"
    assert too_large.status_code == 400
    assert bad_cursor.status_code == 400
    assert unknown_cursor.status_code == 400
    assert unknown_cursor.json()["error"]["code"] == "ConfigError"
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NotFound"


def test_a_malformed_session_id_is_a_validation_error(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        body = client.post("/ask", json={"query": "вопрос", "session": "bad id"})
        path = client.get("/sessions/bad%20id")

    assert body.status_code == 400
    assert body.json()["error"]["code"] == "ValidationError"
    assert path.status_code == 400
    assert path.json()["error"]["code"] == "ValidationError"


def test_a_body_that_is_not_utf8_is_a_validation_error(tmp_path: Path) -> None:
    # A cp1251 console sends «При» as three single bytes; msgspec raises the bare
    # UnicodeDecodeError for them, which used to reach the client as a 500.
    with _client(tmp_path) as client:
        response = client.post(
            "/ask",
            content=b'{"query":"\xcf\xf0\xe8"}',
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ValidationError"


def test_ask_can_be_filtered_by_document(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        answer = client.post(
            "/ask",
            json={"query": "акт", "document_ids": ["unknown-document"]},
        ).json()

    assert answer["answer"]["citations"] == []


def test_ask_accepts_the_search_window(tmp_path: Path) -> None:
    """The answerer sees the same window `/search` would return for the same knobs."""
    with _client(tmp_path) as client:
        job_id = client.post("/ingest").json()["job_id"]
        _wait_for_job(client, job_id)
        narrow = client.post("/ask", json={"query": "акт", "k": 1}).json()
        wider = client.post("/ask", json={"query": "акт", "k": 5, "candidates": 20}).json()

    assert len(narrow["answer"]["citations"]) == 1
    assert 1 < len(wider["answer"]["citations"]) <= 5


def test_a_citation_carries_its_window_as_plain_text(tmp_path: Path) -> None:
    """D3: a dock that has only `snippet` re-cuts markup and glues a table's rows together."""
    with _client(tmp_path) as client:
        _ingest_all(client)
        answer = client.post("/ask", json={"query": "акт"}).json()

    citations = answer["answer"]["citations"]
    assert citations
    # The window is cut from plain text on the server, so the field is filled for every
    # citation written now; a record from before the field has "" and the client falls back.
    for citation in citations:
        assert citation["snippet_plain"] == citation["snippet"]
        assert "<td" not in citation["snippet_plain"]
        assert citation["table_row"] is None


def test_ask_window_is_bounded(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        too_small = client.post("/ask", json={"query": "акт", "k": 0})
        too_large = client.post("/ask", json={"query": "акт", "k": 51})
        huge_pool = client.post("/ask", json={"query": "акт", "candidates": 201})
        no_room = client.post("/ask", json={"query": "акт", "max_per_document": 0})
        too_many = client.post("/ask", json={"query": "акт", "max_per_document": 51})

    for response in (too_small, too_large, huge_pool, no_room, too_many):
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "ValidationError"


def test_unknown_job_is_a_structured_404(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.get("/jobs/nope")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NotFound"


def test_empty_corpus_fails_the_job(tmp_path: Path) -> None:
    with _client(tmp_path, docs={}) as client:
        job_id = client.post("/ingest").json()["job_id"]
        status = _wait_for_job(client, job_id)

    assert status["state"] == "failed"
    assert "no sources" in status["error"]


def test_one_broken_file_makes_a_job_partial_not_failed(tmp_path: Path) -> None:
    docs = {"bad.txt": b"corrupt", "act.txt": DOCS["act.txt"]}
    with _client(tmp_path, docs=docs, ocr=_BrokenOcr()) as client:
        accepted = client.post("/ingest", json={"sources": ["bad.txt", "act.txt"]})
        status = _wait_for_job(client, accepted.json()["job_id"])

    assert status["state"] == "partial"
    assert status["processed"] == 2
    assert status["total"] == 2
    assert [report["source"] for report in status["documents"]] == ["act.txt"]
    assert status["failures"] == [
        {
            "target": "bad.txt",
            "error": "PermanentError: scan is corrupt",
            "error_code": "permanent",
        }
    ]


def test_a_retry_is_a_new_job_over_only_unfinished_units(tmp_path: Path) -> None:
    ocr = _FlakyOcr()
    docs = {"bad.txt": b"corrupt", "act.txt": DOCS["act.txt"]}
    with _client(tmp_path, docs=docs, ocr=ocr) as client:
        parent = client.post("/ingest", json={"sources": ["bad.txt", "act.txt"]}).json()
        failed = _wait_for_job(client, parent["job_id"])
        accepted = client.post(f"/jobs/{parent['job_id']}/retry")
        child = accepted.json()
        finished = _wait_for_job(client, child["job_id"])
        parent_after = client.get(f"/jobs/{parent['job_id']}").json()

    assert accepted.status_code == 202
    assert failed["state"] == "partial"
    assert child["state"] in {"queued", "running"}
    assert child["retry_of"] == parent["job_id"]
    assert finished["state"] == "done"
    assert [report["source"] for report in finished["documents"]] == ["bad.txt"]
    assert finished["failures"] == []
    assert [report["source"] for report in parent_after["documents"]] == ["act.txt"]
    assert parent_after["state"] == "partial", "the parent remains the history it was"
    assert ocr.calls == ["bad.txt", "act.txt", "bad.txt"]


def test_an_active_retry_is_a_conflict(tmp_path: Path) -> None:
    docs = {"bad.txt": b"corrupt", "act.txt": DOCS["act.txt"]}
    with _client(tmp_path, docs=docs, ocr=_RetryRaceOcr()) as client:
        parent = client.post("/ingest", json={"sources": ["bad.txt", "act.txt"]}).json()
        _wait_for_job(client, parent["job_id"])
        child = client.post(f"/jobs/{parent['job_id']}/retry").json()
        _wait_for_state(client, child["job_id"], "running")
        second = client.post(f"/jobs/{parent['job_id']}/retry")
        client.post(f"/jobs/{child['job_id']}/cancel")
        _wait_for_job(client, child["job_id"])

    assert second.status_code == 409
    assert second.json()["error"]["code"] == "JobConflict"


def test_a_finished_job_cannot_be_retried(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        job_id = client.post("/ingest").json()["job_id"]
        _wait_for_job(client, job_id)
        response = client.post(f"/jobs/{job_id}/retry")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "JobConflict"


def test_whitespace_query_is_a_structured_400(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/ask", json={"query": "   "})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ConfigError"


def test_search_returns_ranked_hits_without_an_answer(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        response = client.post("/search", json={"query": "акт", "k": 1})

    assert response.status_code == 200
    payload = response.json()
    assert payload["namespace"]
    assert len(payload["hits"]) == 1
    hit = payload["hits"][0]
    assert hit["document_id"]
    assert hit["text"]
    assert hit["score_kind"] == "cosine"
    # The screen prints the window, not the chunk: for a chunk shorter than the window the
    # two are the same, and the point (a window around the match) is `test_search.py`'s.
    assert hit["snippet"] == hit["text"].strip()
    # No markup in this corpus, so the plain twin of a short chunk is the chunk itself: a
    # client prints the field that exists instead of stripping tags of its own.
    assert hit["snippet_plain"] == hit["snippet"]
    assert hit["text_plain"] == hit["text"].strip()
    assert set(hit) == {
        "chunk_id",
        "document_id",
        "page_from",
        "page_to",
        "text",
        "score",
        "score_kind",
        "source",
        "file_label",
        "snippet",
        "text_plain",
        "snippet_plain",
        "snippet_highlights",
        "highlight_terms",
        # The blocks the window was cut from: the row opens the page on its passage,
        # the way a citation does (ADR-0096).
        "block_ids",
        "matched",
        # Whether the window is a row of a table rather than a run of prose: the screen
        # labels it instead of printing four cells as a sentence (ADR-0098).
        "table",
        # The row as structure, so a screen can put each value under its own heading
        # instead of guessing where one cell ended (ADR-0118). Null for prose.
        "table_row",
    }
    # The window is what was asked for; the count says whether it is the whole answer.
    assert payload["total"] >= len(payload["hits"])
    assert payload["pool"] >= payload["total"]


TABLE_DOCS = {
    "rent.txt": (
        "<table><tr><th>Наименование</th><th>Сумма</th></tr>"
        "<tr><td>Аренда</td><td>120 000</td></tr>"
        "<tr><td>Долг</td><td>307</td></tr></table>"
    ).encode(),
}


def test_search_hit_carries_the_table_row_it_matched(tmp_path: Path) -> None:
    """A row without its headings is a number under nothing (ADR-0118)."""
    with _client(tmp_path, TABLE_DOCS) as client:
        _ingest_all(client)
        payload = client.post("/search", json={"query": "долг", "k": 1}).json()

    (hit,) = payload["hits"]
    assert hit["table"] is True
    # The window is still the text; the structure is a second reading of the same rows.
    assert hit["snippet_plain"].startswith("| ")
    assert hit["table_row"] == {
        "header": ["Наименование", "Сумма"],
        "rows": [["Аренда", "120 000"], ["Долг", "307"]],
        "index": 0,
        "total": 2,
        "has_header": True,
        "total_rows": [],
        "column_aligns": ["left", "right"],
        "column_kinds": ["hug", "hug"],
        "slack_column": 0,
        "numeric_cells": [[False, False], [False, True], [False, True]],
    }


def test_search_hit_over_prose_serializes_no_row(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        hit = client.post("/search", json={"query": "акт", "k": 1}).json()["hits"][0]

    # `null`, not an absent key and not an empty row: a client that does not know the field
    # prints the window as it always did (ADR-0035: the wire only ever gains keys).
    assert hit["table_row"] is None


def test_search_window_is_bounded_by_k(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        payload = client.post("/search", json={"query": "акт", "k": 2}).json()

    assert len(payload["hits"]) == 2


def test_search_dedupes_per_document(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        payload = client.post(
            "/search",
            json={"query": "акт", "k": 10, "max_per_document": 1},
        ).json()

    documents = [hit["document_id"] for hit in payload["hits"]]
    assert len(documents) == len(set(documents))


def test_search_and_ask_see_the_same_first_hit(tmp_path: Path) -> None:
    """The endpoint exists to inspect what `ask` retrieves; divergence is a regression."""
    with _client(tmp_path) as client:
        _ingest_all(client)
        search = client.post("/search", json={"query": "кто подписал", "k": 3}).json()
        asked = client.post("/ask", json={"query": "кто подписал"}).json()

    assert search["hits"][0]["chunk_id"] == asked["answer"]["citations"][0]["chunk_id"]


def test_search_is_filtered_by_document(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        payload = client.post(
            "/search",
            json={"query": "акт", "document_ids": ["unknown-document"]},
        ).json()

    assert payload["hits"] == []


def test_whitespace_search_query_is_a_structured_400(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/search", json={"query": "   "})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ConfigError"


def test_an_oversized_query_is_rejected_before_any_work(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/search", json={"query": "x" * 2001})

    assert response.status_code == 400


def test_search_limit_is_bounded(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        over = client.post("/search", json={"query": "акт", "k": 51})
        under = client.post("/search", json={"query": "акт", "k": 0})
        candidates = client.post("/search", json={"query": "акт", "candidates": 201})

    assert [over.status_code, under.status_code, candidates.status_code] == [400, 400, 400]


def test_candidates_widen_the_pool_the_reranker_sees(tmp_path: Path) -> None:
    """A chunk dense ranked below `k` must still reach the reranker when the pool is wide."""
    docs = {"words.txt": b"a bb ccc dddd eeeee ffffff"}
    with _client(tmp_path, docs, spec=RERANK_SPEC, reranker=True) as client:
        _ingest_all(client)
        payload = client.post(
            "/search",
            json={"query": "a", "k": 1, "candidates": 3},
        ).json()

    hit = payload["hits"][0]
    assert hit["text"] == "eeeee ffffff"
    assert hit["score_kind"] == "rerank"


def test_a_blown_stage_budget_is_a_503(tmp_path: Path) -> None:
    with _client(tmp_path, embedder=_ExpiredEmbedder()) as client:
        response = client.post("/search", json={"query": "акт"})

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DeadlineExceeded"


def test_validation_failures_use_the_domain_envelope(tmp_path: Path) -> None:
    """A client parses one error shape, not one per layer."""
    with _client(tmp_path) as client:
        response = client.post("/search", json={"query": "акт", "k": 0})

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "ValidationError"
    assert payload["error"]["message"] == "invalid request"
    assert payload["error"]["fields"][0]["key"] == "k"
    assert "status_code" not in payload


def test_document_filter_is_bounded(tmp_path: Path) -> None:
    ids = [f"doc-{number}" for number in range(201)]
    with _client(tmp_path) as client:
        search = client.post("/search", json={"query": "акт", "document_ids": ids})
        asked = client.post("/ask", json={"query": "акт", "document_ids": ids})
        at_limit = client.post("/search", json={"query": "акт", "document_ids": ids[:-1]})

    assert search.status_code == 400
    assert asked.status_code == 400
    assert at_limit.status_code == 200


def test_a_transient_failure_asks_the_client_to_retry(tmp_path: Path) -> None:
    with _client(tmp_path, embedder=_ExpiredEmbedder()) as client:
        response = client.post("/search", json={"query": "акт"})

    assert response.headers["retry-after"] == "5"


def test_a_request_id_is_echoed_or_minted(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        echoed = client.get("/healthz", headers={"X-Request-ID": "abc-123"})
        minted = client.get("/healthz", headers={"X-Request-ID": "bad/id"})
        rejected = client.post("/search", json={"query": "акт", "k": 0})

    assert echoed.headers["x-request-id"] == "abc-123"
    assert minted.headers["x-request-id"] != "bad/id"
    assert len(minted.headers["x-request-id"]) == 16
    # Error responses are tagged too: an exception handler bypasses `after_request`.
    assert rejected.headers["x-request-id"]


async def test_readyz_is_503_until_the_pipeline_is_open() -> None:
    response = await readyz.fn(State())

    assert response.status_code == 503
    assert response.content == {"status": "not_ready", "reason": "pipeline"}


def test_job_state_is_an_enum_on_the_wire(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        accepted = client.post("/ingest")
        job = client.get(f"/jobs/{accepted.json()['job_id']}")

    assert accepted.status_code == 202
    assert accepted.json()["state"] in {"queued", "running", "done"}
    assert job.json()["state"] in {
        "queued",
        "running",
        "done",
        "partial",
        "failed",
        "cancelled",
    }


PDF = "%PDF-1.7\nАкт подписан директором.\n".encode()


def test_upload_stages_the_bytes_and_queues_a_job(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        accepted = client.post(
            "/documents",
            files={"file": ("act.pdf", PDF, "application/pdf")},
            data={"title": "Мой акт"},
        )
        assert accepted.status_code == 202, accepted.text
        status = _wait_for_job(client, accepted.json()["job_id"])
        documents = client.get("/documents").json()["documents"]
        pages = client.get(f"/documents/{documents[0]['document_id']}/pages").json()

    assert status["state"] == "done", status["error"]
    assert status["documents"][0]["title"] == "Мой акт"
    assert documents[0]["title_source"] == "uploader"
    assert documents[0]["origin"] == "upload"
    assert pages["source_name"] == "act.pdf"
    assert pages["media_type"] == "application/pdf"


def test_a_page_image_is_a_cacheable_webp(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_ScanOcr()) as client:
        document_id = _upload_scan(client)
        first = client.get(f"/documents/{document_id}/pages/0/image")
        second = client.get(f"/documents/{document_id}/pages/0/image")
        current = client.get(
            f"/documents/{document_id}/pages/0/image",
            headers={"If-None-Match": first.headers["etag"]},
        )

    assert first.status_code == 200
    assert first.headers["content-type"] == "image/webp"
    assert first.content.startswith(b"RIFF")
    assert first.headers["etag"] == second.headers["etag"]
    assert first.content == second.content
    assert current.status_code == 304, "the bytes are addressed by hash: a match means no body"
    assert current.content == b""
    assert "immutable" in first.headers["cache-control"]
    assert first.headers["x-content-type-options"] == "nosniff"


def test_a_page_beyond_the_document_is_a_404(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_ScanOcr()) as client:
        document_id = _upload_scan(client)
        response = client.get(f"/documents/{document_id}/pages/1/image")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NotFound"


def test_page_image_requires_the_max_side_limit(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_ScanOcr()) as client:
        document_id = _upload_scan(client)
        response = client.get(f"/documents/{document_id}/pages/0/image?max_side=9999")

    assert response.status_code == 400


def test_raw_returns_the_indexed_bytes_inline(tmp_path: Path) -> None:
    expected = SCAN_PDF.read_bytes()
    with _client(tmp_path, ocr=_ScanOcr()) as client:
        document_id = _upload_scan(client)
        response = client.get(f"/documents/{document_id}/raw")
        current = client.get(
            f"/documents/{document_id}/raw",
            headers={"If-None-Match": response.headers["etag"]},
        )

    assert response.status_code == 200
    assert response.content == expected
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == "inline"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["etag"].startswith('"')
    assert current.status_code == 304
    assert current.content == b""
    assert current.headers["etag"] == response.headers["etag"]


def test_raw_of_a_text_source_is_415(tmp_path: Path) -> None:
    with _client(tmp_path, docs=DOCS) as client:
        accepted = client.post("/ingest")
        status = _wait_for_job(client, accepted.json()["job_id"])
        document_id = status["documents"][0]["document_id"]
        response = client.get(f"/documents/{document_id}/raw")

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "UnsupportedMediaType"


def test_a_missing_scan_is_gone_not_a_404(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_ScanOcr()) as client:
        document_id = _upload_scan(client)
        for path in (tmp_path / "uploads").rglob("*"):
            if path.is_file():
                path.unlink()
        response = client.get(f"/documents/{document_id}/pages/0/image")

    assert response.status_code == 410
    assert response.json()["error"]["code"] == "SourceGone"


def test_upload_refuses_bytes_that_are_not_a_document(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post(
            "/documents",
            files={"file": ("evil.pdf", b"PK\x03\x04not a pdf", "application/pdf")},
        )
        jobs = client.get("/jobs").json()["jobs"]

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "UnsupportedFormat"
    assert jobs == [], "a rejected upload must not leave a job behind"


def test_upload_requires_the_file_field(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/documents", data={"title": "no file"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ValidationError"


def test_delete_removes_the_document_and_answers_404_afterwards(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        accepted = client.post("/ingest", json={"sources": ["act.txt"]})
        _wait_for_job(client, accepted.json()["job_id"])
        document = client.get("/documents").json()["documents"][0]

        removed = client.delete(f"/documents/{document['document_id']}")
        listed = client.get("/documents").json()["documents"]
        again = client.delete(f"/documents/{document['document_id']}")

    assert removed.status_code == 200
    assert removed.json()["chunks"] == document["chunks"]
    assert listed == []
    assert again.status_code == 404
    assert again.json()["error"]["code"] == "NotFound"


def test_scan_reports_the_connector_diff_without_ingesting(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        accepted = client.post("/ingest", json={"sources": ["act.txt"]})
        _wait_for_job(client, accepted.json()["job_id"])
        scan = client.post("/sources/scan").json()

    assert [change["uri"] for change in scan["unchanged"]] == ["act.txt"]
    assert [change["uri"] for change in scan["added"]] == ["policy.txt"]
    assert scan["changed"] == []
    assert scan["missing"] == []
    assert scan["scanned_at"]


def test_finished_jobs_survive_a_restart(tmp_path: Path) -> None:
    jobs_root = tmp_path / "jobs"
    with _client(tmp_path, jobs_root=jobs_root) as client:
        accepted = client.post("/ingest", json={"sources": ["act.txt"]}).json()
        _wait_for_job(client, accepted["job_id"])

    with _client(tmp_path, jobs_root=jobs_root) as client:
        jobs = client.get("/jobs").json()["jobs"]

    assert [job["job_id"] for job in jobs] == [accepted["job_id"]]
    assert jobs[0]["state"] == "done"


def test_an_interrupted_upload_job_is_resumed(tmp_path: Path) -> None:
    uploads_root = tmp_path / "uploads"
    jobs_root = tmp_path / "jobs"
    digest = hashlib.sha256(PDF).hexdigest()
    blob = uploads_root / digest[:2] / digest
    blob.parent.mkdir(parents=True)
    blob.write_bytes(PDF)
    jobs_root.mkdir()
    (jobs_root / "cafe12.json").write_text(
        json.dumps(
            {
                "version": 1,
                "id": "cafe12",
                "principal": {"subject": "local", "scopes": ["*"], "kind": "local"},
                "paths": [],
                "sources": [],
                "upload_id": digest,
                "upload_name": "act.pdf",
                "upload_title": "",
                "state": "running",
                "total": 1,
                "processed": 0,
                "error": None,
                "created_at": "2026-01-01T00:00:00+00:00",
                "started_at": "2026-01-01T00:00:01+00:00",
                "finished_at": None,
                "attempts": 1,
                "documents": [],
            }
        ),
        encoding="utf-8",
    )

    with _client(tmp_path, uploads_root=uploads_root, jobs_root=jobs_root) as client:
        status = _wait_for_job(client, "cafe12")

    journal = json.loads((jobs_root / "cafe12.json").read_text(encoding="utf-8"))
    assert status["state"] == "done", status["error"]
    assert journal["version"] == JOURNAL_VERSION, "a v1 journal is migrated by the next write"
    assert journal["attempts"] == 2, "the interrupted attempt is counted, not forgotten"
    assert journal["units"][0]["state"] == "done"
    assert status["documents"][0]["origin"] == "upload"


def test_a_v1_paths_journal_is_replanned_instead_of_trusting_the_argument(
    tmp_path: Path,
) -> None:
    """A v1 paths entry is the argument, not the files: retrying must expand it again."""
    journal = {
        "version": 1,
        "id": "beef01",
        "principal": {"subject": "local", "scopes": ["*"], "kind": "local"},
        "paths": [str(tmp_path)],
        "sources": [],
        "upload_id": "",
        "upload_name": "",
        "upload_title": "",
        "state": "failed",
        "total": 3,
        "processed": 0,
        "error": "PermanentError: unreadable",
        "created_at": "2026-01-01T00:00:00+00:00",
        "started_at": "2026-01-01T00:00:01+00:00",
        "finished_at": "2026-01-01T00:00:02+00:00",
        "attempts": 1,
        "documents": [],
    }

    job = _load(journal)

    assert job.state is JobState.failed
    assert job.units == [], "an empty ledger makes the retry re-expand the directory"


# --- streaming, rename and delete -------------------------------------------

SSE_SEPARATOR = "\n\n"


class _SpeakingAnswerer(FakeAnswerer):
    """A turn that narrates itself: one step, its fragments, then text piece by piece."""

    async def answer(self, query: str, hits, opts) -> Answer:  # type: ignore[no-untyped-def]
        sink = opts.progress
        assert sink is not None
        citations = tuple(
            Citation(
                document_id=hit.chunk.document_id,
                chunk_id=hit.chunk.id,
                page_from=hit.chunk.page_from,
                page_to=hit.chunk.page_to,
                snippet=hit.chunk.text,
            )
            for hit in hits
        )
        sink(StepStarted(step=1, kind="retrieve", query=query))
        sink(HitsFound(step=1, kind="retrieve", query=query, hits=citations, duration_ms=4))
        sink(AnswerDelta(text="Акт "))
        sink(AnswerDelta(text="подписан"))
        return Answer(text="Акт подписан", citations=citations[:1])


def _sse_frames(body: bytes) -> list[tuple[str, dict]]:
    """Parse the wire format the browser sees; a proxy may rewrite `\\r\\n`."""
    text = body.decode("utf-8").replace("\r\n", "\n")
    frames: list[tuple[str, dict]] = []
    for block in text.split(SSE_SEPARATOR):
        if not block.strip():
            continue
        event = ""
        data = ""
        for line in block.split("\n"):
            name, _, value = line.partition(":")
            if name == "event":
                event = value.strip()
            elif name == "data":
                data = value.strip()
        frames.append((event, json.loads(data)))
    return frames


def test_ask_stream_speaks_in_order_and_ends_with_the_whole_answer(tmp_path: Path) -> None:
    with _client(tmp_path, answerer=_SpeakingAnswerer()) as client:
        _ingest_all(client)
        with client.stream(
            "POST", "/ask/stream", json={"query": "кто подписал", "session": "s1"}
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            frames = _sse_frames(response.read())

    assert [name for name, _ in frames] == ["step", "hits", "delta", "delta", "answer"]
    live = "".join(payload["text"] for name, payload in frames if name == "delta")
    assert live == "Акт подписан"
    answer = frames[-1][1]
    assert answer["answer"]["text"] == live
    assert answer["session"] == "s1"
    assert answer["answer"]["citations"][0]["chunk_id"]


def test_ask_stream_answers_a_question_without_a_dialogue(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        with client.stream("POST", "/ask/stream", json={"query": "кто подписал"}) as response:
            frames = _sse_frames(response.read())

    assert frames[-1][0] == "answer"
    assert frames[-1][1]["session"] is None
    assert frames[-1][1]["answer"]["text"]


async def test_closing_the_answer_stream_cancels_the_turn() -> None:
    """A closed tab must stop the model, not leave a turn running for nobody."""
    started = anyio.Event()
    cancelled = anyio.Event()

    async def run(sink) -> None:  # type: ignore[no-untyped-def]
        sink(AnswerDelta(text="начало"))
        started.set()
        try:
            await anyio.sleep_forever()
        except anyio.get_cancelled_exc_class():
            cancelled.set()
            raise

    stream = _stream_turn(run, lambda event: ("delta", json.dumps({"text": event.text})))  # type: ignore[arg-type]
    first = await anext(stream)
    assert first["event"] == "delta"
    assert json.loads(first["data"]) == {"text": "начало"}
    await started.wait()
    await stream.aclose()

    assert cancelled.is_set()


class _JobList:
    """The slice of `JobRegistry` the stream uses: a list that a test can mutate."""

    def __init__(self, *jobs: Job) -> None:
        self._jobs = jobs

    async def list(self, principal) -> tuple[Job, ...]:  # type: ignore[no-untyped-def]
        return tuple(self._jobs)


async def test_job_stream_snapshots_then_sends_the_smallest_change() -> None:
    job = Job(
        id="j1",
        principal=LOCAL_PRINCIPAL,
        state=JobState.running,
        total=2,
        stage="ocr",
        processed=1,
    )
    stream = _stream_jobs(cast(JobRegistry, _JobList(job)), LOCAL_PRINCIPAL, 0)
    snapshot = await anext(stream)
    assert snapshot["event"] == "snapshot"
    assert [item["job_id"] for item in json.loads(snapshot["data"])["jobs"]] == ["j1"]

    job.stage = "chunking"
    stage = await anext(stream)
    assert stage["event"] == "stage"
    assert json.loads(stage["data"]) == {"job_id": "j1", "stage": "chunking"}

    job.processed = 2
    processed = await anext(stream)
    assert processed["event"] == "processed"
    assert json.loads(processed["data"])["processed"] == 2

    job.state = JobState.done
    done = await anext(stream)
    assert done["event"] == "state"
    assert json.loads(done["data"])["state"] == "done"
    await stream.aclose()


def test_a_session_can_be_renamed_and_deleted(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        client.post("/ask", json={"query": "кто подписал", "session": "s1"})
        original = client.get("/sessions/s1").json()["session"]["title"]

        renamed = client.patch("/sessions/s1", json={"title": "  Договор  "})
        listed = client.get("/sessions").json()["sessions"]
        removed = client.delete("/sessions/s1")
        missing = client.get("/sessions/s1")

    assert original == "кто подписал"
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Договор"
    assert listed[0]["title"] == "Договор", "the list shows the latest name, not the header"
    assert removed.status_code == 204
    assert missing.status_code == 404


def test_renaming_an_unknown_session_is_a_404(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        renamed = client.patch("/sessions/nope", json={"title": "Новое"})
        removed = client.delete("/sessions/nope")

    assert renamed.status_code == 404
    assert removed.status_code == 404
    assert renamed.json()["error"]["code"] == "NotFound"


def test_a_blank_title_is_rejected_without_touching_the_session(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        client.post("/ask", json={"query": "кто подписал", "session": "s1"})
        blank = client.patch("/sessions/s1", json={"title": "   "})
        title = client.get("/sessions/s1").json()["session"]["title"]

    assert blank.status_code == 400
    assert blank.json()["error"]["code"] == "ConfigError"
    assert title == "кто подписал"


def test_ask_escalation_flag_is_accepted_and_closed(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        accepted = client.post("/ask", json={"query": "акт", "escalation": "auto"})
        rejected = client.post("/ask", json={"query": "акт", "escalation": "always"})

    assert accepted.status_code == 200, accepted.text
    # A spec without a second answerer simply has nothing to escalate to.
    assert accepted.json()["answer"]["escalation"] is None
    assert rejected.status_code == 400, rejected.text


def _first_document(client: TestClient) -> tuple[str, dict]:
    _ingest_all(client)
    document = client.get("/documents").json()["documents"][0]
    pages = client.get(f"/documents/{document['document_id']}/pages").json()
    return document["document_id"], pages


def _corrected(page: dict, text: str) -> dict:
    """The page the reader saw, with one line rewritten: a version, not a patch."""
    return {
        "page": {
            "index": page["index"],
            "width": page["width"],
            "height": page["height"],
            "blocks": [
                {**page["blocks"][0], "text": text},
                *page["blocks"][1:],
            ],
        },
        "expected_revision": 0,
    }


class _BoilerplateOcr(FakeOcr):
    """The fake corpus plus one running head that carries a whole sentence.

    The chunker drops a `header` by type, so a long one is text lost without a trace: the
    only defect the fake corpus can produce that the report is meant to name.
    """

    async def to_document(self, raw: RawDoc) -> Document:
        document = await super().to_document(raw)
        first = document.pages[0]
        head = Block(
            id="head-0",
            type="header",
            text=(
                "Федеральное государственное автономное образовательное учреждение высшего "
                "образования, его филиалы и представительства в субъектах Российской Федерации"
            ),
            bbox=BBox(x0=0.0, y0=-40.0, x1=800.0, y1=-20.0),
        )
        pages = (first.model_copy(update={"blocks": (head, *first.blocks)}), *document.pages[1:])
        return document.model_copy(update={"pages": pages})


def test_review_names_the_pages_worth_a_check(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_BoilerplateOcr()) as client:
        document_id, pages = _first_document(client)
        review = client.get(f"/documents/{document_id}/review").json()
        unknown = client.get("/documents/missing/review").json()

    assert review["document_id"] == document_id
    assert review["checked"] == len(pages["pages"])
    assert review["corrected"] == 0
    assert [page["index"] for page in review["pages"]] == [0], "only the page with the head"
    flagged = review["pages"][0]
    assert flagged["revision"] == 0, "an uncorrected page echoes revision 0"
    assert flagged["reasons"] == ["text"]
    assert flagged["words"] == "текст"
    assert "будет выброшен" in flagged["note"]
    assert unknown["pages"] == [], "an unknown id is an empty review, not an error"


def test_a_clean_document_is_a_short_review_not_a_page_list(tmp_path: Path) -> None:
    """The fake corpus reads fine: the report must say nothing rather than list every page."""
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        review = client.get(f"/documents/{document_id}/review").json()

    assert review["checked"] == len(pages["pages"])
    assert review["pages"] == []


def test_a_corrected_page_is_what_the_reader_gets(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        machine = pages["pages"][0]
        written = client.put(
            f"/documents/{document_id}/pages/0/layout",
            json=_corrected(machine, "исправленная строка"),
        )
        after = client.get(f"/documents/{document_id}/pages").json()
        review = client.get(f"/documents/{document_id}/review").json()

    assert written.status_code == 200, written.text
    assert written.json()["revision"] == 1
    assert written.json()["reindex_required"] is True
    assert after["pages"][0]["blocks"][0]["text"] == "исправленная строка"
    assert review["corrected"] == 1


def test_a_version_is_readable_on_its_own(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        machine = client.get(f"/documents/{document_id}/pages/0/layout").json()
        client.put(
            f"/documents/{document_id}/pages/0/layout", json=_corrected(pages["pages"][0], "правка")
        )
        human = client.get(f"/documents/{document_id}/pages/0/layout").json()
        outside = client.get(f"/documents/{document_id}/pages/99/layout")

    assert machine["revision"] == 0
    assert machine["reindex_required"] is False, "reading a page changes nothing to reindex"
    assert human["revision"] == 1
    assert human["author"] == "local"
    assert outside.status_code == 400, outside.text
    assert outside.json()["error"]["code"] == "ConfigError"


def test_a_stale_revision_is_refused(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        machine = pages["pages"][0]
        first = client.put(
            f"/documents/{document_id}/pages/0/layout", json=_corrected(machine, "первая правка")
        )
        stale = client.put(
            f"/documents/{document_id}/pages/0/layout", json=_corrected(machine, "вторая правка")
        )
        after = client.get(f"/documents/{document_id}/pages").json()

    assert first.status_code == 200
    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["code"] == "LayoutConflict"
    assert after["pages"][0]["blocks"][0]["text"] == "первая правка"


def test_delete_returns_the_page_to_the_machine(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        machine = pages["pages"][0]
        original = machine["blocks"][0]["text"]
        client.put(
            f"/documents/{document_id}/pages/0/layout",
            json=_corrected(machine, "исправленная строка"),
        )
        undone = client.delete(
            f"/documents/{document_id}/pages/0/layout", params={"expected_revision": 1}
        )
        after = client.get(f"/documents/{document_id}/pages").json()
        again = client.delete(
            f"/documents/{document_id}/pages/0/layout", params={"expected_revision": 0}
        )

    assert undone.status_code == 200, undone.text
    assert undone.json()["revision"] == 0
    assert after["pages"][0]["blocks"][0]["text"] == original
    assert again.status_code == 404, again.text
    assert again.json()["error"]["code"] == "NotFound"


def test_a_correction_of_an_unknown_document_is_not_found(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        page = client.get("/documents/missing/pages").json()
        response = client.put(
            "/documents/missing/pages/0/layout",
            json={"page": {"index": 0, "blocks": []}, "expected_revision": 0},
        )

    assert page["pages"] == []
    assert response.status_code == 422 or response.status_code == 404, response.text


def test_an_empty_page_is_not_a_correction(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        machine = pages["pages"][0]
        response = client.put(
            f"/documents/{document_id}/pages/0/layout",
            json={
                "page": {
                    "index": machine["index"],
                    "width": machine["width"],
                    "height": machine["height"],
                    "blocks": [],
                },
                "expected_revision": 0,
            },
        )

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "LayoutInvalid"


def test_a_page_index_that_does_not_match_the_path_is_refused(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        body = _corrected(pages["pages"][0], "смещённая правка")
        body["page"]["index"] = 5
        response = client.put(f"/documents/{document_id}/pages/0/layout", json=body)

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "ConfigError"
    assert "Traceback" not in response.text


def test_an_unknown_block_type_is_a_bad_request(tmp_path: Path) -> None:
    """The closed IR type is checked before `to_page()`, not after it crashes."""
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        body = _corrected(pages["pages"][0], "неизвестный блок")
        body["page"]["blocks"][0]["type"] = "handwriting"
        response = client.put(f"/documents/{document_id}/pages/0/layout", json=body)

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "ValidationError"
    assert "Traceback" not in response.text
    assert "page_views.py" not in response.text


def test_a_zero_rowspan_is_a_bad_request(tmp_path: Path) -> None:
    """`TableCell` refuses a span below one; the request model must say so first."""
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        body = _corrected(pages["pages"][0], "нулевой rowspan")
        body["page"]["blocks"][0]["tables"] = [
            {"rows": [{"cells": [{"text": "ячейка", "rowspan": 0}]}]}
        ]
        response = client.put(f"/documents/{document_id}/pages/0/layout", json=body)

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "ValidationError"


def test_a_zero_colspan_is_a_bad_request(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        body = _corrected(pages["pages"][0], "нулевой colspan")
        body["page"]["blocks"][0]["tables"] = [
            {"rows": [{"cells": [{"text": "ячейка", "colspan": 0}]}]}
        ]
        response = client.put(f"/documents/{document_id}/pages/0/layout", json=body)

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "ValidationError"


def test_a_negative_expected_revision_is_a_bad_request(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        body = _corrected(pages["pages"][0], "отрицательная ревизия")
        body["expected_revision"] = -1
        response = client.put(f"/documents/{document_id}/pages/0/layout", json=body)

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "ValidationError"


def test_a_valid_correction_still_passes_after_validation_tightening(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        response = client.put(
            f"/documents/{document_id}/pages/0/layout",
            json=_corrected(pages["pages"][0], "валидная правка"),
        )

    assert response.status_code == 200, response.text
    assert response.json()["revision"] == 1


def test_a_corrected_page_stays_in_the_report_so_it_can_be_undone(tmp_path: Path) -> None:
    """A page a person read carries no doubts any more — and must not vanish from the report.

    The report is where a client learns a page's revision. Dropping a corrected page with
    the doubt that brought it there would leave the label «исправлена человеком», the button
    that reopens it and the way back to the machine without anything to hang on.
    """
    with _client(tmp_path, ocr=_BoilerplateOcr()) as client:
        document_id, pages = _first_document(client)
        before = client.get(f"/documents/{document_id}/review").json()
        client.put(
            f"/documents/{document_id}/pages/0/layout",
            json=_corrected(pages["pages"][0], "шапку убрали"),
        )
        after = client.get(f"/documents/{document_id}/review").json()

    assert [page["index"] for page in before["pages"]] == [0]
    assert [page["index"] for page in after["pages"]] == [0], "the corrected page is still there"
    corrected = after["pages"][0]
    assert corrected["revision"] == 1
    assert corrected["reasons"] == [], "a page a person read has no machine doubts"
    assert corrected["words"] == ""
    assert after["corrected"] == 1


def test_a_correction_of_a_page_the_document_does_not_have_is_refused(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        body = _corrected(pages["pages"][0], "фантом")
        body["page"]["index"] = 99
        response = client.put(f"/documents/{document_id}/pages/99/layout", json=body)

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "ConfigError"


def test_undoing_a_correction_names_the_page_that_came_back(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        machine = pages["pages"][0]
        client.put(f"/documents/{document_id}/pages/0/layout", json=_corrected(machine, "правка"))
        undone = client.delete(
            f"/documents/{document_id}/pages/0/layout", params={"expected_revision": 1}
        ).json()

    # The page on screen is the machine's again, so the count is the machine's count and
    # nobody signed it: «0 blocks» and «author rev 1» were claims about a page that is gone.
    assert undone["blocks"] == len(machine["blocks"])
    assert undone["author"] == ""
    assert undone["revision"] == 0


def test_a_correction_reaches_search_when_the_chunks_are_rebuilt(tmp_path: Path) -> None:
    """The half of ADR-0044 that a save cannot do alone, and the one an upload needs.

    Saving edits the page; the chunk rows are a write over the whole document and lag behind.
    Rebuilding them reads the pages the store holds — not the source, which for an upload
    would only hash back to the document that is already indexed.
    """
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        machine = pages["pages"][0]
        client.put(
            f"/documents/{document_id}/pages/0/layout",
            json=_corrected(machine, "исправленная строка"),
        )
        before = client.get(f"/documents/{document_id}/chunks").json()
        rebuilt = client.post(f"/documents/{document_id}/reindex")
        after = client.get(f"/documents/{document_id}/chunks").json()

    assert "исправленная строка" not in str(before), "the chunks lag behind the page"
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["chunks"] == len(after["chunks"]) > 0
    assert "исправленная строка" in str(after), "the page a reader corrected is what is indexed"


def test_rebuilding_a_document_that_is_not_indexed_is_not_found(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/documents/missing/reindex")

    assert response.status_code == 404, response.text


def test_a_rebuilt_document_still_lets_a_person_undo_their_page(tmp_path: Path) -> None:
    """Re-chunking reads the correction, and must not swallow it into the document.

    The store keeps the machine's reading; the human page is a version beside it. Rebuilding
    the chunks from the corrected text is the write that could break that — keeping the
    corrected pages as the document's own text would leave «вернуть машинную разметку» with
    nothing to return to, and the person with no way back.
    """
    with _client(tmp_path) as client:
        document_id, pages = _first_document(client)
        machine = pages["pages"][0]
        original = machine["blocks"][0]["text"]
        client.put(
            f"/documents/{document_id}/pages/0/layout",
            json=_corrected(machine, "исправленная строка"),
        )
        client.post(f"/documents/{document_id}/reindex")
        correctable = client.get(f"/documents/{document_id}/review").json()
        client.delete(f"/documents/{document_id}/pages/0/layout", params={"expected_revision": 1})
        after = client.get(f"/documents/{document_id}/pages").json()

    assert correctable["pages"][0]["revision"] == 1, "a rebuilt page is still a person's"
    assert after["pages"][0]["blocks"][0]["text"] == original, "undo returns the machine's text"


class _RegionOcr(_ScanOcr):
    """OCR that reads whatever raster it is given, in the frame of that raster.

    A real engine answers about the crop it was handed and knows nothing about the page it
    came from, so the fake must be equally ignorant: the size comes from the bytes.
    """

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        if not raw.media_type.startswith("image/"):
            return await super().to_document(raw)
        width, height = Image.open(io.BytesIO(raw.data)).size
        return Document(
            id="",
            source=raw.uri,
            content_hash=raw.content_hash,
            media_type=raw.media_type,
            pages=(
                Page(
                    index=0,
                    width=width,
                    height=height,
                    blocks=(
                        Block(
                            id="r0",
                            type="figure",
                            text="выручка 2025",
                            bbox=BBox(x0=0, y0=0, x1=width, y1=height / 2),
                        ),
                    ),
                ),
            ),
        )


def test_a_region_is_read_and_nothing_is_written(tmp_path: Path) -> None:
    """The figure nobody read: the button answers with text, the page stays as it was."""
    with _client(tmp_path, ocr=_RegionOcr()) as client:
        document_id = _upload_scan(client)
        before = client.get(f"/documents/{document_id}/pages").json()
        page = before["pages"][0]
        response = client.post(
            f"/documents/{document_id}/pages/0/recognize",
            json={"box": [0, 0, page["width"], page["height"]]},
        )
        after = client.get(f"/documents/{document_id}/pages").json()

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["index"] == 0
    (block,) = body["blocks"]
    # Read out of a figure, so it is text: a `figure` block would be dropped by the chunker.
    assert (block["text"], block["type"]) == ("выручка 2025", "text")
    assert block["bbox"] == {
        "x0": 0,
        "y0": 0,
        "x1": page["width"],
        "y1": page["height"] / 2,
    }
    assert after == before, "recognizing a region is a read"


def test_a_smudge_is_not_sent_to_the_engine(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_RegionOcr()) as client:
        document_id = _upload_scan(client)
        response = client.post(
            f"/documents/{document_id}/pages/0/recognize", json={"box": [5, 5, 10, 400]}
        )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ConfigError"


def test_a_region_of_a_page_that_is_not_there_is_a_404(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_RegionOcr()) as client:
        document_id = _upload_scan(client)
        response = client.post(
            f"/documents/{document_id}/pages/7/recognize", json={"box": [0, 0, 100, 100]}
        )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NotFound"


def test_an_engine_that_cannot_read_a_raster_says_so(tmp_path: Path) -> None:
    """The replay rig answers with its own failure instead of an empty page."""

    class _BlindOcr(_ScanOcr):
        async def to_document(self, raw):  # type: ignore[no-untyped-def]
            if raw.media_type.startswith("image/"):
                raise PermanentError("no recording for these bytes")
            return await super().to_document(raw)

    with _client(tmp_path, ocr=_BlindOcr()) as client:
        document_id = _upload_scan(client)
        response = client.post(
            f"/documents/{document_id}/pages/0/recognize", json={"box": [0, 0, 100, 100]}
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "PermanentError"


class _RereadingScan(_ScanOcr):
    """A one-page scan that reads differently on a second pass, like a changed engine."""

    def __init__(self) -> None:
        super().__init__()
        # Per instance: each test builds its own scan, and a class counter would make the
        # expected pass number depend on which test ran before it.
        self.passes = 0

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        self.passes += 1
        document = await super().to_document(raw)
        # An ingest hands over the file; a re-read hands over one rendered page.
        count = 1 if raw.media_type.startswith("image/") else len(document.pages)
        text = f"чтение {self.passes}"
        pages = tuple(
            page.model_copy(
                update={
                    "blocks": tuple(
                        block.model_copy(update={"text": text}) for block in page.blocks
                    )
                }
            )
            for page in document.pages[:count]
        )
        return document.model_copy(update={"pages": pages})


def test_a_page_can_be_read_again_one_page_at_a_time(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_RereadingScan()) as client:
        document_id = _upload_scan(client)
        before = client.get(f"/documents/{document_id}/pages").json()

        response = client.post(f"/documents/{document_id}/pages/0/reread")

        assert response.status_code == 200, response.text
        report = response.json()
        after = client.get(f"/documents/{document_id}/pages").json()

    assert report["index"] == 0
    assert [block["text"] for block in report["blocks"]] == ["чтение 2"]
    assert report["chunks"] > 0
    # The reading is the page's now: a caller need not re-read to see the change.
    assert after["pages"][0]["blocks"][0]["text"] == "чтение 2"
    assert after["pages"][0]["blocks"][0]["text"] != before["pages"][0]["blocks"][0]["text"]


def test_a_page_that_is_not_there_cannot_be_read_again(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_RereadingScan()) as client:
        document_id = _upload_scan(client)

        missing = client.post(f"/documents/{document_id}/pages/7/reread")
        unknown = client.post("/documents/nope/pages/0/reread")

    assert missing.status_code == 404, missing.text
    assert missing.json()["error"]["code"] == "NotFound"
    assert unknown.status_code == 404, unknown.text


def test_a_page_a_person_corrected_is_not_read_again(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_RereadingScan()) as client:
        document_id = _upload_scan(client)
        page = client.get(f"/documents/{document_id}/pages/0/layout").json()
        saved = client.put(
            f"/documents/{document_id}/pages/0/layout",
            json={
                "page": {
                    "index": 0,
                    "blocks": [
                        {
                            "block_id": "human-1",
                            "type": "text",
                            "text": "исправлено человеком",
                            "bbox": None,
                        }
                    ],
                },
                "expected_revision": 0,
            },
        )
        assert saved.status_code == 200, saved.text

        response = client.post(f"/documents/{document_id}/pages/0/reread")
        after = client.get(f"/documents/{document_id}/pages").json()

    # A re-read would replace the machine page the correction's fingerprint vouches for,
    # which is how a person's work disappears from an index without anybody deleting it.
    assert response.status_code == 400, response.text
    assert "верните машинную разметку" in response.json()["error"]["message"]
    assert after["pages"][0]["blocks"][0]["text"] == "исправлено человеком"
    assert page["revision"] == 0


def test_a_document_can_be_read_again_as_a_job_and_keeps_human_pages(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_RereadingScan()) as client:
        document_id = _upload_scan(client)
        client.patch(f"/documents/{document_id}", json={"title": "Мой договор"})
        saved = client.put(
            f"/documents/{document_id}/pages/0/layout",
            json={
                "page": {
                    "index": 0,
                    "blocks": [
                        {"block_id": "human-1", "type": "text", "text": "исправлено человеком"}
                    ],
                },
                "expected_revision": 0,
            },
        )
        assert saved.status_code == 200, saved.text

        accepted = client.post(f"/documents/{document_id}/reread")

        assert accepted.status_code == 202, accepted.text
        status = _wait_for_job(client, accepted.json()["job_id"])
        after = client.get(f"/documents/{document_id}/pages").json()

    assert status["state"] == "done", status["error"]
    assert status["kind"] == "reread"
    # The card names the document the way a person does, not by its content hash.
    assert status["targets"] == ["Мой договор"]
    assert status["documents"][0]["kept"] == 1
    assert after["pages"][0]["blocks"][0]["text"] == "исправлено человеком"


def test_reading_a_document_again_needs_it_to_exist(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_RereadingScan()) as client:
        response = client.post("/documents/no-such-document/reread")

    # Queuing a re-read of nothing would be a job that fails later, after a person waited.
    assert response.status_code == 404, response.text


def test_a_re_read_job_survives_a_restart_with_its_document(tmp_path: Path) -> None:
    jobs_root = tmp_path / "jobs"
    uploads_root = tmp_path / "uploads"
    with _client(
        tmp_path, ocr=_RereadingScan(), uploads_root=uploads_root, jobs_root=jobs_root
    ) as client:
        document_id = _upload_scan(client)
        client.patch(f"/documents/{document_id}", json={"title": "Мой договор"})
        accepted = client.post(f"/documents/{document_id}/reread").json()
        _wait_for_job(client, accepted["job_id"])

    with _client(
        tmp_path, ocr=_RereadingScan(), uploads_root=uploads_root, jobs_root=jobs_root
    ) as client:
        jobs = client.get("/jobs").json()["jobs"]

    journal = json.loads((jobs_root / f"{accepted['job_id']}.json").read_text(encoding="utf-8"))
    # A re-read names a document, and the journal keeps both halves: after a restart the card
    # still says which document it was about and what a person calls it.
    assert journal["reread_id"] == document_id
    assert journal["reread_label"] == "Мой договор"
    rereads = [job for job in jobs if job["kind"] == "reread"]
    assert [job["targets"] for job in rereads] == [["Мой договор"]]


def test_batch_tag_reports_missing_document_and_keeps_success(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, _ = _first_document(client)
        response = client.post(
            "/v1/documents/batch",
            json={
                "action": "tag",
                "document_ids": [document_id, "missing"],
                "attrs": {"year": "2026"},
            },
        )
        assert response.status_code == 202, response.text
        job = _wait_for_job(client, response.json()["job_id"])
        assert job["state"] == "partial"
        assert job["processed"] == 2
        assert [failure["target"] for failure in job["failures"]] == ["missing"]
        documents = client.get("/documents").json()["documents"]
        assert (
            next(row for row in documents if row["document_id"] == document_id)["attrs"]["year"]
            == "2026"
        )


def test_a_heading_is_offered_not_assigned_and_a_person_adopts_it(tmp_path: Path) -> None:
    """What the OCR read is kept beside the file name until someone says it is the name."""
    with _client(tmp_path, ocr=_TitledOcr()) as client:
        _ingest_all(client)
        before = client.get("/documents").json()["documents"]
        ids = [row["document_id"] for row in before]
        accepted = client.post(
            "/v1/documents/batch", json={"action": "adopt_heading", "document_ids": ids}
        )
        job = _wait_for_job(client, accepted.json()["job_id"])
        after = client.get("/documents").json()["documents"]
        pages = client.get(f"/documents/{ids[0]}/pages").json()

    assert sorted(row["display_name"] for row in before) == sorted(DOCS)
    assert {row["heading"] for row in before} == {"Договор аренды"}
    assert {row["title_source"] for row in before} == {"ocr"}
    assert accepted.status_code == 202, accepted.text
    assert job["state"] == "done", job
    assert {(row["display_name"], row["title_source"]) for row in after} == {
        ("Договор аренды", "uploader")
    }
    assert pages["display_name"] == "Договор аренды"


def test_adopting_a_heading_never_renames_what_a_person_named(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_TitledOcr()) as client:
        _ingest_all(client)
        named, other = (row["document_id"] for row in client.get("/documents").json()["documents"])
        client.patch(f"/documents/{named}", json={"title": "Мой акт"})
        accepted = client.post(
            "/v1/documents/batch",
            json={"action": "adopt_heading", "document_ids": [named, other]},
        )
        job = _wait_for_job(client, accepted.json()["job_id"])
        rows = {row["document_id"]: row for row in client.get("/documents").json()["documents"]}

    assert job["state"] == "partial", job
    assert len(job["failures"]) == 1
    assert "already has a name" in job["failures"][0]["error"]
    assert rows[named]["display_name"] == "Мой акт"
    assert rows[other]["display_name"] == "Договор аренды"


def test_a_document_without_a_heading_has_none_to_adopt(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, _ = _first_document(client)
        with_tags = client.post(
            "/v1/documents/batch",
            json={"action": "adopt_heading", "document_ids": [document_id], "attrs": {"a": "b"}},
        )
        accepted = client.post(
            "/v1/documents/batch",
            json={"action": "adopt_heading", "document_ids": [document_id]},
        )
        job = _wait_for_job(client, accepted.json()["job_id"])

    assert with_tags.status_code == 400
    assert job["state"] == "failed", job
    assert "no heading" in job["failures"][0]["error"]


def test_multiple_uploads_are_one_job(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post(
            "/v1/documents/uploads",
            data={"titles": '["First", "Second"]'},
            files=[
                ("files", ("first.pdf", PDF, "application/pdf")),
                ("files", ("second.pdf", PDF + b" second", "application/pdf")),
            ],
        )
        assert response.status_code == 202, response.text
        job = _wait_for_job(client, response.json()["job_id"])
        assert job["state"] == "done", job
        assert job["total"] == 2
        assert job["targets"] == ["first.pdf", "second.pdf"]


def test_batch_refuses_oversize_and_duplicate_without_creating_a_job(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        for ids in (["a", "a"], [f"doc-{i}" for i in range(201)]):
            response = client.post(
                "/v1/documents/batch", json={"action": "delete", "document_ids": ids}
            )
            assert response.status_code == 400, response.text
        assert client.get("/jobs").json()["jobs"] == []


def test_batch_upload_refuses_a_bad_file_without_creating_a_job(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post(
            "/v1/documents/uploads",
            data={"titles": '["ok", "bad"]'},
            files=[
                ("files", ("ok.pdf", PDF, "application/pdf")),
                ("files", ("bad.pdf", b"not a pdf", "application/pdf")),
            ],
        )
        assert response.status_code == 422, response.text
        assert client.get("/jobs").json()["jobs"] == []


def test_batch_untag_and_delete(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        document_id, _ = _first_document(client)
        client.patch(f"/documents/{document_id}", json={"attrs": {"year": "2026"}})
        for action, attrs in (("untag", {"year": ""}), ("delete", {})):
            response = client.post(
                "/v1/documents/batch",
                json={"action": action, "document_ids": [document_id], "attrs": attrs},
            )
            assert response.status_code == 202, response.text
            assert _wait_for_job(client, response.json()["job_id"])["state"] == "done"
            documents = client.get("/documents").json()["documents"]
            if action == "untag":
                assert (
                    "year"
                    not in next(d for d in documents if d["document_id"] == document_id)["attrs"]
                )
            else:
                assert all(d["document_id"] != document_id for d in documents)


def test_document_find_outline_and_relevance_sort_routes(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest_all(client)
        listed = client.get("/v1/documents", params={"q": "act", "sort": "relevance"})
        assert listed.status_code == 200
        body = listed.json()
        assert body["total"] >= 1
        assert body["total_pages"] >= 1
        doc_id = body["documents"][0]["document_id"]

        pages = client.get(
            f"/v1/documents/{doc_id}/pages",
            params={"page_from": 0, "page_to": 0, "include_markup": False, "include_outline": True},
        )
        assert pages.status_code == 200
        pages_json = pages.json()
        assert pages_json["has_scan"] is False
        assert "outline" in pages_json
        assert pages_json["pages"][0]["blocks"][0]["text"] == ""
        assert pages_json["pages"][0]["blocks"][0]["text_plain"]

        found = client.get(f"/v1/documents/{doc_id}/find", params={"q": "акт"})
        assert found.status_code == 200
        find_json = found.json()
        assert find_json["total"] >= 1
        assert find_json["matches"]
        assert find_json["terms"]


def test_a_server_side_decode_error_stays_a_server_error(tmp_path: Path) -> None:
    """Only the request body makes a UnicodeDecodeError the client's fault; the same error
    from the server's own code must not be reported as «your body is not UTF-8»."""
    from ocrrag_api.routes.errors import _undecodable_body

    try:
        b"\xcf\xf0\xe8".decode("utf-8")
    except UnicodeDecodeError as exc:
        response = _undecodable_body(None, exc)  # type: ignore[arg-type]
    assert response.status_code == 500
