"""HTTP client for the patched `llama-server` that serves Unlimited-OCR-2.

The server is a process the operator runs (Metal/CUDA build with the
`unlimited-ocr2` patch). This module only speaks its OpenAI-compatible API and
translates transport failures into core error types: transient -> retryable,
everything else -> permanent.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import httpx
from ocrrag_core import OcrFailed, TransientError

PROMPT_TAIL = "Multi page parsing."


@dataclass(frozen=True)
class ParseResult:
    text: str
    finish_reason: str


class ParseClient(Protocol):
    """What the engine needs from a client. Fakeable, so tests never need a GPU."""

    async def parse(
        self,
        images: Sequence[bytes],
        *,
        gundam: bool,
        max_tokens: int,
        no_repeat_ngram_size: int = 24,
        no_repeat_ngram_window: int = 1024,
    ) -> ParseResult: ...

    async def aclose(self) -> None: ...


class LlamaServerClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_s: float = 600.0,
        api_key: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._timeout_s = timeout_s
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_s),
            headers=headers,
            transport=transport,
        )

    async def parse(
        self,
        images: Sequence[bytes],
        *,
        gundam: bool,
        max_tokens: int,
        no_repeat_ngram_size: int = 24,
        no_repeat_ngram_window: int = 1024,
    ) -> ParseResult:
        payload: dict[str, object] = {
            "temperature": 0,
            "top_k": 1,
            "max_tokens": max_tokens,
            # Without this the server replays the previous page's KV prefix and the
            # decoder drifts into the neighbouring page.
            "cache_prompt": False,
            "stream": False,
            "messages": [{"role": "user", "content": _content(images)}],
        }
        if no_repeat_ngram_size > 0:
            payload["no_repeat_ngram_size"] = no_repeat_ngram_size
            payload["no_repeat_ngram_window"] = no_repeat_ngram_window
        try:
            response = await self._client.post("/v1/chat/completions", json=payload)
        except httpx.TimeoutException as exc:
            raise TransientError(f"OCR server timed out after {self._timeout_s}s") from exc
        except httpx.TransportError as exc:
            raise TransientError(f"OCR server unreachable: {exc}") from exc

        if response.status_code == 429 or response.status_code >= 500:
            raise TransientError(
                f"OCR server returned {response.status_code}: {response.text[:200]}"
            )
        if response.status_code >= 400:
            raise OcrFailed(
                f"OCR server rejected the request ({response.status_code}): {response.text[:200]}"
            )

        try:
            body = response.json()
            choice = body["choices"][0]
            text = choice["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise OcrFailed(f"OCR server returned an unexpected payload: {exc}") from exc
        if not isinstance(text, str):
            raise OcrFailed("OCR server returned non-string content")
        return ParseResult(text=text, finish_reason=str(choice.get("finish_reason") or "unknown"))

    async def aclose(self) -> None:
        await self._client.aclose()


def _content(images: Sequence[bytes]) -> list[dict[str, object]]:
    """`<PAGE><image>` per page, then the prompt tail. Order is part of the contract."""
    content: list[dict[str, object]] = []
    for image in images:
        content.append({"type": "text", "text": "<PAGE>"})
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": "data:image/png;base64," + base64.b64encode(image).decode()},
            }
        )
    content.append({"type": "text", "text": PROMPT_TAIL})
    return content
