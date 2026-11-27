---
id: contract-core-citation-blocks
owner: session-1
scope:
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/pipeline.py
  - packages/core/src/ocrrag_core/conformance/answerer.py
  - packages/core/tests/
  - packages/lib-answer/src/ocrrag_lib_answer/citations.py
  - packages/lib-answer/tests/
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/types.ts
  - apps/web/src/components/Answer.test.tsx
  - docs/tasks/contract-core-citation-blocks.md
depends_on: [s1-web-transport-adr]
status: done
dod:
  - citation-field
  - resolve-blocks
  - finalize-blocks
  - conformance-blocks
  - schema-regenerated
---

# contract-core-citation-blocks: цитата знает свои блоки

## Зачем

`Chunk.block_ids` уже несёт блоки (`packages/core/src/ocrrag_core/types.py:175`), но `Citation`
(`types.py:243`) их теряет. Без этой связи подсветить цитату на скане можно только угадыванием
подстроки в тексте страницы - а OCR-текст не совпадает с текстом цитаты после обрезки и склейки.
Это единственное изменение контракта, без которого фаза 2 не начинается.

## Границы

- Входит: поле `block_ids` в `Citation`, заполнение в `lib-answer` и в auto-цитатах пайплайна,
  проверка в conformance, перегенерация `schema.d.ts`.
- Не входит: `confidence` у блока (нет источника данных), `bbox` в цитате (блоки уже отдаются
  `GET /documents/{id}/pages`), новые роуты.

## Решения

- **Аддитивное поле с дефолтом - без бампа `PROTOCOL_MAJOR`** (ADR-0035). Сигнатуры портов не
  меняются; плагины, которые не заполняют поле, остаются валидными.
- **Источник - `Chunk.block_ids`, а не поиск по тексту.** `citation(hit)`
  (`packages/lib-answer/src/ocrrag_lib_answer/citations.py:29`) уже держит `Hit`, поэтому поле
  заполняется там и в `Pipeline._finalize` (`pipeline.py:536`) без новых запросов.
- **Conformance доказывает связь.** Если у процитированного чанка есть блоки, `Citation.block_ids`
  обязан совпасть с ними дословно; пустой список допустим для legacy-записи без блоков, и тест
  падает только на потере блоков, а не на их отсутствии в источнике.

## DoD

| DoD | Где |
|---|---|
| `citation-field` | `Citation.block_ids: tuple[str, ...] = ()` |
| `resolve-blocks` | `lib-answer/citations.py`: `citation(hit)` переносит `hit.chunk.block_ids` |
| `finalize-blocks` | `pipeline._finalize` заполняет поле для `grounding="auto"` |
| `conformance-blocks` | `conformance/answerer.py`: блоки цитаты совпадают с блоками чанка; тесты на копирование и потерю |
| `schema-regenerated` | `make ui-types`: `Citation.block_ids` в `schema.d.ts`; `types.ts` берёт тип из схемы |
