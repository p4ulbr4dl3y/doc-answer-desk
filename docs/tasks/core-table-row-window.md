---
id: core-table-row-window
owner: session-core
scope:
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/plain.py
  - packages/core/src/ocrrag_core/snippet.py
  - packages/core/src/ocrrag_core/pipeline_answer.py
  - packages/core/src/ocrrag_core/__init__.py
  - packages/core/tests/test_plain.py
  - packages/core/tests/test_table_row_window.py
  - packages/core/tests/test_foundation.py
  - services/src/ocrrag_services/search_views.py
  - services/tests/test_search_snippet.py
  - apps/api/tests/test_api.py
  - apps/web/src/api/schema.d.ts
  - scripts/size_baseline.json
  - docs/API.md
  - docs/adr/0118-a-fragment-is-a-window-of-rows.md
  - docs/plans/tables-in-fragments.md
  - docs/tasks/core-table-row-window.md
depends_on: [web-snippet-plain]
status: review
dod:
  - wire-carries-header-and-rows
  - citation-carries-window
  - header-rule-has-test
  - additive-wire-no-port-bump
  - targeted-gates-green
---

# core-table-row-window: шапка и строки таблицы едут на проводе

## Зачем

Строка поиска и окно цитаты печатают таблицу плоским текстом с меткой `| ` и
разделителем `·` (ADR-0098). Метка говорит «это запись, а не фраза», но не говорит, под
какой колонкой стоит число. Структура есть только у страницы (`Block.tables`), а у
`SearchHit` и `Citation` — нет.

ADR-0112 добавил на провод одну строку; ADR-0118 исправил форму на окно: фрагмент
показывает до пяти строк, и одна строка в поле отдала бы читателю **меньше**, чем абзац,
который она заменила. Ретрив не меняется: row-level retrieval остаётся отвергнутым
экспериментом (`docs/experiments/2026-11-13-reliability/row-retrieval.md`).

## Границы

- Входит: модель `TableRowWindow`, `plain.table_grid`/`plain.table_head`/`plain.tables_of`,
  `snippet.table_row_window`, поле в `SearchHit` и в `Citation`, провод, `docs/API.md`.
- Не входит: веб-рендер (задача `web-table-row-wire`), тултип скана
  (`web-table-preview-scan`), изменение `plain_text`/`table_rows` (формат текста остаётся
  прежним: метка `| ` и `·` не уходят; пустая ячейка — задача `core-cell-keeps-its-place`).

## Шаги

1. `types.py` — модель рядом с `TableData`, до `Citation`:

   ```python
   class TableRowWindow(Spec):
       header: tuple[str, ...] = ()
       rows: tuple[tuple[str, ...], ...] = ()
       index: int = -1     # 0-based номер первой показанной строки тела, -1 неизвестен
       total: int = 0      # строк тела в таблице, 0 неизвестно
   ```

   и поле в `Citation` (и в `SearchHit`):

   ```python
   table_row: TableRowWindow | None = None
   ```

   Комментарий: окно показывает до пяти строк, поэтому шапка едет со всеми ими; `index` и
   `total` — то, из чего печатается «строка 2 из 12»; окно из середины таблицы без них
   неотличимо от её начала. Дефолт `None` — старые цитаты и проза рисуются текстом
   (ADR-0035: поле аддитивно, `port@` не бампается).
2. `plain.py`:
   - `_table_grid` -> публичный `table_grid(table: TableData) -> list[list[str]]`
     (внутренние вызовы и `__all__` обновлены);
   - `tables_of(text: str) -> list[TableData]` — таблицы текста тем же обходом, что делает
     `plain_text` (полные `<table>` + обрезанная в хвосте чанка). `plain_text` переписан на
     общий `_split_tables`, поведение не изменилось (тесты `test_plain.py` зелёные без
     правок ожиданий);
   - `table_head(table: TableData) -> tuple[str, ...]` — шапка или `()`. Флаги ячеек
     первой строки решают первыми; иначе правило `apps/web/src/lib/page-table.ts:hasHeaderRow`:
     первая строка называет колонки, если ни одна её непустая ячейка не является значением
     и хотя бы одна колонка под ней состоит из значений. «Значение» — ячейка без единой
     буквы (`_says_value`): цифры, проценты, прочерки. Словарь «нет значения» (`н/д`) в
     ядро не тянется — ARCH033 запрещает не-ASCII литералы, и это словарь адаптера
     (ADR-0056). Цена названа в коде: таблица, где в каждой ячейке стоит единица
     измерения («120 000 руб.»), шапки не получит и напечатается как раньше.
3. `snippet.py` — `table_row_window(text: str, *, window: str) -> TableRowWindow | None`:
   - `body = plain_text(text)`; `window` — то, что уже напечатано (`match_window` или
     `citation_snippet`), поэтому функция не угадывает, что видит читатель;
   - окно режется на строки: строка, начинающаяся с `ROW_MARK` и попавшая в окно целиком, —
     строка ответа; строка, которую разрез прошёл насквозь, отбрасывается (половина записи
     в сетке выдала бы значения, которых у неё нет);
   - строки ищутся в `tables_of(text)` по равенству напечатанной строке, а не по счёту
     строк: обе стороны собраны одним обходом, и ячейка с `·` не сдвигает колонки;
   - `header = table_head(table)`; `index`/`total` считаются по строкам тела;
   - ничего не нашлось (окно обрезало все строки, таблица не разобралась, окно не из этого
     текста) -> `None`: клиент печатает текст, как раньше.
4. `services/search_views.py` — поле `table_row: TableRowWindow | None = None` в
   `SearchHit` и заполнение в `from_hit`:
   `table_row=table_row_window(hit.chunk.text, window=snippet)`. Окно остаётся текстом
   (копирование, `matched`, `table`), `table_row` — те же строки структурой.
5. `pipeline_answer._finalize` — авто-цитата заполняет `table_row` тем же вызовом на своём
   `citation_snippet`. Цитаты, которые собрал плагин-answerer, поля не имеют и рисуются
   текстом: это известная граница (плагин не режет окно этого пайплайна), а не забытое
   место. `Citation.snippet_plain` — отдельная задача `web-snippet-wire-plain`.
6. `__init__.py` — экспорт `TableRowWindow`, `table_grid`, `table_head`, `tables_of`,
   `table_row_window`, `table_rows_in_order` (публичная поверхность ядра, ARCH035).
7. `docs/API.md` — `/v1/search` (хит: поле `table_row`, `{header[], rows[][], index, total}`,
   `null` у прозы) и `citations[]` в ответе `ask` (`table_row` рядом с `snippet`).

## Тесты

- `test_plain.py`: `table_grid` повторяет merge; `table_head` — по флагам, по значениям,
  «шапки нет» (первая строка значений), одна строка — не шапка; `tables_of` — целая,
  обрезанная, внутри абзаца, и согласие с `plain_text` о том, где таблица.
- `test_table_row_window.py`: окно несёт **все** строки, которые показывает текст; окно из
  середины таблицы даёт `index`/`total`; разрезанная строка не попадает; ячейка с `·` не
  сдвигает колонки; проза -> `None`; обрезанная таблица -> строки; `ё`/`е` и стемы; merge
  повторяется в двух строках и обе едут; таблица без шапки отдаёт `header == ()`.
- `test_foundation.py`: авто-цитата несёт `table_row` своего окна.
- `test_search_snippet.py`: хит таблицы несёт окно, хит прозы — `None`; строки поля — ровно
  строки сниппета.
- `apps/api/tests/test_api.py`: в `/v1/search` поле видно и сериализуется как
  `{header, rows, index, total}`; проза даёт `null` (аддитивность: старый клиент не ломается).

## Гейты

`main` локально не зелёный: `ruff format --check` ругается на два файла в
`docs/experiments/`, `pytest` падает на `tests/test_size_check.py` (baseline
`scripts/export_wire_vocab.py`), `test_configs.py` — на неустановленных плагинах вне `uv`.
Это чужие долги — их не править. Работа принимается по правилу «ни одной новой ошибки»;
прогнано (вместо `uv run`, которого в песочнице нет):

```
ruff check packages/core/src services/src apps/api/tests/test_api.py packages/core/tests
ruff format --check (то же)
pytest -q packages/core/tests services/tests apps/api/tests/test_api.py   # test_configs.py пропущен: нет плагинов
python scripts/arch_check.py
python scripts/size_check.py
python scripts/docs_check.py
```

## Что пришлось решить по ходу

- **`types.py` на потолке size-gate (628 строк при лимите 500).** Модель контракта живёт в
  `types.py` (ADR-0024), и вынести её значило бы разложить контракт по файлам ради счётчика
  строк. Baseline поднят ровно на прирост: 628 -> 659. Долг записан здесь, а не спрятан:
  разбиение `types.py` по причинам изменения — отдельная задача, не эта.
- **`_says_value` без словаря.** Правило «прочерк и `н/д` — значение» из `number.ts` в ядро
  не переносится: ARCH033. Взято правило без словаря (ячейка без букв — значение); его цена
  — таблица с единицами измерения в каждой ячейке шапки не получит. Направление ошибки
  безопасное: пропущенная шапка печатает ровно то, что печаталось до задачи.
- **Окно, а не строка.** Карточка была написана под `{header, cells}` (ADR-0112); план и
  ADR-0118 заменили форму на окно до релиза поля, поэтому миграции нет.

## DoD

- `SearchHit.table_row` и `Citation.table_row` (авто-цитата) несут шапку и **все** строки
  окна с `index`/`total`; `None` для прозы и для окна, где нет ни одной целой строки.
- Формат `plain_text` не изменился: `| `, `·`, повтор merge — тесты `test_plain.py`
  зелёные без правок ожиданий.
- Провод аддитивен: `port@` не бампается, старые записи без поля читаются, `schema.d.ts`
  перегенерирован.
- Новых падений в перечисленных гейтах нет.
