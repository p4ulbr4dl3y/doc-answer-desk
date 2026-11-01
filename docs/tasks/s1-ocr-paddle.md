---
id: s1-ocr-paddle
owner: session-1
scope:
  - packages/plugin-ocr-paddle/**
  - packages/plugin-ocr-unlimited/**
  - configs/pipeline/paddle.yaml
  - pyproject.toml
  - uv.lock
  - docs/tasks/s1-ocr-paddle.md
depends_on: [s1-ocr-ru-bench]
status: doing
dod:
  - paddle-plugin-passes-ocr-conformance
  - rasteriser-shared-not-copied
  - unlimited-rejects-v1-weights-loudly
  - make-check-green
---

# s1-ocr-paddle: PP-OCRv6 как `ocr@1`-плагин

## Цель
Эксперимент `2026-11-01-ocr-ru-cpu.md` выбрал дефолтом PP-OCRv6 tiny: CER 0.088 против 0.244 у
Tesseract, 24 страницы в минуту, 3.1 ГБ. Цифры сняты харнессом на одной строке текста на
страницу; теперь то же самое должно жить в пайплайне как плагин с блоками и координатами.

## Что делаем
- растеризация: `packages/lib-pdf` уже вынесен из `plugin-ocr-unlimited` (плагин не имеет
  права импортировать другой плагин, ARCH003), поэтому paddle берёт `iter_pages` оттуда же, а
  не заводит второй растеризатор, который разъедется на первом же баге с `max_side`.
- `packages/plugin-ocr-paddle`: `OcrEngine` над PaddleOCR. Движок зависит от протокола
  `LineRecognizer`, а не от paddle: conformance и юнит-тесты идут на фейке, paddle живёт в
  опциональной зависимости и в `backend.py`.
- `size: tiny` - дефолт (`PP-OCRv6_small_det` + `metrika-labs/PP-OCRv6_tiny_rec_cyrillic`),
  `medium` остаётся переключателем: он выигрывает только по CER на чистых страницах и стоит
  6x времени.
- `configs/pipeline/paddle.yaml`: тот же пайплайн, что `default.yaml`, но OCR-стадия на
  paddle. `default.yaml` не трогаем - его значения привязаны к референсному корпусу
  (ADR-0005), смена OCR-стадии требует переингеста и отдельного прогона eval.
- `plugin-ocr-unlimited`: молчаливый пустой документ, когда сервер отдаёт не тот диалект.
  На этой машине лежали веса v1 (`deepseek2-ocr`, маркеры `<|det|>`), парсер v2 не находил ни
  одного блока и возвращал пустые страницы - пайплайн индексировал пустоту без ошибки.

## DoD
- `check_ocr` на фейковом распознавателе зелёный, плюс юнит-тесты на порядок блоков, bbox,
  пустую страницу и неподдерживаемый формат.
- `plugin-ocr-unlimited` поднимает `OcrFailed` на ответе без единого блока и говорит, что
  дело в диалекте, а не в пустой странице.
- `make check` зелёный; `configs/pipeline/paddle.yaml` проходит `test_configs`.
