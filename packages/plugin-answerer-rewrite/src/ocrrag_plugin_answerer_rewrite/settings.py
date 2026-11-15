"""Settings for the query-rewriting answerer plugin. Frozen, closed, no env reads."""

from __future__ import annotations

from typing import Any, Final

from ocrrag_core import Spec
from ocrrag_lib_answer import JSON_INSTRUCTION, default_system_prompt, json_schema_body
from pydantic import Field, model_validator

DEFAULT_REWRITE_PROMPT = (
    "Ты готовишь поисковые запросы по корпусу официальных документов. "
    "Из вопроса сформируй JSON с двумя ракурсами поиска:\n"
    '- "focus": ключевые слова и дословные сущности (номера, даты, коды, суммы, аббревиатуры) '
    "без вопросительных слов.\n"
    '- "hyde": утвердительное предложение-ответ (как данный факт записан в самом документе).\n\n'
    "Сохраняй дословно номера, коды, даты, суммы, названия и аббревиатуры: "
    '"No 1/26", "код строки 29", "выдел 5 квартал 69". '
    "Это то, чем строки отличаются друг от друга.\n"
    "- Остальные слова меняй: синоним, термин документа, более общая формулировка.\n"
    "- Пиши на языке вопроса.\n\n"
    "Формат вывода строго JSON:\n"
    '{"focus": "...", "hyde": "..."}\n\n'
    "Если сказано, что прошлый поиск отказал:\n"
    "- ищи другие документы, страницы и строки, а не пересказывай вопрос;\n"
    "- не повторяй запросы и фрагменты, которые уже показаны."
)

DUAL_REWRITE_SCHEMA: Final[dict[str, Any]] = {
    "type": "json_schema",
    "json_schema": {
        "name": "dual_queries",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "focus": {"type": "string"},
                "hyde": {"type": "string"},
            },
            "required": ["focus", "hyde"],
            "additionalProperties": False,
        },
    },
}

# The example carries the rule the old one broke: it keeps `код строки 29`, because in this
# corpus the row code is what separates the wanted cell from its neighbours. The five-word
# ceiling that used to sit in the prompt dropped exactly that token, and the numbers below
# are the ones the answerer then took from the adjacent row.
DEFAULT_REWRITE_FEW_SHOT: tuple[tuple[str, str], ...] = (
    (
        "Вопрос: Сколько тысяч рублей планом на 2014 год предусмотрено на эксплуатацию "
        "средств телекоммуникаций (код строки 29)?",
        '{"focus": "план 2014 код строки 29 телекоммуникации эксплуатация", '
        '"hyde": "На эксплуатацию средств телекоммуникаций код строки 29 планом предусмотрено"}',
    ),
)


def served_system_prompt(settings: RewriteSettings) -> str:
    prompt = settings.system_prompt or default_system_prompt(settings.json_verdict)
    if settings.json_verdict:
        return prompt + JSON_INSTRUCTION
    return prompt


class RewriteSettings(Spec):
    """Configuration for RewriteAnswerer."""

    base_url: str = "http://127.0.0.1:8081"
    model: str = ""
    api_key: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)

    json_verdict: bool = False
    json_schema: bool = False

    rewrite_base_url: str | None = None
    rewrite_model: str | None = None
    rewrite_prompt: str = DEFAULT_REWRITE_PROMPT
    # The example is data a caller may own: the strategy it demonstrates depends on the corpus,
    # and a pinned tuple in code made "zero-shot versus one-shot" uncomparable without a patch.
    few_shot: tuple[tuple[str, str], ...] = DEFAULT_REWRITE_FEW_SHOT
    rewrite_json_schema: bool = True
    system_prompt: str = ""

    num_queries: int = Field(default=3, ge=1, le=5)
    min_score: float = Field(default=0.0, ge=0.0)

    # Card recommendation for non-thinking mode. `0.0` is greedy decoding, which the Qwen3
    # card warns against (degradation and endless repetitions); a spec that says nothing
    # gets the value the model was published with, not the cheapest one.
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1024, ge=1)
    max_hits: int = Field(default=8, ge=1)
    max_hit_chars: int = Field(default=3200, ge=100)
    max_context_chars: int = Field(default=12000, ge=500)
    # Same fail-closed default as `plain`: production answers one question without
    # history, so a spec that says nothing gets `0` instead of silently widening the
    # prompt. Labs that rewrite follow-ups pass a budget explicitly.
    max_history_tokens: int = Field(default=0, ge=0)

    timeout_s: float = Field(default=30.0, gt=0)
    retry_attempts: int = Field(default=2, ge=0)
    retry_backoff_s: float = Field(default=0.5, ge=0)
    turn_budget_s: float = Field(default=60.0, gt=0)

    trace_meta: dict[str, Any] = Field(default_factory=dict)

    @property
    def response_format(self) -> dict[str, Any]:
        if not (self.json_verdict and self.json_schema):
            return {}
        if "response_format" in self.extra_body:
            return {}
        return {"response_format": json_schema_body()}

    @property
    def rewrite_response_format(self) -> dict[str, Any]:
        if not self.rewrite_json_schema:
            return {}
        if "response_format" in self.extra_body:
            return {}
        return {"response_format": DUAL_REWRITE_SCHEMA}

    @model_validator(mode="after")
    def _headers_are_single_line(self) -> RewriteSettings:
        for name, value in self.headers.items():
            if "\r" in name or "\n" in name or "\r" in value or "\n" in value:
                raise ValueError(f"header {name!r} must not contain line breaks")
        return self
