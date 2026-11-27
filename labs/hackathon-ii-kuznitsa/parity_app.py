"""Prod-parity stand: lab-regulations app wired to the real retrieval contour.

The hackathon ablation (`app_factory.build_kuznitsa_app`) runs entirely in process with a
char-n-gram embedder and an in-memory store, so its numbers say nothing about the deployed
stack. This factory keeps the same four `.docx` rules, the same chunker and the same
`KuznitsaAnswerer` configuration, and swaps only the retrieval stages for the production
ones: Giga-Embeddings (`:18098`), pgvector store and the ru-reranker (`:18090`), all reached
through the Colab tunnel.

Chunking stays on the lab budget (500 tokens, 2 chars/token) on purpose: the production
chunker needs `tokenizer-giga.json`, a deploy artifact that is not part of the repository.
The parity claim is therefore about retrieval, rerank and the answerer - not about OCR.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from litestar import Litestar
from ocrrag_api import create_app
from ocrrag_api.auth import AuthMode, AuthSettings
from ocrrag_core import Registry
from ocrrag_eval import CachingRegistry, ChatCacheTransport
from ocrrag_plugin_answerer_kuznitsa import KuznitsaAnswerer

REPO_ROOT = Path(__file__).resolve().parents[2]
LAB_DIR = Path(__file__).resolve().parent
REGULATIONS_DIR = LAB_DIR

DEFAULT_DSN = "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag"


def build_parity_app(
    state_dir: Path,
    *,
    variant: str = "prod_parity",
    llm_url: str | None = None,
    llm_model: str = "gemma-4-E2B-it",
    llm_api_key: str = "EMPTY",
    giga_url: str = "http://127.0.0.1:18098",
    rerank_url: str = "http://127.0.0.1:18090",
    dsn: str | None = None,
    dim: int = 1024,
    rerank_top_n: int = 15,
    chat_cache: str | Path | None = None,
    embed_cache: str | Path | None = None,
    rerank_cache: str | Path | None = None,
    host: str = "127.0.0.1",
) -> Litestar:
    """Build the app with real embedder, pgvector store and reranker."""
    state_dir.mkdir(parents=True, exist_ok=True)
    rulings_dir = state_dir / "quality_kb"
    rulings_dir.mkdir(parents=True, exist_ok=True)
    # `ChatService` keeps its tickets under `<sessions_root>/_quality_tickets` and publishes a
    # ruling as `kb_rulings/<ticket>.md` there. Mount that directory too: the in-process store
    # indexes the ruling at publish time, but a restart rebuilds the store from the corpus and
    # the published answers must survive it.
    published_dir = state_dir / "sessions" / "_quality_tickets" / "kb_rulings"
    published_dir.mkdir(parents=True, exist_ok=True)
    os.environ["OCRAG_QUALITY_EMAIL_TO"] = "quality-desk@softline.example"

    registry = Registry()
    registry.load()
    from standalone_retrieval import OfficeLocalOcr

    registry.register_instance("ocr", OfficeLocalOcr())
    transport = ChatCacheTransport(chat_cache) if chat_cache is not None else None
    registry.register_instance(
        "answerer", KuznitsaAnswerer(transport=transport, condense_transport=transport)
    )

    spec_dict = {
        "version": "2",
        "corpus": "softline-quality",
        "corpus_version": variant,
        "options": {
            "budget": {"deadline_s": 180},
            "ocr": {"languages": ["ru", "en"], "bbox": True, "tables": True},
            "chunk": {
                "max_tokens": 500,
                "overlap": 80,
                "min_tokens": 24,
                "respect_layout": True,
            },
            "embed": {"batch": 32},
            "retrieve": {"k": 40, "mode": "hybrid", "rrf_k": 60},
            "rerank": {"top_n": rerank_top_n},
            "answer": {
                "max_citations": 5,
                "prompt": "cite_v1",
                "auto_citations": False,
                "context": {"max_per_document": 5, "reorder": True},
            },
        },
        "stages": [
            {
                "port": "connector",
                "plugin": "multi",
                "config": {
                    "mounts": [
                        {
                            "name": "regulations",
                            "plugin": "files",
                            "config": {
                                "root": str(REGULATIONS_DIR),
                                "patterns": ["*.docx"],
                            },
                        },
                        {
                            "name": "rulings",
                            "plugin": "files",
                            "config": {"root": str(rulings_dir), "patterns": ["*.md"]},
                        },
                        {
                            "name": "published",
                            "plugin": "files",
                            "config": {"root": str(published_dir), "patterns": ["*.md"]},
                        },
                    ]
                },
            },
            {"port": "ocr", "plugin": "office_local"},
            {
                "port": "chunker",
                "plugin": "layout",
                "config": {
                    "reading_order": "geometry",
                    "prepend_context": True,
                    "chars_per_token": 2.0,
                },
            },
            {
                "port": "embedder",
                "plugin": "giga",
                "config": {"base_url": giga_url, "dim": dim},
            },
            {
                "port": "store",
                "plugin": "pgvector",
                "config": {
                    "dsn": dsn or os.environ.get("OCRAG_STORE_DSN") or DEFAULT_DSN,
                    "dim": dim,
                    "hnsw_ef_search": 40,
                    "bm25_k1": 1.2,
                    "bm25_b": 0.75,
                },
            },
            {
                "port": "reranker",
                "plugin": "llamacpp",
                "config": {
                    "base_url": rerank_url,
                    "model": "ru-reranker-edge-150m",
                    "batch": 8,
                },
            },
            {
                "port": "answerer",
                "plugin": "kuznitsa",
                "config": {
                    "base_url": llm_url or "http://127.0.0.1:18081",
                    "api_key": llm_api_key,
                    "model": llm_model,
                    "max_clarify_rounds": 2,
                    "max_history_tokens": 4096,
                    "max_hits": 24,
                    "max_context_chars": 32000,
                    "num_queries": 3,
                    # Same verdict temperature as configs/pipeline/kuznitsa.yaml: the eval
                    # measures the configuration that ships, not a noisier one.
                    "temperature": 0.0,
                    "trace_dir": str(state_dir / "traces"),
                },
            },
        ],
    }

    spec_path = state_dir / f"pipeline-{variant}.yaml"
    spec_path.write_text(yaml.safe_dump(spec_dict, allow_unicode=True), encoding="utf-8")

    if embed_cache is not None or rerank_cache is not None:
        registry = CachingRegistry(registry, embed_cache, rerank_cache)

    return create_app(
        spec_path=spec_path,
        host=host,
        auth=AuthSettings(mode=AuthMode.off),
        registry=registry,
        sessions_root=state_dir / "sessions",
        jobs_root=state_dir / "jobs",
        uploads_root=state_dir / "uploads",
        page_cache_root=state_dir / "pages",
        keys_path=state_dir / "keys.json",
        layouts_path=state_dir / "layouts.json",
    )
