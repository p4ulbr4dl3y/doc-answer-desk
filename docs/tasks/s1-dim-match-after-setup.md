---
id: s1-dim-match-after-setup
owner: session-1
scope:
  - packages/core/**
  - docs/ARCHITECTURE.md
  - docs/tasks/s1-dim-match-after-setup.md
depends_on: [s1-core, s1-model-baseline]
status: done
dod: [dim-match-runs-after-setup, late-dim-store-test, mismatch-closes-pipeline, make-check-green]
---

# s1-dim-match-after-setup: `dim` проверяется после `setup()`

## Цель
Полный пайплайн `giga + pgvector` должен собираться. Сейчас `DimMatch` сравнивает
`embedder.dim` с `store.dim` до `setup()`, а `PgVectorStore.dim` равен нулю до инициализации:
любая сборка с реальным store падает с `CapabilityMismatch ... dim=0`.

## Решение
Правила делятся на две фазы:

- `before_setup` - структурные проверки, которые не требуют инициализации плагина:
  полнота стадий, lexical для hybrid, поддержка OCR-опций, окно контекста.
- `after_setup` - проверки, которым нужны значения, появляющиеся только после `setup()`
  (сейчас только `DimMatch`).

`Pipeline.build` выполняет `before_setup` до создания дорогих ресурсов, затем `setup()`
всех стадий, затем `after_setup`. Если пост-проверка падает, уже поднятые плагины
закрываются через `aclose()`, как и при ошибке `setup()`.

## Не входит
- правка `packages/plugin-store-pgvector/**` (владелец - автор плагина); README пакета
  всё ещё описывает ограничение, снять его должен S2 отдельным коммитом;
- перенос остальных правил в пост-фазу: им это не нужно.

## DoD
- `DimMatch` в фазе `after_setup`, `check_rules` принимает фазу.
- Тест: store, который узнаёт `dim` только в `setup()`, собирается и индексирует.
- Тест: несовпадение после `setup()` падает и закрывает созданные плагины.
- Тест: структурное правило падает до вызова `setup()`.
- `make check` зелёный.
