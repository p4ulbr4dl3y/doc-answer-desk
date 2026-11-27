"""Fair prose CER for PaddleOCR: drop table blocks, keep everything else.

`labs/ocr_quality.py` flattens tables into the page text while the reference `text` field
does not contain them, so its CER is not comparable to the Unlimited block output. This
uses the plugin's own layout blocks and removes `type=table` before scoring prose.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import time
from pathlib import Path

import anyio
from rapidfuzz.distance import Levenshtein

from ocrrag_core import RawDoc
from ocrrag_plugin_ocr_paddle import PaddleOcr, PaddleSettings


def normalize(text: str) -> str:
    text = re.sub(r"```[a-zA-Z]*\n?", "", text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = text.replace("|", " ")
    text = re.sub(r"(\*\*|__|\*|_|`)", "", text)
    return re.sub(r"\s+", " ", text).strip()


def words(text: str) -> list[str]:
    return text.split(" ") if text else []


async def run(args: argparse.Namespace) -> None:
    engine = PaddleOcr()
    await engine.setup(PaddleSettings(layout=True, tables=False), {})
    rows = [
        json.loads(line)
        for line in Path(args.ground_truth).read_text(encoding="utf-8").splitlines()
        if line
    ]
    pages = []
    for row in rows:
        name = f"{row['doc']}-{row['page']}.png"
        path = Path(args.pages) / name
        started = time.monotonic()
        try:
            raw = RawDoc(uri=name, data=path.read_bytes(), media_type="image/png")
            document = await engine.to_document(raw)
            parts = [
                block.text
                for page in document.pages
                for block in page.blocks
                if block.type != "table"
            ]
            text = "\n".join(parts)
            error = None
        except Exception as exc:  # noqa: BLE001 - keep the page in the denominator
            text = ""
            error = f"{type(exc).__name__}: {exc}"[:300]
        reference = normalize(row["text"])
        prose = normalize(text)
        char_edits = Levenshtein.distance(prose, reference)
        ref_words = words(reference)
        word_edits = Levenshtein.distance(words(prose), ref_words)
        compact = re.sub(r"\s+", "", normalize(text)).casefold()
        amounts = [
            a for a in row.get("amounts") or [] if re.sub(r"\s+", "", a).casefold() in compact
        ]
        pages.append(
            {
                "page_id": f"{row['doc']}-{row['page']}",
                "variant": "degraded" if str(row.get("expect_degraded")) == "True" else "clean",
                "cer": round(char_edits / len(reference), 4) if reference else 0.0,
                "wer": round(word_edits / len(ref_words), 4) if ref_words else 0.0,
                "latency_s": round(time.monotonic() - started, 3),
                "ref_chars": len(reference),
                "prose_chars": len(prose),
                "ref_words": len(ref_words),
                "word_edits": word_edits,
                "amounts": {"gold": len(row.get("amounts") or []), "found": len(amounts)},
                "error": error,
            }
        )
        print(
            json.dumps({k: pages[-1][k] for k in ("page_id", "cer", "wer", "latency_s")}),
            flush=True,
        )

    ref_chars = sum(p["ref_chars"] for p in pages)
    body = {
        "engine": "paddle-plugin-prose",
        "settings": {"layout": True, "tables": False, "size": "tiny"},
        "summary": {
            "pages": len(pages),
            "cer": round(sum(p["cer"] * p["ref_chars"] for p in pages) / ref_chars, 4)
            if ref_chars
            else 0.0,
            "cer_mean": round(statistics.fmean(p["cer"] for p in pages), 4),
            "wer": round(
                sum(p["word_edits"] for p in pages) / sum(p["ref_words"] for p in pages), 4
            )
            if sum(p["ref_words"] for p in pages)
            else 0.0,
            "latency_s_mean": round(statistics.fmean(p["latency_s"] for p in pages), 3),
            "errors": sum(bool(p["error"]) for p in pages),
            "amount_recall": round(
                sum(p["amounts"]["found"] for p in pages)
                / sum(p["amounts"]["gold"] for p in pages),
                4,
            )
            if sum(p["amounts"]["gold"] for p in pages)
            else None,
        },
        "pages": pages,
    }
    Path(args.out).write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(body["summary"], ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ground-truth", required=True)
    parser.add_argument("--pages", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    anyio.run(run, args)


if __name__ == "__main__":
    main()
