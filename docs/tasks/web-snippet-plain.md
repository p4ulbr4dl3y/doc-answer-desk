---
id: web-snippet-plain
owner: arena
scope:
  - packages/core/src/ocrrag_core/tables.py
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/snippet.py
  - packages/core/tests/
  - packages/plugin-chunker-layout/src/ocrrag_plugin_chunker_layout/chunker.py
  - packages/plugin-chunker-layout/tests/
  - services/src/ocrrag_services/views.py
  - services/src/ocrrag_services/page_views.py
  - services/tests/
  - apps/api/src/ocrrag_api/schemas.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/types.ts
  - apps/web/src/lib/answer.ts
  - apps/web/src/lib/answer.test.ts
  - apps/web/src/lib/document.ts
  - apps/web/src/lib/document.test.ts
  - apps/web/src/routes/SearchScreen.tsx
  - apps/web/src/components/VerificationDock.tsx
  - docs/tasks/web-snippet-plain.md
depends_on: [web-answer-normalized]
status: planned
dod:
  - snippet-is-plain-text
  - page-block-has-plain-twin
  - table-rendered-from-cells
  - flatten-markup-deleted
  - ui-check
---

# web-snippet-plain: разметка таблиц не доезжает до экрана

## Зачем

OCR отдаёт таблицу как инлайн-HTML (`<table><tr><td>`), и это правильно: это транспортный
формат. Ядро разбирает его один раз (`core/tables.py`, ADR-0031) и дальше носит `TableData`.
Но **текст чанка остаётся HTML**: чанкер укладывает в `chunk.text` исходную разметку
(`plugin-chunker-layout/tests/test_chunker.py:256` прямо проверяет `<tr` в тексте чанка).
`views.SearchHit.from_hit` кладёт в `snippet` окно этого текста — с тегами.

Следствие: браузер разбирает HTML регэкспами в двух местах и по-разному:

- `lib/answer.ts:249 flattenMarkup` — аккуратный обход `<tr>/<td>` с восстановлением строк
  (нужен, потому что «20417+20418+324» — это три числа в трёх ячейках, и без разделителя
  смысл теряется);
- `lib/document.ts:76 blockText` — грубая зачистка `<[^>]+>` для блоков страницы.

Плюс `cleanSnippet` дополнительно чистит дубли строк, мягкие переносы и `(обрезано)`. Итог —
три регэксп-машины на клиенте вместо одного поля на проводе.

## Границы

- Входит: `SearchHit.snippet_plain` и `BlockView.text_plain` (аддитивно, рядом с сырыми), сборка
  окна из плейн-текста на сервере, рендер таблиц в списке поиска из `tables`, удаление
  `flattenMarkup`.
- Не входит: `Block.text` — он остаётся HTML, потому что редактор страницы правит его и
  сохраняет обратно (`PageLayoutRequest` → `parse_tables(view.text)`).

## Шаги

1. `core/tables.py`: `plain_text(document|block) -> str` — таблица как строки, ячейки через
   разделитель, который переживает копирование (`·` с неразрывными пробелами — как уже сделано
   в `flattenMarkup`). Один источник правды, тест на трёх формах: целая таблица, обрезанная
   посередине, вложенная в абзац.
2. `core/snippet.py`: окно выбирается по плейн-тексту, а не по разметке (иначе 200 символов
   уходят на `<td>`). `match_window` получает уже нормализованный текст.
3. `services/views.py`: `SearchHit.snippet_plain` (и `snippet` остаётся для обратной
   совместимости до следующего мажора); `PageView`/`BlockView` — `text_plain`.
4. `apps/api/schemas.py`: поля в `SearchHit` и `BlockResponse` с дефолтом `""`.
5. Веб: `SearchScreen` печатает `snippet_plain`, `cleanSnippet` сокращается до «схлопнуть
   пробелы»; `flattenMarkup` удаляется (~60 строк); таблица в доке рендерится из `block.tables`,
   а если их нет — из `text_plain`.

## DoD

- `grep -rn "flattenMarkup\|<tr" apps/web/src` — пусто.
- `lib/answer.ts` минус ~70 строк; `lib/document.ts` минус ~20.
- Фикстура: чанк с таблицей из трёх ячеек даёт в списке поиска три числа, разделённые `·`,
  и они не слипаются — тест на строке из реального корпуса.
- `make ui-check`, `make check` зелёные.
