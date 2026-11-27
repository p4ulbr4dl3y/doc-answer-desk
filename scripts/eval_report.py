#!/usr/bin/env python3
"""Ablation report and metrics table for the kuznitsa harness.

Split from `eval_kuznitsa.py` so the harness stays within the repository's file-size budget;
only the three-variant ablation run has a report, single-variant runs are read from JSON.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


def matches_any(text: str, terms: list[str]) -> bool:
    """Substring match with a Russian-inflection fallback.

    Regulation answers inflect role names ("руководитель" -> "руководителем"), so an exact
    substring check fails correct answers. The fallback compares 6-letter stems word by
    word (the same stem rule `junction._shares_word` uses for titles): a multi-word term
    matches when every term word of length >= 4 shares a stem with some text word.
    """
    low = text.lower().replace("ё", "е")
    for term in terms:
        t = term.lower().replace("ё", "е")
        if t and t in low:
            return True
        words = re.findall(r"[а-яёa-z0-9]+", t)
        if words and all(_stem_hit(w, low) for w in words):
            return True
    return False


def _stem_hit(word: str, low_text: str) -> bool:
    if len(word) < 4:
        return word in low_text
    stem = word[:6] if len(word) >= 6 else word
    return any(
        w.startswith(stem) or stem.startswith(w)
        for w in re.findall(r"[а-яёa-z0-9]+", low_text)
        if len(w) >= 4
    )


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
