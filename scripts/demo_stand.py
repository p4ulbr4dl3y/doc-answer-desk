#!/usr/bin/env python3
"""Self-contained live demo stand for Hackathon «ИИкузница» — Softline Quality Service.

Starts the Litestar API (`127.0.0.1:8000`) wired with the 4 Softline `.docx` regulations,
`KuznitsaAnswerer` (`answer | clarify | escalate`), and `QualityTicketService`, ingests
the corpus automatically on startup, and seeds realistic escalations so `/` and `/quality`
are immediately ready for live demonstration.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import time
from pathlib import Path
from threading import Thread
from typing import Any

import httpx
from ocrrag_api.serve import serve

REPO_ROOT = Path(__file__).resolve().parents[1]
LAB_DIR = REPO_ROOT / "labs" / "hackathon-ii-kuznitsa"
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))


# Litestar logs each request through `uvicorn.access` with a pre-formatted message and no
# `record.args`; uvicorn's own `AccessFormatter` unpacks `args` and crashes with a logging
# traceback on every request. A plain formatter keeps the demo console readable.
LOG_CONFIG: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "plain",
            "stream": "ext://sys.stderr",
        }
    },
    "loggers": {
        name: {"handlers": ["console"], "level": "INFO", "propagate": False}
        for name in ("uvicorn", "uvicorn.error", "uvicorn.access")
    },
}


def _load_app_factory() -> Any:
    spec = importlib.util.spec_from_file_location("app_factory", LAB_DIR / "app_factory.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("Failed to load app_factory.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _demo_token() -> str | None:
    """The first token from `OCRAG_AUTH_TOKENS_FILE`, when the stand runs in token mode."""
    path = os.environ.get("OCRAG_AUTH_TOKENS_FILE")
    if not path:
        return None
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        fields = line.strip().split()
        if fields and not fields[0].startswith("#"):
            return fields[0]
    return None


def _shorten(value: str, limit: int = 64) -> str:
    """Demo-local copy of `quality_tickets._shorten_tag`: word-boundary cut + ellipsis."""
    text = value.strip()
    if len(text) <= limit:
        return text
    cut = text.rfind(" ", 0, limit)
    return (text[:cut] if cut > 0 else text[: limit - 1]) + "…"


def _restore_ruling_attrs(client: httpx.Client, tickets: list) -> None:
    """Re-apply ruling tags lost by an API restart.

    The store is in-process: a restart rebuilds it from the connector mounts, and the
    `published/*.md` files carry no tags. The tickets persist on disk, so re-merge the
    four tags the resolve path wrote (`kind`, `ticket_number`, `linked_document_id`,
    `linked_regulation`) instead of re-publishing a resolved ticket.
    """
    try:
        docs = client.get("/v1/documents?limit=100").json().get("documents", [])
    except httpx.HTTPError:
        return
    by_id = {d.get("document_id"): d.get("attrs", {}) for d in docs}
    for ticket in tickets:
        doc_id = ticket.get("ruling_document_id")
        if ticket.get("status") != "resolved" or not doc_id:
            continue
        have = by_id.get(doc_id)
        if have is None:
            continue
        want = {"kind": "quality_ruling", "ticket_number": _shorten(ticket.get("number", ""))}
        if ticket.get("regulation_document_id"):
            want["linked_document_id"] = _shorten(ticket["regulation_document_id"])
        if ticket.get("regulation_title"):
            want["linked_regulation"] = _shorten(ticket["regulation_title"])
        missing = {k: v for k, v in want.items() if v and have.get(k) != v}
        if missing:
            try:
                client.patch(f"/v1/documents/{doc_id}", json={"attrs": missing})
                print(f"[demo_stand] Restored ruling tags on {doc_id}: {sorted(missing)}.")
            except httpx.HTTPError:
                pass


def _seed_corpus_and_demo_scenarios(api_base: str) -> None:
    """Wait for API readiness, ingest the 4 `.docx` regulations, and seed demo sessions."""
    token = _demo_token()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with httpx.Client(base_url=api_base, timeout=30.0, headers=headers) as client:
        for _ in range(100):
            try:
                if client.get("/v1/healthz").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.1)

        docs = client.get("/v1/documents?limit=50").json().get("documents", [])
        if not docs:
            print("[demo_stand] Ingesting 4 Softline .docx regulations...")
            resp = client.post("/v1/ingest")
            resp.raise_for_status()
            job_id = resp.json()["job_id"]
            for _ in range(300):
                job = client.get(f"/v1/jobs/{job_id}").json()
                if job["state"] in {"done", "failed"}:
                    break
                time.sleep(0.05)
            docs = client.get("/v1/documents?limit=50").json().get("documents", [])
            print(f"[demo_stand] Indexed {len(docs)} documents.")

        tickets = client.get("/v1/quality-tickets").json().get("items", [])
        if tickets:
            _restore_ruling_attrs(client, tickets)
            return

        # 1. Seed a sample 2-turn clarifying dialogue on cross-regulation variability.
        client.post(
            "/v1/ask",
            json={
                "query": "Кто назначает руководителя проекта на этапе реализации?",
                "session": "demo-clarify-ib",
            },
        )
        client.post(
            "/v1/ask",
            json={
                "query": "Проектная деятельность Дирекции ИБ",
                "session": "demo-clarify-ib",
            },
        )

        # 2. Seed two open escalations into Quality Service (`№СК-0001`, `№СК-0002`).
        client.post(
            "/v1/ask",
            json={
                "query": (
                    "Каков регламентный срок согласования нестандартного SLA "
                    "внешнего облачного провайдера?"
                ),
                "session": "demo-escalate-sla",
            },
        )
        client.post(
            "/v1/ask",
            json={
                "query": (
                    "Каков максимальный размер суточных при зарубежной командировке "
                    "архитектора проекта в ОАЭ?"
                ),
                "session": "demo-escalate-travel",
            },
        )

        # 3. Seed one escalated + resolved ruling (`№СК-0003`) to showcase live KB replenishment.
        esc3 = client.post(
            "/v1/ask",
            json={
                "query": (
                    "Как согласуется использование open-source компонентов "
                    "с лицензией AGPLv3 в проектах?"
                ),
                "session": "demo-replenished-agpl",
            },
        ).json()["answer"]
        if esc3.get("ticket_id"):
            client.post(
                f"/v1/quality-tickets/{esc3['ticket_id']}/resolve",
                json={
                    "specialist_answer": (
                        "Применение компонентов с копилефт-лицензией AGPLv3 допускается "
                        "только после письменного одобрения Архитектурного комитета и "
                        "патентно-правовой группы в срок до 5 рабочих дней."
                    ),
                    "regulation_document_id": "be8a863862767683",
                    "regulation_title": (
                        "Проектная деятельность ДБРЦТ (Департамента бизнес-решений "
                        "и цифровой трансформации)"
                    ),
                    "section_ref": "Раздел 13, п. 13.8",
                },
            )
        print("[demo_stand] Seeded demo dialogues, open escalations, and published KB ruling.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Softline Quality Service API demo server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=Path("/tmp/ocrrag-kuznitsa-demo"),
    )
    parser.add_argument("--llm-url", default=None)
    parser.add_argument("--llm-model", default="Qwen/Qwen3-8B")
    parser.add_argument("--embed-url", default=None, help="llama-server --embeddings (Giga)")
    parser.add_argument("--rerank-url", default=None, help="llama-server --reranking")
    parser.add_argument("--no-seed", action="store_true")
    args = parser.parse_args()

    app = _load_app_factory().build_kuznitsa_app(
        args.state_dir,
        variant="kuznitsa_v2",
        llm_url=args.llm_url,
        llm_model=args.llm_model,
        host=args.host,
        embed_url=args.embed_url,
        rerank_url=args.rerank_url,
    )

    if not args.no_seed:
        seeder = Thread(
            target=_seed_corpus_and_demo_scenarios,
            args=(f"http://127.0.0.1:{args.port}",),
            daemon=True,
        )
        seeder.start()

    serve(app, host=args.host, port=args.port, log_level="info", log_config=LOG_CONFIG)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
