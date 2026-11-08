---
id: web-answer-normalized
owner: arena
scope:
  - docs/adr/0078-answer-text-is-a-log.md
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/conformance/answerer.py
  - packages/core/src/ocrrag_core/__init__.py
  - packages/core/tests/
  - packages/lib-answer/src/ocrrag_lib_answer/text.py
  - packages/lib-answer/src/ocrrag_lib_answer/citations.py
  - packages/lib-answer/tests/
  - packages/plugin-answerer-plain/src/ocrrag_plugin_answerer_plain/answerer.py
  - packages/plugin-answerer-agent/src/ocrrag_plugin_answerer_agent/answers.py
  - packages/plugin-answerer-rewrite/src/ocrrag_plugin_answerer_rewrite/answerer.py
  - services/src/ocrrag_services/session_views.py
  - services/tests/
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/
  - apps/cli/src/ocrrag_cli/render.py
  - apps/cli/tests/test_cli_render.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/types.ts
  - apps/web/src/lib/answer.ts
  - apps/web/src/lib/answer.test.ts
  - apps/web/src/components/Answer.tsx
  - apps/web/src/components/Answer.test.tsx
  - apps/web/src/components/Chat.tsx
  - docs/tasks/web-answer-normalized.md
depends_on: [web-citation-claim]
status: planned
dod:
  - adr-decides-where-markers-live
  - body-arrives-ready-to-print
  - truncation-marker-off-the-text
  - parse-answer-becomes-layout
  - cli-eval-unchanged
  - ui-check
---

# web-answer-normalized: маркеры не разбираются в браузере

## Зачем

`apps/web/src/lib/answer.ts` — 564 строки, и большая часть — **парсер чужого формата**:

| Участок | Строки | Что делает |
|---|---|---|
| `TRUNCATED`, `isTruncated` | 29, 158 | ищет `(обрезано)` в тексте, хотя `Answer.truncated` — флаг с `core/types.py:389` |
| `MARKER`, `MARKER_PREFIX`, `MARKER_ID`, `readMarker` | 30-56 | разбирает `[chunk_id]`, `[chunk_id: …]`, `[source=…]`, терпит кириллические похожие буквы |
| `tokenize`, `tighten`, `merge` | 105-153 | превращает маркер в номер, чинит пробелы после удаления, срезает «— » |
| `dejargon` | 77 | переводит «чанк» → «фрагмент» во всех падежах |
| `normalizeQuotes`, `tidy` | 159-190 | `《》` → `«»`, убирает `**`, схлопывает переводы строк |
| `flattenMarkup`, `cleanSnippet` | 249, 341 | регэкспами разбирает `<tr>/<td>` в тексте чанка |
| `trimTrailingCitations` | 436 | выбрасывает хвостовую пачку `[1],[2],[3]` без слов |

Это не «презентация» в смысле ADR-0030 — это реконструкция того, что сервер знал. Причины:

- `Answer.text` едет с `[chunk_id]`, потому что это адресация для логов (её читают `apps/cli`
  и `npm run eval`), — но экран получает **тот же** текст;
- `TRUNCATION_MARKER` (`lib-answer/text.py:12`) клеится в `text` (`plugin-answerer-plain/answerer.py:329`),
  хотя `Answer.truncated` уже несёт этот факт отдельно: клиент обязан вычищать маркер из текста
  и **одновременно** помнить флаг;
- `strip_citation_markers` применяется сервером **только к отказу** (`answerer.py:323`); на
  обычный ответ — нет.

Итог: два представления одного текста смешаны в одной строке, и браузер вынужден их
распутывать. Каждый изъян ответчика (модель написала `[chunk‑id]`, поставила кириллическую
«д») становится багом вёрстки.

## Решение (ADR-0078, обязателен до кода)

`Answer.text` объявляется **логом**: маркеры и технические метки в нём законны, CLI и eval
продолжают его читать. Для чтения человеком рядом появляется готовое представление:

1. `Answer.body: tuple[AnswerPart, ...]` — упорядоченная последовательность
   `{"kind":"text","text":...}` / `{"kind":"citation","number":N}`. Позиции расставляет тот,
   кто резолвил цитаты (там же, где `resolve_citations`), — то есть сервер, знающий, какой
   маркер настоящий.
2. `TRUNCATION_MARKER` больше не клеится в `text`; остаётся `truncated=True` и, для логов,
   строка в `attrs`. Читатель получает флаг, а не скобку в середине фразы.
3. `dejargon`-перевод («чанк» → «фрагмент») переезжает в промпт/постобработку сервера, где
   формируется текст: слова, которые человек не должен видеть, не должны рождаться вовсе.

Альтернатива, если ADR не согласуют: оставить маркеры в `text`, но добавить `Answer.body`
как **дополнительное** поле (без изменения `text`). Тогда таск всё равно снимает с браузера
разбор — но не трогает CLI и eval.

## Шаги

1. ADR-0078: где живут маркеры, что такое `body`, почему `text` — лог, что это значит для
   `port@` (поле с дефолтом → без бампа по ADR-0035).
2. `core/types.py`: `AnswerPart`, `Answer.body`. Попутно `Answer.attr`-строка `truncation` для логов.
3. `lib-answer`: `resolve_citations` возвращает и `body` (он и так идёт по тексту маркер-за-маркером).
4. Три ответчика: не клеить `TRUNCATION_MARKER` в `text` (или клеить только при
   `attrs["truncation"]="marker"` для CLI); заполнить `body`.
5. `session_views.py`: журнал хранит `body` рядом с `text` (аддитивно к формату сессии, поле с
   дефолтом).
6. Веб: `parseAnswer` → `layoutAnswer(body, citations)` ≤ 80 строк: `body` уже упорядочен,
   клиенту остаётся подставить номер и решить, показывать ли `Claim`. Удаляются `TRUNCATED`,
   `tokenize`, `readMarker`, `dejargon`, `trimTrailingCitations`, `tidy` (остаётся `normalizeQuotes`
   для старых сессий, читаемых по `text`).
7. Совместимость: сессии, записанные до ADR, `body` не имеют — клиент падает обратно на
   `parseAnswer` **одной** веткой (`if (!body.length) return parseAnswer(text, citations)`), и
   эта ветка покрыта фикстурой старого формата.

## DoD

- ADR-0078 в статусе accepted; `docs-check` зелёный.
- `grep -rn "обрезано" apps/web/src` — только в ветке чтения старых сессий.
- `lib/answer.ts` ≤ 240 строк (было 564); `parseAnswer` не содержит `[chunk_id]`-логики в
  основной ветке.
- Тест: ответ с мусорным `[deadbeef12]` не печатает хеш **и** не съедает соседние слова.
- CLI и eval: `make test` без правок ожиданий (маркеры на месте).
