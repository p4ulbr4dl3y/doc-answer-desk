# ocrrag-plugin-answerer-agent

`Answerer` с tool-calling циклом. Единственный тул - `search_documents` - вызывает
`deps["search"]`, то есть тот же `Pipeline.retrieve`, что и обычный `ask()`:
embedder + store/lexical + RRF + reranker. Второго индекса и второй формулы ранжирования
в плагине нет (ADR-0004). Политика цикла описана в ADR-0010.

```
"ocrrag.answerer" = agent -> ocrrag_plugin_answerer_agent.answerer:AgentAnswerer
```

## Конфиг

| поле | дефолт | смысл |
|---|---|---|
| `base_url` | `http://127.0.0.1:8091` | OpenAI-compatible endpoint; `/v1` в конце можно указывать или нет |
| `model` | `Qwen2.5-7B-Instruct` | имя модели в запросе |
| `headers` | `{}` | дополнительные заголовки (сессия, идентификация клиента); перекрывают `Content-Type` и `Authorization` |
| `extra_body` | `{}` | поля тела вне OpenAI-схемы (`thinking`, `reasoning_effort` и флаги шлюза); обязательные поля запроса перекрывают их |
| `max_steps` | `6` | потолок раундов; после него финальный вызов без тулов |
| `max_tool_calls` | `12` | потолок вызовов тула за ход |
| `max_tool_calls_per_step` | `4` | потолок вызовов тула в одном раунде |
| `max_stalled_steps` | `2` | раундов без новых чанков до форсированного финала; `0` выключает |
| `temperature` | `0.0` | детерминизм |
| `max_tokens` | `1024` | потолок ответа |
| `timeout_s` | `120.0` | HTTP-таймаут одного запроса |
| `api_key` | `""` | Bearer, если сервер его требует |
| `search_k` | `8` | `k` по умолчанию, если модель его не указала |
| `max_initial_hits` | `8` | сколько стартовых `Hit` показать модели |
| `max_initial_chars` | `6000` | обрезка блока стартовых фрагментов |
| `max_hit_chars` | `1200` | обрезка текста одного чанка в тул-результате |
| `max_tool_result_chars` | `6000` | обрезка всего тул-результата |
| `max_history_tokens` | `1500` | бюджет истории при сборке сообщений; `0` выключает историю |
| `context_window` | `32768` | окно модели для оценки контекста |
| `reserve_tokens` | `2048` | запас под ответ и служебные токены |
| `retry_attempts` | `2` | повторов на transient-ошибку (всего попыток `+1`) |
| `retry_backoff_s` | `0.5` | база экспоненциального backoff |
| `repair_truncated` | `true` | один ремонтный вызов при `finish_reason=length` |
| `system_prompt` | встроенный | инструкция про цитаты, повторы и отказ |

## Провайдер

Путь чата выводится из `base_url`: если path заканчивается на `/v1`, плагин зовёт
`/chat/completions`, иначе `/v1/chat/completions`. Поэтому работают и llama.cpp
(`http://127.0.0.1:8091`), и шлюзы вида `https://gateway.example/openai/v1`, и OpenCode Go
(`https://opencode.ai/inference/go/openai`).

Провайдеру с обязательными заголовками они передаются через `headers`; значения
с переводами строк отвергаются на этапе настроек. Пример для OpenCode Go:

```yaml
base_url: "https://opencode.ai/inference/go/openai"
model: "deepseek-v4.1-flash"
api_key: "..."            # лучше через секрет-конфиг, не в git
headers:
  User-Agent: "opencode/2.1.4"
  x-opencode-session: "<uuid>"
extra_body: {thinking: {type: disabled}}   # без этого шлюз тратит токены на reasoning
```

HTTP-ошибка содержит URL запроса: `chat HTTP 404 at <url>: <body>`.

## Поведение

- **Строгие цитаты.** Плагин собирает `[chunk_id]` из ответа модели и оставляет только
  фрагменты, которые модель видела: стартовые `hits`, результаты `search_documents` и
  `Turn.citations` прошлых ходов. Нет маркеров - `citations == ()` и
  `attrs["citations"] == "none"`. Fallback первых хитов удалён; в `agent.yaml` также
  выключен `answer.auto_citations`, иначе ядро добавило бы свои цитаты.
- **История.** `AnswerOptions.history` вставляется перед текущим вопросом и режется по
  `max_history_tokens`. Цитаты прошлых ответов разрешаются, поэтому многоходовый диалог
  может ссылаться на старые чанки.
- **Прогресс.** Повторный запрос (без учёта регистра и пробелов) обслуживается из кэша
  хода и получает текст «результаты уже выше». Пустой поиск объясняется модели. Раунд без
  новых `chunk_id` увеличивает счётчик остановки; после `max_stalled_steps` цикл делает
  финальный вызов без тулов.
- **Бюджет контекста.** Перед каждым запросом `_fit_messages` ужимает сообщения под
  `context_window - reserve_tokens`: сначала длинные тул-результаты, затем старые ходы
  истории, затем текущий вопрос. Пара `assistant.tool_calls` + `tool` не разрывается.
- **Ошибки.** Transport/5xx/429 ретраятся с backoff, затем `LlmFailed`; 4xx и битый JSON -
  `PermanentError`. Ошибка `SearchFn` возвращается модели как текст тул-результата, а не
  роняет ход. Невалидные аргументы тула тоже не роняют цикл.
- **Финальный ответ.** Форсированный финал (лимит шагов или остановка по прогрессу)
  идёт без `tools` и с явной репликой, что инструменты недоступны. Если модель всё равно
  пишет вызов текстом (`<tool_call>`, `<|tool_call`, `<｜tool▁calls▁begin｜>`,
  `<function=`), маркап отбрасывается вместе со всем, что после него; проза до маркера
  сохраняется. Пустой остаток заменяется на `EMPTY_ANSWER`.
- **Метрики.** `Answer.attrs`: `steps`, `llm_calls`, `tool_calls`, `tool_calls_rejected`,
  `searches`, `duplicate_searches`, `chunks_seen`, `history_citations`, `citations`,
  `tool_markup`, `truncated`, `model`.

## Границы

- Плагин не импортирует store/embedder и не зовёт `Pipeline.part()`: только `SearchFn`.
- `max_steps`/`max_tool_calls` - бюджет плагина; wall-clock deadline
  (`StageOptions.budget.deadline_s`) остаётся за ядром и обрывает `answer()`.
- Один тул. `get_document` и расширение соседних чанков появятся только после eval
  (`s1-eval-harness`), если узкое место окажется в retrieval, а не в модели.
