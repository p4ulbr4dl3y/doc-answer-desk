"""Live integration test: a real OpenAI-compatible chat server.

Skipped unless `OCRRAG_LLM_URL` is set, so `make test` stays offline. Point it at anything
that serves `/v1/chat/completions`, for example a local `llama-server`.

Run: `OCRRAG_LLM_URL=http://127.0.0.1:8091 OCRRAG_LLM_MODEL=<model> \
    uv run pytest -q -m integration packages/plugin-contextualizer-llm -s`
"""

from __future__ import annotations

import os

import pytest
from ocrrag_core import Block, Chunk, Document, Page
from ocrrag_core.conformance import check_contextualizer
from ocrrag_plugin_contextualizer_llm import ContextualizerSettings, LlmContextualizer

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("OCRRAG_LLM_URL"), reason="OCRRAG_LLM_URL is not set"),
]

URL = os.environ.get("OCRRAG_LLM_URL", "")
MODEL = os.environ.get("OCRRAG_LLM_MODEL", "Qwen2.5-7B-Instruct")

PAGES = (
    "Договор аренды нежилого помещения номер 42. Арендодатель: ООО Ромашка. "
    "Арендатор: ИП Иванов. Срок аренды - с 1 января по 31 декабря 2026 года.",
    "Арендная плата составляет 120 000 рублей в месяц и вносится не позднее пятого "
    "числа текущего месяца.",
    "За просрочку платежа начисляется штраф 500 рублей за каждый день просрочки. "
    "Обеспечительный платёж возвращается в течение десяти дней после расторжения.",
)

DOC = Document(
    id="doc-1",
    source="аренда.pdf",
    content_hash="live",
    pages=tuple(
        Page(index=index, blocks=(Block(id=f"b{index}", text=text),))
        for index, text in enumerate(PAGES)
    ),
)

CHUNKS = [
    Chunk(
        id=f"doc-1:{index}",
        document_id="doc-1",
        text=text,
        order=index,
        page_from=index,
        page_to=index,
    )
    for index, text in enumerate(PAGES)
]


async def build(tmp_path) -> LlmContextualizer:
    plugin = LlmContextualizer()
    settings = ContextualizerSettings(
        base_url=URL,
        model=MODEL,
        cache_path=str(tmp_path / "context.sqlite"),
        timeout_s=180.0,
    )
    await plugin.setup(settings, {})
    return plugin


async def test_live_contextualizer(tmp_path):
    async def fresh() -> LlmContextualizer:
        return await build(tmp_path)

    plugin = await build(tmp_path)
    try:
        await check_contextualizer(plugin, DOC, fresh=fresh)
        out = await plugin.contextualize(DOC, CHUNKS)
    finally:
        await plugin.aclose()

    assert len(out) == len(CHUNKS)
    for before, after in zip(CHUNKS, out, strict=True):
        assert after.text.endswith(before.text), f"text was rewritten: {before.id}"
        prefix = after.text.removesuffix(before.text).strip()
        assert prefix, f"no context generated for {before.id}"
