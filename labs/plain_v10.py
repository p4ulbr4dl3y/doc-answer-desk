"""plain-v10 dataset builder: 0% dev/heldout leakage, 6-8 hits, HTML+MD."""

from __future__ import annotations

import argparse
import collections
import glob
import hashlib
import json
import os
import pathlib
import re
import sys
import unicodedata
from typing import Any

import psycopg

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import corpus_v2 as cv2
import merge_sets as ms
import plain_v8 as pv8
import sft_refusal_audit as refusal_audit
import table_cells as tc
from ocrrag_core import Chunk, Hit, PriorAttempt
from ocrrag_lib_answer.hits import select_hits
from ocrrag_lib_answer.messages import user_message
from ocrrag_lib_answer import DEFAULT_SYSTEM_PROMPT

DSN = os.environ.get("OCRRAG_PG_DSN", "postgresql://yegor@127.0.0.1:5432/ocrrag")
NUMBERS, DIGITS = re.compile(r"[-+]?\d+(?:[.,\s]\d+)?%?"), re.compile(r"\d")
CHUNK_ID_RE, WORDY = re.compile(r"\[([0-9a-f]{16})\]"), re.compile(r"[А-Яа-яЁёA-Za-z]{3,}")
YEAR_RE = re.compile(r"\b(?:199\d|20[0-3]\d)\b")
DENIALS = ("нет сведений", "не указано", "отсутствует", "нет данных", "не приводится")
ABSENT_YEARS = (2017, 2018, 2019, 2020, 2021, 2027, 2028, 2029)
NAMESPACES = (
    "doc2seek-distill_uocr2-q4km-ru-v2-20261106_giga_1024_ba85939c",
    "doc2seek-distill_uocr2-q4km-ru-20261028_giga_1024_539ccb02",
)
TEMPLATES = (
    "Какое значение указано в строке «{label}» по показателю {quoted}?",
    "Сколько составляет «{label}» ({quoted})?",
    "Каков показатель {quoted} для позиции «{label}»?",
    "Чему равен параметр «{label}» в графе {quoted}?",
    "Приведите данные по строке «{label}» для разреза {quoted}.",
    "Какое числовое значение приведено для «{label}» ({quoted})?",
    "Укажите величину «{label}» по колонке {quoted}.",
    "Каков объём или показатель «{label}» за период/раздел {quoted}?",
)
MAX_CELL_PER_DOC = 16
MAX_NEAR_MISS_PER_DOC = 10


def fold(s: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", s or "").split())


def extract_numbers(s: str) -> set[str]:
    raw = NUMBERS.findall(CHUNK_ID_RE.sub("", s or ""))
    return {t for m in raw if DIGITS.search(t := re.sub(r"\s+", "", m).replace(",", "."))}


def split_of(did: str) -> str:
    h = int(hashlib.sha1(did.encode()).hexdigest()[:8], 16) % 100
    if 77 <= h < 85:
        return "val"
    if h >= 91:
        return "test"
    return "train"


class Corpus:
    def __init__(self, dsn: str = DSN) -> None:
        self.banned_slugs, self.banned_queries = self._load_banned()
        self.seen_queries: set[str] = set()
        self.chunks: dict[str, Chunk] = {}
        self.by_split: dict[str, list[Chunk]] = collections.defaultdict(list)
        self.by_doc: dict[str, list[Chunk]] = collections.defaultdict(list)
        self.by_block: dict[str, str] = {}
        self.labels_by_doc: dict[str, list[str]] = collections.defaultdict(list)
        self._load_sql(dsn)

    def _load_banned(self) -> tuple[set[str], set[str]]:
        lp = pathlib.Path("data/golden/plain-corpus-v2.labels.json")
        gp = pathlib.Path("data/golden/plain-corpus-v2.jsonl")
        s, q = set(), set()
        if lp.is_file():
            for v in json.loads(lp.read_text()).values():
                if v.get("split") in ("dev", "heldout"):
                    s.update(d.split("-")[-1].lower() for d in v.get("documents", []))
        if gp.is_file():
            for line in gp.read_text().splitlines():
                if line.strip():
                    q.add(fold(json.loads(line).get("query", "")).lower())
        return s, q

    def _load_sql(self, dsn: str) -> None:
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            for ns in NAMESPACES:
                cur.execute(
                    "SELECT chunk_id, document_id, text, page_from, page_to, order_idx, block_ids "
                    "FROM metal_chunks WHERE ns = %s",
                    (ns,),
                )
                for cid, did, txt, pf, pt, ord_idx, bids in cur.fetchall():
                    if did[:8].lower() in self.banned_slugs:
                        continue
                    c = Chunk(
                        id=cid,
                        document_id=did,
                        text=txt or "",
                        page_from=pf or 0,
                        page_to=pt or 0,
                        order=ord_idx or 0,
                    )
                    self.chunks[cid] = c
                    self.by_split[split_of(did)].append(c)
                    self.by_doc[did].append(c)
                    for b in bids or []:
                        self.by_block[b] = cid
                    if "<table" in c.text:
                        for tbl in re.findall(r"<td>([А-Яа-яЁё\s]{4,35})</td>", c.text):
                            if len(fl := fold(tbl)) >= 4:
                                self.labels_by_doc[did].append(fl)
        for did in self.by_doc:
            self.by_doc[did].sort(key=lambda c: c.order)

    def build_window(
        self,
        target_cids: list[str],
        did: str,
        seed: str,
        prior: PriorAttempt | None = None,
        overrides: dict[str, str] | None = None,
    ) -> tuple[str, list[Hit]] | tuple[None, None]:
        sp = split_of(did)
        targets = [self.chunks[cid] for cid in target_cids if cid in self.chunks]
        if not targets:
            return None, None
        t_orders = {c.order for c in targets}
        is_prose_q = all("<table" not in c.text for c in targets)
        prefer_prose = is_prose_q and (
            int(hashlib.sha1(f"prose:{seed}".encode()).hexdigest()[:4], 16) % 2 == 0
        )
        sibs = sorted(
            [c for c in self.by_doc[did] if c.id not in target_cids],
            key=lambda c: min(abs(c.order - o) for o in t_orders),
        )
        prose_sibs = [c for c in sibs if "<table" not in c.text]
        kept = prose_sibs[:2] if prefer_prose and len(prose_sibs) >= 2 else sibs[:2]
        other_docs = sorted(
            [d for d in {c.document_id for c in self.by_split[sp]} if d != did],
            key=lambda d: hashlib.sha1(f"{seed}:{d}".encode()).hexdigest(),
        )
        distractors: list[Chunk] = []
        for od in other_docs:
            if not self.by_doc[od]:
                continue
            p_chunks = [c for c in self.by_doc[od] if "<table" not in c.text]
            distractors.append(p_chunks[0] if prefer_prose and p_chunks else self.by_doc[od][0])

        j = int(hashlib.sha1(str(seed).encode()).hexdigest()[:4], 16) % 100
        raw = targets + kept + distractors
        if 50 <= j < 80:
            raw = kept[:1] + targets + kept[1:] + distractors
        elif j >= 80:
            raw = distractors[:2] + targets + kept + distractors[2:]

        h_hits = int(hashlib.sha1(f"hits:{seed}".encode()).hexdigest()[:4], 16) % 100
        win_hits, max_hit_chars = (6 if h_hits < 45 else 8), (1500 if prior else 3200)
        seen: set[str] = set()
        ordered = [c for c in raw if not (c.id in seen or seen.add(c.id))][:win_hits]
        if overrides:
            ordered = [
                Chunk(
                    id=c.id,
                    document_id=c.document_id,
                    text=overrides.get(c.id, c.text),
                    page_from=c.page_from,
                    page_to=c.page_to,
                    order=c.order,
                )
                for c in ordered
            ]
        hits = [Hit(chunk=c, score=1.0 - 0.05 * i) for i, c in enumerate(ordered)]
        selection = select_hits(
            hits, max_hits=win_hits, max_hit_chars=max_hit_chars, max_chars=24000
        )
        shown, sel = selection.text, list(selection.hits)
        return (
            (shown, sel)
            if all(cid in {h.chunk.id for h in sel} for cid in target_cids)
            else (None, None)
        )

    def is_valid_q(self, q: str) -> bool:
        return bool(q and q.lower() not in self.banned_queries and q not in self.seen_queries)


def get_prior(qid: str, did: str, var: str) -> PriorAttempt | None:
    h = int(hashlib.sha1(f"prior:{qid}".encode()).hexdigest()[:4], 16) % 100
    if h >= (35 if var == "refusal" else 10):
        return None
    idx = int(hashlib.sha1(did.encode()).hexdigest()[:4], 16) % len(pv8.REFUSALS)
    return PriorAttempt(refusal_text=pv8.REFUSALS[idx])


def make_row(
    qid: str,
    q: str,
    ref: str,
    text: str,
    cits: list[str],
    hits: list[Hit],
    shown: str,
    did: str,
    src: str,
    var: str,
    prior: PriorAttempt | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    prompt = user_message(q, shown, prior=prior)
    meta = {
        "id": qid,
        "document_id": did,
        "variant": var,
        "source": src,
        "split": split_of(did),
        "window_chars": len(prompt),
        "fragments": len({h.chunk.id for h in hits}),
        **(extra or {}),
    }
    return {
        "id": qid,
        "messages": [
            {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "target": {"text": text, "refused": (var == "refusal"), "citations": cits},
        "meta": meta,
        "question": q,
        "reference": ref,
    }


def collect_cell_rows(corp: Corpus, caps: dict[str, int]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    by_sp: dict[str, int] = collections.defaultdict(int)
    by_doc_c: dict[str, int] = collections.defaultdict(int)
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        for ns in NAMESPACES:
            cur.execute(
                "SELECT document_id, table_id, block_id, n_rows, n_cols "
                "FROM metal_chunks_tables WHERE ns = %s",
                (ns,),
            )
            for did, tid, bid, nr, nc in cur.fetchall():
                sp = split_of(did)
                if (
                    by_sp[sp] >= caps.get(sp, 0)
                    or by_doc_c[did] >= MAX_CELL_PER_DOC
                    or did[:8].lower() in corp.banned_slugs
                    or not (cid := corp.by_block.get(bid))
                    or not nr
                    or not nc
                ):
                    continue
                cur.execute(
                    "SELECT row_no, col_no, rowspan, colspan, header, text FROM metal_chunks_cells "
                    "WHERE ns = %s AND document_id = %s AND table_id = %s",
                    (ns, did, tid),
                )
                c_rows = [
                    tc.Cell(r, c, rs, cs, h, t or "") for r, c, rs, cs, h, t in cur.fetchall()
                ]
                if not c_rows:
                    continue
                for item in tc.unique_label_rows(c_rows, nr, nc):
                    if by_sp[sp] >= caps.get(sp, 0) or by_doc_c[did] >= MAX_CELL_PER_DOC:
                        break
                    if (
                        not (3 <= len(item.label) <= 90)
                        or not DIGITS.search(item.value)
                        or not item.path
                        or not all(WORDY.search(p) for p in item.path)
                    ):
                        continue
                    quoted = ", ".join(f"«{p}»" for p in item.path)
                    t_idx = (
                        int(hashlib.sha1(f"{did}:{tid}:{item.label}".encode()).hexdigest()[:4], 16)
                        % 8
                    )
                    q = TEMPLATES[t_idx].format(label=item.label, quoted=quoted)
                    if not corp.is_valid_q(q):
                        continue
                    qid = f"p10-cell-{hashlib.sha1(q.encode()).hexdigest()[:10]}"
                    prior = get_prior(qid, did, "positive")
                    overrides = None
                    if (
                        int(hashlib.sha1(f"md:{qid}".encode()).hexdigest()[:4], 16) % 4 == 0
                        and cid in corp.chunks
                    ):
                        md_table = tc.render(c_rows, nr, nc)
                        sub_txt, how = cv2.substitute(corp.chunks[cid].text, [md_table])
                        if how in ("exact", "normalised"):
                            overrides = {cid: sub_txt}
                    shown, hits = corp.build_window(
                        [cid], did, qid, prior=prior, overrides=overrides
                    )
                    if not shown or not hits:
                        continue
                    path_str = " / ".join(item.path)
                    ans_forms = (
                        f"{item.label}, {path_str}: {item.value} [{cid}].",
                        f"По позиции «{item.label}» ({path_str}) значение {item.value} [{cid}].",
                        f"Строка «{item.label}» ({path_str}) равна {item.value} [{cid}].",
                        f"Согласно таблице, «{item.label}» ({path_str}): {item.value} [{cid}].",
                    )
                    target_text = ans_forms[t_idx % 4]
                    for y in YEAR_RE.findall(q):
                        if y in shown and y not in target_text:
                            target_text = f"По данным за {y} год: {target_text}"
                            break
                    f_win = ms.THOUSANDS.sub("", ms.fold(shown))
                    if (
                        len(WORDY.findall(target_text)) < 6
                        or shown.count(item.value) != 1
                        or not all(ms.fold(str(p)) in f_win for p in (*item.path, item.label))
                        or extract_numbers(target_text) - extract_numbers(shown)
                    ):
                        continue
                    rows.append(
                        make_row(
                            qid,
                            q,
                            f"{item.value} — {item.label}",
                            target_text,
                            [cid],
                            hits,
                            shown,
                            did,
                            "cell",
                            "positive",
                            prior=prior,
                            extra={"table_id": tid, "path": list(item.path), "chunk_id": cid},
                        )
                    )
                    corp.seen_queries.add(q)
                    by_sp[sp] += 1
                    by_doc_c[did] += 1
    return rows


def collect_prose_rows(corp: Corpus) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    v9 = pathlib.Path("/tmp/plain-v9-all.jsonl")
    if v9.is_file():
        for line in v9.read_text().splitlines():
            r = json.loads(line) if line.strip() else {}
            if r.get("meta", {}).get("source") in ("teacher", "legacy-v1") and not r.get(
                "target", {}
            ).get("refused"):
                candidates.append(r)

    hf_pattern = os.path.expanduser(
        "~/.cache/huggingface/hub/datasets--p4ulbr4dl3y--ocrrag-plain-data-source/**/"
        "dataset/plain-v2-trl-v7raw/*.jsonl"
    )
    for hp in glob.glob(hf_pattern, recursive=True):
        with open(hp, encoding="utf-8") as f:
            for line in f:
                item = json.loads(line) if line.strip() else {}
                if item.get("meta", {}).get("variant") != "positive":
                    continue
                asst = next(
                    (
                        m["content"]
                        for m in item.get("completion", [])
                        if m.get("role") == "assistant"
                    ),
                    "",
                )
                ans = json.loads(asst).get("answer", "") if asst.startswith("{") else asst
                if not (cids := CHUNK_ID_RE.findall(ans)):
                    continue
                u = next(
                    (m["content"] for m in item.get("prompt", []) if m.get("role") == "user"), ""
                )
                candidates.append(
                    {
                        "question": u.split("Уже найденные", 1)[0].replace("Вопрос:", "").strip(),
                        "reference": item.get("meta", {}).get("reference", ""),
                        "target": {"text": ans, "refused": False, "citations": cids},
                        "meta": {
                            "document_id": item.get("meta", {}).get("document_id", ""),
                            "source": "teacher-v7",
                        },
                    }
                )

    for item in candidates:
        did = item["meta"].get("document_id", "")
        if did[:8].lower() in corp.banned_slugs:
            continue
        q = fold(item.get("question", ""))
        if not corp.is_valid_q(q):
            continue
        cits = [c for c in item["target"].get("citations", []) if c in corp.chunks]
        ans_text = item["target"]["text"]
        if (
            not cits
            or len(cits) > 2
            or not (6 <= len(ans_text.split()) <= 45)
            or any(p in ans_text.lower() for p in DENIALS)
        ):
            continue
        qid = f"p10-prose-{hashlib.sha1(q.encode()).hexdigest()[:10]}"
        prior = get_prior(qid, did, "positive")
        shown, hits = corp.build_window(cits, did, qid, prior=prior)
        if not shown or not hits:
            continue
        for y in YEAR_RE.findall(q):
            if y in shown and y not in ans_text:
                ans_text = f"По данным за {y} год: {ans_text}"
                break
        ref = fold(item.get("reference", ""))
        if (
            not (6 <= len(ans_text.split()) <= 50)
            or any(p in ans_text.lower() for p in DENIALS)
            or not ms.fact_readable(shown, ref)
            or (extract_numbers(ans_text) - extract_numbers(shown))
        ):
            continue
        rows.append(
            make_row(
                qid,
                q,
                ref,
                ans_text,
                cits,
                hits,
                shown,
                did,
                item["meta"].get("source", "teacher"),
                "positive",
                prior=prior,
            )
        )
        corp.seen_queries.add(q)
    return rows


def collect_near_miss_refusals(corp: Corpus, caps: dict[str, int]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    by_sp: dict[str, int] = collections.defaultdict(int)
    by_doc_nm: dict[str, int] = collections.defaultdict(int)
    tbl_chunks = sorted(
        [c for c in corp.chunks.values() if "<table" in c.text and c.document_id in corp.by_doc],
        key=lambda c: hashlib.sha1(c.id.encode()).hexdigest(),
    )
    all_foreign = [label for did, lbs in corp.labels_by_doc.items() for label in lbs]

    for c in tbl_chunks:
        did = c.document_id
        sp = split_of(did)
        if by_sp[sp] >= caps.get(sp, 0) or by_doc_nm[did] >= MAX_NEAR_MISS_PER_DOC:
            continue
        labels = re.findall(r"<td>([А-Яа-яЁё\s]{4,35})</td>", c.text)
        if not labels or len(label := fold(labels[0])) < 4:
            continue

        h_nm = int(hashlib.sha1(f"nm:{c.id}".encode()).hexdigest()[:4], 16) % 100
        if h_nm < 55:
            for yr in ABSENT_YEARS:
                qid = f"p10-nm-yr-{c.id[:6]}-{yr}"
                prior = get_prior(qid, did, "refusal")
                shown, hits = corp.build_window([c.id], did, qid, prior=prior)
                if not shown or not hits or str(yr) in shown:
                    continue
                q = f"Какое значение указано в строке «{label}» за {yr} год?"
                if not corp.is_valid_q(q):
                    continue
                ref_text = f"данные за {yr} год по строке {label}"
                h_idx = int(hashlib.sha1(f"{did}:{yr}".encode()).hexdigest()[:4], 16) % len(
                    pv8.REFUSALS
                )
                rows.append(
                    make_row(
                        qid,
                        q,
                        ref_text,
                        pv8.REFUSALS[h_idx],
                        [],
                        hits,
                        shown,
                        did,
                        "cell-near-miss",
                        "refusal",
                        prior=prior,
                        extra={"chunk_id": c.id},
                    )
                )
                corp.seen_queries.add(q)
                by_sp[sp] += 1
                by_doc_nm[did] += 1
                break
        else:
            other_labels = [
                lbl
                for od, lbs in corp.labels_by_doc.items()
                if od != did
                for lbl in lbs
                if lbl != label and len(lbl) >= 4
            ] or all_foreign
            if not other_labels:
                continue
            f_idx = int(hashlib.sha1(f"flab:{c.id}".encode()).hexdigest()[:4], 16) % len(
                other_labels
            )
            other_label = other_labels[f_idx]
            qid = f"p10-nm-row-{c.id[:6]}-{hashlib.sha1(other_label.encode()).hexdigest()[:6]}"
            prior = get_prior(qid, did, "refusal")
            shown, hits = corp.build_window([c.id], did, qid, prior=prior)
            if not shown or not hits or fold(other_label).lower() in fold(shown).lower():
                continue
            cols = [
                fold(col)
                for col in re.findall(r"<th>([А-Яа-яЁё\s]{4,30})</th>", c.text)
                if len(fold(col)) >= 4
            ]
            col_quoted = f"«{cols[0]}»" if cols else "«Отчётный период»"
            q = f"Какое значение указано в строке «{other_label}» по показателю {col_quoted}?"
            if not corp.is_valid_q(q):
                continue
            ref_text = f"данные по строке {other_label} показатель {col_quoted}"
            h_idx = int(hashlib.sha1(f"{did}:{other_label}".encode()).hexdigest()[:4], 16) % len(
                pv8.REFUSALS
            )
            rows.append(
                make_row(
                    qid,
                    q,
                    ref_text,
                    pv8.REFUSALS[h_idx],
                    [],
                    hits,
                    shown,
                    did,
                    "cell-near-miss",
                    "refusal",
                    prior=prior,
                    extra={"chunk_id": c.id},
                )
            )
            corp.seen_queries.add(q)
            by_sp[sp] += 1
            by_doc_nm[did] += 1
    return rows


def collect_cross_doc_refusals(corp: Corpus, caps: dict[str, int]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    by_sp: dict[str, int] = collections.defaultdict(int)
    v9 = pathlib.Path("/tmp/plain-v9-all.jsonl")
    if not v9.is_file():
        return rows
    candidates = [
        (did, q, ref)
        for line in v9.read_text().splitlines()
        if (r := json.loads(line) if line.strip() else {})
        and (did := r.get("meta", {}).get("document_id", ""))[:8].lower() not in corp.banned_slugs
        and (q := fold(r.get("question", "")))
        and (ref := fold(r.get("reference", "")))
    ]
    candidates.sort(key=lambda x: hashlib.sha1(f"absent:{x[1]}".encode()).hexdigest())

    for did, q, ref in candidates:
        sp = split_of(did)
        if by_sp[sp] >= caps.get(sp, 0) or not corp.is_valid_q(q):
            continue
        other_docs = sorted(
            [d for d in {c.document_id for c in corp.by_split[sp]} if d != did],
            key=lambda d: hashlib.sha1(f"{q}:{d}".encode()).hexdigest(),
        )
        qid = f"p10-cd-{hashlib.sha1(q.encode()).hexdigest()[:10]}"
        prior = get_prior(qid, did, "refusal")
        h_hits = int(hashlib.sha1(f"hits:{qid}".encode()).hexdigest()[:4], 16) % 100
        win_hits, max_hit_chars = (6 if h_hits < 45 else 8), (1500 if prior else 3200)
        distractors = [corp.by_doc[od][0] for od in other_docs if corp.by_doc[od]][:win_hits]
        if len(distractors) < 3:
            continue
        hits = [Hit(chunk=c, score=1.0 - 0.05 * i) for i, c in enumerate(distractors)]
        selection = select_hits(
            hits, max_hits=win_hits, max_hit_chars=max_hit_chars, max_chars=24000
        )
        shown, selected = selection.text, list(selection.hits)
        norm_ref = refusal_audit.normalise(ref)
        if (
            ms.fact_readable(shown, ref)
            or (len(norm_ref.split()) >= 4 and norm_ref in refusal_audit.normalise(q))
            or (len(norm_ref.split()) >= 4 and norm_ref in refusal_audit.normalise(shown))
        ):
            continue
        h_idx = int(hashlib.sha1(qid.encode()).hexdigest()[:4], 16) % len(pv8.REFUSALS)
        rows.append(
            make_row(
                qid,
                q,
                ref,
                pv8.REFUSALS[h_idx],
                [],
                selected,
                shown,
                did,
                "absent-doc",
                "refusal",
                prior=prior,
            )
        )
        corp.seen_queries.add(q)
        by_sp[sp] += 1
    return rows


def build_dataset(out_dir: pathlib.Path, trl_dir: pathlib.Path | None = None) -> dict[str, Any]:
    corp = Corpus()
    cells = collect_cell_rows(corp, caps={"train": 800, "val": 80, "test": 80})
    prose = collect_prose_rows(corp)
    near_miss = collect_near_miss_refusals(corp, caps={"train": 450, "val": 40, "test": 65})
    cross_doc = collect_cross_doc_refusals(corp, caps={"train": 550, "val": 40, "test": 65})
    all_rows = cells + prose + near_miss + cross_doc

    by_s: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for r in all_rows:
        by_s[r["meta"]["split"]].append(r)

    out_dir.mkdir(parents=True, exist_ok=True)
    if trl_dir:
        trl_dir.mkdir(parents=True, exist_ok=True)
    for sp in ("train", "val", "test"):
        sp_rows = sorted(by_s[sp], key=lambda r: (r["meta"]["source"], r["id"]))
        (out_dir / f"{sp}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in sp_rows) + "\n"
        )
        if trl_dir:
            lines = [
                json.dumps(
                    {
                        "prompt": r["messages"][:2],
                        "completion": [{"role": "assistant", "content": r["target"]["text"]}],
                        "chat_template_kwargs": {"enable_thinking": False},
                        "meta": r["meta"],
                        "id": r["id"],
                    },
                    ensure_ascii=False,
                )
                for r in sp_rows
            ]
            (trl_dir / f"{sp}.jsonl").write_text("\n".join(lines) + "\n")
            if sp == "val":
                (out_dir / "val-trl.jsonl").write_text("\n".join(lines) + "\n")

    sidecar = [
        {
            "id": r["id"],
            "source": r["meta"]["source"],
            "variant": r["meta"]["variant"],
            "split": r["meta"]["split"],
        }
        for r in all_rows
    ]
    (out_dir / "mix.jsonl").write_text(
        "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in sidecar)
    )

    priors_by_var = collections.Counter(
        r["meta"]["variant"]
        for r in all_rows
        if "Ответ предыдущей попытки" in r["messages"][1]["content"]
    )
    tables_md = sum(1 for r in all_rows if "| --- |" in r["messages"][1]["content"])
    tables_html = sum(1 for r in all_rows if "<table" in r["messages"][1]["content"])
    pure_prose = sum(
        1
        for r in all_rows
        if "<table" not in r["messages"][1]["content"]
        and "| --- |" not in r["messages"][1]["content"]
    )
    report = {
        "rows": len(all_rows),
        "splits": {k: len(v) for k, v in by_s.items()},
        "families": dict(collections.Counter(r["meta"]["variant"] for r in all_rows)),
        "sources": dict(collections.Counter(r["meta"]["source"] for r in all_rows)),
        "window_fragments": dict(collections.Counter(r["meta"]["fragments"] for r in all_rows)),
        "windows": {
            "tables_html": tables_html,
            "tables_md": tables_md,
            "pure_prose": pure_prose,
            "pure_prose_pct": round(100.0 * pure_prose / max(1, len(all_rows)), 1),
        },
        "priors_total": sum(priors_by_var.values()),
        "priors_by_variant": dict(priors_by_var),
    }
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=pathlib.Path, default=pathlib.Path("/tmp/plain-v10"))
    parser.add_argument("--trl-out", type=pathlib.Path, default=pathlib.Path("/tmp/plain-v10-trl"))
    args = parser.parse_args(argv)
    print(json.dumps(build_dataset(args.out, args.trl_out), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
