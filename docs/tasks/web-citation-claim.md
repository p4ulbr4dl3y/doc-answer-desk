---
id: web-citation-claim
owner: arena
scope:
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/__init__.py
  - packages/core/src/ocrrag_core/conformance/answerer.py
  - packages/core/tests/
  - packages/lib-answer/src/ocrrag_lib_answer/citations.py
  - packages/lib-answer/tests/
  - packages/plugin-answerer-plain/src/ocrrag_plugin_answerer_plain/answerer.py
  - packages/plugin-answerer-agent/src/ocrrag_plugin_answerer_agent/answers.py
  - packages/plugin-answerer-rewrite/src/ocrrag_plugin_answerer_rewrite/answerer.py
  - services/src/ocrrag_services/views.py
  - services/src/ocrrag_services/session_views.py
  - services/tests/
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/test_contract.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/types.ts
  - apps/web/src/lib/answer.ts
  - apps/web/src/lib/answer.test.ts
  - apps/web/src/features/session/hooks/useSessionSources.ts
  - apps/web/src/api/queries/documents.ts
  - apps/web/src/features/document/hooks/useDocumentPages.ts
  - docs/adr/0035-contract-versions.md
  - docs/tasks/web-citation-claim.md
depends_on: [web-document-name-one-rule]
status: planned
dod:
  - claim-on-the-wire
  - title-and-pages-on-the-wire
  - claims-of-deleted
  - no-n-plus-one-for-names
  - conformance-proves-claim
  - ui-check
---

# web-citation-claim: цитата приносит утверждение и имя

## Зачем

Сервер **уже** вычисляет, какое предложение ответа опирается на фрагмент:
`citing_sentence(text, chunk_id)` (`packages/lib-answer/src/ocrrag_lib_answer/citations.py:57`),
и кладёт его в `citation_snippet(claim=...)`. Дальше это значение теряется: в `Citation`
(`packages/core/src/ocrrag_core/types.py:318`) нет поля `claim`.

Поэтому браузер режет текст ответа заново — `claimsOf()` (`apps/web/src/lib/answer.ts:519`):
ищет маркеры, берёт предложение перед каждым, обрезает до 240 символов, дописывает точку. Это
вторая реализация правила, которое на сервере уже написано и протестировано, и она расходится:
сервер режет по `(?<=[.!?…])\s+|\n{2,}`, клиент — по своему `SENTENCE_BREAK`, а после
`parseAnswer` маркеры из текста уже вырезаны, так что клиент восстанавливает границу иначе.

Второе: имя документа и число страниц для каждой цитаты клиент добывает **отдельным запросом на
документ** (`api/queries/documents.ts:98-106`, `useDocumentLookup`): `GET /documents/{id}/pages`
с окном `0..0` — только чтобы прочитать `title` и `page_count`. Диалог с двенадцатью
источниками вне загруженной страницы корпуса — двенадцать запросов на один экран.

## Границы

- Входит: `Citation.claim`, `Citation.document_title`, `Citation.page_count` (аддитивно, с
  дефолтами); заполнение во всех трёх ответчиках и в `views.Citation`; удаление `claimsOf` и
  N+1-запросов; conformance-проверка «claim ∈ text».
- Не входит: `Citation.text`/`snippet` (это `web-snippet-plain`) и позиции маркеров
  (`web-answer-normalized`).

## Шаги

1. `core/types.py`: `claim: str = ""`, `document_title: str = ""`, `page_count: int = 0` в
   `Citation`. По ADR-0035 аддитивное поле с дефолтом порт не бампает; conformance обязан
   доказать новое поведение.
2. `lib-answer/citations.py`: `citation(hit, claim)` кладёт `claim` в `Citation`; `resolve_citations`
   уже считает его — достаточно передать, а не терять. `document_title` заполняется там, где
   известно (`k`/`store` не знает — заполняет `views.Citation.from_*` и `session_views`).
3. `conformance/answerer.py`: для каждой цитаты — `claim` пуст **или** является подстрокой
   `answer.text` (после нормализации пробелов). Это ловит ответчика, который выдумал утверждение.
4. `services/views.py`, `session_views.py`: `Citation` на проводе несёт три поля;
   `page_count` берётся из статистики документа, которую сервер и так читает.
5. Веб: `claimsOf`, `SENTENCE_BREAK`, `CLAIM_LIMIT`, `lastSentence`, `clipClaim` удаляются;
   `useSessionSources` читает `citation.claim`; `Answer` печатает утверждение из цитаты.
6. Веб: `useDocumentLookup` и `useDocumentNames` перестают ходить в `/pages` за именем —
   берут `document_title`/`page_count` из цитаты. `useDocumentNames` остаётся только для
   строки поиска, если `SearchHit` не получит имя (тогда — отдельный пункт в `web-search-match-on-server`).

## DoD

- `make check` и `make ui-check` зелёные; `apps/api/tests/test_contract.py` фиксирует поля.
- `grep -rn "claimsOf\|CLAIM_LIMIT" apps/web/src` — пусто; `lib/answer.ts` ≤ 520 строк.
- Сетевой сценарий в e2e: диалог с 8 цитатами даёт **ноль** запросов `/pages` за именами
  (проверяется счётчиком `page.route`).
- Негативный conformance-тест: ответчик, вернувший `claim`, которого нет в `text`, краснеет.
