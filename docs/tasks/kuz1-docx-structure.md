---
id: kuz1-docx-structure
owner: arena
scope:
  - packages/lib-office/**
  - packages/plugin-chunker-layout/**
  - packages/lib-answer/**
  - packages/core/tests/test_configs.py
  - services/src/ocrrag_services/use_cases/retrieval.py
  - docs/tasks/kuz1-docx-structure.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: []
status: review
dod:
  - normal-style-docx-headings-and-clauses
  - filename-stem-title-enrichment
  - hit-source-and-section-breadcrumbs
  - unit-tests-pass
---

# kuz1-docx-structure: структурное распознавание разделов/пунктов `.docx` и имени регламента

Корпоративные регламенты в `.docx` часто набраны стилем `Normal` без `Heading` и `outlineLvl`,
а название дирекции присутствует только в имени файла. Доработка выделяет заголовки разделов,
сохраняет иерархический контекст разделов в блоках и передаёт человекочитаемое имя источника
во фрагментах для ответчика.
