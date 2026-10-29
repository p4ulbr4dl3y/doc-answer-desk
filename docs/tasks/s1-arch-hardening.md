---
id: s1-arch-hardening
owner: session-1
scope:
  - packages/core/**
  - packages/lib-uocr-format/**
  - packages/plugin-ocr-unlimited/**
  - packages/plugin-answerer-agent/**
  - packages/eval/**
  - pyproject.toml
  - uv.lock
  - Makefile
  - scripts/arch_check.py
  - pyrightconfig*.json
  - .github/**
  - configs/pipeline/default.yaml
  - labs/**
  - docs/**
status: doing
dod: [no-vacuous-contracts, pyright-strict-core, scope-in-check, ci-green, docs-match-gates]
---

# s1-arch-hardening: гейты соответствуют заявленным гарантиям

## Цель
Убрать расхождение между тем, что обещают `docs/ARCHITECTURE.md` и `AGENTS.md`,
и тем, что реально проверяется. Транш 0 из разбора архитектуры.

## Решение
1. Удалить import-linter: контракт `independence` с одним модулем не проверяет
   ничего, а список `forbidden_modules` устарел (нет ни одного реального плагина,
   зато есть несуществующий `ocrrag_plugin_ocr_docling`). Направление слоёв
   проверяет `arch_check.py`.
2. `pyright` strict для `packages/core/src`, basic для остальных пакетов.
3. `make check` включает `arch-scope` (ARCH013), CI гоняет её против базы PR.
4. Добавить CI: `make check` + `make eval` на 3.12 и 3.13.
5. Убрать мёртвый код, который маскирует ошибки: `refs` в `Pipeline.build`,
   лишние имена в `pipeline.__all__`, устаревший комментарий в `default.yaml`,
   `BudgetOptions.max_llm_calls` (бюджет цикла принадлежит плагину, ADR-0010).
6. Переписать `scripts/arch_check.py` в реестр правил: `--list`, `--select`,
   `--ignore`, `--format text|github|json`, чистый `analyze_source` и самотесты
   на каждое правило. Новые правила: ARCH017 plugin видит только контракт ядра, ARCH018 eval↛plugin,
   ARCH019 порт↔стадия↔capability, ARCH020 мёртвое поле `*Options`,
   ARCH021 plugin↛testing/conformance, ARCH022 lib→только core, ARCH023 docs↔PORTS,
   ARCH024 core↛верхние слои, ARCH025 layout пакета, ARCH026 плагин вызывает
   conformance, ARCH027 цель entry point резолвится, ARCH028 импорт workspace-пакета объявлен в зависимостях, ARCH029 вид пакета известен.
7. Вынести парсер Unlimited-OCR-2 в `packages/lib-uocr-format`: его читают и
   плагин, и eval replay, поэтому ARCH018 требует общего lib, а не импорта плагина.
   `CAPABILITY_PORTS` в `stage_kinds.py` отделяет `lexical` от стадий для ARCH019.

## Не входит
- Разделение `contract`/`runtime` как отдельных модулей - следующий транш.
- `lexical` как стадия, `ingest_corpus` - следующий транш.
- Таксономия ошибок - следующий транш.

## DoD
- `make check` зелёный на чистом клоне.
- В репозитории нет `lint-imports`, `import-linter` и `.import_linter_cache`.
- `pyright -p packages/core` в strict: 0 ошибок.
- `.github/workflows/ci.yml` гоняет check и eval.
- `scripts/arch_check.py --list` совпадает с таблицей в `docs/ARCHITECTURE.md`.
- `packages/core/tests/test_arch_rules.py` падает, если правило перестало срабатывать.
- `docs/ARCHITECTURE.md`, `AGENTS.md`, `docs/CONVENTIONS.md` описывают только
  существующие гейты.
