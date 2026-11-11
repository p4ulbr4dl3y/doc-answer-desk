---
id: d9-web-check-gates
owner: arena
scope:
  - apps/web/e2e/scan-viewer.spec.ts
  - apps/web/src/features/document/components/ReadingList.tsx
  - apps/web/src/styles.css
  - apps/web/src/components/Chat.tsx
  - apps/web/src/components/Composer.tsx
  - apps/web/src/components/DocumentTable.tsx
  - apps/web/src/components/Refusal.tsx
  - apps/web/src/components/ScanPage.tsx
  - apps/web/src/components/ScanPage.test.tsx
  - apps/web/src/lib/corrections.test.ts
  - apps/web/src/routes/access/columns.ts
  - apps/web/src/routes/SessionScreen.tsx
  - apps/web/src/components/**
  - apps/web/src/routes/**
  - apps/web/src/features/session/components/**
  - docs/audits/2026-11-10-web-check.md
  - docs/audits/2026-11-10-handoff.md
  - scripts/web_size_baseline.json
  - docs/tasks/d9-web-check-gates.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: [d8-local-web-check]
status: done
dod:
  - overlong-modules-refactored-without-baseline-increase
  - prettier-check-passes
  - make-ui-check-passes
  - browser-smoke-attempted-in-suitable-environment
---

# d9: завершить web-гейт

На срезе `31a6f13` `make ui-check` останавливается на трёх превышениях размера;
`prettier --check` отдельно находит девять файлов. См. [сверку](../audits/2026-11-10-web-check.md).
Не повышать baseline, чтобы скрыть рост: выделить самостоятельные ответственности и
сохранить поведение, затем отдельно пройти форматирование и полный гейт. Browser smoke
требует подходящего Chromium; мокированный API не равен интеграции с реальным backend.

После выделения ответственности и форматирования `make ui-check` проходит. Запуск
браузерных сценариев на альтернативном Chromium выявил оставшиеся проблемы; они
отдельно отслеживаются в [d10](d10-browser-smoke.md). Штатная версия браузера не была
доступна. Подробности — в [отчёте](../audits/2026-11-10-web-check.md).
