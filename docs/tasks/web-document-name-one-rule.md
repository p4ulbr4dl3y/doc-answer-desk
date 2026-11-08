---
id: web-document-name-one-rule
owner: arena
scope:
  - packages/core/src/ocrrag_core/titles.py
  - packages/core/src/ocrrag_core/__init__.py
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
  - apps/web/src/lib/format.ts
  - apps/web/src/lib/format.test.ts
  - apps/web/src/lib/answer.ts
  - docs/tasks/web-document-name-one-rule.md
depends_on: []
status: planned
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

## Решение (принять в PR, поставить в шапку файла)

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
