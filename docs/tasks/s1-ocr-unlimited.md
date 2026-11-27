---
id: s1-ocr-unlimited
owner: session-1
scope:
  - packages/plugin-ocr-unlimited/**
  - packages/core/src/ocrrag_core/types.py
  - docs/tasks/s1-ocr-unlimited.md
depends_on: [s1-core]
status: done
dod:
  - parser-tested-on-real-pages
  - conformance-ocr-green
  - engine-green-against-live-server
  - canonical-ir-cache-in-postgres
  - make-check-green
---

# s1-ocr-unlimited: OCR-плагин Unlimited-OCR-2 (GGUF, llama.cpp)

## Цель
`plugin-ocr-unlimited` — реализация `OcrEngine` поверх патченного `llama-server`
(`unlimited-ocr2`, Q4_K_M + ru-imatrix). Выход модели `<PAGE><BLOCK>type[x0,y0,x1,y1]<FORK>text`
маппится в типизированный IR: страницы, блоки, bbox в пикселях.

## Контракт
- порт `ocr@1`, `name="unlimited"`;
- `capabilities`: `bbox=True, tables=True, layout=True, needs_gpu=True, max_batch=1`;
- PDF и картинки на входе, PDF рендерится `pypdfium2` (MIT), не PyMuPDF (AGPL);
- окна по `pages_per_request` страниц (память: DASH = dense-маска, `-np 1`);
- `finish_reason != stop` или несбалансированные `<BLOCK>/<FORK>` -> `OcrFailed`, не глотать;
- 5xx/429/timeout -> `TransientError` (ядро ретраит), 4xx -> `OcrFailed`.

## Параметры (из карточек модели)
`dpi=200, max_side=2600, max_tokens_per_page=8192, max_page_tokens=20000, ngram=24/1024`,
режим `base` для мультистраницы, `gundam` для одиночной.

## DoD
Парсер на реальных страницах корпуса, conformance `check_ocr` зелёный,
прогон против живого сервера, `make check` зелёный.

## Результаты

Наблюдения по реальному выходу чекпойнта (корпус `uocr2-q4km-ru-20261028`), учтённые в коде:

- заголовки приходят как `title<LEVEL1>`, `text<LEVEL2>` — регуярка парсера их принимает;
- ответ всегда оканчивается control-токеном `<｜end▁of▁sentence｜>` (сервер запущен с
  `--special`/`skip_special_tokens=false`), иначе маркеры не видны — из текста блока он вырезается;
- `finish_reason` на всём корпусе `stop`; truncation ловится по нему, а не по структуре.

Живой прогон (`OCR_UNLIMITED_URL=http://127.0.0.1:8099`, `pages_per_request=1`,
`ecology__mnr-gov-ru__1-26-63c1f480.pdf`): 14 страниц, 96 блоков, 175.5 s (12.5 s/стр),
типы `{header: 14, text: 20, footer: 42, figure: 10, table: 6, title: 3, caption: 1}`.

Гейты: `ruff format/check`, `scripts/arch_check.py`, `pyright` (core + плагин),
`pytest -q` (127 passed, 1 skipped = live), `scripts/docs_check.py`.

## Кэш IR
Канонический IR хранится в Postgres (`ocr_documents`, PK `(content_hash, engine_fp)`),
чтобы re-chunk/re-embed не требовали GPU (`ADR-0008`). Кэш — внутреннее свойство
движка, не порт: `cache_dsn` выключен по умолчанию, включение требует `model_fp`
(имя чекпойнта). Промах/запись при недоступной БД деградируют в обычный OCR;
недоступность на `setup()` — ошибка конфигурации.

Сделано (`f7f152d`): `cache.py` (`NullCache`, `PgDocumentCache`), `engine_fingerprint`,
`cache_dsn`/`cache_table`/`cache_pool_size`/`model_fp` в настройках, 10 unit-тестов на ключ
и путь hit/miss + 3 integration-теста на реальном Postgres (round-trip, изоляция ключа,
перезапись строки).
