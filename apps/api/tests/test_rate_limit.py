"""Per-principal rate limits at the HTTP boundary (security audit F-13)."""

from __future__ import annotations

from pathlib import Path

from litestar.testing import TestClient
from ocrrag_api import AuthSettings, create_app
from ocrrag_api.ratelimit import RateLimiter, RateLimitSettings, RouteClass
from ocrrag_core import Registry
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)

SPEC = """
version: "2"
corpus: ratelimit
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

DOCS = {"act.txt": "Акт подписан директором Ивановым.".encode()}
ALICE = "alice-token"
BOB = "bob-token"
SCOPES = ("ask", "search", "ingest", "sessions:read", "sessions:write")


class _Clock:
    """A monotonic clock the test owns: moving time is not sleeping."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _registry() -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector(DOCS))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return registry


def _client(
    tmp_path: Path,
    *,
    limits: RateLimitSettings,
    clock: _Clock,
    tokens: tuple[str, ...] = (ALICE, BOB),
) -> TestClient:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    token_file = tmp_path / "tokens.txt"
    token_file.write_text("\n".join(tokens) + "\n", encoding="utf-8")
    return TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            page_cache_root=tmp_path / "pages",
            jobs_root=tmp_path / "jobs",
            keys_path=tmp_path / "keys.json",
            layouts_path=tmp_path / "layouts.json",
            registry=_registry(),
            auth=AuthSettings(mode="token", tokens_file=token_file, scopes=SCOPES),
            rate_limits=limits,
            rate_limit_clock=clock,
        )
    )


def _off_client(tmp_path: Path) -> TestClient:
    """Loopback mode: no auth, no explicit limits, so the app must stay unlimited."""
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    return TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            page_cache_root=tmp_path / "pages",
            jobs_root=tmp_path / "jobs",
            keys_path=tmp_path / "keys.json",
            layouts_path=tmp_path / "layouts.json",
            registry=_registry(),
        )
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _ask(client: TestClient, token: str = ALICE) -> int:
    return client.post("/ask", json={"query": "кто подписал"}, headers=_bearer(token)).status_code


def test_exceeding_the_budget_is_429_with_retry_after(tmp_path: Path) -> None:
    clock = _Clock()
    limits = RateLimitSettings(
        ask_per_minute=2,
        ingest_per_minute=0,
        read_per_minute=0,
        admin_per_minute=0,
    )
    with _client(tmp_path, limits=limits, clock=clock) as client:
        assert _ask(client) == 200
        assert _ask(client) == 200
        denied = client.post("/ask", json={"query": "кто подписал"}, headers=_bearer(ALICE))

    assert denied.status_code == 429
    assert denied.headers["retry-after"] == "30"
    assert denied.json() == {
        "error": {"code": "RateLimited", "message": "too many requests; retry later"}
    }


def test_two_tokens_have_separate_budgets(tmp_path: Path) -> None:
    clock = _Clock()
    limits = RateLimitSettings(
        ask_per_minute=1,
        ingest_per_minute=0,
        read_per_minute=0,
        admin_per_minute=0,
    )
    with _client(tmp_path, limits=limits, clock=clock) as client:
        assert _ask(client, ALICE) == 200
        assert _ask(client, ALICE) == 429
        assert _ask(client, BOB) == 200, "one token's refusal must not spend another's budget"


def test_the_budget_refills_when_time_moves(tmp_path: Path) -> None:
    clock = _Clock()
    limits = RateLimitSettings(
        ask_per_minute=2,
        ingest_per_minute=0,
        read_per_minute=0,
        admin_per_minute=0,
    )
    with _client(tmp_path, limits=limits, clock=clock) as client:
        assert _ask(client) == 200
        assert _ask(client) == 200
        assert _ask(client) == 429

        clock.advance(30)

        assert _ask(client) == 200, "a full token is available after half the minute budget"


def test_route_classes_do_not_share_a_budget(tmp_path: Path) -> None:
    clock = _Clock()
    limits = RateLimitSettings(
        ask_per_minute=1,
        ingest_per_minute=0,
        read_per_minute=1,
        admin_per_minute=0,
    )
    with _client(tmp_path, limits=limits, clock=clock) as client:
        assert _ask(client) == 200
        assert client.get("/documents", headers=_bearer(ALICE)).status_code == 200
        assert _ask(client) == 429
        assert client.get("/documents", headers=_bearer(ALICE)).status_code == 429


def test_a_stream_open_counts_once_not_per_event(tmp_path: Path) -> None:
    clock = _Clock()
    limits = RateLimitSettings(
        ask_per_minute=2,
        ingest_per_minute=0,
        read_per_minute=0,
        admin_per_minute=0,
    )
    with _client(tmp_path, limits=limits, clock=clock) as client:
        stream = client.post("/ask/stream", json={"query": "кто подписал"}, headers=_bearer(ALICE))
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        assert _ask(client) == 200, "the stream spent one token, not one per event"
        assert _ask(client) == 429


def test_health_and_docs_are_not_counted(tmp_path: Path) -> None:
    clock = _Clock()
    limits = RateLimitSettings(
        ask_per_minute=1,
        ingest_per_minute=1,
        read_per_minute=1,
        admin_per_minute=1,
    )
    with _client(tmp_path, limits=limits, clock=clock) as client:
        for _ in range(5):
            assert client.get("/healthz").status_code == 200
            assert client.get("/readyz").status_code == 200
            assert client.get("/info").status_code == 200
        for _ in range(5):
            assert client.get("/schema/openapi.json", headers=_bearer(ALICE)).status_code == 200


def test_a_disabled_limit_does_not_block(tmp_path: Path) -> None:
    clock = _Clock()
    with _client(tmp_path, limits=RateLimitSettings.disabled(), clock=clock) as client:
        for _ in range(10):
            assert _ask(client) == 200


def test_mode_off_is_unlimited_by_default(tmp_path: Path) -> None:
    with _off_client(tmp_path) as client:
        for _ in range(35):
            assert client.post("/ask", json={"query": "кто подписал"}).status_code == 200


def test_buckets_are_capped_and_full_ones_are_swept() -> None:
    clock = _Clock()
    settings = RateLimitSettings(
        ask_per_minute=10,
        ingest_per_minute=0,
        read_per_minute=0,
        admin_per_minute=0,
        max_buckets=2,
    )
    limiter = RateLimiter(settings, clock=clock)

    for index in range(10):
        assert limiter.check(f"user-{index}", RouteClass.ask) is None
    assert limiter.bucket_count == 2, "the map never grows past max_buckets"

    clock.advance(60)
    assert limiter.check("another-user", RouteClass.ask) is None
    assert limiter.bucket_count == 1, "a full bucket carries no state and is dropped"


def test_env_overrides_leave_other_defaults_intact() -> None:
    settings = RateLimitSettings.from_env(
        {
            "OCRAG_RATE_LIMIT_ASK": "0",
            "OCRAG_RATE_LIMIT_MAX_BUCKETS": "8",
        }
    )

    assert settings.ask_per_minute == 0
    assert settings.max_buckets == 8
    assert settings.read_per_minute == 300
