"""Unit tests for MLX server helpers and OCR server request handling."""

from __future__ import annotations

import base64
import io
import sys
from pathlib import Path

import pytest
from PIL import Image

mx = pytest.importorskip("mlx.core")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "labs"))

from mlx_servers import (  # noqa: E402
    ChatCompletionsRequest,
    _make_no_repeat_ngram_processor,
)


def test_no_repeat_ngram_processor_masks_repeated_ngram() -> None:
    proc = _make_no_repeat_ngram_processor(ngram_size=3, window=100)
    # Sequence: 1, 2, 3, 4, 1, 2 -> next token 3 should complete [1, 2, 3] which already exists
    tokens = mx.array([1, 2, 3, 4, 1, 2])
    logits = mx.zeros((1, 10))
    processed = proc(tokens, logits)

    assert float(processed[0, 3]) == -float("inf")
    assert float(processed[0, 4]) == 0.0
    assert float(processed[0, 5]) == 0.0


def test_no_repeat_ngram_processor_noop_for_short_history() -> None:
    proc = _make_no_repeat_ngram_processor(ngram_size=5, window=100)
    tokens = mx.array([1, 2])
    logits = mx.zeros((1, 10))
    processed = proc(tokens, logits)

    assert float(processed[0, 1]) == 0.0
    assert float(processed[0, 2]) == 0.0


def test_no_repeat_ngram_processor_respects_window() -> None:
    proc = _make_no_repeat_ngram_processor(ngram_size=3, window=4)
    # Sequence: [1, 2, 3], then far in the past; window=4 keeps only [4, 5, 1, 2]
    tokens = mx.array([1, 2, 3, 9, 8, 4, 5, 1, 2])
    logits = mx.zeros((1, 10))
    processed = proc(tokens, logits)

    # Within the window [4, 5, 1, 2], prefix (1, 2) never appeared before, so 3 is NOT banned
    assert float(processed[0, 3]) == 0.0


def test_chat_completions_payload_schema() -> None:
    # Simulates what LlamaServerClient sends from ocrrag_plugin_ocr_unlimited
    buf = io.BytesIO()
    Image.new("RGB", (10, 10), color="white").save(buf, format="PNG")
    b64_img = base64.b64encode(buf.getvalue()).decode()

    payload = ChatCompletionsRequest(
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "<PAGE>"},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_img}"}},
                    {"type": "text", "text": "Multi page parsing."},
                ],
            }
        ],
        max_tokens=4096,
        temperature=0.0,
        no_repeat_ngram_size=24,
    )

    assert len(payload.messages) == 1
    assert payload.max_tokens == 4096
    assert payload.no_repeat_ngram_size == 24


def test_score_documents_micro_batching() -> None:
    from mlx_servers import _score_documents

    class FakeTokenizer:
        def _tokenizer(
            self, queries: list[str], documents: list[str], **kwargs: object
        ) -> dict[str, list[list[int]]]:
            return {
                "input_ids": [[1, 2, 3]] * len(documents),
                "attention_mask": [[1, 1, 1]] * len(documents),
            }

    class FakePooler:
        def __init__(self, n: int) -> None:
            self.pooler_output = mx.array([0.5] * n)

    class FakeModel:
        def __call__(self, ids: object, attention_mask: object = None) -> FakePooler:
            shape = getattr(ids, "shape", (1,))
            return FakePooler(shape[0])

    tokenizer = FakeTokenizer()
    model = FakeModel()

    scores = _score_documents(
        model,
        tokenizer,
        mx,
        query="q",
        documents=["d1", "d2", "d3", "d4", "d5"],
        max_length=128,
        batch_size=2,
    )
    assert len(scores) == 5
    assert all(abs(s - 0.5) < 1e-5 for s in scores)
