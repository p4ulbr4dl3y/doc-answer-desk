---
id: s1-contextualizer
owner: session-1
scope:
  - packages/core/src/ocrrag_core/**
  - packages/core/tests/**
  - packages/plugin-contextualizer-llm/**
  - docs/contracts/**
  - docs/adr/0016-context-in-text.md
  - docs/tasks/s1-contextualizer.md
depends_on: [s1-llm-client]
status: doing
dod:
  - contextualizer-port-with-conformance
  - pipeline-runs-the-stage-between-chunker-and-embedder
  - pipeline-enforces-the-chunk-contract
  - llm-plugin-prefixes-text-and-caches-by-hash
  - document-window-contains-the-chunk
  - document-head-precedes-the-window
  - cache-survives-the-process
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
  `id`/`order`/page span/`document_id`, рост текста только префиксом, детерминизм и (через
  `fresh`) воспроизводимость в новом инстансе.
- `testing.FakeContextualizer` - префикс `[source] `, чтобы ядро тестировалось без сети.
- `pipeline.ingest_document` вызывает стадию, если она есть, и проверяет контракт на
  каждом ingest (`_require_same_chunks`): длина, `id`/`order`, `document_id`, page span,
  «старый текст остался суффиксом», «текст вырос» -> `ContextFailed`.
- `conformance/contextualizer.py` принимает необязательную фабрику `fresh`: второй, заново
  собранный инстанс должен выдать те же префиксы, иначе плагин кэширует контекст не по
  содержимому.
- `packages/plugin-contextualizer-llm` (`ocrrag-plugin-contextualizer-llm`): документ в
  system-сообщении, фрагмент в user, ответ нормализуется и обрезается по
  `max_context_chars`; конкурентность ограничена `concurrency`; транспорт - общий
  `ocrrag_lib_llm.ChatClient`.
- `excerpt.py`: документ показывается головой (`head_chars`) плюс окном вокруг чанка (поиск
  по копии со схлопнутыми пробелами, резка в исходных координатах, `…` как признак
  продолжения). Голова не повторяется, если окно начинается внутри неё; она же - fallback,
  когда чанк не найден дословно.
- `cache.py`: кэш по хэшу `(model, prompt, окно, видимый чанк)`, память + необязательный
  sqlite-файл `cache_path`; sqlite вызывается через `anyio.to_thread` под замком.
- пустой ответ модели -> `LlmFailed` (ядро ретраит стадию, кэш сохраняет готовые чанки);
  4xx -> `PermanentError`; несколько одновременных сбоев разворачиваются в первую
  типизированную ошибку, чтобы ядро классифицировало её, а не `ExceptionGroup`.
- `docs/adr/0016-context-in-text.md`: почему контекст идёт в `text`, а не в отдельное поле.

## Проверки
- conformance: пустой вход, сохранение идентичности, префикс, повтор даёт тот же результат,
  новый инстанс даёт те же префиксы; дрейфующий инстанс conformance отклоняет.
- ядро: префикс доходит до store и до `retrieve`; без стадии чанки сырые; удаление,
  переименование, смена `document_id`, сдвиг page span, переписывание текста и возврат чанка
  без изменений -> `ContextFailed`; порядок стадий проверяется `validate_structure`.
- плагин: форма запроса, кэш в памяти и в файле (новый процесс не делает запросов), окно
  вокруг чанка и fallback на голову, обрезка чанка/контекста, схлопывание пробелов, пустой
  ответ -> `LlmFailed`, 4xx -> `PermanentError`, 5xx -> `LlmFailed`, conformance с `fresh`.
- live: `tests/test_live_contextualizer.py` под `OCRRAG_LLM_URL`, в `make test` не входит.
- `make check` зелёный.

## Не входит
- включение стадии в `configs/pipeline/*.yaml`: это решение по качеству/стоимости, нужен
  прогон на golden-set;
- перевод embedder и reranker на `ocrrag-lib-llm`: другие эндпоинты, отдельная задача.
