"""Tests for `LayoutSettings(prepend_context=True)` regulation/section breadcrumbs."""

from __future__ import annotations

from ocrrag_core.ports import PluginDeps
from ocrrag_core.types import Block, ChunkOptions, Document, Page
from ocrrag_plugin_chunker_layout import LayoutChunker, LayoutSettings


async def test_prepend_context_adds_doc_and_section_within_token_budget() -> None:
    doc = Document(
        id="reg1",
        source="Организация проектной деятельности Тех дирекции.docx",
        content_hash="a" * 64,
        title="Организация проектной деятельности Тех дирекции",
        pages=(
            Page(
                index=0,
                ordered=True,
                blocks=(
                    Block(
                        id="b0",
                        type="title",
                        text="Организация проектной деятельности Тех дирекции",
                    ),
                    Block(
                        id="b1",
                        type="title",
                        text="2. Назначение Технического пресейл-специалиста (TPS)",
                    ),
                    Block(
                        id="b2",
                        type="text",
                        text="2.18. Работы по пресейлу со стороны ТехД координирует TPS.",
                    ),
                    Block(
                        id="b3",
                        type="text",
                        text=(
                            "2.19. В сложных сделках назначается ведущий "
                            "пресейл-инженер со стороны дирекции."
                        ),
                    ),
                    Block(
                        id="b4",
                        type="text",
                        text=(
                            "2.20. При необходимости привлекается профильный "
                            "технический эксперт подразделения."
                        ),
                    ),
                ),
            ),
        ),
    )
    chunker = LayoutChunker()
    await chunker.setup(
        LayoutSettings(chars_per_token=2.0, prepend_context=True),
        PluginDeps(),
    )
    opts = ChunkOptions(max_tokens=180, overlap=0, min_tokens=0)
    chunks = await chunker.chunk(doc, opts)

    assert len(chunks) >= 2
    assert any(
        ch.text.startswith(
            "[Документ: Организация проектной деятельности Тех дирекции | "
            "Раздел: 2. Назначение Технического пресейл-специалиста (TPS)]\n"
        )
        for ch in chunks
    )
    for ch in chunks:
        assert ch.attrs["doc_title"] == "Организация проектной деятельности Тех дирекции"
        assert len(ch.text) // 2 <= opts.max_tokens
