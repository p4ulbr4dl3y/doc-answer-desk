"""3-way verdict parser, clarification loop counter, and private 0600 trace writer."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

import anyio
from ocrrag_core import Turn
from ocrrag_lib_answer import parse_verdict
from ocrrag_lib_fsutil import ensure_private_dir, open_private

from .smalltalk import is_smalltalk_reply

DecisionKind = Literal["answer", "clarify", "escalate"]

ESCALATE_FALLBACK: Final[str] = (
    "В базе корпоративных регламентов недостаточно сведений для точного ответа на этот вопрос. "
    "Обращение передаётся специалистам Службы качества."
)
CLARIFY_FALLBACK: Final[str] = (
    "Уточните, пожалуйста, к какой дирекции или этапу проекта относится ваш вопрос?"
)
_MAX_OPTIONS: Final[int] = 4
_MAX_OPTION_CHARS: Final[int] = 120
_MAX_TOPIC_CHARS: Final[int] = 140
_MAX_CITATIONS: Final[int] = 8


@dataclass(frozen=True, slots=True)
class KuznitsaVerdict:
    """Parsed 3-way corporate QA decision."""

    decision: DecisionKind
    text: str
    clarify_options: tuple[str, ...] = ()
    missing_topic: str = ""
    citations: tuple[str, ...] = ()


def _strip_thinking_and_fence(raw: str) -> str:
    cleaned = re.sub(r"<think\b.*?</think>", "", raw, flags=re.DOTALL)
    cleaned = re.sub(r"</?think\b[^>]*>", "", cleaned).strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rstrip()[:-3]
    return cleaned.strip()


def _extract_json_dict(raw: str) -> dict[str, Any] | None:
    cleaned = _strip_thinking_and_fence(raw)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        parsed = json.loads(cleaned[start : end + 1])
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _clean_options(raw_options: Any) -> tuple[str, ...]:
    if not isinstance(raw_options, list):
        return ()
    seen: list[str] = []
    for item in raw_options:
        if not isinstance(item, str):
            continue
        norm = " ".join(item.split()).strip(" -•;\t")[:_MAX_OPTION_CHARS]
        if norm and norm not in seen:
            seen.append(norm)
        if len(seen) >= _MAX_OPTIONS:
            break
    return tuple(seen)


def _clean_citations(raw: Any) -> tuple[str, ...]:
    """Chunk references the model put in the schema field, in its own order.

    A 2B model that loses the marker in prose still knows which fragment it read, and the
    schema field is where that knowledge survives punctuation. The tokens are kept as
    written: resolving them against `seen` is the answerer's job, and a token that names
    nothing must not become a citation of the nearest chunk.
    """
    if not isinstance(raw, list):
        return ()
    seen: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        norm = " ".join(item.split()).strip(" -•;\t")[:80]
        if norm and norm not in seen:
            seen.append(norm)
        if len(seen) >= _MAX_CITATIONS:
            break
    return tuple(seen)


def _options_from_text(text: str) -> tuple[str, ...]:
    """Last-resort options: a model that lists alternatives inline in prose.

    The harness gate (`clarify` with >= 2 options) measures whether the employee got
    a real choice, not which JSON key carried it. Quoted spans are the house style
    for alternatives in clarification prompts, so they are the extraction source.
    """
    quoted = re.findall(r"«([^»]{2,120})»", text)
    return _clean_options([q for q in quoted if q.strip(" -•;\t")])


def parse_condense_queries(raw: str, *, fallback: str, max_queries: int) -> tuple[str, list[str]]:
    """Return `(anchor_query, deduplicated_queries)` from condenser JSON reply."""
    clean_fallback = " ".join(fallback.split()) or fallback
    data = _extract_json_dict(raw)
    if data is None:
        return clean_fallback, [clean_fallback]

    standalone_raw = data.get("standalone_query")
    anchor = (
        " ".join(standalone_raw.split())
        if isinstance(standalone_raw, str) and standalone_raw.strip()
        else clean_fallback
    )

    candidates: list[str] = []
    for key in ("standalone_query", "focus", "hyde"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(" ".join(val.split()))
    extra = data.get("queries")
    if isinstance(extra, list):
        for item in extra:
            if isinstance(item, str) and item.strip():
                candidates.append(" ".join(item.split()))

    deduped: list[str] = []
    for q in candidates:
        if q and q not in deduped:
            deduped.append(q)
        if len(deduped) >= max_queries:
            break
    if not deduped:
        deduped.append(anchor)
    return anchor, deduped


def parse_kuznitsa_verdict(raw: str) -> KuznitsaVerdict:
    """Parse 3-way JSON verdict, falling back cleanly to 2-way JSON or plain text prefixes."""
    data = _extract_json_dict(raw)
    if data is not None and isinstance(data.get("decision"), str):
        dec_raw = data["decision"].strip().lower()
        text_val = str(data.get("text") or "").strip()
        options = _clean_options(data.get("clarify_options"))
        if not options:
            options = _clean_options(data.get("options"))
        topic = " ".join(str(data.get("missing_topic") or "").split())[:_MAX_TOPIC_CHARS]
        citations = _clean_citations(data.get("citations"))
        if dec_raw == "clarify":
            if len(options) < 2:
                options = _options_from_text(text_val)
            return KuznitsaVerdict(
                decision="clarify",
                text=text_val or CLARIFY_FALLBACK,
                clarify_options=options,
                citations=citations,
            )
        if dec_raw == "escalate":
            return KuznitsaVerdict(
                decision="escalate",
                text=text_val or ESCALATE_FALLBACK,
                missing_topic=topic,
                citations=citations,
            )
        if dec_raw == "answer":
            return KuznitsaVerdict(decision="answer", text=text_val, citations=citations)

    legacy = parse_verdict(raw)
    if legacy is not None:
        text_val, is_refused = legacy
        return KuznitsaVerdict(
            decision="escalate" if is_refused else "answer",
            text=text_val.strip() or (ESCALATE_FALLBACK if is_refused else ""),
        )

    cleaned = _strip_thinking_and_fence(raw)
    upper = cleaned.upper()
    if upper.startswith(("ОТКАЗ:", "ОТКАЗ：", "ЭСКАЛАЦИЯ:")):
        body = cleaned.partition(":")[2].strip() or cleaned
        return KuznitsaVerdict(decision="escalate", text=body)
    if upper.startswith(("УТОЧНЕНИЕ:", "УТОЧНИТЕ:")):
        body = cleaned.partition(":")[2].strip() or CLARIFY_FALLBACK
        return KuznitsaVerdict(decision="clarify", text=body)
    return KuznitsaVerdict(decision="answer", text=cleaned)


def count_prior_clarifications(history: Sequence[Turn]) -> int:
    """Count consecutive trailing assistant clarification turns (ungrounded question turns)."""
    rounds = 0
    for turn in reversed(history):
        if turn.role != "assistant":
            continue
        if is_smalltalk_reply(turn):
            # «Сформулируйте вопрос» spent no clarifying round: the dialogue starts here.
            break
        if turn.decision:
            # The journal recorded what the turn decided: no need to guess from the prose.
            if turn.decision == "clarify":
                rounds += 1
                continue
            break
        txt = turn.text.strip()
        lower = txt.lower()
        is_escalation_msg = "обращение" in lower and "служб" in lower and "качеств" in lower
        is_clarification = (
            not turn.citations
            and not is_escalation_msg
            and ("?" in txt or lower.startswith("уточните"))
        )
        if is_clarification:
            rounds += 1
        else:
            break
    return rounds


def chain_user_words(history: Sequence[Turn], query: str) -> str:
    """The employee's own words in the current clarification chain, oldest first.

    The chain starts after the last grounded answer (an assistant turn with citations):
    a unit named for an earlier, answered question must not settle a new one.
    """
    words: list[str] = [query]
    for turn in reversed(history):
        if turn.role == "assistant" and (turn.citations or turn.decision == "answer"):
            break
        if turn.role == "user" and turn.text.strip():
            words.append(turn.text.strip())
    return " ".join(reversed(words))


def _write_trace_sync(trace_dir: str, payload: Mapping[str, Any]) -> None:
    root = Path(trace_dir)
    ensure_private_dir(root)
    target = root / "kuznitsa-traces.jsonl"
    line = json.dumps(dict(payload), ensure_ascii=False) + "\n"
    with open_private(target, "a") as handle:
        handle.write(line)


async def append_private_trace(trace_dir: str, payload: Mapping[str, Any]) -> None:
    """Append one JSONL record to `kuznitsa-traces.jsonl` with `0700`/`0600` permissions."""
    if not trace_dir.strip():
        return
    stamped = {"timestamp": datetime.now(UTC).isoformat(), **payload}
    await anyio.to_thread.run_sync(_write_trace_sync, trace_dir, stamped)
