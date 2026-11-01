---
id: s1-ocr-ru-crops
owner: session-1
scope:
  - labs/ocr_quality.py
  - docs/experiments/2026-11-01-ocr-ru-crops.md
  - docs/experiments/2026-11-01-ocr-ru-crops.json
  - docs/tasks/s1-ocr-ru-crops.md
depends_on: [s1-ocr-ru-bench]
status: doing
dod:
  - crops-mode-in-harness
  - engines-measured-on-crops
  - rec-vs-det-separated
  - make-check-green
---

# s1-ocr-ru-crops: распознавание отдельно от детекции

## Цель
На страницах tiny проигрывает medium только на `originals` и рвётся на `distortions`
(0.321 против 0.498 - тут наоборот выигрывает). Непонятно, где именно теряется текст: детектор
не нашёл строку, или распознаватель испортил найденную. Датасет даёт 3182 кропа с эталонным
текстом - это и есть ответ.

## Что делаем
`labs/ocr_quality.py --crops <dir>`: по `crops/metadata.csv` гоняет каждый кроп через тот же
движок и считает CER по всем кропам сразу. Детекция на кропе одной строки тривиальна, поэтому
разница «страницы минус кропы» - это цена детекции и склейки, а CER на кропах - цена
распознавания.

Дополнительно считаем строк на кроп: больше одной - детектор развалил строку, ноль - потерял.

## DoD
- `--crops` в харнессе, `--crops-limit` для быстрых прогонов, JSON с постраничной выдачей.
- Tesseract и оба PP-OCRv6 прогнаны на кропах.
- `docs/experiments/2026-11-01-ocr-ru-crops.md` с таблицей «страницы / кропы» и выводом,
  какой движок теряет на детекции, а какой на распознавании.
