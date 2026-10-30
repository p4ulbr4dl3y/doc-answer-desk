---
id: s1-cli-services-e2e
owner: session-1
scope:
  - services/**
  - apps/cli/**
  - tests/e2e/**
  - docs/tasks/s1-cli-services-e2e.md
  - docs/ARCHITECTURE.md
  - pyproject.toml
  - uv.lock
  - Makefile
depends_on: [s1-core]
status: doing
dod:
  - services-composition-root
  - cli-index-ask-doctor
  - walking-skeleton-e2e
  - arch-layers-enforced
  - make-check-green
---

# s1-cli-services-e2e: use cases, CLI и walking skeleton

## Цель
Первый вертикальный срез поверх готового ядра: `apps -> services -> core`, без плагинов
внутри приложения и без второго composition root. CLI - тонкий адаптер, вся сборка
пайплайна живёт в `services`.

## Границы
- `services/` - новый workspace-пакет `ocrrag-services`. Зависит только от `ocrrag-core`.
  Плагины не импортирует: находит их через `Registry.load()` (entry points).
- `apps/cli/` - пакет `ocrrag-cli`, entry point `ocrrag`. `argparse` + `anyio`, без новых
  зависимостей. Пишет только CLI, библиотека возвращает данные.
- `tests/e2e/` - сквозной сценарий файл -> ingest -> ask -> цитата на фейках из
  `ocrrag_core.testing`. Реальный PDF требует OCR-движка и остаётся integration-уровнем.
- API, сессии, очередь задач и авторизация не входят.

## Решения
- **Composition root один.** `PipelineService.open(spec, registry=None)` грузит spec,
  собирает `Pipeline`, закрывает плагины в `aclose`. Eval-раннер не трогаем: его миграция
  на services - отдельный таск.
- **Никакого `Pipeline.part()`.** Диагностика (`doctor`) читает только публичные
  `spec`, `namespace`, `pipeline_hash` и список стадий, а не внутренние плагины.
- **Ingest по явным путям.** У ядра нет публичного use case для `connector.discover()`,
  а `part()` запрещён ARCH007. Поэтому `ocrrag index FILE|DIR...` обходит пути сам,
  сортирует и дедуплицирует; обход через коннектор - отдельный контрактный таск.
- **Медиа-типы в одном месте.** `services.documents` знает расширения, которые принимает
  файловый адаптер; коннектор остаётся владельцем своего маппинга, импорт плагина запрещён.
- **Слои проверяются, а не обсуждаются.** `scripts/arch_check.py` теперь смотрит и на
  `apps/`, `services/`: ARCH017 (импорт вверх по слоям), ARCH018 (плагины/eval вне
  app-path). Плюс layers-контракт import-linter.
- **E2E отделён от unit.** Маркер `e2e`, `make test` его не гоняет, `make e2e` - гоняет;
  `make test-all` включает всё.

## DoD
| DoD | Где |
|---|---|
| `services-composition-root` | `services/src/ocrrag_services/service.py`: `PipelineService.open/ingest_paths/ask/describe/aclose` |
| `cli-index-ask-doctor` | `apps/cli/src/ocrrag_cli/cli.py`: три команды, JSON и человеческий вывод, коды 0/1/2 |
| `walking-skeleton-e2e` | `tests/e2e/test_walking_skeleton.py`: index -> ask -> непустые citations |
| `arch-layers-enforced` | `scripts/arch_check.py` (ARCH017/018), layers-контракт в `pyproject.toml` |
| `make-check-green` | `make check`, `make e2e`, `make docs-check` |
