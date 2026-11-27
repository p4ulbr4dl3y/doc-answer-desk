---
id: web-attach-panel
owner: arena
scope:
  - apps/web/src/**
  - apps/web/e2e/**
  - docs/DESIGN.md
  - docs/design/journal.md
  - docs/ADR_INDEX.md
  - docs/adr/0111-a-panel-floats-over-empty-paper.md
  - docs/tasks/web-attach-panel.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
status: review
dod:
  - picker-does-not-cover-neighbour-section
  - picker-floats-where-there-is-empty-paper
  - regression-covered-by-measured-test
  - web-checks-green
---

# web-attach-panel: пикер документов не закрывает соседнюю секцию

## Зачем

На 768px пикер документов открывался плавающей панелью и падал на «Недавние диалоги»:
заголовок и строки диалогов читались обрезанными («НЕДАВНИЕ Д…», «ЧТО ДОЛЖЕН ДЕ…»).
Измерено: общая площадь панели и заголовка рейла — 836 px². Причина и решение — ADR-0111.

## Объём

- Порог плавающей панели — `lg` вместо `md`: с `lg` у композера своя колонка, рейл стоит
  рядом и под композером пусто. Ниже `lg` выбор открывается внутри карточки композера.
- `PANEL_PLACE` (`apps/web/src/components/panelPlace.ts`) и класс `lg:absolute` в
  `apps/web/src/components/attach.tsx` называют один порог; список в плавающей панели берёт
  всю высоту (`lg:max-h-none`), внутри карточки остаётся окном (`max-h-56`).
- Регресс `apps/web/e2e/attach-panel.spec.ts`: общая площадь пикера и заголовка рейла на 768px
  равна нулю; на 1024px карточка композера не растёт.

## Не входит

Портал для панели, переезд двухколоночной раскладки на `md`, переработка `lib/popover.ts`,
изменение содержимого пикера и списка документов.

## DoD

- Панель не закрывает соседнюю секцию ни на одной ширине, где раскладка одноколоночная.
- Плавающий порог назван в одном месте; ниже порога выбор открывается в карточке.
- Тест падает на старом коде (`Expected: 0 / Received: 836`) и зелен на новом.
- Зелёные format, lint, typecheck, unit, build, design, web-size, web-boundary и браузерные сценарии.

## Результат

- Порог плавающей панели поднят с `md` до `lg` в `attach.tsx`, `panelPlace.ts`,
  `DocumentPicker.tsx`; в `Composer.tsx` — комментарий о причине.
- На 768px выбор открывается внутри карточки композера: страница уезжает вниз, «Недавние
  диалоги» читаются целиком. На 1024px и шире панель по-прежнему висит над пустой бумагой,
  карточка композера не меняется в размере.
- Регресс `attach-panel.spec.ts` (2 сценария) зелёный; на исходном коде первый падает
  (`Expected: 0 / Received: 836`).
- Закон в `docs/DESIGN.md` §10 и запись в `docs/design/journal.md`; решение — ADR-0111.

## Проверки

- `make design`, `make web-size`, `make web-boundary`, `make docs-check`, `make arch-scope`,
  `make typecheck` — зелёные.
- `apps/web`: `npm run build` — зелёный; Prettier и ESLint — зелёные по изменённым файлам;
  Vitest — **1112 passed, 1 failed**. Падает `src/lib/jobs.test.ts` («never returns an empty
  tone for a state this build has not met»): состояние `paused` не знает тон — это наследованное
  расхождение фикстуры и схемы, файл этой задачей не менялся.
- Playwright Chromium (`--project=chromium`): **61 passed, 8 failed, 2 skipped**. Восемь падений
  (action-icons, layout-regression, scan-viewer ×2, search ×2, verification-dock ×2) воспроизведены
  на исходном коде без правок этой задачи — те же восемь, регрессии нет.
- `tsc --noEmit` — 39 ошибок до и после правки (одно и то же число): расхождение фикстуры
  `e2e/fixtures/corpus.ts` со схемой и `isComposing` в типах React — наследованное, этой задачей
  не вызвано.
- `make check` останавливается на `make size`: `scripts/export_wire_vocab.py` — 547 строк при
  baseline 544. Файл вырос на три строки в upstream-коммите `10c4f54` (перенос условия под ruff
  SIM102), baseline не переписывался: рост не был целью этой задачи, а правило гейта прямо это
  запрещает. То же падение воспроизводится на `main` без правок.
