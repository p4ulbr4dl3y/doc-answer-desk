---
id: r1-refusal-field
owner: arena
scope:
  - packages/lib-answer/**
  - packages/plugin-answerer-plain/**
  - packages/plugin-answerer-rewrite/**
  - packages/session-jsonl/**
  - apps/cli/**
  - apps/web/**
  - services/src/ocrrag_services/feedback.py
  - services/src/ocrrag_services/session_views.py
  - tests/security/**
  - tests/test_denial.py
  - docs/SECURITY.md
depends_on: []
status: review
dod: [unit, docs-check, adr]
---

# r1: отказ — это поле, а не разбор текста

Основание: ADR-0113.

## Что делается

- `lib-answer`: `verify.py`, `evidence.py`, `terms.py` и прежние эвристики вердикта убраны;
  вердикт собирается в `verdict.py` из поля ответчика, а не из разбора готового текста.
- `Answer.refused` — единственный носитель отказа; `Answer.truncated` снят (обрезанный
  ответ читается тем же полем), поэтому `apps/cli` и `apps/web` больше не рисуют
  отдельную строку про лимит вывода.
- `plugin-answerer-plain` / `plugin-answerer-rewrite` просят модель о структурном ответе и
  отдают отказ полем; `session-jsonl` пишет его же, `services/feedback` и `session_views`
  читают.
- `tests/test_denial.py` удалён: он проверял эвристики, которых больше нет; негативные
  случаи переехали в тесты ответчиков.
- Старый разбор отказа лежит в `labs/refusal_legacy.py` — на нём гоняли сравнение.

## DoD

- `make check` зелёный; тесты ответчиков покрывают поле отказа и обрезанный ответ.
- `docs/SECURITY.md` не обещает проверок, которых нет.
