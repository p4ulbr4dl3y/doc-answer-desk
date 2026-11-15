---
id: h1-routing-thresholds
owner: arena
scope:
  - packages/plugin-ocr-hybrid/**
depends_on: [x2-one-answerer]
status: review
dod: [unit]
---

# h1: пороги роутинга живут в настройках

Основание: ADR-0124.

## Что делается

- `HybridSettings` получает все пороги, с которыми роутер сравнивает страницу: качество
  текстового слоя (`max_garbled_ratio`, `min_layer_words`, границы средней длины слова,
  `min_alnum_share`), доверие к нативной разметке (`min_layer_ratio`,
  `min_vertical_chars`, `vertical_aspect_ratio`, `max_vertical_share`), эскалацию по
  вёрстке (колонки и таблицы) и рамку `adaptive_dpi`.
- Из тела `router.py` и `engine.py` числа уходят в spec: политику роутинга видно в
  конфиге, а изменение порога не выглядит изменением кода.
- `model_validator` держит границы упорядоченными; `test_vlm_page_routing.py` фиксирует
  решения роутера по страницам.

## DoD

- `make check` зелёный; ни одно сравнение роутера не использует литерал из модуля.
