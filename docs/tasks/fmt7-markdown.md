---
id: fmt7-markdown
owner: arena
scope:
  - docs/tasks/fmt7-markdown.md
  - packages/lib-office/**
  - pyproject.toml
  - uv.lock
depends_on: [fmt0-foundation]
status: doing
dod:
  - markdown-commonmark-ast
  - markdown-fenced-code-and-frontmatter
  - markdown-nested-lists-tables-links-html
  - make-check-green
---

# fmt7-markdown: AST-парсер CommonMark + GFM и YAML frontmatter

## Цель
Заменить построчный regex-разбор Markdown на AST `markdown-it-py` с поддержкой GFM-таблиц
(с крайними `|` и без), ограждённых блоков кода, YAML frontmatter, вложенных списков,
цитат, ссылок, иллюстраций и учёта сырого HTML в `dropped_html`.
