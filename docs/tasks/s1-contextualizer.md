---
id: s1-contextualizer
owner: session-1
scope:
  - packages/core/src/ocrrag_core/**
  - packages/core/tests/**
  - packages/plugin-contextualizer-llm/**
  - docs/contracts/**
  - docs/adr/0014-context-in-text.md
  - docs/tasks/s1-contextualizer.md
depends_on: [s1-llm-client]
status: doing
dod:
  - contextualizer-port-with-conformance
  - pipeline-runs-the-stage-between-chunker-and-embedder
  - llm-plugin-prefixes-text-and-caches-by-hash
  - tests-green
---

# s1-contextualizer: contextual retrieval на ingest

## Почему
Чанк «штраф 500» бесполезен и для dense, и для BM25, пока не сказано, о каком договоре и
каком разделе речь. Anthropic-style contextual retrieval решает это префиксом на этапе
индексации: модель видит документ и фрагмент и пишет одно-два предложения контекста.

## Что сделано
- `ports.Contextualizer` + `contextualizer@1` в `PORTS`, `STAGE_ORDER`, `STAGE_KINDS`
  (ingest, после `chunker`); `embedder.requires_before` теперь требует `contextualizer`,
  если стадия включена.
- `conformance/contextualizer.py`: `check_contextualizer` проверяет identity, сохранение
  `id`/`order`/page span/`document_id`, рост текста только префиксом и детерминизм.
- `testing.FakeContextualizer` - префикс `[source] `, чтобы ядро тестировалось без сети.
- `pipeline.ingest_document` вызывает стадию, если она есть, и проверяет контракт
  (`_require_same_chunks` -> `ContextFailed`).
- `packages/plugin-contextualizer-llm` (`ocrrag-plugin-contextualizer-llm`): документ в
  system-сообщении, фрагмент в user, ответ нормализуется и обрезается по
  `max_context_chars`; кэш по хэшу содержимого; конкурентность ограничена
  `concurrency`; транспорт - общий `ocrrag_lib_llm.ChatClient`.
- `docs/adr/0014-context-in-text.md`: почему контекст идёт в `text`, а не в отдельное поле.

## Проверки
- conformance: пустой вход, сохранение идентичности, префикс, повтор даёт тот же результат.
- ядро: префикс доходит до store и до `retrieve`; без стадии чанки сырые; удаление или
  переименование чанка -> `ContextFailed`; порядок стадий проверяется `validate_structure`.
- плагин: форма запроса, кэш (повтор не делает запросов), обрезка документа/чанка/контекста,
  схлопывание пробелов, пустой ответ модели и 4xx -> `PermanentError`, 5xx -> `LlmFailed`.
- `make check` зелёный.

## Не входит
- включение стадии в `configs/pipeline/*.yaml`: это решение по качеству/стоимости, нужен
  прогон на golden-set;
- персистентный кэш контекста между прогонами;
- перевод embedder и reranker на `ocrrag-lib-llm`: другие эндпоинты, отдельная задача.
