"""Cold start of several replicas against one empty database (B6).

`CREATE TABLE IF NOT EXISTS` is not race-free: concurrent creators can both pass the
catalog check and one dies on `UniqueViolation` for `pg_type_typname_nsp_index`. Docker
Compose starts every replica at once, so the real failure is a crash loop on the first
`up` of a fresh deployment. This test reproduces that shape: two apps build their key
store together, open their lifespans together, and then ask for sessions together.
"""

from __future__ import annotations

import os
import threading
import uuid
from pathlib import Path
from typing import Protocol

import psycopg
import pytest
from litestar.testing import TestClient
from ocrrag_api.app import create_app
from psycopg import sql

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

DSN = os.environ.get("OCRAG_KEYS_PG_DSN", "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag")
TABLE = f"it_boot_{uuid.uuid4().hex[:12]}"
ROOT = Path(__file__).resolve().parents[3]
SKIP_REASON = (
    "postgres is not configured: set OCRAG_KEYS_PG_DSN or run "
    "docker compose up -d db (the compose Postgres on 127.0.0.1:55432)"
)


class ReplicaProbe(Protocol):
    def __call__(
        self, client: TestClient, start: threading.Barrier, request: threading.Barrier
    ) -> None: ...


def _required() -> bool:
    return bool(os.environ.get("OCRAG_KEYS_PG_DSN")) or os.environ.get("CI", "").lower() in {
        "1",
        "true",
        "yes",
    }


def _require_postgres() -> None:
    try:
        with psycopg.connect(DSN, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error as exc:
        if _required():
            pytest.fail(f"postgres is configured at {DSN} but unreachable: {exc}", pytrace=False)
        pytest.skip(f"{SKIP_REASON} ({exc})")


def _drop_tables() -> None:
    names = (
        "key_audit",
        "keys",
        "jobs",
        "blobs",
        "session_events",
        "sessions",
        *(
            f"{TABLE}{suffix}"
            for suffix in ("_cells", "_tables", "_blocks", "_pages", "_documents", "")
        ),
    )
    with psycopg.connect(DSN, connect_timeout=2, autocommit=True) as conn:
        for name in names:
            conn.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(sql.Identifier(name)))


def _spec(tmp_path: Path) -> Path:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    source = (ROOT / "configs/pipeline/default.yaml").read_text(encoding="utf-8")
    source = source.replace("config: {root: data/corpus}", f'config: {{root: "{corpus}"}}', 1)
    store = (
        f'{{port: store, plugin: pgvector, config: {{dim: 1024, dsn: "{DSN}", table: "{TABLE}"}}}}'
    )
    source = source.replace("{port: store, plugin: pgvector, config: {dim: 1024}}", store, 1)
    assert str(corpus) in source, "the default spec changed shape"
    assert DSN in source, "the store replacement did not apply"
    path = tmp_path / "pipeline.yaml"
    path.write_text(source, encoding="utf-8")
    return path


def _run_both(spec: Path, probe: ReplicaProbe) -> None:
    """Two replicas start together; a second barrier aligns their first request."""
    start = threading.Barrier(2)
    request = threading.Barrier(2)
    outcomes: list[BaseException | None] = [None, None]

    def replica(index: int) -> None:
        try:
            start.wait(timeout=30)
            app = create_app(spec_path=spec, host="127.0.0.1")
            with TestClient(app) as client:
                probe(client, start, request)
        except BaseException as exc:
            outcomes[index] = exc

    threads = [threading.Thread(target=replica, args=(index,)) for index in (0, 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert all(not thread.is_alive() for thread in threads), "a replica did not finish"
    failures = [outcome for outcome in outcomes if outcome is not None]
    assert not failures, failures


def test_two_replicas_cold_start_and_share_one_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _require_postgres()
    monkeypatch.setenv("OCRAG_AUTH", "off")
    for name in ("OCRAG_AUTH_TOKENS_FILE", "OCRAG_KEYS_IMPORT", "OCRAG_JOBS_IMPORT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        "OCRAG_KEYS_BACKEND": "pg",
        "OCRAG_KEYS_DSN": DSN,
        "OCRAG_JOBS_BACKEND": "pg",
        "OCRAG_JOBS_DSN": DSN,
        "OCRAG_BLOBS": "pg",
        "OCRAG_BLOBS_DSN": DSN,
        "OCRAG_SESSIONS_BACKEND": "pg",
        "OCRAG_SESSIONS_DSN": DSN,
    }.items():
        monkeypatch.setenv(name, value)
    spec = _spec(tmp_path)

    def first_request(
        client: TestClient, start: threading.Barrier, request: threading.Barrier
    ) -> None:
        del start
        request.wait(timeout=30)
        response = client.get("/v1/sessions")
        response.raise_for_status()

    # Three fresh rounds: with the race present one of the two cold starts died almost
    # every time; the advisory lock turns each round into a queue instead.
    for _ in range(3):
        _drop_tables()
        _run_both(spec, first_request)
    _drop_tables()
