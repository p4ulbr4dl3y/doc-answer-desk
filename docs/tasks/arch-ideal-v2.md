---
id: arch-ideal-v2
owner: session-1
scope:
  - packages/**
  - services/**
  - apps/**
  - configs/**
  - docs/**
  - scripts/**
  - tests/**
  - Makefile
  - README.md
  - AGENTS.md
  - pyproject.toml
  - uv.lock
  - pyrightconfig*.json
  - .github/**
status: done
dod:
  - typed-plugin-deps
  - no-presentation-in-core
  - layout-lib
  - tables-out-of-core
  - storage-ports
  - size-budget
  - config-errors
  - gates-match-docs
---

# arch-ideal-v2: довести архитектуру до проверяемого идеала

## Зачем

Аудит дал 8/10: каркас ports-and-adapters настоящий, но остались системные течи -
нетипизированный DI, знание плагина в services, презентация в core, инфраструктура в
use-case слое, крупные классы и гейты, которые обещают больше, чем проверяют. Этот таск
закрывает их все, а не только описывает.

## Границы

- Входит: `PluginDeps` и `ports@2`, презентация из core, `lib-layout`, таблицы в
  OCR/lib, порты хранилищ, дробление крупных классов + `scripts/size_check.py`,
  `ConfigError` на границе конфига, CI/docs/ARCH parity.
- Не входит: DI-контейнер, generic `Plugin[SettingsT, DepsT]`, coverage-%,
  смена Litestar/anyio, multi-replica auth.

## Фазы

1. **Typed deps.** `PluginDeps` (frozen dataclass), `Plugin.setup(..., deps: PluginDeps)`,
   `STAGE_KINDS[port].injects` как `Literal`, все порты `@2` (`store@8`), новый
   `docs/contracts/ports@2.md`, ADR-0055.
2. **Презентация и spec из core/services.** `Pipeline` отдаёт коды/события, строки
   живут в адаптерах; services не читает `pipeline.spec`/`stage.config`.
3. **`lib-layout`.** `review.py` и `reading_order.py` съезжают в одну библиотеку;
   чанкер и services импортируют её, core больше не зеркалит пороги плагина.
4. **Таблицы.** HTML-парсер уезжает из core в `lib-uocr-format`; OCR-плагины
   заполняют `Block.tables`; conformance проверяет, что сырой HTML не течёт дальше.
5. **Порты хранилищ.** `BlobStorage`, `PageCache`, `LayoutStore`, `SessionStore` -
   протоколы в libs, сервисы принимают их через конструктор.
6. **Размер.** `Pipeline`, `PipelineService`, `PgVectorStore`, `app.py` дробятся по
   причинам изменения; `scripts/size_check.py` держит baseline.
7. **Ошибки конфига.** `Pipeline.build` оборачивает `ValidationError` в `ConfigError`;
   `PipelineSpec.version` типизирован.
8. **Гейты.** CI запускает `make check`, `make test-integration` (Postgres+pgvector
   service) и `make e2e`; bench остаётся измерением, а не PR-гейтом, и это записано в
   `CONVENTIONS.md`. `docs_check` проверяет ADR-номера, ссылки на ADR и `TODO` без таска;
   ARCH-правила закрывают новые инварианты; `CONVENTIONS.md` совпадает с CI.
