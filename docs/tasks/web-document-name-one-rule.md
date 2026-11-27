---
id: web-document-name-one-rule
owner: arena
scope:
  - packages/core/src/ocrrag_core/titles.py
  - packages/core/src/ocrrag_core/__init__.py
  - services/src/ocrrag_services/naming.py
  - services/src/ocrrag_services/page_views.py
  - packages/core/tests/test_pure_functions.py
  - services/src/ocrrag_services/views.py
  - services/src/ocrrag_services/use_cases/documents.py
  - services/src/ocrrag_services/use_cases/retrieval.py
  - services/src/ocrrag_services/__init__.py
  - services/tests/
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/test_contract.py
  - apps/cli/src/ocrrag_cli/render.py
  - apps/cli/tests/test_cli_render.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/components/CommandPalette.test.tsx
  - apps/web/src/components/DocumentPicker.test.tsx
  - apps/web/src/components/DocumentRow.test.tsx
  - apps/web/src/components/DocumentRow.tsx
  - apps/web/src/features/document/hooks/useDocumentPages.ts
  - apps/web/src/features/session/hooks/useSessionSources.ts
  - apps/web/src/lib/palette.test.ts
  - scripts/web_size_baseline.json
  - apps/web/src/lib/format.ts
  - apps/web/src/lib/format.test.ts
  - apps/web/src/lib/answer.ts
  - docs/tasks/web-document-name-one-rule.md
depends_on: []
status: done
dod:
  - one-rule-in-python
  - display-name-on-wire
  - web-formats-not-derives
  - cli-shares-the-rule
  - sort-title-uses-the-same-name
  - make-check
---

# web-document-name-one-rule: у документа одно имя

## Зачем

Имя документа вычисляется в трёх местах и по трём правилам:

| Где | Порядок |
|---|---|
| `apps/web/src/lib/format.ts:218` (`documentName`) | `title` → **`heading`** → `source_name` → `source` → «Документ без названия» |
| `services/src/ocrrag_services/views.py:401` (`_corpus_name`) | `title` → `source_name` → `source` → `document_id` |
| `apps/cli/src/ocrrag_cli/render.py:34` (`document_name`) | `title` → `source_name` → `source` → `?` |

Докстринг `_corpus_name` утверждает: «Та же очерёдность, что у клиента». Это неправда — клиент
вставляет `heading` вторым. Следствия:

- сортировка `sort=title` и печать строки корпуса дают **разный порядок** и **разные имена**
  для одного и того же набора документов (веб сортирует по `title`, сервер — по `title` без
  `heading`, а рисует клиент по `heading`);
- документ без `title`, но с OCR-заголовком называется в вебе заголовком, а в CLI и в курсоре
  сервера — именем файла;
- цитата в доке берёт `heading || documentName` (`useSessionSources.ts:41`), а документ в
  корпусе — `documentName`, и они уже расходятся.

## Границы

- Входит: одна чистая функция в ядре (`document_display_name`), поле `display_name` в
  `DocumentInfo`/`PagesResponse`/`Citation`, использование её сервером для `sort=title`, CLI и
  вебом (веб только печатает).
- Не входит: смена приоритета «title важнее heading» — это продуктовое решение, фиксируется
  в ADR-строке таска, а не в коде.

## Решение

Принято в PR: **`title` → `heading` → имя файла → id**. Кто-то назвал документ руками —
это главное; `heading` — то, как документ называет себя; файл — его последний сегмент без
`__`-префиксов коннектора и без хэша ingest; id — последний честный ответ. Правило
объявлено каноническим: серверный курсор, DTO и CLI перешли на него.

Отдельно решено: **очистка имени файла — часть правила, а не браузера**. `fileLabel`
(`__`-сегменты, хэш ingest, даты) жил в `lib/format.ts`, и сервер о нём не знал; перенос
правила без переноса очистки выдал бы `pipeline__host__act-41.pdf` там, где браузер
печатал `act-41.pdf`. Теперь это `ocrrag_core.titles.file_label`, и обе стороны зовут её.

## Решение (исходная постановка)

Порядок: `title` (кто-то назвал руками — это главное) → `heading` (OCR прочитал заголовок) →
`source_name` → `source` (последний компонент) → `document_id`. Это правило веба, и оно
объявляется каноническим: серверный курсор и CLI переходят на него. Если решат иначе —
меняется одна функция, а не три.

## Шаги

1. `core/titles.py`: `document_display_name(title, heading, source_name, source, document_id, fallback)`.
2. `services/views.py`: `_corpus_name` и `DocumentInfo.from_stat` используют её; `display_name`
   добавляется в DTO (аддитивно, дефолт `""`).
3. `sort == "title"` сортирует по `display_name`, а не по своей копии правила.
4. `Citation` получает `document_title` (см. `web-citation-claim`) — тем же вызовом на сервере;
   если таск идёт первым, поле добавляется здесь и цитата перестаёт спрашивать имя у корпуса.
5. `apps/cli/render.py`: `document_name` удаляется, CLI читает `display_name`.
6. `apps/web/src/lib/format.ts`: `documentName()` перестаёт собирать приоритеты — либо удаляется,
   либо становится `doc.display_name || 'Документ'`. `format.test.ts` переписывается на
   «печатаем то, что пришло».

## DoD

- `make check` зелёный; `apps/api/tests/test_contract.py` фиксирует `display_name` в схеме.
- Тест на одном наборе из трёх документов (только `title`; только `heading`; только `source`)
  даёт одинаковое имя в строке корпуса, в `sort=title` и в цитате.
- `grep -rn "heading" apps/web/src/lib/format.ts` — пусто: приоритет больше не в браузере.

## Результат

**Одна функция.** `ocrrag_core.titles.document_display_name(title, heading, source_name,
source, document_id)` + `file_label(source)` рядом с ней. Ни один вызывающий больше не
перечисляет приоритеты.

**Имя едет на проводе.** `display_name` добавлен в `DocumentInfo`, `IngestReport`,
`PagesResponse` (и в сервисный `DocumentPages`, из которого API его переносит). Поле
аддитивное с дефолтом `""`, поэтому старые payload'ы не ломаются. `sort=title` сортирует
`naming.corpus_name(stat)` — то же значение, которое печатает строка корпуса, поэтому
порядок и подписи больше не могут разойтись.

**CLI** печатает `display_name`; `document_name(...)` остался как честный fallback для
строки, у которой нет DTO, и в той же очерёдности.

**Веб только печатает.** `documentName()` стал `display_name || 'Документ без названия'` —
приоритеты из браузера ушли (`grep heading apps/web/src/lib/format.ts` пуст по существу
правила). `useDocumentPages` и `useSessionSources` больше не предпочитают OCR-заголовок
своей волей: подпись вкладки цитаты и заголовок экрана документа совпадают с тем, что
печатает строка корпуса. `fromFile` (моноширинный набор для документа, названного файлом)
считается сравнением имени с `fileLabel(...)`, а не отсутствием `title`.

**Размер.** `views.py` был 505 строк при пороге 500 (гейт уже красный на `main`), поэтому
правило вынесено в новый `services/naming.py`, а `_corpus_name` удалён: файл стал 497.
`types.py` не тронут — property на `DocumentStat` оказалась не нужна, CLI печатает DTO.

## Проверено

- `apps/web`: `tsc --noEmit`, `eslint .` — чисто; `prettier --check` по изменённым файлам —
  чисто; `vitest run` — **729 passed** / 79 файлов (было 731: два теста браузерной цепочки
  заменены тремя тестами «печатаем то, что пришло»); `vite build` — см. ниже.
- Python (копия с `requires-python = ">=3.11"`; **репозиторий остаётся на `>=3.12`**):
  полный прогон `packages/core/tests apps/cli/tests services/tests apps/api/tests tests` —
  **27 падений, ровно те же, что и на `main`** (baseline снят до правок: `test_agy_quota` 3,
  `test_deep_v2_rows` 6, `test_wire_vocab` 5 (артефакт 3.11: `Literal`-алиасы),
  `test_arch_rules` 4, `test_size_check` 1, `apps/api` 7, `test_jobs_recovery` 1).
  Новых нет.
- Новое: `TestOneNamePerDocument` в `packages/core/tests`, тест `/info`-стиля строка CLI,
  `test_one_document_has_one_name_in_the_row_the_order_and_the_report` в
  `services/tests/test_service.py` (строка, `sort=title` и отчёт дают одно имя),
  `display_name` в трёх схемах — `apps/api/tests/test_contract.py`.
- `arch_check.check_scope` — 0 нарушений; `size_check` — ровно baseline-сообщения, новых
  файлов сверх порога нет; `web_size_check` — `format.ts` 558 → 551 (baseline понижен),
  `client.ts` 448 при baseline 445 — предсуществующее, файл не тронут.
- `export_wire_vocab.py --check` — артефакт актуален.

## Проверено в песочнице (2026-11-12, Python 3.11.2)

Предыдущая сверка гоняла Python на копии дерева с `>=3.11`, потому что репозиторий требовал
3.12. После `d1-python311-compat` этого не нужно: `requires-python = ">=3.11"`, и гейт
запускается как есть.

- `make check` — зелёный целиком (ruff, `arch_check`, `size_check`, pyright, `pytest`
  unit+conformance, `docs_check`).
- `make ui-check` — зелёный целиком; `ui-types` пересобрал `schema.d.ts` и `lib/wire.ts`
  без расхождений, `design`, `web-size`, `web-boundary`, `prettier`, `eslint`, `tsc`,
  `vitest` (865 тестов, 100 файлов), `vite build`. Baseline `format.ts` 551 держится.
- DoD-грep `grep -rn "heading" apps/web/src/lib/format.ts` — пусто (exit 1): правило в
  браузере больше не живёт, `documentName()` печатает `display_name`.
- `apps/api/tests/test_contract.py:149` требует `display_name` в трёх схемах;
  `services/tests/test_service.py:247` — строка корпуса, `sort=title` и отчёт дают одно имя;
  `packages/core/tests/test_pure_functions.py:140` — `TestOneNamePerDocument`.
- **Не проверено:** `make ui-e2e` — Chromium в этой среде не скачивается (нет CDN Playwright
  и системного браузера). Браузерный прогон остаётся за `d10-browser-smoke`.
