---
id: s1-uocr-label-fidelity
owner: session-1
scope:
  - packages/lib-uocr-format/**
  - packages/plugin-ocr-unlimited/**
  - packages/plugin-chunker-layout/**
  - packages/eval/**
  - docs/tasks/s1-uocr-label-fidelity.md
depends_on: [s1-ocr-unlimited, s1-ocr-tolerance, s1-chunker-table-headers]
status: done
dod:
  - label-aliases-mapped
  - unknown-labels-counted
  - cross-page-table-headers-deduped
  - make-check-green
  - eval-green
---

# s1-uocr-label-fidelity: метки OCR и повтор шапки таблицы

## Цель
Убрать две потери, которые видны на реальном корпусе, но не ломают страницу:

1. Парсер знает 12 меток блока, всё остальное молча становится `other`. На корпусе
   `~/work/corpus/distill-ocr` (130 документов, 3285 страниц) это **661 блок на ~307
   страницах**: `aside_text` 451, `chart` 114, `image_footnote` 69, `ref_text` 20,
   `seal` 3, `algorithm` 2, `table_footnote`/`page_foot` по 1. Потеря типа не видна ни в
   IR, ни в eval-отчёте.
2. Когда таблица продолжается на следующей странице, вторая шапка попадает в тот же
   чанк: **31 чанк из 2865 (1.1%), 223 строки, 2 документа**. Дедуп применяется только к
   соседним блокам разных страниц; таблицы, разделённые текстом, и части одного
   разбиения не трогаем - там шапка ещё несёт смысл.

## Что меняется
- `TO_BLOCK_TYPE` получает алиасы чекпойнта: `chart`/`figure`/`picture`/`img`/`seal`
  -> `figure`; `image_footnote`/`table_footnote`/`page_footnote`/`page_foot` -> `footnote`;
  `aside_text`/`ref_text`/`algorithm` -> `text`; `append_*`/`cross_*` -> базовая метка.
- `ParsedPage.unknown_labels` считает метки вне таблицы; движок складывает их в
  `Document.attrs["unknown_labels"]`, replay и eval-отчёт печатают так же, как
  `recovered_blocks`/`dropped_blocks`. Потеря класса становится числом.
- Чанкер дедуплицирует ведущие строки второй таблицы, только если две таблицы соседние,
  из разных страниц и лежат в одном чанке. Сравнение по нормализованному ключу строки
  (без тегов, регистр, пробелы); не больше 5 строк; таблица не может остаться без строк.
  Количество снятых строк видно в `Chunk.attrs["deduped_header_rows"]`.

IR (`Page`, `Block`, `Document`) не меняется, версия порта `ocr@1` та же.

## DoD
- алиасы покрыты табличным тестом, `unknown_labels` проверен на синтетике и recovery;
- шапка снимается только у соседней таблицы из другой страницы в одном чанке;
- `make check` и `make eval` зелёные; на корпусе неизвестных меток 0.

## Результаты
Заполняется после прогона.

- Корпус `~/work/corpus/distill-ocr` (100 документов с raw-строками, 2865 чанков):
  `unknown_labels` 661 -> 0, типы `chart`/`seal`/`image_footnote`/`aside_text` больше не
  схлопываются в `other`. Текст блоков не изменился, только тип.
- Повтор шапки снят в 31 чанке (1.1%), 223 строки, 2 документа; заметно в
  `Chunk.attrs["deduped_header_rows"]`. В отдельных чанках шапка остаётся на месте.
- `make check` и `make eval` зелёные.
