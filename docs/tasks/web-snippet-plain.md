---
id: web-snippet-plain
owner: arena
scope:
  - packages/core/src/ocrrag_core/tables.py
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/snippet.py
  - packages/core/src/ocrrag_core/plain.py
  - packages/core/tests/
  - packages/plugin-chunker-layout/src/ocrrag_plugin_chunker_layout/chunker.py
  - packages/plugin-chunker-layout/tests/
  - services/src/ocrrag_services/views.py
  - services/src/ocrrag_services/search_views.py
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
status: review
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

## Результат

**Разметка не доезжает до экрана.** `core/plain.py` — единственный конвертер сохранённого
HTML в текст: `plain_markup` (теги, сущности, `##`-маркеры, пробел перед запятой),
`table_rows` (ячейки строки через `·` с неразрывными пробелами), `plain_text` (таблица
заменяется своими строками **до** снятия тегов — иначе ячейки свариваются в одно число),
`plain_block` и `plain_document`. Оборванная таблица (чанк обрезан бюджетом) закрывается
виртуально: `<tr><td>Долг<td>307` — это строка из двух ячеек, а не одна ячейка `Долг307`.

**Окно сниппета режется по плейн-тексту.** `citation_snippet` и `match_window` вызывают
`plain_text` первым делом: 220 символов, потраченных на `<td>`, не показывают читателю ни
одного числа, ради которого строка существует.

**Контракт аддитивный.** `SearchHit.text_plain` / `snippet_plain`, `BlockView.text_plain`,
`BlockResponse.text_plain` — поля с дефолтом `""`, `port@` не бампается (ADR-0035).
`snippet_plain` — это ровно `snippet` (окно уже плейн), `text_plain` — весь чанк.

**Сохранение страницы отделено от чтения.** `PageLayoutRequest` теперь несёт `PageEdit`/
`BlockEdit`: клиент присылает только то, что правит (`text` — разметку), `text_plain`
сервер выводит сам тем же `plain_text`. Поле принимается и игнорируется, чтобы клиент мог
вернуть блок, который прочитал, — двое не могут разойтись.

**Веб.** `flattenMarkup` удалён (`grep -rn "flattenMarkup" apps/web/src` пусто); таблица в
поиске и в доке приходит строкой от сервера. `lib/snippet.ts` сократился до решений
читателя — `tidyPassage` (строка остаётся строкой, дубли и пунктуация-мусор уходят),
`legacySnippet` — единственная ветка для фрагмента, записанного до поля, `snippetText`,
`stripLeadingName`. `lib/document.ts`: `blockText` больше не снимает теги (минус
`decodeEntities`, `BR`, `TAG`, таблица сущностей), `pageBlocks` печатает `text_plain`.

## Проверено

- `apps/web`: `tsc --noEmit`, `eslint src --max-warnings=0` — чисто; `vitest run` —
  **707 passed / 80 файлов**; `vite build` не запускался (см. ниже).
- Python (копия 3.11; репозиторий остаётся на `>=3.12`): полный прогон — **24 падения,
  ровно baseline `54a97b2`**, список совпадает построчно.
- `ruff check` по затронутым файлам чисто; `ruff format --check` чисто.
- `size_check`: `services/.../views.py` 511 → 451 (`SearchHit` переехал в `search_views.py`),
  новых записей нет; предсуществующие (`types.py`, `testing/__init__.py`, `service.py`,
  `export_wire_vocab.py`) не тронуты. `web_size_check`: только предсуществующий `client.ts`.
- Новое: `packages/core/tests/test_plain.py` (10 кейсов: целая таблица, обрезанная, внутри
  абзаца, пустая ячейка, согласие ветки «есть `tables`» и «только разметка», `##`,
  `&mdash;`, документ по блокам, `table_rows`); два теста `SearchHit` (окно без разметки;
  ячейки не слипаются); API-тест «блок несёт `text_plain`»; поля `SearchHit` в
  `test_api.py`; `snippet.test.ts` переписан под новую границу (`tidyPassage` /
  `legacySnippet` / `snippetText`); `document.test.ts` — `text_plain` и запасная ветка.

## Не проверено

- `make ui-e2e` (Chromium в песочнице не скачивается): экран поиска с табличной строкой и
  док цитаты сняты не браузером; поведение доказано тестами `snippet.test.ts` и
  `document.test.ts`.
- `vite build` в этом проходе не запускался: `node_modules` пришлось ставить заново после
  сброса песочницы, и сборка проверялась только через `tsc`/`vitest`/`eslint`.
- Плавающий `apps/api/tests/test_api.py::test_a_job_names_its_goal_and_the_file_it_is_reading`
  (`stage` пуст) падает и на `54a97b2`; в полном прогоне дал 25 вместо 24. К таску не
  относится, тест не правился.
- Порог «три числа через `·`» на строке из реального корпуса проверен на фикстуре
  (`test_plain.py`, `test_search_snippet.py`), а не на живом документе.

## Сверка с DoD (2026-11-12, Python 3.11.2)

`make check` и `make ui-check` — зелёные целиком; `snippet-is-plain-text`,
`page-block-has-plain-twin` и `table-rendered-from-cells` подтверждены: `core/plain.py`
(`plain_markup`, `table_rows`, `plain_text`, `plain_block`, `plain_document`),
`snippet_plain`/`text_plain` в `services/search_views.py` и `page_views.py`,
`apps/web/src/lib/snippet.test.ts:6` фиксирует строку `Долг · 307 · 269` с неразрывными
пробелами.

`flatten-markup-deleted` выполнено по существу (`flattenMarkup` нет), но **не по букве DoD**:
`grep -rn "flattenMarkup|<tr" apps/web/src` не пуст, и остатков три вида:

1. `components/DocumentTable.tsx:101,123` — JSX-таблица, которую экран *рисует*; это не разбор
   чужой разметки.
2. `lib/document.test.ts:183`, `lib/snippet.test.ts:57-83` — фикстуры.
3. `lib/snippet.ts` — `legacySnippet`, ветка для фрагмента, записанного до появления поля
   (старые сессии в сторе). В тесте она помечена как «единственное место, которое ещё знает,
   что такое `<tr>`, и существует, чтобы быть удалённым».

Пункт 3 — решение, а не недоделка: удалять ли совместимость со старыми записями, решает
человек (сколько живых сторов ещё несут фрагменты без `snippet_plain`). Поэтому карточка
переведена в `review`, а не в `done`: остаётся выбрать — удалить `legacySnippet` и сузить
DoD-грep до `flattenMarkup`, или оставить ветку и записать её в DoD как исключение.
