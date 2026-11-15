---
id: j4-journal-v6
owner: arena
scope:
  - docs/adr/0122-the-domain-is-a-column.md
  - docs/ADR_INDEX.md
  - docs/ARCHITECTURE.md
  - docs/multi-node.md
  - docs/plans/jobs.md
  - docs/tasks/j4-journal-v6.md
  - docs/tasks/j5-hygiene.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
  - services/src/ocrrag_services/jobs/journal.py
  - services/src/ocrrag_services/jobs/pg.py
  - services/src/ocrrag_services/jobs/pg_schema.py
  - services/src/ocrrag_services/jobs/pg_sql.py
  - services/src/ocrrag_services/jobs/registry.py
  - services/tests/test_jobs_journal.py
  - services/tests/test_jobs_pg.py
depends_on: [j1-job-domains]
status: doing
dod: [unit, integration-postgres, migration, docs-check]
---

# j4: журнал v6 — домен и вид задания на диске

Основание: ADR-0122, `docs/plans/jobs.md` §4 (j4). До этого шага домен выводился из
payload каждым читателем, и один такой вывод уже показывал вопросы в очереди (ADR-0121).

## Что делается

- `jobs/journal.py`: `JOURNAL_VERSION = 6`; документ пишет `domain` и `kind`.
  Версии 1–5 читаются как раньше (домен выводится), версия сверх нашей отвергается.
- Сходимость (I10): документ v6, где объявленный домен расходится с payload, не читается
  (`ValueError`), а не переезжает в чужой домен молча.
- `jobs/pg_schema.py`: `domain` и `kind` — генерируемые колонки `jobs` (`COALESCE` от
  поля v6 и формы payload v5). Миграция аддитивная: реплика со старым кодом продолжает
  вставлять строки, база считает колонки сама.
- Схема применяется один раз: перед DDL идёт чтение каталога (`_SCHEMA_READY_SQL`), и на
  уже мигрированной базе `ALTER TABLE`/`CREATE INDEX` не выполняются вообще — иначе
  каждый старт брал `ACCESS EXCLUSIVE` рядом с пишущей репликой и ловил дедлок.
- `jobs/pg_sql.py`: `domain_clause`, лейн `claim_next` и `unsettled_turns` фильтруют по
  колонке; индекс `jobs_domain_state_created` под запрос «что в домене ещё движется».

## DoD

- `services/tests/test_jobs_journal.py`: v6 туда-обратно, v5 без полей читается, v6 со
  лживым доменом отвергается, версия сверх нашей не угадывается.
- `services/tests/test_jobs_pg.py`: миграция на живой таблице — v5-строка получает
  `domain`/`kind` из payload, запросы по колонке возвращают её; конformance-сьют на
  Postgres зелёный.
- `make check`, `make arch`, `make size` зелёные; `docs/multi-node.md` и
  `docs/ARCHITECTURE.md` называют домен колонкой.
