---
id: s1-lib-pdf
owner: session-1
scope:
  - packages/lib-pdf/**
  - packages/plugin-ocr-unlimited/src/ocrrag_plugin_ocr_unlimited/render.py
  - packages/plugin-ocr-unlimited/src/ocrrag_plugin_ocr_unlimited/engine.py
  - packages/plugin-ocr-unlimited/pyproject.toml
  - pyproject.toml
  - uv.lock
  - docs/tasks/s1-lib-pdf.md
depends_on: [s1-web-transport-adr]
status: done
dod:
  - package-created
  - plugin-uses-lib
  - page-count
  - golden-render-parity
  - arch-green
---

# s1-lib-pdf: рендер страниц вынесен из плагина

## Зачем

Рендер живёт в OCR-плагине (`packages/plugin-ocr-unlimited/src/ocrrag_plugin_ocr_unlimited/render.py`,
79 строк, `pypdfium2` + PIL), а `services` обязан отдать растр страницы. Импортировать плагин из
сервиса запрещено (`ARCH031`), дублировать 79 строк - тоже. Значит рендер переезжает в библиотеку,
которую видят оба.

## Границы

- Входит: новый `packages/lib-pdf` с `iter_pages`, `page_count`, `RenderedPage`; плагин импортирует
  его; golden-тест паритета.
- Не входит: кэш страниц (это `services`), WebP-конвертация, изменение `dpi`/`max_side` по
  умолчанию, поддержка новых форматов.

## Решения

- **Переезд без изменения поведения.** Те же `dpi`, `max_side`, тот же порядок страниц, тот же
  `OcrFailed` на битом PDF. Иначе `bbox`, записанные в индексе, перестанут совпадать с растром.
- **`page_count(data, media_type)` - новая функция ради прогресса и лимитов.** Для PDF читается
  без рендера, для изображения - `1`.
- **Паритет доказывается хэшем.** Фикстура на одну страницу рендерится до и после переезда при
  фиксированном `dpi`; тест сравнивает размеры и хэш пикселей, а не «выглядит похоже».

## DoD

| DoD | Где |
|---|---|
| `package-created` | `packages/lib-pdf/pyproject.toml`, `src/ocrrag_lib_pdf/{__init__,render}.py` |
| `plugin-uses-lib` | `engine.py` импортирует `ocrrag_lib_pdf`, `render.py` удалён, зависимость в `pyproject.toml` |
| `page-count` | `page_count(data, media_type)` в `render.py`; `packages/lib-pdf/tests/test_render.py`: PDF 1/2 стр., PNG, sniff по `%PDF-` |
| `golden-render-parity` | `test_render.py`: `240x160` и sha256 `d44ae0f…` для `tests/fixtures/single.pdf` при `dpi=72`, `max_side=1000` |
| `arch-green` | `make check` (`ARCH022`, `ARCH028`, `ARCH029`), `uv.lock` обновлён |
