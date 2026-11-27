"""Замер токенов для шаблона стоимости: живой ретривал + настоящая сборка промпта.

Запуск из корня репозитория (нужен поднятый стенд, `bash labs/hackathon-ii-kuznitsa/demo.sh`):
    uv run --with transformers --with tokenizers --with huggingface_hub \\
        python labs/hackathon-ii-kuznitsa/measure_tokens.py

Замер 27.11.2026 (токенизатор ai-sage/Giga-Embeddings-instruct-480M-0826):
    verdict system: 859; condense system: 160
    direct:   in=3387 (12 фрагментов из 40, окно 10182 симв.), реранк 40 канд. по ~178 (сумма 7125)
    junction: in=3509 (окно 10724 симв.), реранк по ~187 (сумма 7481)
    oot:      in=3468 (окно 10469 симв.), реранк по ~184 (сумма 7375)
    condense turn2 in=232; verdict turn2 in=3476
    выходы вердикта (raw живой gemma из eval-диагностик, v1+v2):
    answer n=58 медиана 46 среднее 61.5 мин 20 макс 201;
    clarify n=18 медиана 70 среднее 62.1 мин 26 макс 119
В шаблоне заложено с запасом: вердикт 3460/80, конденсация 240/100, реранк 7900.
"""

import glob as _glob
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in _glob.glob(str(ROOT / "packages" / "*" / "src")):
    sys.path.insert(0, _p)

from ocrrag_core import Chunk, Hit  # noqa: E402
from ocrrag_core.types import AnswerOptions, Turn  # noqa: E402
from ocrrag_lib_answer.hits import select_hits  # noqa: E402
from ocrrag_lib_answer.messages import append_history, user_message  # noqa: E402
from ocrrag_plugin_answerer_kuznitsa.condense import condense_messages  # noqa: E402
from ocrrag_plugin_answerer_kuznitsa.settings import (  # noqa: E402
    DEFAULT_KUZNITSA_SYSTEM_PROMPT,
    KuznitsaSettings,
)
from transformers import AutoTokenizer  # noqa: E402

TOK = AutoTokenizer.from_pretrained("ai-sage/Giga-Embeddings-instruct-480M-0826")
API = "http://127.0.0.1:8000"
TOKEN = open("/tmp/ocrrag-kuznitsa-demo/tokens.txt").read().split()[0]


def search(query, k=40):
    req = urllib.request.Request(
        API + "/v1/search",
        data=json.dumps({"query": query, "k": k}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["hits"]


def to_hits(raw):
    out = []
    for i, h in enumerate(raw):
        chunk = Chunk(
            id=h.get("chunk_id", ""),
            document_id=h.get("document_id", ""),
            text=h.get("text", ""),
            order=i,
            page_from=h.get("page_from", 0) or 0,
            page_to=h.get("page_to", h.get("page_from", 0) or 0) or 0,
        )
        out.append(Hit(chunk=chunk, score=h.get("score", 0.0)))
    return out


def count(text):
    return len(TOK.encode(text))


QUERIES = {
    "direct": "Кто проводит скоринг возможной сделки в Технической дирекции?",
    "junction": "Кто назначает руководителя проекта?",
    "oot": "Кто подписывает агентский договор?",
}
settings = KuznitsaSettings()
print("condense system tokens:", count(settings.condense_prompt))
print("verdict system tokens:", count(DEFAULT_KUZNITSA_SYSTEM_PROMPT))

for name, q in QUERIES.items():
    hits = to_hits(search(q))
    sel = select_hits(hits, max_hits=12, max_hit_chars=3200, max_chars=24000)
    user = user_message(q, sel.text)
    full_in = DEFAULT_KUZNITSA_SYSTEM_PROMPT + user
    print(
        f"--- {name}: nhits={len(hits)} shown={sel.shown} dropped={sel.dropped} "
        f"trunc_hits={sel.truncated_hits} window_cut={sel.truncated_text}"
    )
    print(f"    user_msg_chars={len(user)} in_tokens={count(full_in)}")
    doc_toks = [count(h.chunk.text) for h in hits]
    print(
        f"    rerank cand=40 avg_doc_tok={sum(doc_toks) // len(doc_toks)} "
        f"total_doc_tok={sum(doc_toks)}"
    )

opts2 = AnswerOptions(
    history=(
        Turn(role="user", text=QUERIES["junction"]),
        Turn(
            role="assistant",
            text="Вопрос затрагивает несколько регламентов. Уточните: Техническая дирекция; Дирекция ИБ?",
            decision="clarify",
        ),
        Turn(role="user", text="Техническая дирекция"),
    )
)
cm = condense_messages(settings, "Техническая дирекция", opts2)
print("condense turn2 in_tokens:", sum(count(m["content"]) for m in cm))

hits = to_hits(search("Техническая дирекция " + QUERIES["junction"]))
sel = select_hits(hits, max_hits=12, max_hit_chars=3200, max_chars=24000)
msgs = [{"role": "system", "content": DEFAULT_KUZNITSA_SYSTEM_PROMPT}]
append_history(msgs, opts2.history, max_tokens=4096)
msgs.append(
    {"role": "user", "content": user_message("Техническая дирекция", sel.text)}
)
print(
    f"verdict turn2: history_msgs={len(msgs) - 1} "
    f"in_tokens={sum(count(m['content']) for m in msgs)}"
)

import collections  # noqa: E402

outs = collections.defaultdict(list)
for path in [
    "labs/hackathon-ii-kuznitsa/eval_direct_diagnostics_gemma4_t4_after.jsonl",
    "labs/hackathon-ii-kuznitsa/eval_dialog_diagnostics_gemma4_t4_after_junction.jsonl",
]:
    for line in open(ROOT / path, encoding="utf-8"):
        d = json.loads(line)
        try:
            rawj = json.loads(d["raw"])
            if rawj.get("text"):
                outs[d.get("decision", "?")].append(count(rawj["text"]))
        except Exception:
            pass
for k, v in sorted(outs.items()):
    v.sort()
    print(
        f"output {k}: n={len(v)} median={v[len(v) // 2]} min={v[0]} max={v[-1]}"
    )
