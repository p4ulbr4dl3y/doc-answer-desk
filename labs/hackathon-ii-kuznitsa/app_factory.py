"""Self-contained Litestar app factory for the Softline Quality Service stand & benchmark."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

import yaml
from litestar import Litestar
from ocrrag_api import create_app
from ocrrag_api.auth import AuthSettings
from ocrrag_core import Registry
from ocrrag_eval import CachingRegistry, ChatCacheTransport
from ocrrag_plugin_answerer_kuznitsa import KuznitsaAnswerer
from ocrrag_plugin_answerer_plain import PlainAnswerer
from standalone_llm import build_standalone_transport
from standalone_retrieval import OfficeLocalOcr, RussianHybridStore, RussianNgramEmbedder

REPO_ROOT = Path(__file__).resolve().parents[2]
REGULATIONS_DIR = REPO_ROOT / "labs" / "hackathon-ii-kuznitsa"

VariantKind = Literal["naive_rag", "kuz1_only", "kuznitsa_v2"]


def build_kuznitsa_app(
    state_dir: Path,
    *,
    variant: VariantKind = "kuznitsa_v2",
    llm_url: str | None = None,
    llm_model: str = "Qwen/Qwen3-8B",
    llm_api_key: str = "EMPTY",
    chat_cache: str | Path | None = None,
    embed_cache: str | Path | None = None,
    rerank_cache: str | Path | None = None,
    host: str = "127.0.0.1",
    embed_url: str | None = None,
    rerank_url: str | None = None,
) -> Litestar:
    """Create a complete Litestar app wired with Softline `.docx` regulations & Quality KB."""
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

    prepend_context = variant in {"kuz1_only", "kuznitsa_v2"}
    use_kuznitsa_answerer = variant == "kuznitsa_v2"

    registry = Registry()
    registry.load()
    registry.register_instance("ocr", OfficeLocalOcr())
    # Real models are opt-in: `embed_url` swaps the n-gram stub for Giga (1024-dim) on a
    # `llama-server --embeddings --pooling mean`, `rerank_url` adds the GGUF reranker on a
    # `llama-server --reranking`. The in-process hybrid store stays: it is dim-agnostic.
    embed_dim = 1024 if embed_url else 512
    if embed_url:
        embedder_stage: dict = {
            "port": "embedder",
            "plugin": "giga",
            "config": {"base_url": embed_url, "dim": embed_dim},
        }
    else:
        registry.register_instance("embedder", RussianNgramEmbedder(dim=embed_dim))
        embedder_stage = {"port": "embedder", "plugin": "ru_ngram"}
    registry.register_instance("store", RussianHybridStore(dim=embed_dim))
    reranker_stages: list[dict] = []
    if rerank_url:
        reranker_stages.append(
            {
                "port": "reranker",
                "plugin": "llamacpp",
                "config": {"base_url": rerank_url, "model": "ru-reranker-edge-150m", "batch": 8},
            }
        )

    effective_base_url = llm_url or "http://standalone.local/v1"
    # Vendors fronted by a gateway (e.g. OpenCode Go) may require routing headers.
    # `ChatClient` merges these into every request; harmless for plain servers.
    llm_headers = {
        "x-opencode-session": os.environ.get("OCRAG_LLM_SESSION", "kuznitsa-eval"),
        "User-Agent": os.environ.get("OCRAG_LLM_USER_AGENT", "kuznitsa-eval/1.0"),
    }
    try:
        llm_extra_body = json.loads(os.environ.get("OCRAG_LLM_EXTRA_BODY_JSON", "{}"))
    except ValueError:
        llm_extra_body = {}
    if not isinstance(llm_extra_body, dict):
        llm_extra_body = {}
    if use_kuznitsa_answerer:
        if llm_url and chat_cache is not None:
            transport = ChatCacheTransport(chat_cache)
        else:
            transport = None if llm_url else build_standalone_transport(allow_3way=True)
        # A stub answers in one chunk; pace it so the stand reads as typing. Live models
        # stream their own tokens and never set this.
        typewriter_cps = 0.0
        if llm_url is None:
            try:
                typewriter_cps = float(os.environ.get("OCRAG_DEMO_TYPEWRITER_CPS", "0") or 0)
            except ValueError:
                typewriter_cps = 0.0
        registry.register_instance(
            "answerer",
            KuznitsaAnswerer(transport=transport, condense_transport=transport),
        )
        answerer_stage = {
            "port": "answerer",
            "plugin": "kuznitsa",
            "config": {
                "base_url": effective_base_url,
                "api_key": llm_api_key,
                "model": llm_model,
                "headers": llm_headers,
                "extra_body": llm_extra_body,
                "max_clarify_rounds": 2,
                "max_history_tokens": 4096,
                "max_hits": 24,
                "max_context_chars": 32000,
                "num_queries": 3,
                "typewriter_cps": typewriter_cps,
                "trace_dir": str(state_dir / "traces"),
            },
        }
    else:
        transport = None if llm_url else build_standalone_transport(allow_3way=False)
        registry.register_instance("answerer", PlainAnswerer(transport=transport))
        answerer_stage = {
            "port": "answerer",
            "plugin": "plain",
            "config": {
                "base_url": effective_base_url,
                "api_key": llm_api_key,
                "model": llm_model,
                "headers": llm_headers,
                "extra_body": llm_extra_body,
            },
        }

    spec_dict = {
        "version": "2",
        "corpus": "softline-quality",
        "corpus_version": variant,
        "options": {
            "budget": {"deadline_s": 120},
            "ocr": {"languages": ["ru", "en"], "bbox": True, "tables": True},
            "chunk": {
                "max_tokens": 500,
                "overlap": 80,
                "min_tokens": 24,
                "respect_layout": prepend_context,
            },
            "embed": {"batch": 64},
            "retrieve": {"k": 40, "mode": "hybrid", "rrf_k": 60},
            **({"rerank": {"top_n": 16}} if rerank_url else {}),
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
                            "config": {
                                "root": str(rulings_dir),
                                "patterns": ["*.md"],
                            },
                        },
                        {
                            "name": "published",
                            "plugin": "files",
                            "config": {
                                "root": str(published_dir),
                                "patterns": ["*.md"],
                            },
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
                    "prepend_context": prepend_context,
                    "chars_per_token": 2.0,
                },
            },
            embedder_stage,
            {"port": "store", "plugin": "ru_hybrid"},
            *reranker_stages,
            answerer_stage,
        ],
    }

    spec_path = state_dir / f"pipeline-{variant}.yaml"
    spec_path.write_text(yaml.safe_dump(spec_dict, allow_unicode=True), encoding="utf-8")

    if embed_cache is not None or rerank_cache is not None:
        registry = CachingRegistry(registry, embed_cache, rerank_cache)

    return create_app(
        spec_path=spec_path,
        host=host,
        auth=AuthSettings.from_env(),
        registry=registry,
        sessions_root=state_dir / "sessions",
        jobs_root=state_dir / "jobs",
        uploads_root=state_dir / "uploads",
        page_cache_root=state_dir / "pages",
        keys_path=state_dir / "keys.json",
        layouts_path=state_dir / "layouts.json",
    )
