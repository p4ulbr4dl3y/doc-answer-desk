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
  - apps/web/src/lib/answer.ts
  - apps/web/src/lib/answer.test.ts
  - apps/web/src/lib/citation.test.ts
  - apps/web/src/components/Answer.test.tsx
  - apps/web/src/routes/SessionScreen.tsx
  - apps/web/e2e/layout-regression.spec.ts
  - scripts/web_size_baseline.json
  - packages/core/tests/test_conformance.py
  - packages/lib-answer/tests/test_answer_text.py
  - apps/web/src/api/queries/documents.ts
  - apps/web/src/features/document/hooks/useDocumentPages.ts
  - docs/adr/0035-contract-versions.md
  - docs/tasks/web-citation-claim.md
depends_on: [web-document-name-one-rule]
status: review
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

## Результат

**Утверждение считается один раз — на сервере.** `Citation.claim` заполняется в
`citation(hit, claim)`, то есть из `resolve_citations`, где `citing_sentence` уже резал
предложение. В браузере `claimsOf`, `SENTENCE_BREAK`, `CLAIM_LIMIT`, `lastSentence` и
`clipClaim` удалены (`answer.ts` 564 → 511 строк); `useSessionSources` читает
`citation.claim`.

**Имя и число страниц едут с цитатой.** `Citation.document_title` и `Citation.page_count`
заполняет `naming.named_citations` на выходе `ask` — один `document_stat` на документ, а не
на цитату. `useSessionSources` больше не вызывает `useDocumentLookup`: диалог с двенадцатью
источниками — ноль запросов `/pages` вместо двенадцати. Пустое имя означает «документ
удалён», и док говорит это, как и раньше.

`useDocumentNames` остаётся: им пользуется экран поиска, где имена берутся из `SearchHit`
(это предмет `web-search-match-on-server`).

**Conformance доказывает утверждение.** `check_answerer` требует, чтобы непустой `claim`
был подстрокой `answer.text` после нормализации пробелов. Пустой `claim` законен:
auto-цитата не цитирует предложение, а цитата из прошлого хода сохраняет своё.

## Проверено

- `apps/web`: `tsc --noEmit`, `eslint .`, `prettier --check` — чисто; `vitest run` —
  **724 passed** / 79 файлов (минус пять тестов `claimsOf`: правило уехало на сервер).
- Python (копия с `requires-python = ">=3.11"`; репозиторий остаётся на `>=3.12`): полный
  прогон — **24 падения, ровно baseline `bfd5c2e`**, новых нет.
- Новое: два conformance-теста (выдуманное утверждение краснеет; перенос строки не делает
  текст другим), два теста `resolve_citations` (claim — то самое предложение; без прозы
  claim пуст), сервисный тест «ответ называет источники сам», поля цитаты в
  `apps/api/tests/test_contract.py`.
- `web_size_check`: `answer.ts` 564 → 511, baseline понижен; `client.ts` 448 при baseline
  445 — предсуществующее на `bfd5c2e`, файл не тронут.

## Не проверено

`make ui-e2e` (Chromium в песочнице не скачивается): сценарий «восемь цитат — ноль
запросов `/pages`» подтверждён структурно (в `useSessionSources` больше нет
`useDocumentLookup`, `SessionScreen` не передаёт хуку список корпуса), но счётчиком
`page.route` не измерен.
