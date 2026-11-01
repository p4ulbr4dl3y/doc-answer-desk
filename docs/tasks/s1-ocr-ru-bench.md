---
id: s1-ocr-ru-bench
owner: session-1
scope:
  - labs/ocr_quality.py
  - docs/tasks/s1-ocr-ru-bench.md
  - docs/experiments/2026-11-01-ocr-ru-cpu.md
  - docs/experiments/2026-11-01-ocr-ru-cpu.json
depends_on: [s1-ocr-unlimited]
status: done
dod:
  - cer-wer-harness
  - engines-measured-on-ru-bench
  - report-with-table
  - make-check-green
---

# s1-ocr-ru-bench: качество OCR на русском, CPU-набор

## Цель
Выбрать дефолтный OCR-движок для русского на измеримых данных, а не на карточках
моделей. Меряем то, что важно пайплайну: текст страницы, порядок чтения и структуру
блоков, а не только «модель называет себя SOTA».

## Почему отдельный таск
`packages/eval` меряет retrieval и ответы на golden-set, но не качество самой OCR-стадии.
Ошибка распознавания приезжает в индекс уже как «факт»: recall падает, но причина не видна.
CER/WER по страницам даёт прямой сигнал до чанкинга.

## Датасет
`metrika-labs/ru-ocr-benchmark-hard` (CC BY 4.0, 155 страниц + 3182 кропа):
31 исходный документ в пяти вариантах — originals, scans, low-quality, print-defects,
distortions. Есть эталонный текст и координаты символов, поэтому меряется и полный
пайплайн (страницы), и распознавание отдельно от детекции (кропы).

## Движки
Тир A (CPU, эта машина):

| движок | что это | лицензия |
|---|---|---|
| `tesseract` | tesseract 5.5 + `rus`, psm 3 | Apache-2.0 |
| `ppocrv6-medium` | `PP-OCRv6_medium_det` + `metrika-labs/PP-OCRv6_medium_rec_cyrillic` | Apache-2.0 |
| `ppocrv6-tiny` | `PP-OCRv6_small_det` + `metrika-labs/PP-OCRv6_tiny_rec_cyrillic` | Apache-2.0 |
| `unlimited` | Unlimited-OCR-2 Q4_K_M ru-imatrix + патчи llama.cpp | MIT |

Тир B (GPU, отдельный трек): PaddleOCR-VL 1.5, dots.mocr, chandra-2.
Тир C (облако, потолок): Yandex Vision OCR — только при наличии ключа.

## Метрики
- `CER` — символьная ошибка (Levenshtein / длина эталона); в отчёте самого бенчмарка
  колонка `SER` - это sentence-level error rate, с нашим CER она не сравнивается;
- `WER` — словесная ошибка;
- `1-NED` — 1 − нормированное расстояние по странице;
- `exact` — доля страниц без единой ошибки;
- `pages/min`, `peak RSS` — цена качества на CPU.

Нормализация: пробелы (включая переводы строк) схлопываются в один, регистр и пунктуация
сохраняются; markdown-разметка из вывода VLM срезается, иначе модель штрафуется за таблицы.
Runaway-генерации ограничиваются `max_tokens`, страницы с обрывом считаются отдельно.

## Решение по итогам
- Дефолт на CPU - PP-OCRv6 **tiny** (`PP-OCRv6_small_det` + tiny rec): CER 0.088 против 0.244
  у Tesseract и 0.148 у medium, 24 страницы в минуту, 3.1 ГБ;
- Medium не берём: выигрывает только по CER на чистых страницах, проигрывает по WER везде,
  на искажённых страницах attention-декодер теряет половину строки, и стоит 6x времени;
- Unlimited-OCR-2 на 12 ядрах не конкурент (57 с/страница, 5 страниц из 31 с CER > 30%),
  его место - GPU-трек;
- рукопись в этот таск не входит (HWR200 / Omar-2002) - отдельный трек.

## DoD
- `labs/ocr_quality.py` считает CER/WER/1-NED по страницам и подмножествам, пишет JSON.
- Tesseract и оба PP-OCRv6 прогнаны на 155 страницах; Unlimited-OCR-2 - на подвыборке 31
  страницы (`--limit 31`, 57 с/страница), цифры воспроизводимы командами из отчёта.
- `docs/experiments/2026-11-01-ocr-ru-cpu.md` с таблицами, разбором отказов и выводом.
- `make check` зелёный (labs/ в линте, но без ANN/T20 — это зона экспериментов).
