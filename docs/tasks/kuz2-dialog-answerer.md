---
id: kuz2-dialog-answerer
owner: arena
scope:
  - packages/plugin-answerer-kuznitsa/**
  - configs/pipeline/kuznitsa.yaml
  - docs/SECURITY.md
  - tests/security/**
  - docs/tasks/kuz2-dialog-answerer.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
  - uv.lock
depends_on: [kuz1-docx-structure]
status: review
dod:
  - conformance-answerer
  - conversational-query-condenser
  - three-way-decision-answer-clarify-escalate
  - clarify-loop-guard
  - private-trace-0600
---

# kuz2-dialog-answerer: трёхрежимный диалоговый плагин `kuznitsa` (`answer | clarify | escalate`)

Плагин порта `answerer@2` для корпоративных регламентов: переписывает короткие реплики диалога
в самодостаточные поисковые запросы через `deps.search_many`, различает однозначный ответ по
регламенту, вариативность (с генерацией уточняющего вопроса и вариантов выбора) и отсутствие
данных (эскалация в Службу качества без додумывания).
