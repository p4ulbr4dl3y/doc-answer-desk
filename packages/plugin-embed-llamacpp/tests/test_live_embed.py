"""Live integration test: real `llama-server` + the Giga-Embeddings GGUF.

Skipped when the patched binary or the model file is absent, so `make test` stays offline.
The server is started on a free port, waited for via `/health`, and always stopped by the
fixture; nothing is left listening after the run.

Run: `uv run pytest -q -m integration packages/plugin-embed-llamacpp/tests/test_live.py -s`
"""

from __future__ import annotations

import math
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
from ocrrag_core import EmbedOptions
from ocrrag_core.conformance import check_embedder
from ocrrag_plugin_embed_llamacpp import GigaEmbedder, GigaSettings

pytestmark = pytest.mark.integration

BINARY = (
    Path(os.environ.get("OCRRAG_LLAMA_SERVER"))
    if os.environ.get("OCRRAG_LLAMA_SERVER")
    else (Path(shutil.which("llama-server")) if shutil.which("llama-server") else None)
)
MODEL = Path(os.environ.get("OCRRAG_GIGA_GGUF")) if os.environ.get("OCRRAG_GIGA_GGUF") else None
DIM = 1024
READY_TIMEOUT_S = 180.0

DOCS = (
    "Арендная плата вносится ежемесячно не позднее пятого числа текущего месяца.",
    "Перед началом работ наденьте каску, спецобувь и проверьте исправность инструмента.",
    "Для борща нарежьте свёклу соломкой, тушите с томатной пастой и уксусом.",
    "Гарантийный срок на оборудование составляет двадцать четыре месяца с даты поставки.",
)
QUESTION = "когда нужно платить за аренду помещения?"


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
    # A rig that is already up wins over starting one: `OCRRAG_EMBED_URL` points the suite
    # at a running server of the same shape (Metal via `labs/mlx_rig.sh`, a remote fleet)
    # and nothing is loaded or stopped here.
    external = os.environ.get("OCRRAG_EMBED_URL")
    if external:
        yield external
        return

    for path in (BINARY, MODEL):
        if path is None or not Path(path).exists():
            pytest.skip(f"missing {path}")

    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    log = Path(tempfile.mkstemp(prefix="llama-server-", suffix=".log")[1])
    with log.open("wb") as sink:
        proc = subprocess.Popen(
            [
                str(BINARY),
                "-m",
                str(MODEL),
                "--embeddings",
                "--pooling",
                "mean",
                "-ngl",
                "99",
                "-c",
                "8192",
                "-np",
                "1",
                # default -ub 512 rejects any batched request above 512 tokens in total
                "-b",
                "8192",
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


async def _open(url: str) -> GigaEmbedder:
    embedder = GigaEmbedder()
    settings = GigaSettings(base_url=url)
    await embedder.setup(settings, {})
    return embedder


async def test_dim_is_1024_and_vectors_are_unit(server_url: str) -> None:
    embedder = await _open(server_url)
    try:
        started = time.perf_counter()
        vectors = await embedder.embed(["оплата аренды"], EmbedOptions())
        latency_ms = (time.perf_counter() - started) * 1000
    finally:
        await embedder.aclose()

    assert embedder.dim == DIM
    vec = vectors[0]
    assert len(vec) == DIM
    norm = math.sqrt(math.fsum(v * v for v in vec))
    print(f"\nlive: dim={len(vec)} norm={norm:.6f} latency={latency_ms:.0f} ms")
    assert math.isclose(norm, 1.0, rel_tol=1e-5)


async def test_query_and_document_are_separate_kinds(server_url: str) -> None:
    embedder = await _open(server_url)
    try:
        started = time.perf_counter()
        doc_vecs = await embedder.embed(DOCS, EmbedOptions(), kind="document")
        query_vec = (await embedder.embed([QUESTION], EmbedOptions(), kind="query"))[0]
        latency_ms = (time.perf_counter() - started) * 1000
    finally:
        await embedder.aclose()

    scores = sorted(
        (sum(a * b for a, b in zip(query_vec, doc, strict=True)), index)
        for index, doc in enumerate(doc_vecs)
    )
    ranking = [index for _, index in reversed(scores)]
    print(
        f"\nlive: ranking={ranking} scores={[round(score, 4) for score, _ in reversed(scores)]}"
        f" latency={latency_ms:.0f} ms for {len(DOCS) + 1} texts"
    )

    assert ranking[0] == 0, f"rent clause must win, got {ranking}"
    assert scores[-1][0] - scores[-2][0] > 0.1, f"no margin: {[score for score, _ in scores]}"


async def test_live_embedder_passes_conformance(server_url: str) -> None:
    embedder = await _open(server_url)
    try:
        await check_embedder(embedder, ("hello world", "привет мир", "a" * 4000))
    finally:
        await embedder.aclose()
