---
id: s1-embed-giga
owner: session-1
scope:
  - packages/core/**
  - packages/plugin-embed-llamacpp/**
  - docs/contracts/**
  - docs/adr/**
  - pyproject.toml
depends_on: [s1-core]
status: doing
dod: [embed-kind-contract, conformance-embedder, giga-live-8192, make-check-green]
---

# s1-embed-giga: асимметричный embedder (Giga-Embeddings-instruct-480M)

## Цель
Контракт `embedder` умеет различать запрос и документ, и есть первый настоящий плагин:
GGUF-модель `ai-sage/Giga-Embeddings-instruct-480M-0826` через `llama-server`.

## Почему асимметрия нужна сейчас
Модель обучена с инструкцией на стороне запроса: документы эмбеддятся как есть, запрос —
с префиксом `Instruct: {задача}\nQuery: {текст}`. Без `kind` плагин не может понять, что ему
дали, а ядро не может это угадать. Это не «на будущее»: без `kind` качество на этой модели
падает, потому что запрос уходит без инструкции.

## Сделано
- `types.py`: `EmbedKind = Literal["document", "query"]`, экспорт из `ocrrag_core`.
- `ports.py`: `embed(texts, opts, *, kind: EmbedKind = "document")`.
- `pipeline.py`: ingest -> `kind="document"`, retrieve -> `kind="query"`.
- `conformance/embedder.py`: оба вида, dim, длина, конечность, детерминизм, пустой вход.
- `testing/`: `FakeEmbedder` принимает `kind`, пишет `last_kind` и `kinds`.
- `packages/plugin-embed-llamacpp`: settings, httpx-клиент, батчи, L2, ошибки, entry point `giga`.
- Тесты: unit на MockTransport, conformance на фейковом транспорте, live на реальном сервере.

## Сервер (важно)
```
llama-server -m giga-embeddings-480m-0826-q8_0.gguf --embeddings --pooling mean \
  -ngl 99 -c 8192 -np 1 -b 8192 -ub 8192
```
`-b/-ub` обязательны: дефолт `-ub 512` считает лимит на весь запрос, и батч из 32 чанков
падает с HTTP 500 `input (...) is too large to process`. Плагин распознаёт это сообщение и
поднимает `EmbedFailed` с подсказкой про флаг, а не молчаливое `TransientError`.

## Не входит
- реранкер/генератор на этой модели, квантованные варианты кроме Q8_0;
- `port@2`: версия контракта не бумпается, нет выпущенного плагина-эмбеддера на старом
  подписи (см. ADR-0006);
- бенч латентности против baseline (пока только числа live-прогона).
