---
id: e1-evidence-first
owner: arena
scope:
  - packages/lib-answer/src/ocrrag_lib_answer/messages.py
  - packages/lib-answer/src/ocrrag_lib_answer/prompts.py
  - labs/prompt_parts.py
  - labs/sft_build.py
  - labs/sft_repack.py
  - labs/sft_rig.py
  - labs/hybrid_rows.py
  - tests/test_prompt_parts.py
  - tests/test_hybrid_rows.py
  - tests/test_answer_prompt_agreement.py
depends_on: [r1-refusal-field]
status: review
dod: [unit, docs-check, adr]
---

# e1: фрагменты идут перед вопросом

Основание: ADR-0116.

## Что делается

- `user_message()` собирает тёрн как `фрагменты -> (прошлая попытка) -> вопрос`; вопрос
  закрывает тёрн. `system`-промпт не тронут, плейсхолдеры `{{ }}` в `JSON_INSTRUCTION`
  тоже.
- `labs/prompt_parts.py` разбирает последний фрагмент на блок `Вопрос:` по новой
  раскладке; фикстура `tests/test_prompt_parts.py` переставлена в тот же порядок.
- `tests/test_answer_prompt_agreement.py` — новый сторож: собранный тёрн и промпт
  ответчика говорят об одном и том же порядке.

## Что осталось

- Прогон на golden-set не сделан (ADR-0116 «Что осталось»): стенд дал 12/16 против 5/16, но
  `make eval` на этом коммите не гонялся.
