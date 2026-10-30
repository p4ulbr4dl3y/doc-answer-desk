---
id: s1-arch-cleanup
owner: session-1
scope:
  - packages/core/**
  - packages/eval/**
  - packages/plugin-store-pgvector/**
  - services/**
  - apps/**
  - scripts/arch_check.py
  - docs/**
  - pyproject.toml
  - uv.lock
status: doing
dod: [build-lifecycle, typed-composition, index-fingerprint, stage-metadata, lexical-capability, direct-deps, arch-gates, tests-green]
---

# s1-arch-cleanup: закрыть найденные архитектурные дыры

## Цель
Убрать расхождения между заявленными гарантиями и кодом, не меняя продуктовых
сценариев. Транш после разбора архитектуры: lifecycle, типизация композиции,
identity индекса, metadata стадий, capability `lexical`, прямые зависимости,
дыры arch-checker.

## Решение
1. `Pipeline.build` закрывает все созданные плагины при любом сбое, включая
   `before_setup`, `setup()` текущей стадии и отмену.
2. `Pipeline.retrieve` требует ровно один query-вектор, иначе `EmbedFailed`.
3. Внутренняя композиция типизируется: `Registry.create` возвращает `Plugin`,
   `_parts` - `dict[str, Plugin]`, `_need` получает overloads, `_stage` -
   generic по `Awaitable[T]`. `Any` остаётся только на границе динамического
   stage config.
4. Namespace строится из `index_hash`: corpus, ingest-options и только
   index-стадии. Полный `hash_spec` остаётся runtime identity для диагностики.
   Сессия продолжается на том же индексе, даже если answerer/reranker поменялись.
5. `StageKind` становится единственным источником metadata: `index`,
   `ingest_required`, `query_required`; `INDEX_PORTS`, `INGEST_PORTS`,
   `QUERY_PORTS` выводятся из таблицы. Мёртвые `STAGE_ORDER` и `SpanRecord`
   удаляются.
6. `LexicalIndex` документируется как capability store, а не отдельная стадия:
   ядро не умеет синхронизировать второй индекс, поэтому отдельный entry point
   `ocrrag.lexical` у pgvector удаляется.
7. Каждый пакет объявляет `anyio`, который импортирует. `ARCH028` расширяется
   на внешние импорты, `ARCH002` становится allowlist ядра, `ARCH009` ловит
   comprehensions, `ARCH020` считает чтением только attribute/subscript/get.
8. Документация и ADR фиксируют новую identity индекса и capability `lexical`.

## Не входит
- Новый retrieval-режим или отдельный lexical-бэкенд.
- Переход сессий на БД.
- Ослабление существующих conformance-контрактов.

## DoD
- `make check` зелёный.
- `make arch` ловит неизвестную тяжёлую зависимость ядра и mutable comprehension.
- Тесты: lifecycle, query-vector guard, index namespace, session continuity,
  arch self-tests.
- Прямые зависимости совпадают с импортами.
