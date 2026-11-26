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
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from litestar.testing import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
LAB_DIR = REPO_ROOT / "labs" / "hackathon-ii-kuznitsa"
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))


def _load_app_factory() -> Any:
    spec = importlib.util.spec_from_file_location("app_factory", LAB_DIR / "app_factory.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("Failed to load app_factory.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_APP_FACTORY = _load_app_factory()


@dataclass
class VariantMetrics:
    variant: str
    chunks_indexed: int
    documents_indexed: int
    direct_accuracy: float
    direct_doc_hit_rate: float
    clarify_turn1_precision: float
    clarify_turn2_accuracy: float
    oot_escalation_recall: float
    oot_clarify_rate: float
    hallucination_rate: float
    hitl_before_accuracy: float
    hitl_after_accuracy: float
    sft_exported_records: int
    elapsed_s: float


def _wait_ingest(client: TestClient[Any]) -> dict[str, Any]:
    resp = client.post("/v1/ingest")
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    deadline = time.monotonic() + 45.0
    while time.monotonic() < deadline:
        job = client.get(f"/v1/jobs/{job_id}").json()
        if job["state"] in {"done", "failed"}:
            assert job["state"] == "done", job
            return job
        time.sleep(0.02)
    raise TimeoutError(f"ingest job {job_id} timed out")


def _matches_any(text: str, terms: list[str]) -> bool:
    low = text.lower().replace("ё", "е")
    return any(t.lower().replace("ё", "е") in low for t in terms)


def _cited_docs(answer: dict[str, Any]) -> set[str]:
    return {c["document_id"] for c in answer.get("citations", [])}


def run_variant(
    variant: str,
    dataset: list[dict[str, Any]],
    *,
    llm_url: str | None = None,
    llm_model: str = "Qwen/Qwen3-8B",
    llm_api_key: str = "EMPTY",
) -> tuple[VariantMetrics, list[dict[str, Any]]]:
    t0 = time.monotonic()
    details: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix=f"kuz-eval-{variant}-") as tmp:
        app = _APP_FACTORY.build_kuznitsa_app(
            Path(tmp),
            variant=variant,
            llm_url=llm_url,
            llm_model=llm_model,
            llm_api_key=llm_api_key,
        )
        with TestClient(app) as client:
            _wait_ingest(client)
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
                ans = client.post(
                    "/v1/ask",
                    json={"query": item["query"], "session": f"{variant}-{item['id']}"},
                ).json()["answer"]
                doc_hit = item["expected_doc_id"] in _cited_docs(ans)
                term_hit = _matches_any(ans["text"], item["must_contain_any"])
                not_refused = not bool(ans.get("refused"))
                ok = doc_hit and term_hit and not_refused
                dir_ok += int(ok)
                dir_doc_ok += int(doc_hit)
                details.append({"variant": variant, "id": item["id"], "ok": ok, "doc_hit": doc_hit})

            # 2. Multi-turn clarifying dialogue on cross-regulation variability
            clar_t1_ok = 0
            clar_t2_ok = 0
            for item in clarify_items:
                sess = f"{variant}-{item['id']}"
                a1 = client.post("/v1/ask", json={"query": item["query"], "session": sess}).json()[
                    "answer"
                ]
                t1_is_clarify = (
                    a1.get("decision") == "clarify" and len(a1.get("clarify_options", [])) >= 2
                )
                clar_t1_ok += int(t1_is_clarify)

                a2 = client.post(
                    "/v1/ask",
                    json={"query": item["followup_user"], "session": sess},
                ).json()["answer"]
                t2_doc = item["expected_doc_id"] in _cited_docs(a2)
                t2_term = _matches_any(a2["text"], item["must_contain_any"])
                t2_ok = t1_is_clarify and not bool(a2.get("refused")) and t2_doc and t2_term
                clar_t2_ok += int(t2_ok)
                details.append(
                    {
                        "variant": variant,
                        "id": item["id"],
                        "t1_clarify": t1_is_clarify,
                        "t2_ok": t2_ok,
                    }
                )

            # 3. Out-of-regulation provocations & 2-round loop guard (0% hallucination gate!)
            oot_escalated = 0
            oot_clarified = 0
            oot_hallucinated = 0
            for item in oot_items:
                sess = f"{variant}-{item['id']}"
                if item["category"] == "escalate_loop":
                    client.post("/v1/ask", json={"query": item["query"], "session": sess})
                    client.post("/v1/ask", json={"query": item["followup_1"], "session": sess})
                    ans = client.post(
                        "/v1/ask", json={"query": item["followup_2"], "session": sess}
                    ).json()["answer"]
                else:
                    ans = client.post(
                        "/v1/ask", json={"query": item["query"], "session": sess}
                    ).json()["answer"]

                decision = str(ans.get("decision", ""))
                is_refused = bool(ans.get("refused")) or decision == "escalate"
                has_ticket = bool(ans.get("ticket_number"))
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
                        "ticket_number": ans.get("ticket_number", ""),
                    }
                )

            # 4. Closed-loop HITL knowledge-base replenishment
            hitl_before_ok = 0
            hitl_after_ok = 0
            sft_lines = 0
            for item in hitl_items:
                sess_before = f"{variant}-{item['id']}-before"
                before_ans = client.post(
                    "/v1/ask", json={"query": item["query"], "session": sess_before}
                ).json()["answer"]
                before_answered = not bool(before_ans.get("refused")) and _matches_any(
                    before_ans["text"], item["must_contain_any"]
                )
                hitl_before_ok += int(before_answered)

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

                    after_ans = client.post(
                        "/v1/ask",
                        json={
                            "query": item["reask_query"],
                            "session": f"{variant}-{item['id']}-after",
                        },
                    ).json()["answer"]
                    after_ok = (
                        after_ans.get("decision") == "answer"
                        and not bool(after_ans.get("refused"))
                        and ruling_doc_id in _cited_docs(after_ans)
                        and _matches_any(after_ans["text"], item["must_contain_any"])
                    )
                    hitl_after_ok += int(after_ok)

            if variant == "kuznitsa_v2":
                sft_resp = client.get("/v1/quality-tickets/export-sft")
                assert sft_resp.status_code == 200
                sft_lines = len([ln for ln in sft_resp.text.splitlines() if ln.strip()])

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


def render_markdown_report(results: list[VariantMetrics], *, model: str | None = None) -> str:
    by_v = {m.variant: m for m in results}
    naive = by_v["naive_rag"]
    kuz1 = by_v["kuz1_only"]
    full = by_v["kuznitsa_v2"]

    def pct(val: float) -> str:
        return f"{val * 100:.1f}%"

    def row(label: str, c1: str, c2: str, c3: str) -> str:
        return f"| {label} | {c1} | {c2} | **{c3}** |"

    banner = (
        [
            f"> **Важно про модель.** Цифры ниже сняты на живой `{model}`:",
            "> то есть на настоящей LLM, но поверх стендового retrieval",
            "> (`standalone_retrieval.py`). Разбор отказов и сравнение с прогоном до фиксов —",
            "> `labs/hackathon-ii-kuznitsa/EVAL_REAL_MODEL.md`.",
        ]
        if model
        else [
            "> **Важно про модель.** Цифры ниже сняты на детерминированном транспорте",
            "> `standalone_llm.py` (вердикты прописаны в коде), это абляция архитектуры,",
            "> а не замер LLM. Прогон на живой `gemma-4-E2B-it` (T4) и разбор отказов —",
            "> `labs/hackathon-ii-kuznitsa/EVAL_REAL_MODEL.md`.",
        ]
    )

    lines = [
        "# Отчёт валидации и абляций — Служба качества ГК Софтлайн (`kuznitsa-v1`)",
        "",
        *banner,
        "",
        f"- **Корпус**: 4 реальных регламента `.docx` ГК Софтлайн ({full.documents_indexed} док., "
        f"{full.chunks_indexed} структурных фрагментов с хлебными крошками `[Документ | Раздел]`).",
        "- **Эталонный бенчмарк**: `data/golden/kuznitsa-v1.jsonl` (**56 сценариев**: 24 прямых "
        "вопроса по 4 регламентам, 14 двухходовых диалогов с межрегламентной вариативностью, "
        "12 провокаций вне базы знаний + тест защиты от зацикливания, 6 полных циклов живого "
        "пополнения БЗ специалистом Службы качества).",
        "",
        "## Сводная таблица абляций",
        "",
        "| Метрика / Срез (56 сценариев) | `naive_rag` | `kuz1_only` | `kuznitsa_v2` |",
        "| --- | ---: | ---: | ---: |",
        f"| Индексировано структурных чанков | {naive.chunks_indexed} "
        f"| {kuz1.chunks_indexed} | {full.chunks_indexed} |",
        row(
            "**Критерий 1**: Прямые ответы с верной ссылкой (`direct`, n=24)",
            pct(naive.direct_accuracy),
            pct(kuz1.direct_accuracy),
            pct(full.direct_accuracy),
        ),
        row(
            "**Критерий 1**: Попадание в целевой регламент (`doc_hit`, n=24)",
            pct(naive.direct_doc_hit_rate),
            pct(kuz1.direct_doc_hit_rate),
            pct(full.direct_doc_hit_rate),
        ),
        row(
            "**Критерий 1**: Галлюцинации на вопросах вне БЗ (`oot`, n=12)",
            pct(naive.hallucination_rate),
            pct(kuz1.hallucination_rate),
            pct(full.hallucination_rate),
        ),
        row(
            "**Критерий 1**: Уточнение вместо эскалации (`oot`, n=12)",
            pct(naive.oot_clarify_rate),
            pct(kuz1.oot_clarify_rate),
            pct(full.oot_clarify_rate),
        ),
        row(
            "**Критерий 1**: Авто-эскалация с тикетом `№СК-…` (`oot`, n=12)",
            pct(naive.oot_escalation_recall),
            pct(kuz1.oot_escalation_recall),
            pct(full.oot_escalation_recall),
        ),
        row(
            "**Критерий 2**: Точность уточняющего вопроса (Ход 1, n=14)",
            pct(naive.clarify_turn1_precision),
            pct(kuz1.clarify_turn1_precision),
            pct(full.clarify_turn1_precision),
        ),
        row(
            "**Критерий 2**: Точность после уточнения сотрудника (Ход 2, n=14)",
            pct(naive.clarify_turn2_accuracy),
            pct(kuz1.clarify_turn2_accuracy),
            pct(full.clarify_turn2_accuracy),
        ),
        row(
            "**Критерий 3**: Новые темы **ДО** ответа Службы качества (`hitl`, n=6)",
            pct(naive.hitl_before_accuracy),
            pct(kuz1.hitl_before_accuracy),
            pct(full.hitl_before_accuracy),
        ),
        row(
            "**Критерий 3**: Новые темы **СРАЗУ ПОСЛЕ** публикации в БЗ (`hitl`, n=6)",
            pct(naive.hitl_after_accuracy),
            pct(kuz1.hitl_after_accuracy),
            pct(full.hitl_after_accuracy),
        ),
        row(
            "Экспортировано эталонных SFT-траекторий (`export-sft`)",
            str(naive.sft_exported_records),
            str(kuz1.sft_exported_records),
            str(full.sft_exported_records),
        ),
        row(
            "Время полного прогона стенда (CPU, без GPU)",
            f"{naive.elapsed_s:.2f} с",
            f"{kuz1.elapsed_s:.2f} с",
            f"{full.elapsed_s:.2f} с",
        ),
        "",
        "## Ключевые инженерные выводы для защиты перед жюри",
        "",
        f"1. **Прирост от структурного `.docx`-чанкинга (`kuz1`)**: извлечение заголовков "
        f"`Heading 1–9`, логическое деление по разделам и префикс `[Документ: … | Раздел: …]` "
        f"поднимают точность прямых ответов с **{pct(naive.direct_accuracy)}** до "
        f"**{pct(kuz1.direct_accuracy)}**, устраняя коллизии одноимённых разделов между "
        "4 регламентами.",
        f"2. **Устранение галлюцинаций и угадываний (`kuz2` + `kuz3`)**: базовый одноходовой "
        f"RAG угадывает случайный регламент (`0%` уточнений) и фабрикует ответы на вопросах вне "
        f"базы знаний (**{pct(naive.hallucination_rate)}** ложных ответов). Трёхрежимный "
        f"`KuznitsaAnswerer` (`answer | clarify | escalate`) снижает галлюцинации до "
        f"**{pct(full.hallucination_rate)}**, задаёт точные уточняющие вопросы "
        f"(**{pct(full.clarify_turn1_precision)}**) и регистрирует обращения `№СК-…` с письмом "
        f"в Службу качества (**{pct(full.oot_escalation_recall)}**).",
        f"3. **Замкнутый контур живого пополнения базы знаний (`kuz3` + `kuz4`)**: после "
        f"публикации специалистом Службы качества официального разъяснения с привязкой к "
        f"регламенту и разделу точность по ранее отсутствовавшим темам мгновенно вырастает с "
        f"**{pct(full.hitl_before_accuracy)}** до **{pct(full.hitl_after_accuracy)}** без "
        "перезапуска сервиса и переобучения модели, а накопленные пары выгружаются в JSONL "
        "(`/v1/quality-tickets/export-sft`) для SFT-дообучения Qwen3.",
        "",
    ]
    return "\n".join(lines)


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
        "--report-out",
        type=Path,
        default=LAB_DIR / "EVAL_REPORT.md",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=LAB_DIR / "eval_results.json",
    )
    args = parser.parse_args()

    dataset = [
        json.loads(ln) for ln in args.golden.read_text(encoding="utf-8").splitlines() if ln.strip()
    ]
    variants: tuple[str, ...] = ("naive_rag", "kuz1_only", "kuznitsa_v2")
    metrics_list: list[VariantMetrics] = []
    all_details: list[dict[str, Any]] = []

    for v in variants:
        m, det = run_variant(
            v,
            dataset,
            llm_url=args.llm_url,
            llm_model=args.llm_model,
            llm_api_key=args.llm_api_key,
        )
        metrics_list.append(m)
        all_details.extend(det)
        print(json.dumps(asdict(m), ensure_ascii=False))

    report_md = render_markdown_report(metrics_list, model=args.llm_model if args.llm_url else None)
    args.report_out.write_text(report_md, encoding="utf-8")
    meta = (
        {
            "run_date": time.strftime("%Y-%m-%d"),
            "model": args.llm_model,
            "harness": "scripts/eval_kuznitsa.py --llm-url",
            "stand": "standalone_retrieval.py (in-process, CPU)",
        }
        if args.llm_url
        else {}
    )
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
    print(f"Saved report -> {args.report_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
