"""Ask three questions of one table chunk: do they name three different cells?

Why this exists. The corpus is spent: 2326 of the 2330 chunks in the working band already have a
paid question, one per chunk, and `pick_chunks` drops any chunk that appears in `exclude` - so a
second question on a chunk is impossible by construction, not by policy. The only way to buy more
data without new documents is to ask more than one question per chunk, and that idea rests on an
unmeasured assumption: that the second question names a *different* row and column of the table
rather than the same cell in other words.

The assumption is not free. `Builder.question()` starts at temperature 0.0, so a second call with
an identical request replays the same bytes: the second question would be a copy of the first, and
more questions would buy duplicates at $0.00123 each.

So the probe asks the same chunk three times, each time with the questions already asked listed and
the instruction not to repeat them, and reports whether the answers are distinct. The answer is the
checkable part: the teacher returns the exact string the fact lives in, so three different answers
are three different facts. Nothing here is a judgment call.

Usage:
    uv run python labs/question_multi_probe.py --chunks 20 --questions 3

Exit codes: 0 wrote the report, 1 nothing to ask.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import pathlib
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import sft_build
import sft_rig
from facts import numbers
from ocrrag_core import load_spec
from ocrrag_core.pipeline import Pipeline

OUT_DIR = pathlib.Path.home() / ".cache/ocrrag/sft/question-multi"

NO_REPEAT = """
По этому фрагменту уже заданы вопросы:
{prior}

Придумай ДРУГОЙ вопрос: он должен спрашивать про другое место фрагмента - другую строку или
другой столбец таблицы, - а не пересказывать уже заданное. Если все очевидные факты исчерпаны,
верни {{"question": "", "answer": ""}}.
"""


async def ask(builder: Any, chunk: dict[str, Any], prior: list[dict[str, str]]) -> dict[str, str]:
    prompt = sft_build.TABLE_QUESTION_PROMPT
    if prior:
        listed = "\n".join(f"- {p['question']} (ответ: {p['answer'][:60]})" for p in prior)
        prompt += NO_REPEAT.format(prior=listed)
    messages = [{"role": "user", "content": f"{prompt}\n\nФрагмент:\n{chunk['text']}"}]
    # The same three-step retry as the builder: a reply without JSON is retried with a different
    # request, because the cache would otherwise replay the same broken bytes.
    for temperature, max_tokens in ((0.0, 400), (0.4, 500), (0.8, 600)):
        reply = await builder.teacher.complete(
            messages, max_tokens=max_tokens, temperature=temperature
        )
        try:
            made = sft_build.extract_json(reply.content)
        except (ValueError, json.JSONDecodeError):
            continue
        return {
            "question": str(made.get("question") or ""),
            "answer": str(made.get("answer") or ""),
        }
    return {"question": "", "answer": ""}


def describe(answers: list[str]) -> tuple[int, set[str]]:
    """How many distinct facts, by the exact strings and by the numbers inside them."""
    seen: set[str] = set()
    union: set[str] = set()
    for text in answers:
        if not text.strip():
            continue
        seen.add(" ".join(text.lower().split()))
        union |= numbers(text)
    return len(seen), union


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="question_multi_probe", description=__doc__.splitlines()[0]
    )
    parser.add_argument("--chunks", type=int, default=20)
    parser.add_argument("--questions", type=int, default=3)
    parser.add_argument("--min-chars", type=int, default=1000)
    parser.add_argument("--max-chars", type=int, default=3200)
    parser.add_argument("--out", type=pathlib.Path, default=None)
    parser.add_argument("--concurrency", type=int, default=6)
    args = parser.parse_args(argv)

    chunks = sft_rig.pick_chunks(
        plain=0,
        table=args.chunks,
        per_document=1,
        chars=(args.min_chars, args.max_chars),
    )
    if not chunks:
        print("no table chunks: check the namespace", file=sys.stderr)
        return 1

    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    out = args.out or OUT_DIR / f"{stamp}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)

    spec = load_spec(sft_rig.render_spec())
    with out.open("a") as sink:

        def write(record: dict[str, Any]) -> None:
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
            sink.flush()
            os.fsync(sink.fileno())

        async def run() -> None:
            async with await Pipeline.build(spec, sft_rig.registry()) as pipeline:
                builder = sft_build.Builder(spec, pipeline)
                gate = asyncio.Semaphore(args.concurrency)

                async def one(index: int, chunk: dict[str, Any]) -> None:
                    async with gate:
                        await questions_of(index, chunk)

                async def questions_of(index: int, chunk: dict[str, Any]) -> None:
                    asked: list[dict[str, str]] = []
                    for step in range(args.questions):
                        made = await ask(builder, chunk, asked)
                        if not made["question"]:
                            break
                        asked.append(made)
                        write(
                            {
                                "chunk_id": chunk["chunk_id"],
                                "document_id": chunk["document_id"],
                                "chars": len(chunk["text"]),
                                "step": step,
                                "question": made["question"],
                                "answer": made["answer"],
                            }
                        )
                    distinct, facts = describe([a["answer"] for a in asked])
                    print(
                        f"{index:2d}/{len(chunks)} {chunk['chunk_id'][:12]} "
                        f"вопросов {len(asked)}, разных ответов {distinct}, "
                        f"цифр в ответах {len(facts)}"
                    )
                    if len(asked) < args.questions:
                        print(f"    учитель исчерпал факты после {len(asked)}")

                await asyncio.gather(*(one(i, c) for i, c in enumerate(chunks, 1)))

        asyncio.run(run())

    print(f"written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
