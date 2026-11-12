---
id: sec6-tenancy-acl
owner: arena
scope:
  - packages/core/src/ocrrag_core/pipeline_catalog.py
  - packages/core/src/ocrrag_core/conformance/store.py
  - packages/core/tests/
  - services/src/ocrrag_services/service.py
  - services/src/ocrrag_services/policy.py
  - services/src/ocrrag_services/principal.py
  - services/src/ocrrag_services/use_cases/ingest.py
  - services/src/ocrrag_services/use_cases/documents.py
  - services/src/ocrrag_services/use_cases/retrieval.py
  - services/src/ocrrag_services/use_cases/pages.py
  - services/src/ocrrag_services/use_cases/ask.py
  - services/tests/
  - packages/plugin-store-pgvector/src/ocrrag_plugin_store_pgvector/
  - packages/plugin-store-pgvector/tests/
  - apps/api/src/ocrrag_api/
  - apps/api/tests/
  - apps/web/src/
  - tests/security/
  - .env.example
  - docs/adr/0075-tenancy-row-acl.md
  - docs/SECURITY.md
  - docs/plans/security.md
  - docs/multi-node.md
  - docs/API.md
  - docs/tasks/sec6-tenancy-acl.md
  - docs/tasks/README.md
depends_on: [sec3-db-boundary]
status: done
dod:
  - owner-key-reserved
  - owner-stamped-on-write
  - filter-merged-server-side
  - catalog-owner-check-404
  - corpus-admin-scope
  - rls-second-layer
  - backfill-fail-closed
  - store-conformance-attrs
  - eval-within-2pp
  - negative-tests-13-18
---

# sec6-tenancy-acl: владелец документа, обязательный фильтр, RLS

## Зачем

F-08 (crit) и F-20 (high): корпус не изолирован по принципалу — namespace выводится из
спеки, поэтому любой токен со `search`/`ask` читает всё, а с `ingest` удаляет и
переиндексирует чужое. Ключ `owner` при этом не зарезервирован в `attrs`, так что вместе с
тенантностью его обязан защищать сервер.

Решение целиком: `docs/adr/0075-tenancy-row-acl.md`. Профиль деплоя —
`docs/adr/0074-security-hardening.md` §1: дорожка обязательна для профиля B и выключена
(`OCRAG_TENANCY=single`, дефолт) для профиля A.

## Границы

- Входит: шаги 6.1–6.8 плана (`docs/plans/security.md` → дорожка 6): резервирование ключа,
  запись владельца при ingest, обязательное слияние фильтра в `PipelineService`, проверка
  владельца в каталоге и use cases, scope `corpus:admin`, `owner="*"` для общего корпуса,
  RLS + `SET LOCAL ocrrag.owner`, индекс `(ns, owner)` и GIN на `attrs`, backfill с
  fail-closed, расширение conformance `store`.
- Не входит: версия порта `store` (новых методов нет), namespace-на-тенанта (альтернатива
  в ADR-0075), ACL-таблица шеринга (отдельный ADR при доказанной потребности).

## Решения по ходу

- `attrs["owner"]` не меняет `index_hash` (считаются только corpus, corpus_version, стадии
  из `INDEX_PORTS` и опции `ocr/chunk/embed`), поэтому переиндексация не требуется —
  требуется backfill существующих строк.
- Слияние фильтров — пересечение: `document_ids` сужается, `attrs` объединяются, конфликт
  по `owner` решает сервер. Семантика уже заявлена в `AnswerOptions.flt` («сузить можно,
  расширить нельзя») и становится инвариантом с тестом.
- Чужой документ неотличим от несуществующего (404/пусто), как в `journal.check_session_owner`:
  никакого 403-оракула.
- `LOCAL_PRINCIPAL` несёт `"*"`, поэтому CLI и `off`-режим получают `corpus:admin` без
  специальных веток кода.
- RLS — второй слой, а не замена фильтра: без серверного фильтра топ-K считался бы по всему
  корпусу и отсекался постфактум, ломая качество выдачи.

## DoD

- Тесты 13–18 из плана, включая RLS на реальном Postgres (`integration,postgres`).
- `make eval`: падение recall@10 и citation precision не более 2 п.п.
  (`docs/CONVENTIONS.md` §2).
- Режим `single` не меняет ни одного существующего теста; статусы F-08, F-20 обновлены.
- Ветка `feat/sec6-tenancy-acl` смержена в main (коммит `582e272`). DoD закрыт полностью.
