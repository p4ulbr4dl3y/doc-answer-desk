---
id: web-wire-vocab
owner: arena
scope:
  - packages/lib-storage/src/ocrrag_lib_storage/**
  - services/src/ocrrag_services/__init__.py
  - services/src/ocrrag_services/service.py
  - scripts/export_wire_vocab.py
  - scripts/web_size_check.py
  - tests/test_wire_vocab.py
  - Makefile
  - apps/web/src/lib/wire.ts
  - apps/web/src/api/stream/**
  - apps/web/src/lib/access.ts
  - apps/web/src/lib/citation.ts
  - apps/web/src/lib/citation.test.ts
  - apps/web/src/lib/jobs.ts
  - apps/web/src/lib/jobs.test.ts
  - apps/web/src/lib/search.ts
  - apps/web/src/lib/search.test.ts
  - apps/web/src/lib/format.ts
  - apps/web/src/lib/format.test.ts
  - apps/web/src/routes/DocumentScreen.tsx
  - apps/web/src/features/document/components/**
  - apps/web/src/components/VerificationDock.tsx
  - scripts/web_size_baseline.json
  - apps/web/src/lib/access.test.ts
  - apps/web/src/lib/review.ts
  - apps/web/src/lib/review.test.ts
  - apps/web/src/lib/corpus.ts
  - apps/web/src/lib/upload.ts
  - apps/web/src/lib/corrections.ts
  - apps/web/src/components/Uploads.tsx
  - apps/web/src/components/LiveSteps.tsx
  - apps/web/src/components/LiveSteps.test.tsx
  - docs/tasks/web-wire-vocab.md
  - docs/adr/0077-web-vocabulary-is-generated.md
status: doing
dod:
  - vocabulary-generated-from-python
  - ui-check-fails-on-stale-vocabulary
  - python-test-agrees-with-modules
  - no-hand-copied-token-set-in-lib
  - unknown-token-degrades-instead-of-dropping
  - ui-check
---

# web-wire-vocab

Веб не знает имён плагинов, но знал их **словари**: `StepKind`, `JobKind`, типы блока,
scopes, provenance-ключи, форматы загрузки — копиями в `lib/`. Копии разошлись с сервером
(9 типов блока из 12, свой `DOUBT_ORDER`, свой `PROVENANCE_ATTRS` после ADR-0065), и
расхождение видно только пользователем. Задача делает источник один: словарь печатается
из Python в `apps/web/src/lib/wire.ts` и проверяется тем же гейтом, что `schema.d.ts`.
Решение и альтернативы — `docs/adr/0077-web-vocabulary-is-generated.md`.

## Что сделано

| Шаг | Где |
|---|---|
| Экспортёр словаря (AST, без импорта тяжёлых пакетов) | `scripts/export_wire_vocab.py` |
| Список форматов загрузки как одна константа | `packages/lib-storage/.../uploads.py` → `UPLOAD_MEDIA_TYPES` |
| Публичный реэкспорт `PROVENANCE_ATTRS` | `services/src/ocrrag_services/__init__.py`, `service.py` |
| Гейт в CI | `Makefile` (`ui-types` пишет, `ui-check` падает на диффе) |
| Генерируемый файл вне лимитов размера | `scripts/web_size_check.py` (`GENERATED`) |
| Сверка статического чтения с модулями | `tests/test_wire_vocab.py` |
| Клиент берёт токены из словаря | `lib/{access,review,corpus,upload,corrections}.ts`, `api/stream/events.ts` |
| Незнакомый токен деградирует, а не выбрасывается | `api/stream/events.ts`, `components/LiveSteps.tsx`, `lib/review.ts` |
| Подписи для трёх забытых типов блока | `lib/corrections.ts` (`footnote`, `caption`, `other`) |
| Пределы поиска и страницы — из словаря, не из своих чисел | `lib/search.ts` → `BOUNDS` |
| Исчерпывающий `jobTone`: новый `JobState` — ошибка компиляции | `lib/jobs.ts`, `lib/jobs.test.ts` |
| Цитата несёт `block_ids` до подсветки на странице | `lib/citation.ts`, `lib/search.ts` (`?blocks=`), `routes/DocumentScreen.tsx` → `PageEditing.citedBlocks` → `DocumentView` |
| Мёртвый код удалён | `lib/steps.ts` (файл целиком), `matchKindLabel`, `jobGoalLabel` |
| Форматирование не красное на `main` | `components/Answer.tsx`, `components/QuestionIndex.test.tsx` |

## Что осталось (вне этой задачи)

Пункты 1, 2 и 4 из плана — серверные, и здесь они не проверяемы: в песочнице нет Python
3.12 (`uv` ставится, а `python-build-standalone` с GitHub блокируется), поэтому
`apps/api`, `services` и перегенерация `schema.d.ts` остаются на CI.


- `capabilities` (`bbox`, `tables`, `layout`) не публикуются в `/info` — это новое поле
  контракта, отдельный ADR.
- `DOUBT_WORD`/`DOUBT_NOTE` остаются русскими в `lib/review.ts`: это язык, а не токен.
- Рантайм-словарь (`GET /v1/vocabulary`) не нужен, пока клиент один; вернуться, если
  появится второй клиент не на TypeScript.

## Проверка

```
make ui-types      # печатает api/schema.d.ts и lib/wire.ts
make ui-check      # падает, если любой из двух файлов отличается от напечатанного
uv run pytest -q tests/test_wire_vocab.py
```
