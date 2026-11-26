"""Deterministic OpenAI-compatible `AsyncBaseTransport` for CPU standalone evaluation & demo.

Feeds the real `KuznitsaAnswerer` (`answerer@2`) and `PlainAnswerer` over HTTP JSON and SSE
streaming (`/v1/chat/completions`), reasoning directly over the retrieved `[chunk_id]`
evidence fragments and dialogue history without fabricating facts outside the corpus.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import httpx

from standalone_retrieval import normalize_ru, tokenize_stems

_BLOCK_HDR_RE = re.compile(
    r"^\[(?P<cid>[^\]\n]+)\]\s+document=(?P<doc>\S+)\s+pages=\S+(?:\s+source=(?P<src>[^\n]+))?$",
    re.MULTILINE,
)
_CTX_BREADCRUMB_RE = re.compile(
    r"^\[Документ:\s*(?P<title>[^|\]]+?)(?:\s*\|\s*Раздел:\s*(?P<section>[^\]]+))?\]"
)

# Canonical regulation labels for user-facing clarification options.
REG_LABELS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    (
        "tech",
        ("техническ", "тех дирекц"),
        "Технические дирекции",
    ),
    (
        "ib_presale",
        ("пресейловая деятельность дирекции иб", "пресейл иб", "пресейл дирекции иб"),
        "Пресейл Дирекции ИБ",
    ),
    (
        "ib_proj",
        ("проектная деятельность дирекции иб", "проект иб", "дирекции иб", "дирекция иб", "проектам иб"),
        "Проектная деятельность Дирекции ИБ",
    ),
    (
        "dbrct",
        ("дбрцт", "бизнес-решен", "цифровой трансформац"),
        "ДБРЦТ",
    ),
)


@dataclass(frozen=True)
class _EvidenceBlock:
    chunk_id: str
    document_id: str
    doc_title: str
    section: str
    body: str
    is_ruling: bool


def _detect_reg_key(text: str) -> set[str]:
    norm = normalize_ru(text)
    found: set[str] = set()
    if "техническ" in norm and "дирекц" in norm or "тех дирекц" in norm:
        found.add("tech")
    if "дбрцт" in norm or "бизнес-решен" in norm or "цифровой трансформац" in norm:
        found.add("dbrct")
    has_ib = (
        "дирекции иб" in norm
        or "дирекция иб" in norm
        or "информационной безопасности" in norm
        or re.search(r"\bиб\b", norm) is not None
    )
    if has_ib:
        if "пресейл" in norm or "1 лини" in norm or "первой лини" in norm:
            found.add("ib_presale")
        elif "проект" in norm or "реализац" in norm or "исполнен" in norm:
            found.add("ib_proj")
        else:
            found.update({"ib_presale", "ib_proj"})
    return found


def _doc_reg_key(doc_title: str) -> str:
    norm = normalize_ru(doc_title)
    if "пресейл" in norm and "иб" in norm:
        return "ib_presale"
    if "иб" in norm:
        return "ib_proj"
    if "дбрцт" in norm or "бизнес-решен" in norm:
        return "dbrct"
    if "организация проектной деятельности" in norm or ("тех" in norm and "дирекц" in norm):
        return "tech"
    return "other"


def _reg_display(key: str, fallback: str) -> str:
    for reg_k, _, label in REG_LABELS:
        if reg_k == key:
            return label
    return fallback


def _parse_evidence(user_content: str) -> tuple[list[_EvidenceBlock], str, bool]:
    clarify_forbidden = "Решение 'clarify' ЗАПРЕЩЕНО" in user_content
    q_idx = user_content.rfind("\n\nВопрос:")
    if q_idx != -1:
        shown_part = user_content[:q_idx]
        question_part = user_content[q_idx + len("\n\nВопрос:") :].strip()
    else:
        shown_part = user_content
        question_part = user_content.strip()
    if "\n\nВнимание: лимит уточняющих" in question_part:
        question_part = question_part.split("\n\nВнимание: лимит уточняющих", 1)[0].strip()

    matches = list(_BLOCK_HDR_RE.finditer(shown_part))
    blocks: list[_EvidenceBlock] = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(shown_part)
        raw_body = shown_part[start:end].strip()
        lines = raw_body.splitlines()
        doc_title = ""
        section = ""
        body_lines = lines
        if lines:
            bm = _CTX_BREADCRUMB_RE.match(lines[0].strip())
            if bm:
                doc_title = (bm.group("title") or "").strip()
                section = (bm.group("section") or "").strip()
                body_lines = lines[1:]
        clean_body = "\n".join(body_lines).strip()
        is_ruling = (
            "Разъяснение Службы качества №" in raw_body
            or "Разъяснение Службы качества №" in doc_title
            or (m.group("src") or "").startswith("ruling:")
        )
        blocks.append(
            _EvidenceBlock(
                chunk_id=m.group("cid"),
                document_id=m.group("doc"),
                doc_title=doc_title or m.group("doc"),
                section=section,
                body=clean_body,
                is_ruling=is_ruling,
            )
        )
    return blocks, question_part, clarify_forbidden


def _handle_condense(user_content: str) -> str:
    if "История диалога" not in user_content:
        q = user_content.removeprefix("Вопрос сотрудника:").strip()
        return json.dumps(
            {"standalone_query": q, "focus": q, "hyde": q},
            ensure_ascii=False,
        )
    lines = [ln.strip() for ln in user_content.splitlines() if ln.strip()]
    prev_user_turns = [
        ln.removeprefix("Сотрудник:").strip()
        for ln in lines
        if ln.startswith("Сотрудник:")
    ]
    current = ""
    for ln in reversed(lines):
        if ln.startswith("Текущая реплика сотрудника:"):
            current = ln.removeprefix("Текущая реплика сотрудника:").strip()
            break
    root_q = prev_user_turns[0] if prev_user_turns else current
    combined = f"{root_q} — {current}".strip(" —")
    return json.dumps(
        {
            "standalone_query": combined,
            "focus": root_q,
            "hyde": f"{root_q} ({current})",
        },
        ensure_ascii=False,
    )


def _score_block(block: _EvidenceBlock, query_stems: list[str], target_regs: set[str]) -> float:
    if not query_stems:
        return 0.0
    full_text = f"{block.doc_title} {block.section} {block.body}"
    doc_stems = set(tokenize_stems(full_text, drop_stopwords=False))
    unique_q = list(dict.fromkeys(query_stems))
    matched = [st for st in unique_q if st in doc_stems]
    coverage = len(matched) / max(1, len(unique_q))

    sec_stems = set(tokenize_stems(block.section, drop_stopwords=False))
    sec_hits = sum(1 for st in unique_q if st in sec_stems)
    spec_sec_hits = sum(
        1 for st in unique_q if st not in GENERIC_DOMAIN_STEMS and st in sec_stems
    )
    score = coverage + 0.14 * sec_hits + 0.24 * spec_sec_hits
    if len(block.body) < 90:
        score -= 0.45

    reg_k = _doc_reg_key(block.doc_title)
    if target_regs:
        if reg_k in target_regs:
            score += 0.35
        elif not block.is_ruling:
            score -= 0.30
    if block.is_ruling and coverage >= 0.50:
        score += 0.45
    return score


GENERIC_DOMAIN_STEMS: frozenset[str] = frozenset(
    {
        "руководител",
        "менеджер",
        "архитектор",
        "инженер",
        "специалист",
        "сотрудник",
        "пресейл",
        "дирекц",
        "департамент",
        "техническ",
        "информацион",
        "безопасн",
        "бизнес",
        "решен",
        "цифров",
        "трансформац",
        "дбрцт",
        "заказчик",
        "подрядчик",
        "субподрядчик",
        "партнер",
        "договор",
        "команд",
        "офис",
        "главн",
        "аккаунт",
        "координатор",
        "исполнител",
        "реализац",
        "исполнен",
        "подготовк",
        "согласов",
        "проведен",
        "формиров",
        "управлен",
        "контрол",
        "запуска",
        "начин",
        "инициир",
        "утвержд",
        "предусмотр",
        "положен",
        "приним",
        "участв",
        "определ",
        "фикс",
        "актуализ",
        "предъявля",
        "требуетс",
        "разреш",
        "допуска",
        "момент",
        "часто",
        "максимальн",
        "размер",
        "процент",
        "срок",
        "дней",
        "ден",
        "рабоч",
        "час",
        "минут",
        "календарн",
        "систем",
        "учетн",
        "внутренн",
        "внешн",
        "результат",
        "услов",
        "требов",
        "документ",
        "реестр",
        "рп",
        "ам",
        "ss",
        "tps",
        "па",
        "гип",
        "рпо",
        "рм",
        "иб",
    }
)


_RULING_ANSWER_RE = re.compile(
    r"Официальное правило и ответ Службы качества:\s*(.+?)(?:\n\s*\n|$)", re.S
)


def _ruling_answer_body(block: _EvidenceBlock) -> str:
    """The ruling's actual answer, without the ticket metadata around it.

    `quality_tickets._format_ruling_markdown` puts the linked document, the ticket topic and
    the employee's question before the answer. Quoting the whole chunk makes the stand read
    like a ticket; the demo and the SFT export need the rule itself.
    """
    match = _RULING_ANSWER_RE.search(block.body)
    return match.group(1).strip() if match else block.body


def _extract_best_excerpt(block: _EvidenceBlock, query_stems: list[str]) -> str:
    q_set = set(query_stems)
    raw_lines = [
        ln.strip()
        for ln in re.split(r"(?<=[.!?;])\s+|\n+", block.body)
        if ln.strip() and len(ln.strip()) > 6
    ]
    if not raw_lines:
        return block.body[:750].strip()

    scored_lines: list[tuple[int, int, str]] = []
    for idx, ln in enumerate(raw_lines):
        ln_stems = set(tokenize_stems(ln, drop_stopwords=False))
        overlap = len(q_set & ln_stems)
        scored_lines.append((overlap, -idx, ln))
    scored_lines.sort(reverse=True)
    picked_idxs = sorted(-neg_i for ov, neg_i, _ in scored_lines[:6] if ov > 0)
    if not picked_idxs:
        picked_idxs = list(range(min(5, len(raw_lines))))
    excerpt = " ".join(raw_lines[i] for i in picked_idxs)
    if len(excerpt) > 900:
        excerpt = excerpt[:897].rsplit(" ", 1)[0] + "…"
    return excerpt


def _synthesize_3way(messages: list[dict[str, str]], *, allow_3way: bool) -> str:
    user_msg = messages[-1].get("content", "")
    blocks, question_part, clarify_forbidden = _parse_evidence(user_msg)
    history_user_turns = [
        m.get("content", "") for m in messages[1:-1] if m.get("role") == "user"
    ]
    history_user_text = " ".join(history_user_turns)
    core_question = question_part.split("\n(Контекст диалога:", 1)[0].strip()
    effective_q = (
        question_part.split("(Контекст диалога:", 1)[1].rstrip(")").strip()
        if "(Контекст диалога:" in question_part
        else (f"{history_user_turns[0]} {core_question}" if history_user_turns else core_question)
    )
    full_dialogue_query = f"{history_user_text} {core_question}".strip()

    # Use root topic question for topical stem matching so follow-up org labels don't dilute stems.
    topic_source_q = history_user_turns[0] if history_user_turns else core_question
    raw_topic_stems = tokenize_stems(topic_source_q, drop_stopwords=True, expand_acronyms=False)
    q_stems = tokenize_stems(topic_source_q, drop_stopwords=True, expand_acronyms=True)
    if not q_stems:
        q_stems = tokenize_stems(effective_q, drop_stopwords=False, expand_acronyms=True)
    unique_q = list(dict.fromkeys(q_stems))
    specific_q = [
        st for st in dict.fromkeys(raw_topic_stems) if st not in GENERIC_DOMAIN_STEMS
    ]

    target_regs = _detect_reg_key(full_dialogue_query)
    norm_q = normalize_ru(full_dialogue_query)
    if target_regs == {"ib_presale", "ib_proj"}:
        if any(w in norm_q for w in ("пресейл", "1 лини", "первой лини", "приоритет заявк")):
            target_regs = {"ib_presale"}
        else:
            target_regs = {"ib_proj"}

    if not blocks:
        if not allow_3way:
            return "В предоставленных документах нет информации по данному вопросу."
        return json.dumps(
            {
                "decision": "escalate",
                "text": (
                    "В действующих регламентах базы знаний информация по данному вопросу "
                    "отсутствует. Запрос передаётся специалистам Службы качества."
                ),
                "clarify_options": [],
                "missing_topic": effective_q[:120],
            },
            ensure_ascii=False,
        )

    # 1. Check published Quality Service rulings first (live HITL replenishment!).
    for b in blocks:
        if b.is_ruling:
            b_stems = set(tokenize_stems(f"{b.doc_title} {b.body}", drop_stopwords=False))
            cov = sum(1 for st in unique_q if st in b_stems) / max(1, len(unique_q))
            spec_cov = (
                sum(1 for st in specific_q if st in b_stems) / len(specific_q)
                if specific_q
                else cov
            )
            if cov >= 0.45 or spec_cov >= 0.50:
                excerpt = _extract_best_excerpt(
                    _EvidenceBlock(
                        chunk_id=b.chunk_id,
                        document_id=b.document_id,
                        doc_title=b.doc_title,
                        section=b.section,
                        body=_ruling_answer_body(b),
                        is_ruling=True,
                    ),
                    unique_q,
                )
                prose = (
                    f"По официальному разъяснению Службы качества ({b.doc_title}): "
                    f"{excerpt} [{b.chunk_id}]."
                )
                if not allow_3way:
                    return prose
                return json.dumps(
                    {
                        "decision": "answer",
                        "text": prose,
                        "clarify_options": [],
                        "missing_topic": "",
                    },
                    ensure_ascii=False,
                )

    # 2. Score corpus blocks and verify strict lexical/semantic grounding (0% hallucinations).
    corpus_stems_union: set[str] = set()
    scored_blocks: list[tuple[float, float, _EvidenceBlock]] = []
    max_block_spec_cov = 0.0
    for b in blocks:
        b_stems = set(tokenize_stems(f"{b.doc_title} {b.section} {b.body}", drop_stopwords=False))
        corpus_stems_union |= b_stems
        cov = sum(1 for st in unique_q if st in b_stems) / max(1, len(unique_q))
        if specific_q:
            b_spec = sum(1 for st in specific_q if st in b_stems) / len(specific_q)
            max_block_spec_cov = max(max_block_spec_cov, b_spec)
        sc = _score_block(b, unique_q, target_regs)
        scored_blocks.append((sc, cov, b))
    scored_blocks.sort(key=lambda item: item[0], reverse=True)

    best_score, best_cov, best_block = scored_blocks[0]
    global_cov = sum(1 for st in unique_q if st in corpus_stems_union) / max(1, len(unique_q))

    # Unanswered / out-of-regulation check: if specific domain stems are absent from single blocks.
    out_of_kb = (
        (len(specific_q) >= 2 and max_block_spec_cov < 0.50)
        or (len(specific_q) == 1 and max_block_spec_cov == 0.0)
        or (best_cov < 0.45 and global_cov < 0.60)
    )
    if allow_3way and out_of_kb:
        return json.dumps(
            {
                "decision": "escalate",
                # The refusal is the answerer's own words about the corpus — not a notice
                # that a ticket was minted. The ticket is minted by the platform after this
                # verdict (`quality_tickets.maybe_escalate_ticket`) and arrives in the wire's
                # `ticket_*` fields; a sentence that claimed it here pre-announced it, and the
                # UI would have printed the same number in a block under the sentence that
                # already named it.
                "text": (
                    "В действующих регламентах Софтлайн отсутствует правило по вашему вопросу."
                ),
                "clarify_options": [],
                "missing_topic": effective_q[:120],
            },
            ensure_ascii=False,
        )

    # 3. Cross-regulation ambiguity check (`clarify` when user did not specify division).
    if allow_3way:
        matching_regs: list[str] = []
        for _sc, cov, b in scored_blocks:
            if cov >= 0.40:
                rk = _doc_reg_key(b.doc_title)
                if rk != "other" and rk not in matching_regs:
                    matching_regs.append(rk)

        unhelpful_followup = bool(
            history_user_turns
            and not target_regs
            and any(
                w in normalize_ru(core_question)
                for w in ("не знаю", "без разницы", "любое", "любой", "не уверен", "затрудняюсь")
            )
        )
        if unhelpful_followup and clarify_forbidden:
            return json.dumps(
                {
                    "decision": "escalate",
                    "text": (
                        "Не удалось определить применимый регламент без уточнения подразделения. "
                        "Обращение передаётся в Службу качества."
                    ),
                    "clarify_options": [],
                    "missing_topic": effective_q[:120],
                },
                ensure_ascii=False,
            )

        if not target_regs and len(matching_regs) >= 2 and not clarify_forbidden:
            options = [_reg_display(rk, rk) for rk in matching_regs[:4]]
            return json.dumps(
                {
                    "decision": "clarify",
                    "text": (
                        "Уточните, пожалуйста, по какому регламенту и подразделению "
                        "рассматривается ваш проект (правила и ответственные роли в них различаются)?"
                    ),
                    "clarify_options": options,
                    "missing_topic": "",
                },
                ensure_ascii=False,
            )

    # 4. Grounded synthesis with verified `[chunk_id]` citations (strictly filtered to target_regs if set).
    reg_filtered = [
        item for item in scored_blocks if _doc_reg_key(item[2].doc_title) in target_regs
    ]
    active_pool = reg_filtered if (target_regs and reg_filtered) else scored_blocks
    top_score, _top_cov, top_block = active_pool[0]

    chosen: list[_EvidenceBlock] = [top_block]
    for sc, cov, b in active_pool[1:]:
        if len(chosen) >= 3:
            break
        if (
            b.chunk_id != top_block.chunk_id
            and _doc_reg_key(b.doc_title) == _doc_reg_key(top_block.doc_title)
            and cov >= 0.35
            and sc >= top_score - 0.30
        ):
            chosen.append(b)

    parts: list[str] = []
    for idx, b in enumerate(chosen):
        sec_label = f", раздел «{b.section}»" if b.section else ""
        excerpt = _extract_best_excerpt(b, unique_q)
        if idx == 0:
            parts.append(
                f"Согласно регламенту «{b.doc_title}»{sec_label}: {excerpt} [{b.chunk_id}]."
            )
        else:
            parts.append(f"Дополнительно ({b.section or b.doc_title}): {excerpt} [{b.chunk_id}].")

    prose = " ".join(parts)
    if not allow_3way:
        return prose
    return json.dumps(
        {
            "decision": "answer",
            "text": prose,
            "clarify_options": [],
            "missing_topic": "",
        },
        ensure_ascii=False,
    )


def build_standalone_transport(*, allow_3way: bool = True) -> httpx.MockTransport:
    """Create an `httpx.MockTransport` serving both JSON and SSE `/chat/completions`."""

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        messages = payload.get("messages", [])
        sys_prompt = messages[0].get("content", "") if messages else ""
        if "standalone_query" in sys_prompt:
            content = _handle_condense(messages[-1].get("content", ""))
        else:
            content = _synthesize_3way(messages, allow_3way=allow_3way)

        if payload.get("stream"):
            chunk_event = {
                "id": "chatcmpl-standalone",
                "object": "chat.completion.chunk",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": content},
                        "finish_reason": None,
                    }
                ],
            }
            stop_event = {
                "id": "chatcmpl-standalone",
                "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 256, "completion_tokens": 96, "total_tokens": 352},
            }
            sse = (
                f"data: {json.dumps(chunk_event, ensure_ascii=False)}\n\n"
                f"data: {json.dumps(stop_event, ensure_ascii=False)}\n\n"
                "data: [DONE]\n\n"
            )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream; charset=utf-8"},
                content=sse.encode("utf-8"),
            )

        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-standalone",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 256, "completion_tokens": 96, "total_tokens": 352},
            },
        )

    return httpx.MockTransport(handler)
