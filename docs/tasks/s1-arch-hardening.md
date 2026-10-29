---
id: s1-arch-hardening
owner: session-1
scope:
  - packages/core/**
  - packages/lib-uocr-format/**
  - packages/plugin-ocr-unlimited/**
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
   проверяют ARCH001..003 и `tests/test_import_hygiene.py`.
2. `pyright` strict для `packages/core/src`, basic для остальных пакетов.
3. `make check` включает `arch-scope` (ARCH013), CI гоняет её против базы PR.
4. Добавить CI: `make check` + `make eval` на 3.12 и 3.13.
5. Убрать мёртвый код, который маскирует ошибки: `refs` в `Pipeline.build`,
   лишние имена в `pipeline.__all__`, устаревший комментарий в `default.yaml`.

## Не входит
- Разделение `contract`/`runtime` и ARCH017..023 - следующий транш.
- `lexical` как стадия, `ingest_corpus`, `eval -> plugin` - следующий транш.
- `max_llm_calls` и таксономия ошибок - следующий транш.

## DoD
- `make check` зелёный на чистом клоне.
- В репозитории нет `lint-imports`, `import-linter` и `.import_linter_cache`.
- `pyright -p packages/core` в strict: 0 ошибок.
- `.github/workflows/ci.yml` гоняет check и eval.
- `docs/ARCHITECTURE.md`, `AGENTS.md`, `docs/CONVENTIONS.md` описывают только
  существующие гейты.
