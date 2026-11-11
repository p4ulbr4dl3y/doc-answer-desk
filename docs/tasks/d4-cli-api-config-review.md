---
id: d4-cli-api-config-review
owner: arena
scope:
  - README.md
  - docs/CLI.md
  - docs/API.md
  - docs/plans/documentation-and-repository.md
  - docs/audits/2026-11-10-cli-api-config.md
  - apps/cli/src/ocrrag_cli/cli.py
  - apps/api/tests/test_contract.py
  - packages/core/tests/test_configs.py
  - docs/tasks/d4-cli-api-config-review.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: [d3-documentation-indexes]
status: done
dod:
  - cli-examples-use-consistent-answer-capable-spec
  - api-route-table-matches-openapi
  - nested-experiment-configs-and-production-example-validated
  - review-conditions-and-limitations-recorded
  - focused-checks-pass
---

# d4: сверка CLI, API и конфигураций

Сверить примеры CLI, маршруты API и статическую валидацию конфигураций. Не выполнять
операционные команды и не объявлять статическую проверку доказательством готовности сервисов.

Подробности, границы и результаты проверок: [сверка от 2026-11-10](../audits/2026-11-10-cli-api-config.md).
