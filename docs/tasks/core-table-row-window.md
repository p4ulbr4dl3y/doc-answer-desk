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
  - packages/core/tests/test_snippet.py
  - services/src/ocrrag_services/search_views.py
  - services/tests/test_search_snippet.py
  - apps/api/tests/test_api.py
  - docs/API.md
  - docs/tasks/core-table-row-window.md
depends_on: [web-snippet-plain]
status: doing
dod:
  - wire-carries-header-and-row
  - citation-carries-row
  - header-rule-has-test
  - additive-wire-no-port-bump
  - targeted-gates-green
---

# core-table-row-window: шапка и строка таблицы едут на проводе

## Зачем

Строка поиска и окно цитаты печатают таблицу плоским текстом с меткой `| ` и
разделителем `·` (ADR-0098). Метка говорит «это запись, а не фраза», но не говорит, под
какой колонкой стоит число. Структура есть только у страницы (`Block.tables`), а у
`SearchHit` и `Citation` — нет.

ADR-0112: поиск и цитата получают `table_row` — шапку и ячейки совпавшей строки — из
того же чанка, который retrieval уже вернул. Ретрив не меняется: row-level retrieval
остаётся отвергнутым экспериментом
(`docs/experiments/2026-11-13-reliability/row-retrieval.md`).

## Границы

- Входит: модель `TableRowWindow`, `plain.table_grid`/`plain.table_head`/`plain.tables_of`,
  `snippet.table_row_window`, поле в `SearchHit` и в `Citation`, провод, `docs/API.md`.
- Не входит: веб-рендер (задача `web-table-row-wire`), тултип скана
  (`web-table-preview-scan`), изменение `plain_text`/`table_rows` (формат текста остаётся
  прежним: метка `| ` и `·` не уходят).

## Шаги

1. `types.py` — модель рядом с `TableData`, до `Citation`:

   ```python
   class TableRowWindow(Spec):
       header: tuple[str, ...] = ()
       cells: tuple[str, ...] = ()
   ```

   и поле в `Citation`:

   ```python
   table_row: TableRowWindow | None = None
   ```

   Комментарий: окно показывает одну строку, поэтому шапка едет с ней; без шапки число
   читается без названия колонки (ADR-0098, ADR-0112). Дефолт `None` — старые цитаты
   рисуются текстом.
2. `plain.py`:
   - `_table_grid` -> публичный `table_grid(table: TableData) -> list[list[str]]`
     (внутренние вызовы и `__all__` обновить);
   - `tables_of(text: str) -> list[TableData]` — таблицы текста тем же обходом, что уже
     делает `plain_text` (полные `<table>` + `_plain_tail` для обрезанной). `plain_text`
     переписать на него, поведение не менять (тесты `test_plain.py` остаются зелёными);
   - `table_head(table: TableData) -> tuple[str, ...]` — шапка или `()`. Флаги ячеек
     первой строки решают первыми; иначе правило `page-table.ts:hasHeaderRow`: первая
     строка называет колонки, если ни одна её непустая ячейка не является значением и
     хотя бы одна колонка под ней состоит из значений. «Значение» здесь — ячейка с
     цифрой или прочерк/`н/д` (`_says_value`); полный `readNumber` в ядро не тянем, это
     UI-решение о выравнивании. Комментарий в коде ссылается на `apps/web/src/lib/
     page-table.ts` и `number.ts`, как `snippet.py` ссылается на `match.ts`.
3. `snippet.py` — `table_row_window(text: str, *, claim: str) -> TableRowWindow | None`:
   - `body = plain_text(text)`; `offset = _match_offset(body, claim)`; нет совпадения ->
     `None`;
   - строка окна — та, что содержит `offset`; она обязана начинаться с `ROW_MARK`, иначе
     `None` (совпадение в прозе — не повод рисовать таблицу);
   - ячейки строки — её текст без метки; таблица ищется в `tables_of(text)`, строка — по
     равенству `CELL_DIVIDER.join(непустые ячейки) == текст строки` (обе стороны собраны
     из одних данных, поэтому равенство точное и не ломается на `·` внутри ячейки);
   - `header = table_head(table)`, если совпавшая строка не сама шапка, иначе `()`;
     `cells` — непустые ячейки строки;
   - строка не нашлась (окно обрезало ячейку, таблица не разобралась) -> `None`: клиент
     печатает текст, как раньше.
4. `services/search_views.py` — поле `table_row: TableRowWindow | None = None` в
   `SearchHit` и заполнение в `from_hit`:
   `table_row=table_row_window(hit.chunk.text, claim=claim) if claim else None`.
   Комментарий: окно остаётся текстом (копирование, `has_table_row`), `table_row` —
   то же место структурой.
5. `pipeline_answer._finalize` — авто-цитата заполняет `table_row` тем же вызовом
   (`claim=answer.text`). Цитаты, которые собрал плагин-answerer, поля не имеют и
   рисуются текстом: это известная граница, а не забытое место.
6. `__init__.py` — экспорт `TableRowWindow`, `table_grid`, `table_head`, `tables_of`,
   `table_row_window` (публичная поверхность ядра, ARCH035).
7. `docs/API.md` — `/v1/search` (хит: поле `table_row`, `{header[], cells[]}`, `null` у
   прозы) и `citations[]` в ответе `ask` (`table_row` рядом с `snippet`).

## Тесты

- `test_plain.py`: `table_grid` повторяет merge (уже есть кейсы — перевести на публичное
  имя), `table_head` — по флагам, по значениям и «шапки нет» (таблица из слов),
  `tables_of` — целая, обрезанная, внутри абзаца.
- `test_table_row_window.py`: совпадение в средней строке -> шапка + ячейки; совпадение в
  шапке -> `header == ()`; ячейка содержит `·` -> строка всё равно найдена; проза ->
  `None`; обрезанная таблица (чанк кончился) -> строка найдена; `ё`/`е` и стемы — как в
  `test_snippet.py`.
- `test_search_snippet.py`: хит таблицы несёт `table_row`, хит прозы — `None`.
- `apps/api/tests/test_api.py`: в ответе `/v1/search` поле видно и сериализуется как
  `{header, cells}`; старый клиент без поля не ломается (аддитивность).

## Гейты

`main` локально не зелёный: `ruff format --check` ругается на два файла в
`docs/experiments/`, `pytest` падает на `tests/test_size_check.py` (baseline
`scripts/export_wire_vocab.py`). Это чужие долги — их не править. Работа принимается по
правилу «ни одной новой ошибки»:

```
uv run ruff check packages/core/src services/src apps/api/tests/test_api.py
uv run ruff format --check packages/core/src services/src apps/api/tests/test_api.py
uv run pytest -q packages/core/tests services/tests apps/api/tests/test_api.py
uv run python scripts/arch_check.py
uv run python scripts/size_check.py
uv run --with pyright pyright -p packages/core
```

## DoD

- `SearchHit.table_row` и `Citation.table_row` заполнены для совпадения в таблице и
  `None` для прозы и для неразобранной таблицы.
- Формат `plain_text` не изменился: `| `, `·`, повтор merge — тесты `test_plain.py`
  зелёные без правок ожиданий.
- Провод аддитивен: `port@` не бампается, старые записи без поля читаются.
- Новых падений в перечисленных гейтах нет.
