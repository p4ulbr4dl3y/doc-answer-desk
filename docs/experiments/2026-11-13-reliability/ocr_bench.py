"""Score an OCR engine on the 9-page canonical corpus, separating prose from tables.

The reference `text` field deliberately omits table content (it lives in `table` and
`amounts`), so feeding the whole HTML table into CER measures the format, not the OCR.
Block types are available in the Unlimited-OCR output; prose blocks are scored as text,
table blocks as cell sets, and amounts/headings as presence checks over the full page.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import re
import statistics
import time
from pathlib import Path

import httpx
from rapidfuzz.distance import Levenshtein

BLOCK_RE = re.compile(
    r"<BLOCK>(?P<kind>[a-zA-Z_]+)(?:<LEVEL\d+>)?\[[^\]]*\]<FORK>(?P<text>.*?)(?=<BLOCK>|\Z)",
    re.DOTALL,
)
ROW_RE = re.compile(r"<tr[^>]*>(?P<row>.*?)</tr>", re.DOTALL | re.IGNORECASE)
CELL_RE = re.compile(r"<t[dh][^>]*>(?P<cell>.*?)</t[dh]>", re.DOTALL | re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")


def strip_markdown(text: str) -> str:
    text = re.sub(r"```[a-zA-Z]*\n?", "", text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = text.replace("|", " ")
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"(\*\*|__|\*|_|`)", "", text)
    return text


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", strip_markdown(text)).strip()


def words(text: str) -> list[str]:
    return text.split(" ") if text else []


def _clean_cell(cell: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", cell))).strip().casefold()


def parse_blocks(raw: str) -> list[tuple[str, str]]:
    return [(m.group("kind").lower(), m.group("text").strip()) for m in BLOCK_RE.finditer(raw)]


def table_cells(text: str) -> list[str]:
    return [
        _clean_cell(cell.group("cell"))
        for row in ROW_RE.finditer(text)
        for cell in CELL_RE.finditer(row.group("row"))
    ]


def multiset_scores(gold: list[str], pred: list[str]) -> dict:
    have: dict[str, int] = {}
    for cell in pred:
        have[cell] = have.get(cell, 0) + 1
    matched = 0
    for cell in gold:
        if have.get(cell, 0) > 0:
            have[cell] -= 1
            matched += 1
    return {
        "gold": len(gold),
        "pred": len(pred),
        "matched": matched,
        "precision": round(matched / len(pred), 4) if pred else 0.0,
        "recall": round(matched / len(gold), 4) if gold else 1.0,
    }


def ocr_raw(base_url: str, image: Path, max_tokens: int = 4096) -> str:
    payload = base64.b64encode(image.read_bytes()).decode()
    body = {
        "model": "unlimited-ocr2",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "<PAGE>"},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{payload}"},
                    },
                    {"type": "text", "text": "Multi page parsing."},
                ],
            }
        ],
        "temperature": 0.0,
        "top_k": 1,
        "max_tokens": max_tokens,
        "cache_prompt": False,
        "skip_special_tokens": False,
        "no_repeat_ngram_size": 24,
        "no_repeat_ngram_window": 1024,
    }
    with httpx.Client(base_url=base_url, timeout=900) as client:
        response = client.post("/v1/chat/completions", json=body)
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]


def score_page(raw: str, row: dict, latency_s: float) -> dict:
    blocks = parse_blocks(raw)
    prose = normalize("\n".join(text for kind, text in blocks if kind != "table"))
    reference = normalize(row["text"])
    char_edits = Levenshtein.distance(prose, reference)
    ref_words = words(reference)
    word_edits = Levenshtein.distance(words(prose), ref_words)
    full = normalize("\n".join(text for _, text in blocks))
    compact = re.sub(r"\s+", "", full).casefold()

    gold_cells = [cell.casefold() for cells in row.get("table") or [] for cell in cells]
    pred_cells = [cell for kind, text in blocks if kind == "table" for cell in table_cells(text)]
    tables = multiset_scores(gold_cells, pred_cells) if gold_cells else None
    amounts = [amount for amount in row.get("amounts") or []]
    found_amounts = [a for a in amounts if re.sub(r"\s+", "", a).casefold() in compact]
    headings = [normalize(h).casefold() for h in row.get("headings") or []]
    found_headings = [h for h in headings if h and h in normalize(full).casefold()]
    return {
        "page_id": row.get("page_id") or f"{row['doc']}-{row['page']}",
        "variant": "degraded" if str(row.get("expect_degraded")) == "True" else "clean",
        "cer": round(char_edits / len(reference), 4) if reference else 0.0,
        "wer": round(word_edits / len(ref_words), 4) if ref_words else 0.0,
        "ned": round(1 - char_edits / max(len(prose), len(reference)), 4)
        if max(len(prose), len(reference))
        else 0.0,
        "latency_s": round(latency_s, 3),
        "ref_chars": len(reference),
        "ref_words": len(ref_words),
        "word_edits": word_edits,
        "prose_chars": len(prose),
        "raw_chars": len(raw),
        "empty": not prose,
        "runaway": len(prose) > 3 * len(reference) and len(prose) > 1000,
        "tables": tables,
        "amounts": {
            "gold": len(amounts),
            "found": len(found_amounts),
            "recall": round(len(found_amounts) / len(amounts), 4) if amounts else 1.0,
        },
        "headings": {
            "gold": len(headings),
            "found": len(found_headings),
            "recall": round(len(found_headings) / len(headings), 4) if headings else 1.0,
        },
    }


def summary(pages: list[dict]) -> dict:
    ref_chars = sum(p["ref_chars"] for p in pages)
    total_word_ref = sum(p["ref_words"] for p in pages)
    total_word_edits = sum(p["word_edits"] for p in pages)
    table_gold = sum((p["tables"] or {}).get("gold", 0) for p in pages)
    table_matched = sum((p["tables"] or {}).get("matched", 0) for p in pages)
    amounts_gold = sum(p["amounts"]["gold"] for p in pages)
    amounts_found = sum(p["amounts"]["found"] for p in pages)
    headings_gold = sum(p["headings"]["gold"] for p in pages)
    headings_found = sum(p["headings"]["found"] for p in pages)
    return {
        "pages": len(pages),
        "cer": round(sum(p["cer"] * p["ref_chars"] for p in pages) / ref_chars, 4)
        if ref_chars
        else 0.0,
        "cer_mean": round(statistics.fmean(p["cer"] for p in pages), 4),
        "wer": round(total_word_edits / total_word_ref, 4) if total_word_ref else 0.0,
        "ned_mean": round(statistics.fmean(p["ned"] for p in pages), 4),
        "empty": sum(p["empty"] for p in pages),
        "runaway": sum(p["runaway"] for p in pages),
        "latency_s_mean": round(statistics.fmean(p["latency_s"] for p in pages), 3),
        "pages_per_min": round(60 / statistics.fmean(p["latency_s"] for p in pages), 2),
        "table_cell_recall": round(table_matched / table_gold, 4) if table_gold else None,
        "table_cells_gold": table_gold,
        "amount_recall": round(amounts_found / amounts_gold, 4) if amounts_gold else None,
        "amounts_gold": amounts_gold,
        "heading_recall": round(headings_found / headings_gold, 4) if headings_gold else None,
        "headings_gold": headings_gold,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ground-truth", required=True)
    parser.add_argument("--pages", required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8097")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in Path(args.ground_truth).read_text(encoding="utf-8").splitlines()
        if line
    ]
    pages = []
    for row in rows:
        name = f"{row['doc']}-{row['page']}.png"
        image = Path(args.pages) / name
        started = time.monotonic()
        try:
            raw = ocr_raw(args.base_url, image)
            error = None
        except Exception as exc:  # noqa: BLE001 - keep the page in the denominator
            raw = ""
            error = f"{type(exc).__name__}: {exc}"[:300]
        page = score_page(raw, row, time.monotonic() - started)
        page["file_name"] = name
        page["error"] = error
        pages.append(page)
        print(json.dumps({k: page[k] for k in ("page_id", "cer", "wer", "latency_s")}), flush=True)

    report = {
        "engine": "unlimited-ocr2",
        "base_url": args.base_url,
        "ground_truth": args.ground_truth,
        "summary": summary(pages),
        "pages": pages,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
