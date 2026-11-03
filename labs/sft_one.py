"""One training example, priced: the cheapest way to see what the builder does.

chunk -> question (teacher) -> the real retrieval window -> the real `plain` answerer,
then the same question against a window built from other documents. Prints token usage
per call, so the price of one sample is measured against provider numbers, not guessed.

    uv run python labs/sft_one.py plain          # a pseudo-random plain chunk
    uv run python labs/sft_one.py table 1be7181f # a named chunk
"""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

import sft_rig
from ocrrag_core import load_spec, pack
from ocrrag_core.pipeline import Pipeline
from ocrrag_lib_llm import ChatClient
from sft_build import QUESTION_PROMPT, extract_json


def client_for(config: dict[str, Any]) -> ChatClient:
    body = {k: v for k, v in (config.get("extra_body") or {}).items() if k != "response_format"}
    return ChatClient(
        config["base_url"],
        model=config["model"],
        api_key=config.get("api_key", ""),
        headers=config.get("headers", {}),
        extra_body=body,
        timeout_s=120.0,
    )


def usage_of(answer: Any) -> Any:
    """The pipeline keeps token counters as strings in `attrs`; rebuild them as usage."""
    attrs = answer.attrs or {}
    return type(
        "Usage",
        (),
        {
            "prompt_tokens": int(attrs.get("prompt_tokens") or 0),
            "completion_tokens": int(attrs.get("completion_tokens") or 0),
        },
    )()


async def main() -> int:
    parser = argparse.ArgumentParser(prog="sft_one", description=__doc__.splitlines()[0])
    parser.add_argument("kind", nargs="?", default="plain", choices=["plain", "table"])
    parser.add_argument("chunk_id", nargs="?", default=None)
    args = parser.parse_args()

    chunk = sft_rig.chunk_row(args.chunk_id, args.kind)
    spec = load_spec(sft_rig.render_spec())
    config = spec.primary_answerer().config
    spend = {"prompt": 0, "completion": 0}
    calls: list[dict[str, Any]] = []

    def meter(name: str, usage: Any) -> None:
        prompt = usage.prompt_tokens if usage else 0
        completion = usage.completion_tokens if usage else 0
        spend["prompt"] += prompt
        spend["completion"] += completion
        calls.append({"call": name, "prompt": prompt, "completion": completion})

    print(
        f"chunk {chunk['chunk_id']} doc={chunk['document_id']} "
        f"pages={chunk['page_from']}-{chunk['page_to']}"
    )

    async with client_for(config) as teacher:
        reply = await teacher.complete(
            [{"role": "user", "content": f"{QUESTION_PROMPT}\n\nФрагмент:\n{chunk['text']}"}],
            max_tokens=400,
        )
    meter("question", reply.usage)
    made = extract_json(reply.content)
    question, reference = made["question"], made["answer"]
    print(f"question: {question}\nreference: {reference}")

    async with await Pipeline.build(spec, sft_rig.registry()) as pipeline:
        hits = await pipeline.retrieve(question, k=spec.options.retrieve.k)
        context = spec.options.answer.context
        window = pack(hits, max_per_document=context.max_per_document, reorder=context.reorder)
        ids = [hit.chunk.id for hit in window]
        rank = ids.index(chunk["chunk_id"]) if chunk["chunk_id"] in ids else "-"
        present = chunk["chunk_id"] in ids
        print(f"window: {len(window)} chunks, source present: {present} at rank {rank}")

        positive = await pipeline.ask(question, hits=window)
        meter("answer-positive", usage_of(positive))
        print(
            f"positive refused={positive.refused} cites={[c.chunk_id for c in positive.citations]}"
        )
        print("  text:", positive.text[:200].replace("\n", " "))

        # Substitution, not a cut: the fact must be absent from every fragment shown.
        substitutes = [
            hit
            for hit in window
            if hit.chunk.document_id != chunk["document_id"]
            and reference.casefold() not in hit.chunk.text.casefold()
        ]
        negative = await pipeline.ask(question, hits=substitutes)
        meter("answer-negative", usage_of(negative))
        print(
            f"negative refused={negative.refused} cites={[c.chunk_id for c in negative.citations]}"
        )
        print("  text:", negative.text[:200].replace("\n", " "))

    print("\nspend per call:", json.dumps(calls, ensure_ascii=False))
    prompt, completion = spend["prompt"], spend["completion"]
    print(f"total tokens: prompt {prompt}, completion {completion}")
    for label, price_in, price_out in (
        ("deepseek-chat list price", 0.27, 1.10),
        ("2x cache-miss worst case", 0.54, 2.20),
    ):
        cost = prompt / 1e6 * price_in + completion / 1e6 * price_out
        print(f"  {label}: ${cost:.6f} per sample -> ${cost * 1000:.2f} per 1000 samples")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
