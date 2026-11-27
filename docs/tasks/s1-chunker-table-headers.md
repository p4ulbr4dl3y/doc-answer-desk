---
id: s1-chunker-table-headers
owner: session-1
scope:
  - packages/plugin-chunker-layout/**
  - configs/experiments/**
  - docs/experiments/**
  - docs/tasks/s1-chunker-table-headers.md
depends_on: [s1-chunker-tuning, s1-golden-set, s1-chunk-size-vs-rerank]
status: done
dod:
  - header-repeated-in-every-part
  - row-never-torn-between-parts
  - regression-tests-without-network
  - chunker-conformance-green
  - paired-measurement-against-baseline
  - make-check-green
---

# s1-chunker-table-headers: шапка таблицы и целостность строки

## Почему

Отчёт `2026-10-30-chunk-size-vs-rerank.md` оставил два дефекта чанкера, которые не лечатся
размером окна:

- **D1.** Если шапка таблицы нарисована через `<td rowspan>`, а не `<th>`, чанкер её не
  узнаёт. Первая часть таблицы начинается с шапки, остальные - сразу с данных.
- **D2.** Строка таблицы рвётся между чанками: следующий чанк начинается с `</td>` или
  `<td>` без `<tr>`, то есть с невалидного HTML.

Оба подтверждены SQL по `eval_chunks`, а не на глаз.

## Доказательства до правки

Namespace `distill-ocr_uocr2-q4km-ru-20261028_giga_1024_5280a270`, документ
`e0c4b1a13981ccf5` (`finance__data-nalog-ru__planinform14_1516-6f156f0b`):

```sql
select order_idx, page_from, left(text, 300)
from eval_chunks
where ns='distill-ocr_uocr2-q4km-ru-20261028_giga_1024_5280a270'
  and document_id like 'e0c4b1a13981ccf5%'
  and order_idx between 9 and 20
order by order_idx;
```

- D1: `order_idx=11` начинается с `<td rowspan="2">Код строки`; `12..17` начинаются с
  `<tr><td>...` и шапки не содержат.
- D2: `order_idx=19` начинается с `</td><td>0,0000...` - продолжение строки, разорванной
  между чанками 18 и 19.

## Причины

D1. `_header_split` считал шапкой только ведущие строки с `<th>`. Многоуровневая шапка
«Код строки / На начало / На конец» в этих таблицах - это `<td rowspan="2">` без единого
`<th>`. Правило расширено: шапка - ведущие `<th>`-строки, либо первая строка, где **две или
более** непустых ячейки объявляют `rowspan`/`colspan`; глубина шапки - максимальный
`rowspan` (`colspan` глубину не увеличивает). Одна ячейка со span - это строка данных
(случай vcot-списков), а не шапка.

D2, две независимые причины:

1. OCR теряет закрывающий `</tr>` последней строки перед `</table>`. `ROW_RE` требует оба
   тега, `_split_table` видит «текст вне строк» и отказывается от структурного реза, после
   чего `_split_markup` режет по тегам и оставляет кусок, начинающийся с `</td>`.
   Исправление: `_close_dangling_row` вставляет `</tr>` перед `</table>`, если последняя
   `<tr>` не закрыта. Усечённая таблица без `</table>` не трогается.
2. Счёт BPE не аддитивен. `_row_to_rows` вычитал оценку обвязки из внутреннего бюджета, и
   собранная строка оказывалась на 1 токен больше 800 (экология, `p93-b0`, ячейка 9013
   символов), после чего структурный рез отказывал и включался теговый fallback.
   Исправление: `_cell_rows` измеряет уже собранные строки и сужает внутренний бюджет на
   фактический перебор, до 8 итераций.

Дополнительно `_split_markup` стал строко-атомарным: `_row_segments` группирует теги в
`<tr>...</tr>`, граница части может упасть только между строками. Фрагмент полной таблицы
переоткрывается как `<tr>` (`_as_row`); усечённая таблица сохраняет прежний lossless-контракт.
Рез markup вынесен из ветки «только таблица»: текстовый блок с HTML больше не режется по
словам (иначе чанк начинался с `colspan="3">`).

Найден и исправлен побочный баг: если шапка не помещалась рядом со строкой, retry
`_table_parts` без шапки терял её строки; теперь в retry уходят все строки.

## Что изменено

- `packages/plugin-chunker-layout/src/ocrrag_plugin_chunker_layout/chunker.py`:
  `_close_dangling_row`, `_span`, `_header_split`, `_cell_rows`, `_row_to_rows`,
  `_split_table`, `_row_segments`, `_as_row`, `_split_markup`, `_split_unit`,
  `HEADER_BUDGET_DIVISOR = 2`.
- `packages/plugin-chunker-layout/tests/test_chunker.py`: четыре регрессионных теста
  (`test_td_rowspan_header_repeats_in_every_part`, `test_lone_span_cell_is_not_a_header`,
  `test_unterminated_last_row_is_still_split_as_rows`,
  `test_oversized_cell_is_split_between_cells_not_inside_markup`). Два из них падают на
  старом коде. Тесты без сети, на фикстурном токенайзере.

## Проверка

- До правки: `pytest` - два новых теста красные; после - 39 тестов плагина зелёные,
  conformance `chunker@1` зелёный.
- Аудит корпуса (`subset30`, точный токенайзер): 518 → 541 чанк (+4.4%); ни один чанк не
  начинается с `<td`/`</td>`; 13 чанков начинаются с `<tr>` - это переоткрытые строки
  сломанных таблиц, не разрыв ячейки; ни один чанк не начинается с атрибута тега.
- Документ `e0c4b1a13981ccf5`: 25 → 37 чанков; шапка p2 (275 токенов) повторяется во всех
  12 частях, p3-b0 разложена на 3 структурные части, каждая начинается с `<table><tr><th>`.
- Цена: потолок повтора шапки - половина бюджета (`HEADER_BUDGET_DIVISOR = 2`); без этого
  шапка на 275 токенов не помещалась рядом со строкой-ответом.

## Результат

Парный прогон dev против `replay-giga-dense-rerank.yaml` (800/120, тот же эмбеддер и
реранкер), спека `configs/experiments/replay-giga-dense-rerank-table-headers.yaml`,
namespace `..._4d94fcac`. Отчёт: `docs/experiments/2026-10-30-chunker-table-headers.md`.

| Метрика (dev, 50 отвечаемых) | до | после | Δ, 95% CI |
| --- | ---: | ---: | --- |
| recall@10 | 1.0000 | 0.9733 | −0.0267 [−0.0733, 0.0000] |
| recall@40 | 1.0000 | 1.0000 | 0 |
| doc_recall@10 | 1.0000 | 1.0000 | 0 |
| mrr@10 | 0.9212 | 0.9162 | −0.0050 [−0.0150, 0.0000] |
| nDCG@10 | 0.9365 | 0.9256 | −0.0109 [−0.0303, 0.0000] |

Структурно: чанков с `<td>`/`</td>` в начале 9 → 0; чанков 518 → 541 (+4.4%); частей p2
с шапкой `<td rowspan="2">` 1 → 12. Вопросы `gs-010` и `gs-031` - единственные изменения;
оба разобраны в отчёте (артефакт владельцев цитаты и конкуренция повторённых шапок).

**Вердикт:** структурно принято, retrieval-выигрыша нет (нулевой результат с объяснённым
минусом на двух вопросах). Дефолты `800/120` и `HEADER_BUDGET_DIVISOR = 2` не менялись.

| DoD | Где |
|---|---|
| `header-repeated-in-every-part` | тест `test_td_rowspan_header_repeats_in_every_part`; SQL: p2 1 → 12 частей с шапкой |
| `row-never-torn-between-parts` | тесты `test_unterminated_last_row_is_still_split_as_rows`, `test_oversized_cell_is_split_between_cells_not_inside_markup`; SQL: 9 → 0 чанков с `<td`/`</td>` в начале |
| `regression-tests-without-network` | `packages/plugin-chunker-layout/tests/test_chunker.py`, 39 passed |
| `chunker-conformance-green` | `make check` |
| `paired-measurement-against-baseline` | отчёт, таблица бутстрэпа; recall@40 без изменений, nDCG@10 −1.1 п.п., CI накрывает ноль |
| `make-check-green` | `make check` |
