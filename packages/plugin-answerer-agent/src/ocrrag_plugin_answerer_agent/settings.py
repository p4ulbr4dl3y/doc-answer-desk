"""Settings for the agentic answerer plugin. Frozen, closed, no environment reads."""

from __future__ import annotations

from ocrrag_core import Spec

DEFAULT_SYSTEM_PROMPT = """Ты - ассистент по поиску в документах.
Отвечай только по уже показанным фрагментам и результатам инструмента search_documents.
Если фактов не хватает, вызови поиск с другим запросом.
Каждый факт подкрепляй идентификатором чанка в квадратных скобках: [chunk_id].
Не выдумывай chunk_id и не цитируй то, чего нет в результатах поиска.
Если ответа нет в документах, скажи об этом прямо.
"""


class AgentSettings(Spec):
    """Connection to an OpenAI-compatible `/v1/chat/completions` with tool calling.

    `max_steps` bounds the agent loop inside the plugin. The wall-clock deadline is
    enforced by the core around `answer()`, so a slow server still cannot hang `ask()`.
    `search_k` is the default number of chunks per tool call; the model may ask for fewer
    or more, up to the tool schema's limit.
    """

    base_url: str = "http://127.0.0.1:8091"
    model: str = "Qwen2.5-7B-Instruct"
    max_steps: int = 6
    temperature: float = 0.0
    max_tokens: int = 1024
    timeout_s: float = 120.0
    api_key: str = ""
    search_k: int = 8
    max_initial_hits: int = 8
    max_hit_chars: int = 1200
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
