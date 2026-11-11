---
id: s1-heading-offer
owner: arena
scope:
  - docs/tasks/s1-heading-offer.md
  - docs/adr/0091-heading-is-an-offer.md
  - docs/adr/0032-document-titles.md
  - docs/adr/0033-production-ingest.md
  - docs/ADR_INDEX.md
  - docs/OPEN_TASKS.md
  - docs/tasks/README.md
  - docs/API.md
  - docs/design/journal.md
  - scripts/web_size_baseline.json
  - packages/core/src/ocrrag_core/titles.py
  - packages/core/src/ocrrag_core/__init__.py
  - packages/core/tests/test_pure_functions.py
  - services/src/ocrrag_services/naming.py
  - services/src/ocrrag_services/page_views.py
  - services/src/ocrrag_services/use_cases/retrieval.py
  - services/src/ocrrag_services/use_cases/documents.py
  - services/src/ocrrag_services/jobs/batch.py
  - services/tests/test_service.py
  - apps/api/src/ocrrag_api/batch_schemas.py
  - apps/api/tests/test_api.py
  - apps/cli/src/ocrrag_cli/render.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/lib/corpus.ts
  - apps/web/src/lib/corpus.test.ts
  - apps/web/src/components/DocumentRow.tsx
  - apps/web/src/components/DocumentRow.test.tsx
  - apps/web/src/components/VerificationDock.tsx
  - apps/web/src/routes/CorpusScreen.tsx
  - apps/web/src/routes/CorpusScreen.test.tsx
  - apps/web/src/routes/corpus/SelectionBar.tsx
  - apps/web/src/routes/corpus/useBulkJob.ts
depends_on: [s1-one-way-in]
status: review
dod:
  - unnamed-document-is-called-by-its-file
  - heading-is-printed-as-an-offer
  - one-and-many-headings-can-be-adopted
  - checks-green
---

# s1-heading-offer: заголовок OCR — предложение, а не название

## Цель
OCR-заголовок перестаёт быть названием документа по умолчанию: имя — то, что назвал
человек, иначе файл; заголовок печатается под именем и принимается явным действием
(ADR-0091).

## Что сделано
- Ядро: `document_display_name` — название от человека → файл → заголовок → id,
  `title_source` обязателен; `heading_offer` — что предложить.
- Сервисы: все вызовы правила передают `title_source`; `adopt_heading` читает заголовок
  на сервере и не переименовывает названное человеком; действие `adopt_heading` в
  batch-заданиях.
- API: `BatchRequest.action` принимает `adopt_heading`.
- CLI: запасная цепочка имени в том же порядке.
- Веб: строка описи печатает заголовок под именем; «Взять заголовок» в поле
  переименования; «Назвать по заголовку» в панели выбранных; общий `useBulkJob` для
  тегов, удаления и названий.

## Вне scope
- Хранилище и миграции: `title`/`title_source`/`heading` пишутся как раньше.
- Предложение заголовка до отправки файла и в карточке задания.
- Экран документа: заголовок там виден в тексте страницы, отдельной кнопки нет.
- Переименование на телефоне: карандаш в строке по-прежнему только на десктопе;
  массовое действие работает везде.

## DoD
`make check BASE=main`, `make ui-check`.
