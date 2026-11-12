---
id: d1-python311-compat
owner: arena
scope:
  - pyproject.toml
  - README.md
  - docs/CONVENTIONS.md
  - pyrightconfig.json
  - uv.lock
  - packages/*/pyproject.toml
  - packages/core/pyrightconfig.json
  - packages/core/src/ocrrag_core/tracing.py
  - packages/plugin-embed-llamacpp/tests/test_embedder.py
  - packages/lib-storage/src/ocrrag_lib_storage/uploads.py
  - packages/lib-storage/tests/test_uploads.py
  - apps/*/pyproject.toml
  - services/pyproject.toml
  - services/src/ocrrag_services/keys/audit.py
  - .github/workflows/ci.yml
  - scripts/README.md
  - tests/README.md
  - docs/tasks/d1-python311-compat.md
  - docs/tasks/README.md
depends_on: []
status: doing
dod:
  - workspace-resolves-on-python311
  - python311-unit-and-conformance
  - lint-and-types-on-python311
  - python311-added-to-ci-with-python312-and313-retained
  - previous-python-versions-regression-checked
---

# d1-python311-compat: поддержка Python 3.11

Пользователь попросил, если возможно, поддержать Python, доступный в текущем окружении
(3.11). Минимальная версия workspace и инструменты анализа опускаются до 3.11; проверка
3.12/3.13 в CI и Docker-образ на 3.12 сохраняются. Два синтаксических выражения Python
3.12 заменены совместимыми типами. Lock разрешён для 3.11 и более новых версий.
Тест векторной нормализации сравнивает
значения с допуском из-за изменения суммирования float в 3.12. Выявленный при полном
прогоне дефект порядка вытеснения кэша при совпадающих mtime исправлен с регрессионным
тестом; существующий формат дискового кэша не меняется.

## Границы проверки

Не считать непроверенные integration, GPU, Paddle extra или Docker подтверждёнными. Наличие 3.11 в
3.11 добавлен в матрицу CI вручную в этой ветке (`jobs.check.strategy.matrix`: 3.11, 3.12, 3.13 — обе старые версии сохранены). Прогон GitHub CI после мержа проверить отдельно.

## Результаты на Python 3.11.2

`uv sync --all-packages`, `make check`, `make e2e`, `make eval` и `uv lock --check`
прошли. В `make check` есть два skip и один xfail; внешние сервисы при этом не
проверялись. До исправления тест float отличался на доли ULP, а тест вытеснения кэша
выявил совпадающие mtime. Для обоих случаев есть проверки.

Python 3.12/3.13 (кроме unit+conformance ниже), PostgreSQL integration, Docker, Paddle extra и GPU здесь не
запускались. Статус `doing` сохранён до прогона GitHub CI по новой матрице; Python 3.11 в workflow уже добавлен в этой ветке. Локально на 3.11/3.12/3.13 прогнан unit+conformance: везде 2557 passed, 3 skipped, 1 xfail; `make check` на 3.11 — ok. Точная правка для оператора —
в [итоге сверки](../audits/2026-11-10-handoff.md#ci-добавить-python-311-вручную).
