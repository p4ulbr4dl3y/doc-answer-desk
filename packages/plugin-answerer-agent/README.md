# ocrrag-plugin-answerer-agent

`Answerer` с tool-calling циклом. Единственный тул - `search_documents` - вызывает
`deps["search"]`, то есть тот же `Pipeline.retrieve`, что и обычный `ask()`:
embedder + store/lexical + RRF + reranker. Второго индекса и второй формулы ранжирования
в плагине нет (ADR-0004).

```
"ocrrag.answerer" = agent -> ocrrag_plugin_answerer_agent.answerer:AgentAnswerer
```

## Конфиг

| поле | дефолт | смысл |
|---|---|---|
| `base_url` | `http://127.0.0.1:8091` | OpenAI-compatible endpoint llama-server |
| `model` | `Qwen2.5-7B-Instruct` | имя модели в запросе |
| `max_steps` | `6` | потолок итераций цикла; после него финальный вызов без тулов |
| `temperature` | `0.0` | детерминизм |
| `max_tokens` | `1024` | потолок ответа |
| `timeout_s` | `120.0` | HTTP-таймаут одного запроса |
| `api_key` | `""` | Bearer, если сервер его требует |
| `search_k` | `8` | `k` по умолчанию, если модель его не указала |
| `max_initial_hits` | `8` | сколько стартовых `Hit` показать модели |
| `max_hit_chars` | `1200` | обрезка текста одного чанка в тул-результате |
| `system_prompt` | встроенный | инструкция про цитаты `[chunk_id]` |

## Что важно

- Цитаты собирает плагин: маркеры `[chunk_id]` из ответа модели, иначе первые
  `max_citations` увиденных чанков. Так цитируются и чанки, найденные тулом.
- `max_steps` - бюджет плагина; wall-clock deadline (`StageOptions.budget.deadline_s`)
  остаётся за ядром и обрывает `answer()` через `anyio.fail_after`.
- Плагин не импортирует store/embedder и не зовёт `Pipeline.part()`: только `SearchFn`.
- Ошибки: transport/5xx/429 -> `LlmFailed` (retryable), 4xx/битый JSON -> `PermanentError`.
- Невалидные аргументы тула не роняют цикл: модель получает текст ошибки и может
  переформулировать запрос.
