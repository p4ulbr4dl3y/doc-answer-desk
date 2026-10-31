---
id: s1-services-page-image
owner: session-1
scope:
  - services/src/ocrrag_services/uploads.py
  - services/src/ocrrag_services/service.py
  - services/src/ocrrag_services/models.py
  - services/pyproject.toml
  - services/tests/
  - docs/tasks/s1-services-page-image.md
depends_on: [s1-lib-pdf, contract-core-citation-blocks]
status: planned
dod:
  - blob-store
  - page-image-usecase
  - cache-and-limits
  - source-gone
  - unit-no-double-fetch
---

# s1-services-page-image: байты любой страницы документа

## Зачем

`UploadStore` (`services/src/ocrrag_services/uploads.py`) хранит только загрузки, а документы из
коннектора читаются на лету. Сервис не умеет отдать растр страницы, поэтому скан под текстом
показать нечем. Хранилище байтов должно стать общим для обоих путей, а не «загрузки плюс особый
случай».

## Границы

- Входит: обобщение `UploadStore` до `BlobStore` по `content_hash`, разрешение байтов через
  `connector.fetch` для коннекторных документов, `page_image`, дисковый кэш с потолком, лимиты.
- Не входит: HTTP-роуты (следующий таск), рендер в WebP как обязательство, инвалидация кэша при
  удалении документа сверх проверки хэша.

## Решения

- **Один адрес - `content_hash`.** Загрузка уже адресуется хэшем, а `Document.content_hash` есть у
  каждого проиндексированного документа (store@6). Коннекторный документ разрешается
  `connector.fetch(SourceRef(uri=doc.source))` и кэшируется тем же способом.
- **Кэш страниц на диске, а не в памяти.** `data/cache/pages/<hash[:2]>/<hash>-<index>-<side>.webp`;
  потолок объёма и вытеснение по времени доступа, иначе скриншоты съедят диск.
- **Лимиты в сервисе, а не в роуте.** `index < page_count`, `max_side <= 2400`, `dpi <= 200`:
  повторный вызов с большим `dpi` не должен запускать тяжёлый рендер.
- **Пропавший источник - `SourceGone`, а не `NotFound`.** Цитата на удалённый из коннектора файл -
  нормальная ситуация интерфейса (философия ADR-0033), клиент покажет сохранённый текст без скана.

## DoD

| DoD | Где |
|---|---|
| `blob-store` | `BlobStore` в `uploads.py`, `stage_upload`/`read` работают как раньше |
| `page-image-usecase` | `PipelineService.page_image(principal, document_id, index, *, max_side=1600)` под scope `search` |
| `cache-and-limits` | кэш с потолком, `page_count` из `lib-pdf`, лимиты `dpi`/`max_side`/`index` |
| `source-gone` | `SourceGone` при отсутствии блоба и недоступном коннекторе, тест на оба пути |
| `unit-no-double-fetch` | повторный запрос страницы не вызывает коннектор второй раз |
