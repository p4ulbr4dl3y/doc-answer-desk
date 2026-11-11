---
id: d5-deploy-static-review
owner: arena
scope:
  - README.md
  - docs/PRODUCTION_STACK.md
  - docs/multi-node.md
  - docs/SECURITY.md
  - docs/audits/2026-11-10-cli-api-config.md
  - docs/tasks/d6-restore-safety.md
  - docs/plans/documentation-and-repository.md
  - docs/audits/2026-11-10-deployment-static.md
  - docs/tasks/d5-deploy-static-review.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
  - packages/plugin-ocr-hybrid/src/ocrrag_plugin_ocr_hybrid/engine.py
  - packages/plugin-ocr-hybrid/src/ocrrag_plugin_ocr_hybrid/settings.py
  - packages/plugin-ocr-hybrid/tests/test_hybrid_routing.py
  - tests/test_production_hybrid_setup.py
depends_on: [d4-cli-api-config-review]
status: done
dod:
  - review-compose-bootstrap-security-and-backup-statically
  - hybrid-key-handling-regression-tested-with-real-settings
  - risky-and-misleading-deploy-instructions-clarified
  - limitations-and-open-risks-recorded
  - checks-pass
---

# d5: статическая сверка развёртывания

Без запуска контейнеров, БД или внешних моделей сверить инструкции с Compose, шаблонами и
операционными скриптами; исправить обнаруженный блокер конфигурации и записать ограничения.

Проверки и открытые риски: [статическая сверка](../audits/2026-11-10-deployment-static.md).
На Python 3.11.2 прошёл `make check` (2 skip, 1 xfail); Docker и БД не запускались.
