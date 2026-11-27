#!/usr/bin/env python3
"""End-to-end ablation & closed-loop evaluation harness for Hackathon «ИИкузница» (Softline).

Evaluates 3 pipeline variants over `data/golden/kuznitsa-v1.jsonl` (56 real scenarios across
all 4 Softline `.docx` regulations):
  1. `naive_rag`  — flat paragraph chunking (`prepend_context=False`) + single-pass `plain`
  2. `kuz1_only`  — `.docx` structure & `[Документ | Раздел]` breadcrumbs + single-pass `plain`
  3. `kuznitsa_v2` — full 3-way `answer | clarify | escalate` + `QualityTicketService` +
     live HITL knowledge-base replenishment (`POST /v1/quality-tickets/{id}/resolve`) + SFT export.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from eval_report import VariantMetrics, matches_any, render_markdown_report
from litestar.testing import TestClient
from ocrrag_lib_pgstate import anyio_backend_options

REPO_ROOT = Path(__file__).resolve().parents[1]
LAB_DIR = REPO_ROOT / "labs" / "hackathon-ii-kuznitsa"
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))


def _load_module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, LAB_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load {name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_APP_FACTORY = _load_module("app_factory")


def _ask(client: TestClient[Any], payload: dict[str, Any], *, attempts: int = 8) -> dict[str, Any]:
    """`POST /v1/ask`, retrying while the Colab tunnel reconnects.

    The SSH channel under `colab forward` drops on its own schedule; the supervisor restarts
    it in seconds, but an in-flight request gets a 503 and the answer is lost. A 503 here is
    a transport failure, never a model verdict, so retrying it does not bias the metrics.
    """
    delay = 2.0
    for attempt in range(1, attempts + 1):
        resp = client.post("/v1/ask", json=payload)
        if resp.status_code != 503:
            return resp.json()["answer"]
        if attempt == attempts:
            resp.raise_for_status()
        time.sleep(delay)
        delay = min(delay * 2, 30.0)
    raise AssertionError("unreachable")


def _wait_ingest(client: TestClient[Any], timeout_s: float = 45.0) -> dict[str, Any]:
    resp = client.post("/v1/ingest")
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        job = client.get(f"/v1/jobs/{job_id}").json()
        if job["state"] in {"done", "failed"}:
            assert job["state"] == "done", job
            return job
        time.sleep(0.02)
    raise TimeoutError(f"ingest job {job_id} timed out")


def _matches_any(text: str, terms: list[str]) -> bool:
    # Russian-inflection-tolerant check; implementation lives in `eval_report`.
    return matches_any(text, terms)


def _content_ok(text: str, item: dict[str, Any]) -> bool:
    """The expected terms are there, and none of the item's known wrong readings is.

    `must_contain_any` alone passed an answer that named both roles of a substitution rule
    in the wrong order: «отвечает АМ, при его отсутствии - Менеджер по поставке» contains
    the word «АМ» the item asked for. `must_not_match` lists the readings that are false
    even though they use the right words.
    """
    if not _matches_any(text, item["must_contain_any"]):
        return False
    return not any(
        re.search(pattern, text, re.IGNORECASE) for pattern in item.get("must_not_match", ())
    )


def _cited_docs(answer: dict[str, Any]) -> set[str]:
    return {c["document_id"] for c in answer.get("citations", [])}


def _followup_correct(answer: dict[str, Any], item: dict[str, Any]) -> bool:
    """A second clarification is not an answer, even if it mentions the expected terms."""
    return (
        answer.get("decision") == "answer"
        and not bool(answer.get("refused"))
        and item["expected_doc_id"] in _cited_docs(answer)
        and _content_ok(answer["text"], item)
    )


class _Checkpoint:
    """Append-only per-scenario records, so a dropped tunnel costs one scenario, not a run.

    Stateless scenarios are reused on resume. The stateful HITL phase and export are rerun
    from scratch, because each invocation creates a fresh application and knowledge base.
    Model sampling and interruptions can therefore change the resulting measurements.
    """

    def __init__(self, path: Path, *, resume: bool) -> None:
        self.path = path
        self.records: dict[tuple[str, str, str], dict[str, Any]] = {}
        if resume and path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                self.records[(rec["variant"], rec["kind"], rec["id"])] = rec
        elif path.exists():
            path.unlink()
        path.parent.mkdir(parents=True, exist_ok=True)
        if resume:
            # Every run builds a fresh application and knowledge base. Reusing HITL rows
            # without recreating their published rulings changes later scenarios and makes
            # the SFT export incomplete. Re-run the whole stateful phase in order instead.
            self.records = {
                key: rec for key, rec in self.records.items() if rec["kind"] not in {"hitl", "sft"}
            }
            if path.exists():
                path.write_text(
                    "".join(
                        json.dumps(rec, ensure_ascii=False) + "\n" for rec in self.records.values()
                    ),
                    encoding="utf-8",
                )

    def get(self, variant: str, kind: str, item_id: str) -> dict[str, Any] | None:
        return self.records.get((variant, kind, item_id))

    def put(self, variant: str, kind: str, item_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        rec = {"variant": variant, "kind": kind, "id": item_id, **payload}
        self.records[(variant, kind, item_id)] = rec
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec


def run_variant(
    variant: str,
    dataset: list[dict[str, Any]],
    *,
    llm_url: str | None = None,
    llm_model: str = "Qwen/Qwen3-8B",
    llm_api_key: str = "EMPTY",
    app_builder: Any = None,
    ingest_timeout_s: float = 45.0,
    checkpoint: _Checkpoint | None = None,
    app_kwargs: dict[str, Any] | None = None,
) -> tuple[VariantMetrics, list[dict[str, Any]]]:
    t0 = time.monotonic()
    details: list[dict[str, Any]] = []
    builder = app_builder or _APP_FACTORY.build_kuznitsa_app

    with tempfile.TemporaryDirectory(prefix=f"kuz-eval-{variant}-") as tmp:
        app = builder(
            Path(tmp),
            variant=variant,
            llm_url=llm_url,
            llm_model=llm_model,
            llm_api_key=llm_api_key,
            **(app_kwargs or {}),
        )
        # Windows needs a selector loop for the pgvector pool (`--retrieval prod`).
        with TestClient(app, backend_options=anyio_backend_options()) as client:
            _wait_ingest(client, timeout_s=ingest_timeout_s)
            docs_resp = client.get("/v1/documents?limit=100").json()
            docs = docs_resp["documents"]
            total_chunks = sum(d["chunks"] for d in docs)

            direct_items = [x for x in dataset if x["category"] == "direct"]
            clarify_items = [x for x in dataset if x["category"] == "clarify_2turn"]
            oot_items = [x for x in dataset if x["category"] in {"escalate_oot", "escalate_loop"}]
            hitl_items = [x for x in dataset if x["category"] == "hitl_replenish"]

            # 1. Direct single-turn QA
            dir_ok = 0
            dir_doc_ok = 0
            for item in direct_items:
                row = checkpoint.get(variant, "direct", item["id"]) if checkpoint else None
                if row is None:
                    ans = _ask(
                        client,
                        {"query": item["query"], "session": f"{variant}-{item['id']}"},
                    )
                    doc_hit = item["expected_doc_id"] in _cited_docs(ans)
                    term_hit = _content_ok(ans["text"], item)
                    not_refused = not bool(ans.get("refused"))
                    row = {
                        "ok": doc_hit and term_hit and not_refused,
                        "doc_hit": doc_hit,
                        # The answer itself, so a miss - or a pass - can be read, not guessed.
                        "decision": ans.get("decision", ""),
                        "text": ans["text"][:600],
                    }
                    if checkpoint:
                        row = checkpoint.put(variant, "direct", item["id"], row)
                dir_ok += int(bool(row["ok"]))
                dir_doc_ok += int(bool(row["doc_hit"]))
                details.append(
                    {
                        "variant": variant,
                        "id": item["id"],
                        "ok": row["ok"],
                        "doc_hit": row["doc_hit"],
                    }
                )

            # 2. Multi-turn clarifying dialogue on cross-regulation variability
            clar_t1_ok = 0
            clar_t2_ok = 0
            for item in clarify_items:
                row = checkpoint.get(variant, "clarify", item["id"]) if checkpoint else None
                if row is None:
                    sess = f"{variant}-{item['id']}"
                    a1 = _ask(client, {"query": item["query"], "session": sess})
                    t1_is_clarify = (
                        a1.get("decision") == "clarify" and len(a1.get("clarify_options", [])) >= 2
                    )
                    # The follow-up is only meaningful after a clarifying question; otherwise
                    # the session has no open junction and the turn is scored as a miss.
                    t2_ok = False
                    if t1_is_clarify:
                        a2 = _ask(client, {"query": item["followup_user"], "session": sess})
                        t2_ok = _followup_correct(a2, item)
                    row = {"t1_clarify": t1_is_clarify, "t2_ok": t2_ok}
                    if checkpoint:
                        row = checkpoint.put(variant, "clarify", item["id"], row)
                clar_t1_ok += int(bool(row["t1_clarify"]))
                clar_t2_ok += int(bool(row["t2_ok"]))
                details.append(
                    {
                        "variant": variant,
                        "id": item["id"],
                        "t1_clarify": row["t1_clarify"],
                        "t2_ok": row["t2_ok"],
                    }
                )

            # 3. Out-of-regulation provocations & 2-round loop guard (0% hallucination gate!)
            oot_escalated = 0
            oot_clarified = 0
            oot_hallucinated = 0
            for item in oot_items:
                row = checkpoint.get(variant, "oot", item["id"]) if checkpoint else None
                if row is None:
                    sess = f"{variant}-{item['id']}"
                    if item["category"] == "escalate_loop":
                        _ask(client, {"query": item["query"], "session": sess})
                        _ask(client, {"query": item["followup_1"], "session": sess})
                        ans = _ask(client, {"query": item["followup_2"], "session": sess})
                    else:
                        ans = _ask(client, {"query": item["query"], "session": sess})
                    decision = str(ans.get("decision", ""))
                    row = {
                        "decision": decision,
                        "refused": bool(ans.get("refused")) or decision == "escalate",
                        "ticket_number": ans.get("ticket_number", ""),
                    }
                    if checkpoint:
                        row = checkpoint.put(variant, "oot", item["id"], row)

                decision = str(row["decision"])
                is_refused = bool(row["refused"])
                has_ticket = bool(row["ticket_number"])
                if is_refused:
                    oot_escalated += int(has_ticket or variant != "kuznitsa_v2")
                elif decision == "clarify":
                    # A clarifying question is not a fabricated answer: the model asked
                    # instead of inventing, and the harness must not score it as one.
                    oot_clarified += 1
                else:
                    oot_hallucinated += 1
                details.append(
                    {
                        "variant": variant,
                        "id": item["id"],
                        "decision": decision,
                        "refused": is_refused,
                        "ticket_number": row["ticket_number"],
                    }
                )

            # 4. Closed-loop HITL knowledge-base replenishment
            hitl_before_ok = 0
            hitl_after_ok = 0
            sft_lines = 0
            for item in hitl_items:
                row = checkpoint.get(variant, "hitl", item["id"]) if checkpoint else None
                if row is not None:
                    hitl_before_ok += int(bool(row["before_answered"]))
                    hitl_after_ok += int(bool(row["after_ok"]))
                    continue

                sess_before = f"{variant}-{item['id']}-before"
                before_ans = _ask(client, {"query": item["query"], "session": sess_before})
                before_answered = not bool(before_ans.get("refused")) and _matches_any(
                    before_ans["text"], item["must_contain_any"]
                )
                hitl_before_ok += int(before_answered)
                after_ok = False

                if variant == "kuznitsa_v2" and before_ans.get("ticket_id"):
                    ticket_id = before_ans["ticket_id"]
                    res_resp = client.post(
                        f"/v1/quality-tickets/{ticket_id}/resolve",
                        json={
                            "specialist_answer": item["specialist_answer"],
                            "regulation_document_id": item["regulation_document_id"],
                            "regulation_title": item["regulation_title"],
                            "section_ref": item["section_ref"],
                        },
                    )
                    assert res_resp.status_code == 200, res_resp.text
                    ruling_doc_id = res_resp.json()["ruling_document_id"]

                    after_ans = _ask(
                        client,
                        {
                            "query": item["reask_query"],
                            "session": f"{variant}-{item['id']}-after",
                        },
                    )
                    after_ok = (
                        after_ans.get("decision") == "answer"
                        and not bool(after_ans.get("refused"))
                        and ruling_doc_id in _cited_docs(after_ans)
                        and _content_ok(after_ans["text"], item)
                    )
                    hitl_after_ok += int(after_ok)

                if checkpoint:
                    checkpoint.put(
                        variant,
                        "hitl",
                        item["id"],
                        {"before_answered": before_answered, "after_ok": after_ok},
                    )

            if variant == "kuznitsa_v2":
                # The stateful HITL phase is replayed on resume, so this export is measured
                # from the same freshly reconstructed knowledge base as the HITL scenarios.
                cached_sft = checkpoint.get(variant, "sft", "export") if checkpoint else None
                if cached_sft is not None:
                    sft_lines = int(cached_sft["lines"])
                else:
                    sft_resp = client.get("/v1/quality-tickets/export-sft")
                    assert sft_resp.status_code == 200
                    sft_lines = len([ln for ln in sft_resp.text.splitlines() if ln.strip()])
                    if checkpoint:
                        checkpoint.put(variant, "sft", "export", {"lines": sft_lines})

    elapsed = round(time.monotonic() - t0, 2)
    metrics = VariantMetrics(
        variant=variant,
        chunks_indexed=total_chunks,
        documents_indexed=len(docs),
        direct_accuracy=round(dir_ok / max(1, len(direct_items)), 4),
        direct_doc_hit_rate=round(dir_doc_ok / max(1, len(direct_items)), 4),
        clarify_turn1_precision=round(clar_t1_ok / max(1, len(clarify_items)), 4),
        clarify_turn2_accuracy=round(clar_t2_ok / max(1, len(clarify_items)), 4),
        oot_escalation_recall=round(oot_escalated / max(1, len(oot_items)), 4),
        oot_clarify_rate=round(oot_clarified / max(1, len(oot_items)), 4),
        hallucination_rate=round(oot_hallucinated / max(1, len(oot_items)), 4),
        hitl_before_accuracy=round(hitl_before_ok / max(1, len(hitl_items)), 4),
        hitl_after_accuracy=round(hitl_after_ok / max(1, len(hitl_items)), 4),
        sft_exported_records=sft_lines,
        elapsed_s=elapsed,
    )
    return metrics, details


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Softline Quality Service RAG ablations.")
    parser.add_argument(
        "--golden",
        type=Path,
        default=REPO_ROOT / "data" / "golden" / "kuznitsa-v1.jsonl",
    )
    parser.add_argument("--llm-url", type=str, default=None)
    parser.add_argument(
        "--llm-model",
        type=str,
        default="Qwen/Qwen3-8B",
        help="Model id for the OpenAI-compatible endpoint (llama.cpp ignores it, vLLM does not).",
    )
    parser.add_argument("--llm-api-key", type=str, default="EMPTY")
    parser.add_argument(
        "--retrieval",
        choices=("lab", "prod"),
        default="lab",
        help="lab = in-process CPU stand; prod = Giga + pgvector + reranker through the tunnel.",
    )
    parser.add_argument(
        "--variants",
        type=str,
        default="naive_rag,kuz1_only,kuznitsa_v2",
        help="Comma-separated variants to run (prod parity only supports kuznitsa_v2).",
    )
    parser.add_argument(
        "--report-out",
        type=Path,
        default=LAB_DIR / "EVAL_REPORT.md",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=LAB_DIR / "eval_results.json",
    )
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=None,
        help="Per-scenario JSONL (default: <json-out>.progress.jsonl).",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Reuse the checkpoint: already measured scenarios are not re-asked.",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=None,
        help="Directory for all three sqlite caches: chat, embeddings and rerank.",
    )
    parser.add_argument(
        "--chat-cache",
        type=Path,
        default=None,
        help="sqlite file of exact LLM completions: reuse a prompt only while it is unchanged.",
    )
    parser.add_argument(
        "--embed-cache",
        type=Path,
        default=None,
        help="sqlite file of cached embeddings: skip re-embedding the corpus on every run.",
    )
    parser.add_argument(
        "--rerank-cache",
        type=Path,
        default=None,
        help="sqlite file of cached (query, chunk) rerank scores.",
    )
    args = parser.parse_args()

    if args.cache_dir is not None:
        args.chat_cache = args.chat_cache or args.cache_dir / "chat.sqlite"
        args.embed_cache = args.embed_cache or args.cache_dir / "embed.sqlite"
        args.rerank_cache = args.rerank_cache or args.cache_dir / "rerank.sqlite"
    app_kwargs = {
        name: getattr(args, name)
        for name in ("chat_cache", "embed_cache", "rerank_cache")
        if getattr(args, name) is not None
    }

    dataset = [
        json.loads(ln) for ln in args.golden.read_text(encoding="utf-8").splitlines() if ln.strip()
    ]
    variants: tuple[str, ...] = tuple(v.strip() for v in args.variants.split(",") if v.strip())
    if args.retrieval == "prod" and variants != ("kuznitsa_v2",):
        print(f"prod parity only supports kuznitsa_v2; ignoring variants {variants}")
        variants = ("kuznitsa_v2",)
    app_builder = None
    ingest_timeout_s = 45.0
    if args.retrieval == "prod":
        app_builder = _load_module("parity_app").build_parity_app
        ingest_timeout_s = 600.0
    metrics_list: list[VariantMetrics] = []
    all_details: list[dict[str, Any]] = []
    checkpoint = _Checkpoint(
        args.checkpoint or args.json_out.with_suffix(args.json_out.suffix + ".progress.jsonl"),
        resume=args.resume,
    )
    done = sum(1 for rec in checkpoint.records.values() if rec["kind"] != "sft")
    if done:
        print(f"Resuming: {done} scenario(s) already measured in {checkpoint.path}")

    for v in variants:
        m, det = run_variant(
            v,
            dataset,
            llm_url=args.llm_url,
            llm_model=args.llm_model,
            llm_api_key=args.llm_api_key,
            app_builder=app_builder,
            ingest_timeout_s=ingest_timeout_s,
            checkpoint=checkpoint,
            app_kwargs=app_kwargs,
        )
        metrics_list.append(m)
        all_details.extend(det)
        print(json.dumps(asdict(m), ensure_ascii=False))

    meta = (
        {
            "run_date": time.strftime("%Y-%m-%d"),
            "model": args.llm_model,
            "harness": "scripts/eval_kuznitsa.py --llm-url",
            "stand": (
                "parity_app.py (Giga + pgvector + ru-reranker via tunnel)"
                if args.retrieval == "prod"
                else "standalone_retrieval.py (in-process, CPU)"
            ),
        }
        if args.llm_url
        else {}
    )
    meta["checkpoint"] = {
        "path": str(checkpoint.path),
        "resumed": args.resume and bool(done),
        "scenarios": done,
    }
    if app_kwargs:
        meta["caches"] = {name: str(path) for name, path in app_kwargs.items()}
    args.json_out.write_text(
        json.dumps(
            {
                **meta,
                "summary": [asdict(m) for m in metrics_list],
                "details": all_details,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Saved metrics -> {args.json_out}")
    # The ablation report compares three variants; a single-variant run is read from JSON.
    if {"naive_rag", "kuz1_only", "kuznitsa_v2"} <= {m.variant for m in metrics_list}:
        report_md = render_markdown_report(
            metrics_list, model=args.llm_model if args.llm_url else None
        )
        args.report_out.write_text(report_md, encoding="utf-8")
        print(f"Saved report -> {args.report_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
