"""The published contract: the schema, the request id, capacity and error vocabulary.

A client is written against the OpenAPI document, not against the handlers: if the schema
does not say `401`, the generated client does not handle it. These tests read the document
and the wire the way a client does, so a route added without a tag or a refusal code is a
failing test rather than a surprise in production.
"""

from __future__ import annotations

import json
from pathlib import Path

import anyio
import pytest
from litestar.response import ServerSentEventMessage
from litestar.testing import TestClient
from ocrrag_api import AuthSettings, create_app
from ocrrag_api.routes import common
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
corpus: contract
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
BEARER = {"Authorization": f"Bearer {ALICE}"}
SCOPES = ("ask", "search", "ingest", "admin", "sessions:read", "sessions:write")


def _registry() -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector(DOCS))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return registry


def _client(tmp_path: Path) -> TestClient:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    tokens = tmp_path / "tokens.txt"
    tokens.write_text(f"{ALICE}\n", encoding="utf-8")
    return TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            page_cache_root=tmp_path / "pages",
            jobs_root=tmp_path / "jobs",
            registry=_registry(),
            auth=AuthSettings(mode="token", tokens_file=tokens, scopes=SCOPES),
        )
    )


def _operations(schema: dict) -> list[dict]:
    methods = {"get", "post", "put", "patch", "delete"}
    return [
        operation
        for path in schema["paths"].values()
        for method, operation in path.items()
        if method in methods
    ]


def test_the_schema_is_what_a_client_codes_against(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.get("/schema/openapi.json", headers=BEARER)

    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"] == "ocrrag API"
    assert schema["info"]["version"]
    scheme = schema["components"]["securitySchemes"]["BearerAuth"]
    assert (scheme["type"], scheme["scheme"]) == ("http", "bearer")
    assert scheme["description"], "a scheme without a description is a riddle in the docs UI"
    assert [tag["name"] for tag in schema["tags"]] == [
        "health",
        "auth",
        "access",
        "documents",
        "pages",
        "sources",
        "ask",
        "search",
        "jobs",
        "sessions",
    ]

    ask = schema["paths"]["/v1/ask"]["post"]
    assert ask["security"] == [{"BearerAuth": []}], "a secured route must say how to authenticate"
    assert ask["tags"] == ["ask"]
    assert {"400", "401", "403", "429", "503"} <= set(ask["responses"]), (
        "a generated client only handles refusals the schema lists"
    )
    reference = ask["responses"]["401"]["content"]["application/json"]["schema"]["$ref"]
    assert reference.endswith("/ErrorResponse")
    error = schema["components"]["schemas"]["ErrorResponse"]
    assert error["required"] == ["error"]

    csrf = schema["paths"]["/v1/auth/csrf"]["get"]
    refresh = schema["paths"]["/v1/auth/refresh"]["post"]
    assert "security" not in csrf
    assert "security" not in refresh
    assert {"200", "401"} <= set(refresh["responses"])
    create_key = schema["paths"]["/v1/keys"]["post"]
    invalid_key = create_key["responses"]["400"]["content"]["application/json"]["schema"]["$ref"]
    assert invalid_key.endswith("/ErrorResponse")

    probe = schema["paths"]["/v1/healthz"]["get"]
    assert "security" not in probe, "a probe must not ask for a token"
    stream = schema["paths"]["/v1/ask/stream"]["post"]["responses"]["200"]["content"]
    assert "text/event-stream" in stream, "an SSE endpoint must not claim application/json"
    assert "415" in schema["paths"]["/v1/documents/{document_id}/raw"]["get"]["responses"]
    assert "413" in schema["paths"]["/v1/documents"]["post"]["responses"]
    assert "409" in schema["paths"]["/v1/jobs/{job_id}/cancel"]["post"]["responses"]

    assert all(path.startswith("/v1/") for path in schema["paths"]), (
        "the document describes one spelling: a generated client must not learn the alias"
    )

    # A document has one name, and the server decides it: a client that re-derived the
    # precedence is how three surfaces came to name the same document differently.
    for name in ("DocumentInfo", "PagesResponse", "IngestReport"):
        assert "display_name" in schema["components"]["schemas"][name]["properties"], name
    # A citation arrives able to describe itself: the sentence it was cited for, the name
    # of its document, and the page count. Without them a screen re-cut the answer and asked
    # the server for one name per document.
    citation = schema["components"]["schemas"]["Citation"]["properties"]
    assert {"claim", "document_title", "page_count"} <= set(citation)

    operations = _operations(schema)
    identifiers = [operation["operationId"] for operation in operations]
    assert len(set(identifiers)) == len(identifiers), "two operations cannot share a name"
    assert all(identifier[0].islower() and identifier.isalnum() for identifier in identifiers)
    assert all(operation["tags"] for operation in operations), "every route belongs to a group"


def test_the_request_id_is_on_every_response(tmp_path: Path) -> None:
    """A 404 from the router never reaches a handler, yet its log line needs the id too."""
    with _client(tmp_path) as client:
        ok = client.get("/healthz")
        missing = client.get("/no-such-path")
        wrong_method = client.request("PUT", "/documents", headers=BEARER)
        head = client.request("HEAD", "/documents", headers=BEARER)
        echoed = client.get("/healthz", headers={"X-Request-ID": "trace-42"})
        rejected = client.get("/healthz", headers={"X-Request-ID": "not a valid id"})

    assert len(ok.headers["x-request-id"]) == 16
    assert missing.status_code == 404
    assert missing.headers["x-request-id"]
    assert missing.json()["error"]["code"] == "NotFound"
    assert wrong_method.status_code == 405
    assert wrong_method.headers["x-request-id"]
    assert wrong_method.json()["error"]["code"] == "MethodNotAllowed"
    assert head.status_code == 405
    assert head.headers["x-request-id"]
    assert echoed.headers["x-request-id"] == "trace-42"
    assert rejected.headers["x-request-id"] != "not a valid id"


def test_an_unreadable_body_says_why_it_is_unreadable(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post(
            "/ask",
            content=b"{not json",
            headers={**BEARER, "content-type": "application/json"},
        )

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "ValidationError"
    assert error["fields"] == [], "no field failed: the payload never became a mapping"
    assert "JSON" in error["message"], "a parser refusal must name the parser"


def test_an_oversized_body_is_a_413_not_a_422(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backstop is 66 MB in production; the test moves it down instead of the bytes."""
    import ocrrag_api.app as app_module

    monkeypatch.setattr(app_module, "MAX_BODY_BYTES", 1024)
    with _client(tmp_path) as client:
        response = client.post(
            "/documents",
            files={"file": ("scan.pdf", b"0" * 4096, "application/pdf")},
            headers=BEARER,
        )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PayloadTooLarge"


def test_a_full_queue_is_a_429_with_a_retry_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Capacity is refused before bytes are written: a full queue must not take the file."""
    import ocrrag_services.jobs.registry as registry_module

    monkeypatch.setattr(registry_module, "MAX_PENDING_JOBS", 0)
    with _client(tmp_path) as client:
        response = client.post("/ingest", headers=BEARER)

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "JobQueueFull"
    assert response.headers["retry-after"] == "30"


async def test_an_idle_stream_sends_a_keep_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ten seconds of model silence must not look like a dead connection to a proxy."""
    monkeypatch.setattr(common, "STREAM_HEARTBEAT_S", 0.01)
    answered = anyio.Event()

    async def run(sink) -> None:  # type: ignore[no-untyped-def]
        await anyio.sleep(0.05)
        answered.set()

    frames = [
        frame async for frame in common._stream_turn(run, lambda event: ("delta", json.dumps({})))
    ]
    assert answered.is_set()
    assert frames
    assert isinstance(frames[0], ServerSentEventMessage)
    assert frames[0].comment == "keep-alive"
    assert frames[0].data is None


def test_the_old_spelling_answers_with_a_sunset_date(tmp_path: Path) -> None:
    """A client written before the move keeps working, and learns when it stops working."""
    with _client(tmp_path) as client:
        canonical = client.post("/v1/ask", json={"query": "кто подписал"}, headers=BEARER)
        legacy = client.post("/ask", json={"query": "кто подписал"}, headers=BEARER)
        anonymous = client.get("/documents")
        probe = client.get("/healthz")
        versioned_probe = client.get("/v1/healthz")
        schema = client.get("/schema/openapi.json", headers=BEARER)

    assert canonical.status_code == 200
    assert legacy.status_code == canonical.status_code
    assert legacy.json() == canonical.json(), "an alias is the same handler, not a copy"
    assert "deprecation" not in canonical.headers
    assert legacy.headers["deprecation"] == "@1794009600"
    assert legacy.headers["sunset"] == "Sun, 07 Nov 2027 00:00:00 GMT"
    assert legacy.headers["link"] == '</v1/ask>; rel="successor-version"'
    assert anonymous.status_code == 401
    assert anonymous.headers["deprecation"].startswith("@"), "a refusal is deprecation too"
    assert probe.status_code == 200
    assert versioned_probe.status_code == 200
    assert "deprecation" not in probe.headers, "a probe is infrastructure, not an API call"
    assert "deprecation" not in schema.headers, "the schema is not versioned either"


async def test_stream_does_not_publish_answer_when_recording_fails() -> None:
    from ocrrag_core import Answer, AnswerCompleted, PermanentError

    async def run(sink) -> None:
        sink(AnswerCompleted(answer=Answer(text="uncommitted")))
        raise PermanentError("journal failed")

    frames = [frame async for frame in common._stream_turn(run, lambda event: ("answer", "{}"))]
    assert [frame["event"] for frame in frames if isinstance(frame, dict)] == ["error"]


def test_api_documentation_route_table_matches_versioned_openapi() -> None:
    """The route table covers the schema; placeholders may use reader-friendly names."""
    import re

    root = Path(__file__).resolve().parents[3]
    text = (root / "docs/API.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| `(GET|POST|PATCH|PUT|DELETE)` \| `(/v1/[^`]+)`", text, re.M)

    def normalized(path: str) -> str:
        return re.sub(r"\{[^}]+\}", "{}", path)

    documented = {(method, normalized(path)) for method, path in rows}
    schema = create_app(spec_path=root / "configs/pipeline/default.yaml").openapi_schema.to_schema()
    methods = {"GET", "POST", "PATCH", "PUT", "DELETE"}
    published = {
        (method.upper(), normalized(path))
        for path, operations in schema["paths"].items()
        if path.startswith("/v1/")
        for method in operations
        if method.upper() in methods
    }
    assert documented == published
    assert len(rows) == len(documented), "duplicate route in API table"
