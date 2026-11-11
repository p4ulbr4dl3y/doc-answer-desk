---
id: d2-navigation-check
owner: arena
scope:
  - scripts/docs_check.py
  - scripts/README.md
  - scripts/INVENTORY.md
  - labs/README.md
  - labs/INVENTORY.md
  - configs/README.md
  - data/README.md
  - tests/README.md
  - README.md
  - AGENTS.md
  - docs/PRODUCTION_STACK.md
  - docs/contracts/ports@2.md
  - docs/multi-node.md
  - docs/plans/production.md
  - docs/plans/security.md
  - docs/tasks/b1-session-pg.md
  - docs/tasks/b2-keys-pg.md
  - docs/tasks/b3-blobs-pg.md
  - docs/audits/2026-11-10-production-b1-b3.md
  - tests/test_docs_links.py
  - docs/README.md
  - docs/CONVENTIONS.md
  - docs/plans/documentation-and-repository.md
  - docs/tasks/d2-navigation-check.md
  - docs/tasks/README.md
depends_on: []
status: done
dod:
  - curated-navigation-links-checked
  - missing-and-nonportable-links-rejected
  - navigation-link-check-tested
  - make-check-passes
---

# d2-navigation-check: проверка ссылок навигации

`make docs-check` проверяет относительные inline Markdown-ссылки выбранных карт и
указателей: наличие файла/каталога, нахождение внутри репозитория и отсутствие локальных
`file:` или абсолютных ссылок. Набор страниц задан в `scripts/docs_check.py`. Ссылки на
HTTP(S), email, фрагменты заголовков, изображения, reference-style Markdown и исторические
документы вне списка не проверяются. Это не проверка доступности внешнего ресурса или
актуальности содержания.

На Python 3.11.2 прошли тесты проверки ссылок и `make check`. Проверка ограничена
перечисленными страницами и не заменяет ручной обзор документации.
