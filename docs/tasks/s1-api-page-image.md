---
id: s1-api-page-image
owner: session-1
scope:
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/
  - apps/web/src/api/schema.d.ts
  - docs/tasks/s1-api-page-image.md
depends_on: [s1-services-page-image]
status: done
dod:
  - image-route
  - raw-route
  - etag-cache
  - limits-404
  - tests
---

# s1-api-page-image: растр страницы и исходник

## Зачем

Без HTTP-поверхности скан не нарисовать. Роут должен быть дешёвым для повторных обращений (док
перерисовывается при каждом переключении страницы) и безопасным для произвольных индексов.

## Границы

- Входит: `GET /documents/{id}/pages/{index}/image`, `GET /documents/{id}/raw`, `ETag`,
  `Cache-Control`, sniffed `content-type`, лимиты.
- Не входит: cookie-аутентификация (ADR-0034 выбрал fetch+blob), thumbnail-роут, диапазонные
  запросы к PDF.

## Решения

- **`ETag: "<content_hash>-p<index>-<side>"`, `Cache-Control: immutable`.** Содержимое адресуется
  хэшем байтов, поэтому страница не может измениться под тем же URL - агрессивный кэш корректен.
- **`index >= page_count` - `404`, а не рендер в пустоту.** Лимит известен из `lib-pdf` до рендера;
  отказ дешевле, чем исключение из `pypdfium2`.
- **`/raw` не перекодирует и не переименовывает.** `content-type` берётся по сигнатуре байтов,
  `nosniff`, `inline`; всё, что не PDF/PNG/JPEG, - `415`.
- **Авторизация та же, что у остальных чтений** (scope `search`, ADR-0021), но клиент обязан
  приносить токен `fetch`-ем: `<img src>` запрещён (ADR-0034).

## DoD

| DoD | Где |
|---|---|
| `image-route` | `document_page_image`: `GET /documents/{id}/pages/{index}/image`, `image/webp`, `index >= 0`, `max_side <= 2400` |
| `raw-route` | `document_raw`: тип по сигнатуре, `X-Content-Type-Options: nosniff`, `Content-Disposition: inline` |
| `etag-cache` | `ETag: "<hash>-p<index>-<side>"`, `Cache-Control: private, max-age=31536000, immutable`; тест на повторный запрос |
| `limits-404` | `index >= page_count` → `404`; `/raw` для текстового источника → `415`; `SourceGone` → `410` |
| `tests` | `apps/api/tests/test_api.py`: WebP, ETag, 404/415/410, границы; `test_auth.py`: scope `search`; `schema.d.ts` перегенерирован |
