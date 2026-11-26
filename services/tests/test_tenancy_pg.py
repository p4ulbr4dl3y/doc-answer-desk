"""Tenancy negatives 13-18 (ADR-0075, F-08/F-20): the multi-mode fence over pgvector.

Each test ingests as one subject and attacks as another: a foreign document must read
as missing (never a 403 oracle), the owner tag must refuse the writer's hand, raw SQL
without a claim must not return foreign rows, and only `corpus:admin` governs all.

Skip policy mirrors the other integration suites: an unreachable database skips only
when nothing asked for one; CI or an explicit DSN turns the probe into a failure.
"""

from __future__ import annotations

import os
import uuid

import psycopg
import pytest
from ocrrag_core import ConfigError, StoreFilter, registry_with
from ocrrag_core.testing import FakeAnswerer, FakeChunker, FakeEmbedder, FakeOcr
from ocrrag_plugin_store_pgvector import PgVectorStore
from ocrrag_services import DocumentNotFound, PipelineService, Principal

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

DSN = os.environ.get(
    "OCRAG_TENANCY_PG_DSN", "postgresql://ocrrag_store:ocrrag@127.0.0.1:55432/ocrrag"
)
SKIP_REASON = (
    "postgres is not configured: set OCRAG_TENANCY_PG_DSN or run "
    "docker compose up -d db (the compose Postgres on 127.0.0.1:55432)"
)

ALICE = Principal(subject="alice", kind="token", scopes=frozenset({"ingest", "search", "ask"}))
BOB = Principal(subject="bob", kind="token", scopes=frozenset({"ingest", "search", "ask"}))
ADMIN = Principal(
    subject="admin",
    kind="token",
    scopes=frozenset({"ingest", "search", "ask", "corpus:admin"}),
)


def _require_postgres() -> None:
    try:
        with psycopg.connect(DSN, connect_timeout=2):
            pass
    except psycopg.Error as exc:
        if os.environ.get("OCRAG_TENANCY_PG_DSN") or os.environ.get("CI"):
            pytest.fail(f"postgres is configured at {DSN} but unreachable: {exc}", pytrace=False)
        pytest.skip(f"{SKIP_REASON} ({exc})")


@pytest.fixture
async def fenced(tmp_path, monkeypatch):
    """One fenced corpus per test: multi-mode, RLS on, a table nobody else owns."""
    monkeypatch.setenv("OCRAG_TENANCY", "multi")
    monkeypatch.delenv("OCRAG_TENANCY_RLS", raising=False)
    monkeypatch.delenv("OCRAG_TENANCY_BACKFILL_OWNER", raising=False)
    _require_postgres()
    table = f"tenancy_{uuid.uuid4().hex[:12]}"
    registry = registry_with(
        {
            "ocr": {"fake": FakeOcr},
            "chunker": {"fake": FakeChunker},
            "embedder": {"fake": FakeEmbedder},
            "answerer": {"fake": FakeAnswerer},
        }
    )
    registry.register_instance("store", PgVectorStore())
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(
        f"""version: "2"
corpus: test
corpus_version: v1
options:
  chunk: {{min_tokens: 1}}
stages:
  - {{port: ocr, plugin: fake}}
  - {{port: chunker, plugin: fake}}
  - {{port: embedder, plugin: fake}}
  - {{port: store, plugin: pgvector, config: {{dsn: "{DSN}", dim: 8, table: "{table}",
    hnsw_ef_search: 40, bm25_k1: 1.2, bm25_b: 0.75}}}}
  - {{port: answerer, plugin: fake}}
""",
        encoding="utf-8",
    )
    async with await PipelineService.open(
        spec,
        registry=registry,
        uploads_root=tmp_path / "uploads",
        page_cache_root=tmp_path / "pages",
        layouts_path=tmp_path / "layouts.json",
    ) as pipeline:
        yield pipeline, table


async def _service(fenced) -> PipelineService:
    service, _ = fenced
    return service


async def _ingest(service: PipelineService, principal: Principal, tmp_path, name: str) -> str:
    doc = tmp_path / f"{name}.txt"
    doc.write_text(f"Договор {name}: сумма пятьсот рублей, подпись и печать.", encoding="utf-8")
    reports = await service.ingest_paths(principal, [doc])
    return reports[0].document_id


async def test_13_foreign_document_reads_as_missing(fenced, tmp_path) -> None:
    service, _ = fenced
    """F-08: another owner's rows are invisible in stats, chunks, pages and bytes."""
    document_id = await _ingest(service, ALICE, tmp_path, "alice-doc")
    assert await service.search(BOB, "сумма") == ()
    stranger = await service.document_page(BOB)
    assert (stranger.documents, stranger.total) == ((), 0)
    assert (await service.document_chunks(BOB, document_id)).chunks == ()
    assert (await service.document_pages(BOB, document_id)).pages == ()
    with pytest.raises(DocumentNotFound):
        await service.document_raw(BOB, document_id)
    review = await service.document_review(BOB, document_id)
    assert (review.document_id, review.pages) == (document_id, ())
    # Sanity: the writer still reads her own document through the same fence.
    assert {hit.document_id for hit in await service.search(ALICE, "сумма")} == {document_id}


async def test_14_foreign_id_in_filter_gives_no_hits(fenced, tmp_path) -> None:
    service, _ = fenced
    """F-08: a caller filter keeps its ids, but foreign chunks never match it."""
    document_id = await _ingest(service, ALICE, tmp_path, "alice-doc")
    flt = StoreFilter(document_ids=(document_id,))
    assert await service.search(BOB, "сумма", flt=flt) == ()
    assert await service.search(BOB, "сумма") == ()
    # Sanity: the writer's own filter still hits through the merged owner clause.
    assert {hit.document_id for hit in await service.search(ALICE, "сумма", flt=flt)} == {
        document_id
    }


async def test_15_delete_and_update_of_foreign_is_404(fenced, tmp_path) -> None:
    service, _ = fenced
    """F-08: governing another owner's document answers 404, never 403."""
    document_id = await _ingest(service, ALICE, tmp_path, "alice-doc")
    with pytest.raises(DocumentNotFound):
        await service.delete_document(BOB, document_id)
    with pytest.raises(DocumentNotFound):
        await service.update_document_meta(BOB, document_id, title="Чужое название")
    # Sanity: the document survived both attempts.
    assert {hit.document_id for hit in await service.search(ALICE, "сумма")} == {document_id}


async def test_16_owner_attr_is_reserved_on_write(fenced, tmp_path) -> None:
    service, _ = fenced
    """F-20: `owner` is stamped by the server; a writer's hand is refused."""
    document_id = await _ingest(service, ALICE, tmp_path, "alice-doc")
    with pytest.raises(ConfigError):
        await service.update_document_meta(ALICE, document_id, attrs={"owner": "bob"})
    with pytest.raises(ConfigError):
        await service.update_document_meta(ALICE, document_id, attrs={"owner": "*"})
    # Sanity: an ordinary tag still writes.
    updated = await service.update_document_meta(ALICE, document_id, attrs={"дело": "7"})
    assert updated.attrs.get("дело") == "7"


async def test_17_rls_without_claim_returns_no_foreign_rows(fenced, tmp_path) -> None:
    service, table = fenced
    """F-08, second layer: raw SQL without `SET LOCAL` sees no foreign rows."""
    await _ingest(service, ALICE, tmp_path, "alice-doc")
    ns = service.namespace
    with psycopg.connect(DSN) as conn:
        chunks = conn.execute(f"SELECT count(*) FROM {table} WHERE ns = %s", (ns,)).fetchone()[0]
        docs = conn.execute(
            f"SELECT count(*) FROM {table}_documents WHERE ns = %s", (ns,)
        ).fetchone()[0]
    assert (chunks, docs) == (0, 0)
    # Sanity: the writer's own claim opens her rows on the same connection shape.
    with psycopg.connect(DSN) as conn:
        conn.execute("SELECT set_config('ocrrag.owner', 'alice', true)")
        seen = conn.execute(f"SELECT count(*) FROM {table} WHERE ns = %s", (ns,)).fetchone()[0]
    assert seen > 0


async def test_legacy_rows_without_owner_stay_invisible(fenced) -> None:
    service, table = fenced
    """F-08, backfill fail-closed: pre-tenancy rows name no owner, nobody sees them."""
    ns = service.namespace
    with psycopg.connect(DSN) as conn:
        conn.execute(
            f"INSERT INTO {table} (ns, chunk_id, document_id, text, page_from, page_to,"
            " order_idx, block_ids, attrs, embedding, tsv, doc_len)"
            " VALUES (%s, 'c1', 'legacy', 'договор сумма', 0, 0, 0, '{}', '{}',"
            " '[0,0,0,0,0,0,0,0]'::vector, to_tsvector('russian', 'договор сумма'), 1)",
            (ns,),
        )
        conn.execute(
            f"INSERT INTO {table}_documents (ns, document_id, source, attrs)"
            " VALUES (%s, 'legacy', 'legacy.txt', '{}')",
            (ns,),
        )
    assert await service.search(ALICE, "сумма") == ()
    stranger = await service.document_page(ALICE)
    assert (stranger.documents, stranger.total) == ((), 0)


async def test_18_admin_sees_foreign_but_star_needs_admin(fenced, tmp_path) -> None:
    service, _ = fenced
    """F-20: `corpus:admin` reads all; `owner=\"*\"` is an admin-only mark."""
    document_id = await _ingest(service, ALICE, tmp_path, "alice-doc")
    assert {hit.document_id for hit in await service.search(ADMIN, "сумма")} == {document_id}
    with pytest.raises(ConfigError):
        await service.update_document_meta(ALICE, document_id, attrs={"owner": "*"})
    # `owner` is a provenance attr the facade never echoes (F-20): the public
    # mark is proven by readability, not by the returned tags.
    await service.update_document_meta(ADMIN, document_id, attrs={"owner": "*"})
    # A public document reads as everyone's, but still governs as no one's.
    assert {hit.document_id for hit in await service.search(BOB, "сумма")} == {document_id}
    with pytest.raises(DocumentNotFound):
        await service.delete_document(BOB, document_id)
