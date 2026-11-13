"""Settings for the HTTP ColBERT reranker plugin. Frozen, closed, no environment reads."""

from __future__ import annotations

from ocrrag_core import Spec


class ColbertHttpRerankSettings(Spec):
    """Connection to a service that scores (query, document) pairs with ColBERT MaxSim.

    The service, not this plugin, owns the model weights and torch. This plugin is only
    an HTTP client, so the pipeline process stays free of torch (see the
    `plugin-without-torch` DoD of `s1-rerank-llamacpp`).

    `model` is the model id the service should load; it is also written into
    `Hit.source`-adjacent diagnostics by the service response when available.
    `path` is the rerank endpoint. `batch` is documents per HTTP request.
    """

    base_url: str = "http://127.0.0.1:8100"
    model: str = "jonghwi/ColBERT-XLMR-Mixed-Distill-enru-ru"
    path: str = "/v1/rerank"
    batch: int = 8
    timeout_s: float = 120.0
    api_key: str = ""
