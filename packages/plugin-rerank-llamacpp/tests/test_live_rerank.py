"""Live integration test: real `llama-server --rerank` + the edge-150m reranker GGUF.

Skipped when the binary or the model file is absent, so `make test` stays offline.
The server is started on a free port, waited for via `/health`, and always stopped by the
fixture; nothing is left listening after the run.

Run: `uv run pytest -q -m integration packages/plugin-rerank-llamacpp/tests/test_live_rerank.py -s`
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from ocrrag_core import Chunk, Hit, RerankOptions
from ocrrag_core.conformance import check_reranker
from ocrrag_plugin_rerank_llamacpp import LlamaCppReranker, LlamaCppRerankSettings

pytestmark = pytest.mark.integration

BINARY = (
    Path(os.environ.get("OCRRAG_LLAMA_SERVER"))
    if os.environ.get("OCRRAG_LLAMA_SERVER")
    else (Path(shutil.which("llama-server")) if shutil.which("llama-server") else None)
)
_raw = os.environ.get("OCRRAG_RERANK_GGUF")
MODEL = Path(_raw).expanduser() if _raw else None
READY_TIMEOUT_S = 180.0

DOCS = (
    "Арендная плата вносится ежемесячно не позднее пятого числа текущего месяца.",
    "Перед началом работ наденьте каску, спецобувь и проверьте исправность инструмента.",
    "Для борща нарежьте свёклу соломкой, тушите с томатной пастой и уксусом.",
    "Гарантийный срок на оборудование составляет двадцать четыре месяца с даты поставки.",
)
QUESTION = "когда нужно платить за аренду помещения?"


def _hits() -> list[Hit]:
    return [
        Hit(
            chunk=Chunk(
                id=f"c{index}",
                document_id="doc",
                text=text,
                order=index,
                page_from=1,
                page_to=1,
            ),
            score=1.0 - index / 10,
            score_kind="cosine",
            source="test",
        )
        for index, text in enumerate(DOCS)
    ]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_ready(url: str, proc: subprocess.Popen[bytes], log: Path) -> None:
    """Poll /health until the model is loaded. The only sync point an external process has."""
    deadline = time.monotonic() + READY_TIMEOUT_S
    with httpx.Client(timeout=2.0) as client:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise AssertionError(
                    f"llama-server exited early:\n{log.read_text(encoding='utf-8')[-3000:]}"
                )
            try:
                if client.get(f"{url}/health").status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
    raise AssertionError(
        f"llama-server not ready in {READY_TIMEOUT_S}s:\n{log.read_text(encoding='utf-8')}"
    )


@pytest.fixture(scope="module")
def server_url() -> Iterator[str]:
    # `OCRRAG_RERANK_URL` points the suite at a server that is already up (Metal via
    # `labs/mlx_rig.sh`, a remote fleet) instead of starting one over a local GGUF.
    external = os.environ.get("OCRRAG_RERANK_URL")
    if external:
        yield external
        return

    for path in (BINARY, MODEL):
        if path is None or not Path(path).exists():
            pytest.skip(f"missing {path}")

    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    log = Path(tempfile.mkstemp(prefix="llama-server-rerank-", suffix=".log")[1])
    with log.open("wb") as sink:
        proc = subprocess.Popen(
            [
                str(BINARY),
                "-m",
                str(MODEL),
                "--rerank",
                "--pooling",
                "rank",
                "-c",
                "4096",
                # default -ub 512 rejects any request whose documents exceed 512 tokens
                "-b",
                "4096",
                "-ub",
                "8192",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            stdout=sink,
            stderr=subprocess.STDOUT,
        )
        try:
            _wait_ready(url, proc, log)
            yield url
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            log.unlink(missing_ok=True)


async def _open(url: str) -> LlamaCppReranker:
    reranker = LlamaCppReranker()
    await reranker.setup(LlamaCppRerankSettings(base_url=url), {})
    return reranker


async def test_relevant_clause_wins(server_url: str) -> None:
    reranker = await _open(server_url)
    try:
        started = time.perf_counter()
        out = await reranker.rerank(QUESTION, _hits(), RerankOptions(top_n=4))
        latency_ms = (time.perf_counter() - started) * 1000
    finally:
        await reranker.aclose()

    ranking = [hit.chunk.id for hit in out]
    scores = [round(hit.score, 3) for hit in out]
    print(f"\nlive: ranking={ranking} scores={scores} latency={latency_ms:.0f} ms")

    assert ranking[0] == "c0", f"rent clause must win, got {ranking}"
    assert out[0].score - out[1].score > 1.0, f"no margin: {scores}"


async def test_live_reranker_passes_conformance(server_url: str) -> None:
    reranker = await _open(server_url)
    try:
        await check_reranker(reranker, _hits())
    finally:
        await reranker.aclose()
