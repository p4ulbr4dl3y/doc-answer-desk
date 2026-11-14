---
id: web-table-row-wire
owner: session-web
scope:
  - apps/web/src/features/search/components/SearchHitRow.tsx
  - apps/web/src/features/search/components/SearchHitRow.test.tsx
  - apps/web/src/components/VerificationDock.tsx
  - apps/web/src/components/VerificationDock.test.tsx
  - apps/web/src/components/CitationPanel.tsx
  - apps/web/src/lib/snippet.ts
  - apps/web/src/lib/snippet.test.ts
  - apps/web/src/lib/page-table.ts
  - apps/web/src/lib/page-table.test.ts
  - apps/web/src/api/types.ts
  - apps/web/src/api/schema.d.ts
  - apps/web/src/lib/wire.ts
  - apps/web/openapi.json
  - docs/DESIGN.md
  - docs/tasks/web-table-row-wire.md
depends_on: [core-table-row-window, web-table-preview-scan, web-table-preview-mode]
status: review
dod:
  - search-row-shows-grid
  - citation-shows-grid
  - no-duplicate-rows
  - text-fallback-kept
  - ui-gates-no-new-failures
---

# web-table-row-wire: строка поиска и окно цитаты читают таблицу её колонками

## Зачем

Сервер уже отдаёт `table_row` (задача `core-table-row-window`), компонент превью уже есть
(`web-table-preview-scan`). Остаётся нарисовать: сейчас обе поверхности печатают
`| 1 · Сыр · 228 · 1 · 228`, где не видно, какое число под какой колонкой (ADR-0112).

## Границы

- Входит: строка поиска, окно проверки источников, хелперы (`withoutTableRows`,
  `windowRows`), регенерация схемы, `docs/DESIGN.md`, тесты.
- Не входит: сервер, тултип скана, `DocumentTable`.

## Шаги

1. `lib/snippet.ts` — `withoutTableRows(text: string): string`: убирает строки, которые
   начинаются с `ROW_MARK`, остальные (заголовок, проза вокруг таблицы) оставляет.
   Метка — часть формата (ADR-0098), поэтому фильтр по ней, а не по эвристике.
2. `lib/page-table.ts` — `windowRows(window: { header: readonly string[]; cells:
   readonly string[] }): TableRow[]`: окно с провода в строки превью (ячейки без span,
   шапка — первая строка, если она непустая). Здесь же тест: шапка + строка, только
   строка, пустые ячейки выброшены.
3. `SearchHitRow.tsx`:
   - если `hit.table_row` — печатать `TablePreview` (`rows={windowRows(hit.table_row)}`,
     `query={marking}`) вместо строк таблицы, а текстовое окно показать через
     `withoutTableRows` (заголовок над таблицей остаётся, дубль `| ` уходит); если после
     фильтра текста не осталось — не печатать пустой абзац;
   - подпись «Строка таблицы» остаётся (она говорит, что окно — строка таблицы);
   - `hit.table_row === null` (старый сервер, проза, неразобранная таблица) — прежний
     текстовый путь целиком, без изменений.
4. `VerificationDock.tsx` — если у активной цитаты есть `table_row`, показать
   `TablePreview` и цитату через `withoutTableRows`; копирование на этом шаге остаётся
   текстом окна. **Исправлено при разборе ADR-0118:** копирование меняется, и не жестом,
   а форматом — кнопка должна отдавать TSV с шапкой (`web-table-copy-row`). Здесь стоял
   неверный тезис «ADR-0112: копирование не меняется».
5. `make ui-types` — перегенерировать `schema.d.ts`, `lib/wire.ts`, `openapi.json`;
   `apps/web/src/api/types.ts` — ничего не добавлять, если тип выводится из схемы.
6. `docs/DESIGN.md` — абзац «Таблица — это таблица и в цитате» (строки 293-309):
   дописать, что строка поиска, окно цитаты и тултип скана показывают шапку и строку
   сеткой, текст остаётся там, где структуры нет, и что метка `| ` остаётся в тексте
   (ADR-0112). Не переписывать соседние законы.
7. Тесты: `SearchHitRow.test.tsx` (сетка из `table_row`, ни одной строки `| `, проза
   вокруг сохранена, `table_row: null` — старый вид), `VerificationDock.test.tsx` (сетка в
   доке), `snippet.test.ts` (`withoutTableRows`), `page-table.test.ts` (`windowRows`).

## Гейты

Локальный baseline `main` не зелёный; принимать по правилу «ни одной новой ошибки»:

```
make ui-types
git diff --exit-code apps/web/src/api/schema.d.ts apps/web/src/lib/wire.ts
cd apps/web
npx tsc --noEmit
npx vitest run src/features/search/components/SearchHitRow.test.tsx src/components/VerificationDock.test.tsx src/lib/snippet.test.ts src/lib/page-table.test.ts
npx eslint src/features/search/components/SearchHitRow.tsx src/components/VerificationDock.tsx src/lib/snippet.ts src/lib/page-table.ts
npx prettier --check src/features/search/components/SearchHitRow.tsx src/components/VerificationDock.tsx src/lib/snippet.ts src/lib/page-table.ts
cd ../.. && uv run python scripts/design_check.py
uv run python scripts/web_size_check.py
```

Известные ошибки baseline (не наши, не править): `tsc` — `Composer.tsx:143`,
`FindBar.tsx:75`, `lib/fixtures.contract.test.ts:39` плюс `e2e/fixtures/corpus.ts`;
`vitest` — `src/lib/jobs.test.ts > jobTone`.

## DoD

- Строка поиска с `table_row` рисует сетку «шапка + строка», метка `| ` в ней не
  печатается, заголовок и проза вокруг таблицы остаются.
- Окно цитаты с `table_row` рисует ту же сетку.
- Без `table_row` обе поверхности выглядят ровно как до задачи (текст с `| ` и `·`).
- `schema.d.ts` не устарел, новых ошибок и падений нет, `web-size` без новых записей.

## Что вышло

Сделано ровно по шагам карточки, с тремя уточнениями, которые выяснились по ходу.

1. **`withoutTableRows` фильтрует по метке, а не по счёту разделителей.** Строка — это
   строка таблицы, потому что начинается с `| ` (ADR-0098). Ячейка может содержать `·`
   своего, и это ничего не меняет — тест на `| А·Б·В` это фиксирует.
2. **Заголовок и проза вокруг таблицы остаются.** `withoutTableRows` возвращает их, а
   `SearchHitRow` печатает абзац только если после фильтра что-то есть: пустой `<p>` под
   сеткой — это отступ без содержания.
3. **Док: текст для панели и текст для копирования — разные.** Панель печатает окно без
   строк таблицы; кнопка берёт окно целиком. **Исправлено:** раньше здесь было написано,
   что ADR-0112 оставляет копирование неизменным. ADR-0118 меняет формат — копия уходит
   как TSV с шапкой, чтобы вставка в таблицу дала колонки (`web-table-copy-row`, коммит
   `3544c0d`). Неверный тезис был моим чтением ADR, а не тем, что в нём написано.

### `web_size_check` заставил разгрузить файл

`VerificationDock.tsx` вырос до 428 строк при лимите 400. Поднимать baseline было бы
неверно — гейт говорит «несколько причин меняться в одном файле», и это правда: док держит
и оболочку панели, и разбор цитаты. `CitationPanel` вынесен в свой модуль (131 строка),
док остался 304. Поведение не изменилось: 24 теста дока зелёные до и после.

### Чего не сделал

`hit.table` (булев флаг) продолжает печатать подпись «Строка таблицы» и когда нарисована
сетка. Это правильно: подпись говорит, что фрагмент — это строка таблицы, и она осталась
в карточке как требование. Но рядом с сеткой она теперь дублирует её заголовок — вопрос
к `web-table-fragment-honest` (фаза 3), не к этой карточке.

### Проверка

- `SearchHitRow.test.tsx` 9 (было 6): сетка из `table_row`, ни одной строки `| `
  рядом, проза вокруг сохранена, `table_row: null` — старый вид без изменений.
- `VerificationDock.test.tsx` 24 (было 21): сетка в цитате, проза вокруг, копирование
  доступно.
- `snippet.test.ts` 20 (+3), `page-table.test.ts` 16 (+5).
- Скриншотов нет по той же причине, что и в `web-table-preview-mode`: в sandbox нет
  Chromium, а `/tmp` с харнессом стёрт.
