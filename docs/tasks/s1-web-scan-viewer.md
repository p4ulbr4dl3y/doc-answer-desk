---
id: s1-web-scan-viewer
owner: session-1
scope:
  - apps/web/src/components/ScanPage.tsx
  - apps/web/src/components/ScanPage.test.tsx
  - apps/web/src/components/DocumentView.tsx
  - apps/web/src/components/VerificationDock.tsx
  - apps/web/src/lib/bbox.ts
  - apps/web/src/lib/bbox.test.ts
  - apps/web/src/lib/blobUrl.ts
  - apps/web/src/api/queries.ts
  - docs/tasks/s1-web-scan-viewer.md
depends_on: [s1-api-page-image, s1-web-verification-dock]
status: planned
dod:
  - blob-image
  - bbox-overlay
  - citation-highlight
  - split-mode
  - key-nav
  - unit-bbox-scale
  - e2e-citation-to-block
---

# s1-web-scan-viewer: скан, блок и цитата

## Зачем

Это и есть отличие OCR-RAG от чата поверх поиска: человек видит страницу, на которой стоит ответ, и
блок, из которого взята цитата. `Block.bbox` хранится в пикселях рендера, геометрия страницы лежит
рядом (`PageView.width/height`), `Citation.block_ids` появился в контракте - данных хватает.

## Границы

- Входит: загрузка растра через `fetch` + `blob:`, SVG-слой по `bbox`, подсветка блоков цитаты,
  режим Split «скан ↔ текст», листание страниц с клавиатуры, ховер с распознанным текстом.
- Не входит: `confidence`-заливка (нет данных), зум с прокруткой колесом, миниатюры-оглавление,
  OCR-правка блоков.

## Решения

- **Масштаб считается от `Page.width/height`, а не от DPI.** Растр мог быть отрендерен в другом
  размере, чем при OCR; отношение `rendered_width / page.width` делает подсветку корректной на
  любом DPI и снимает целый класс ошибок «рамка уехала».
- **Картинка - `blob:` из `fetch` с токеном** (ADR-0034), кэш по `(document_id, index, side)` в
  react-query; `URL.revokeObjectURL` на размонтировании, иначе вкладка течёт.
- **Подсветка только по `block_ids`.** Совпадение текста - догадка; если `block_ids` пуст (старая
  цитата), показываем страницу без подсветки и говорим об этом, а не рисуем случайный блок.
- **Split - две колонки одной страницы.** Синхронный скролл к цитируемому блоку, а не ко всему
  документу: иначе «синхронность» превращается в скачки.

## DoD

| DoD | Где |
|---|---|
| `blob-image` | `lib/blobUrl.ts` + `queries.ts`: `usePageImage`, отзыв URL |
| `bbox-overlay` | `ScanPage.tsx`: SVG-слой, ховер даёт текст блока |
| `citation-highlight` | блоки из `Citation.block_ids` подсвечены, остальные нет |
| `split-mode` | `DocumentView.tsx`: переключатель «Скан / Текст / Split» |
| `key-nav` | `J`/`K` и `←`/`→` листают страницы, `Esc` закрывает док |
| `unit-bbox-scale` | `lib/bbox.test.ts`: масштаб на разных `rendered_width` и `page.width` |
| `e2e-citation-to-block` | Playwright: цитата → нужная страница → подсвеченный блок |
