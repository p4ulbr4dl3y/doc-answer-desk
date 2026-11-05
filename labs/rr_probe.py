"""Measure the rerankers the way the collection uses them, not the way a sweep does.

A fixed payload is served from llama.cpp's prompt cache and makes any layout look fast; a
dummy short query hides the real cost too. This probe streams *unseen* corpus chunks, one
batch per request, and reports documents per second for a given url (the splitter or one
instance) at a given concurrency.

    .venv/bin/python labs/rr_probe.py --url http://127.0.0.1:8097 --conc 12 --seconds 20
"""

from __future__ import annotations

import argparse
import json
import threading
import time
import urllib.request

import psycopg

NS = "distill-ocr_uocr2-q4km-ru-20261028_giga_1024_2021b1ed"
DSN = "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag"


def documents(limit: int) -> list[str]:
    with psycopg.connect(DSN) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT text FROM eval_chunks WHERE ns=%s ORDER BY chunk_id LIMIT %s", (NS, limit)
        )
        return [row[0] for row in cursor.fetchall()]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", action="append", required=True)
    parser.add_argument("--conc", type=int, default=12)
    parser.add_argument("--seconds", type=float, default=20.0)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--docs", type=int, default=600)
    args = parser.parse_args()

    texts = documents(args.docs)
    lock = threading.Lock()
    cursor = [0]
    done = [0]
    errors = [0]
    lengths = []
    stop = time.monotonic() + args.seconds

    def take(count: int) -> list[str] | None:
        with lock:
            start = cursor[0]
            if start + count > len(texts):
                return None
            cursor[0] = start + count
            return texts[start : start + count]

    def worker(url: str) -> None:
        while time.monotonic() < stop:
            batch = take(args.batch)
            if batch is None:
                return
            body = {"query": f"вопрос {time.monotonic()}", "documents": batch}
            request = urllib.request.Request(
                f"{url}/rerank",
                data=json.dumps(body, ensure_ascii=False).encode(),
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(request, timeout=900) as response:
                    response.read()
                with lock:
                    done[0] += len(batch)
                    lengths.append(sum(len(text) for text in batch) // len(batch))
            except Exception:
                with lock:
                    errors[0] += 1

    threads = []
    for index in range(args.conc):
        url = args.url[index % len(args.url)]
        thread = threading.Thread(target=worker, args=(url,))
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join()
    rate = done[0] / args.seconds
    mean = sum(lengths) // max(1, len(lengths))
    print(
        f"{' '.join(args.url)} conc {args.conc}: docs/s {rate:.2f} "
        f"errors {errors[0]} mean doc chars {mean} docs used {cursor[0]}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
