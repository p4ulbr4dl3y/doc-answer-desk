---
id: s1-agent-answerer
owner: session-1
scope:
  - packages/plugin-answerer-agent/**
  - configs/pipeline/**
  - uv.lock
  - docs/tasks/s1-agent-answerer.md
depends_on: [s1-core, s1-answerer-conformance-tool-hits, s1-model-baseline]
status: done
dod: [agent-answerer-plugin, search-tool-over-searchfn, tool-citation-test, agent-config, make-check-green]
---

# s1-agent-answerer: агентский answerer с одним тулом поиска

## Цель
Плагин `answerer`, который сам решает, когда искать, и делает это через тот же retrieval,
что и обычный `ask()`: `deps["search"]` -> `Pipeline.retrieve` (embedder + store/lexical +
RRF + reranker). Второго индекса и второй формулы ранжирования нет.

## Решение
- Плагин `packages/plugin-answerer-agent`, entry point `ocrrag.answerer = agent`.
- Цикл tool-calling живёт в плагине; ядро по-прежнему не знает про agentic (ADR-0004).
- Единственный тул `search_documents`: валидирует аргументы pydantic-моделью, вызывает
  `SearchFn`, форматирует `Hit` компактно, возвращает результат модели.
- Плагин не импортирует store/embedder и не зовёт `Pipeline.part()`.
- Цитаты собирает плагин: маркеры `[chunk_id]` из ответа модели, иначе первые
  `max_citations` увиденных чанков. Это покрывает чанки, найденные тулом.
- `max_steps` - настройка плагина; wall-clock deadline остаётся за ядром.

## Конфиг
`configs/pipeline/agent.yaml` отличается от `default.yaml` только стадией `answerer`;
ingest и retrieval идентичны, чтобы eval сравнивал режимы на одном индексе.

## Не входит
- другие тулы (полный документ, список документов): для них нужен отдельный фасад ядра;
- eval-прогон agentic против plain: `packages/eval` ещё не подключён;
- строгая проверка `max_llm_calls`: ядро её не передаёт в `answer()`.

## DoD
- Плагин проходит `check_answerer`, включая цитату из тул-поиска.
- Тесты: цикл с тулом, ответ без тула, форс финального ответа по `max_steps`,
  ошибка аргументов возвращается модели, 5xx -> `TransientError`, 4xx -> `PermanentError`.
- `configs/pipeline/agent.yaml` грузится и называет установленный плагин.
- `make check` зелёный.
