---
id: d8-local-web-check
owner: arena
scope:
  - apps/web/src/api/schema.d.ts
  - apps/web/src/lib/wire.ts
  - apps/web/src/components/ThinkingToggle.tsx
  - apps/web/src/components/ThinkingToggle.test.tsx
  - apps/web/src/components/Composer.test.tsx
  - apps/web/src/features/document/components/ReadingList.tsx
  - apps/web/src/features/document/components/ReadingList.test.tsx
  - apps/web/src/styles.css
  - docs/tasks/d9-web-check-gates.md
  - docs/audits/2026-11-10-web-check.md
  - docs/audits/2026-11-10-handoff.md
  - docs/tasks/d8-local-web-check.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: [d7-review-handoff]
status: done
dod:
  - web-gate-attempted-with-environment-recorded
  - generated-contract-drift-investigated
  - typescript-and-scan-mode-regressions-fixed
  - browser-and-external-service-limitations-documented
  - relevant-checks-pass-or-blockers-recorded
---

# d8: локальная проверка web-гейта

Проверить доступные команды интерфейса без подключения к production-сервисам;
фиксировать ограничения среды и не приравнивать тестовые ответы к живому API.

Результаты и оставшиеся блокеры: [локальная сверка](../audits/2026-11-10-web-check.md);
завершение полного web-гейта — [d9](d9-web-check-gates.md).
