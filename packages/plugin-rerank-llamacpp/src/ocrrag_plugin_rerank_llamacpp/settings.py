"""Settings for the llama.cpp reranker plugin. Frozen, closed, no environment reads."""

from __future__ import annotations

from ocrrag_core import Spec


class LlamaCppRerankSettings(Spec):
    """Connection to `llama-server --rerank --pooling rank`.

    `model` is the GGUF behind the server. It goes into `Hit.source`, so a stored or
    logged ranking says which reranker produced it.

    `batch` is documents per HTTP request, not per ubatch. The server rejects a request
    whose documents together exceed `-ub` tokens (default 512), so keep `batch * 512`
    below the `-ub` value the server was started with.
    """

    base_url: str = "http://127.0.0.1:8090"
    model: str = "ru-reranker-edge-150m"
    batch: int = 8
    timeout_s: float = 120.0
    api_key: str = ""
