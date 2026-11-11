---
id: d3-documentation-indexes
owner: arena
scope:
  - scripts/docs_check.py
  - tests/test_docs_links.py
  - tests/test_docs_indexes.py
  - docs/README.md
  - docs/CONVENTIONS.md
  - docs/ADR_INDEX.md
  - docs/EXPERIMENTS_INDEX.md
  - docs/CONTRACTS_GUIDE.md
  - docs/OPEN_TASKS.md
  - docs/experiments/README.md
  - docs/plans/documentation-and-repository.md
  - docs/tasks/d3-documentation-indexes.md
  - docs/tasks/README.md
depends_on: [d2-navigation-check]
status: done
dod:
  - open-tasks-generated-from-frontmatter
  - adr-and-experiments-indexed-with-coverage-check
  - current-contract-versions-clear
  - navigation-check-tested
  - make-check-passes
---

# d3-documentation-indexes: навигация по решениям, работам и исследованиям

Сделать тематические индексы ADR и экспериментальных отчётов, карту контрактов и
сгенерированный обзор незакрытых карточек. Наличие карточки в обзоре означает только
значение frontmatter, а не подтверждение текущей активности. Исторические записи не
изменяются; охват индексов проверяется автоматически, содержательная актуальность — нет.

На Python 3.11.2 прошли `make docs-check`, тесты генерации/охвата и `make check`
(два skip и один xfail в общем наборе). Индексы проверяют наличие ссылок, но не
подтверждают статус или выводы исторических документов.
