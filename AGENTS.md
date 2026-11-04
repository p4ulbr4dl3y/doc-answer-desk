# ocrrag — agent entry point

OCR-RAG пайплайн с плагинной архитектурой. Ядро (`packages/core`) не знает про OCR-движки, БД и UI.

## Читать в этом порядке
1. `docs/CONVENTIONS.md` — git, тесты, код, зависимости, доки, CI, правила сессий. **Обязательно.**
2. `docs/tasks/<свой-id>.md` — scope и DoD твоей задачи.
3. `docs/contracts/ports@2.md` + `packages/core/src/ocrrag_core/ports.py` — контракты.
4. `docs/adr/` — принятые решения.
5. `docs/ARCHITECTURE.md` — fitness functions (ARCH0xx): что линтер запретит.
6. Правишь `apps/web` — `docs/DESIGN.md`: законы интерфейса и чек-лист (`make design`).

## Карта
```
packages/core/          IR, порты, registry, pipeline, conformance  (владелец: S1)
packages/lib-*/         общий код без портов: форматы, транспорты
packages/plugin-*/      реализации портов (владелец: автор плагина)
apps/{cli,api}/         адаптеры поверх services
configs/pipeline/       yaml-описание пайплайна
docs/{contracts,adr,tasks}/
```

## Законы
- Контракт = код + fixture + conformance. Менять только с версией `port@N+1` и ADR.
- Ядро не импортирует плагины/адаптеры. Плагин не импортирует другой плагин.
- Порт = `Protocol`, не ABC. Данные = pydantic `frozen`, `extra="forbid"`.
- Каждый плагин проходит conformance своего порта.
- Свой worktree, свой scope, свой `git add <paths>`.
- Архитектуру проверяет `make arch`, а не ревьюер. Нарушил ARCH0xx → чини код, не линтер.

## Команды
```
make check    # lint + arch + size + types + unit + conformance + docs-check  (перед PR)
make arch     # scripts/arch_check.py (--list: все правила и коды)
make size     # scripts/size_check.py (файлы >500 строк не растут)
make test-all # + integration + e2e
make bench    # необязательные bench-тесты (тайминги не PR-гейт)
make eval     # качество на golden-set
```
