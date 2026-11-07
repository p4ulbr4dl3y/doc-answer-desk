---
id: sec7-audit-trail
owner: arena
scope:
  - apps/api/src/ocrrag_api/audit.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/logging.py
  - apps/api/src/ocrrag_api/routes/audit.py
  - apps/api/tests/
  - services/src/ocrrag_services/audit.py
  - services/tests/
  - scripts/db_roles.sql
  - tests/security/
  - .env.example
  - docs/API.md
  - docs/SECURITY.md
  - docs/plans/security.md
  - docs/tasks/sec7-audit-trail.md
  - docs/tasks/README.md
depends_on: [sec3-db-boundary]
status: planned
dod:
  - operations-journaled
  - request-id-in-log-audit-response
  - redaction-filter-tested
  - append-only-audit-role
  - negative-tests-19-20
---

# sec7-audit-trail: общий журнал операций, request_id, redaction

## Зачем

F-13: аудит есть только для операций с ключами (`key_audit`). Чтение корпуса, ingest,
удаление, правка метаданных и выдача байтов не оставляют следа, поэтому на вопрос «кто
прочитал этот документ» сегодня ответа нет. Логи при этом не защищены от попадания секрета
системно — только отсутствием таких вызовов в коде.

Решение: `docs/adr/0074-security-hardening.md` §8.

## Границы

- Входит: журнал операций (`request_id, at, subject, key_id, scope, action, resource,
  result, bytes, status`) для ingest, delete, update_meta, чтения документа/страниц/байтов,
  search, ask и операций с ключами; бэкенды — JSONL (профиль A) и Postgres под ролью
  `ocrrag_audit` (профиль B), выбор env как у остальных бэкендов (ADR-0073 §3);
  `request_id` из guard в лог, аудит и заголовок `X-Request-Id`; redaction-фильтр root
  logger'а (токены, DSN, `Authorization`, тела загрузок); расширение `GET /audit` с
  сохранением формата для клиентов ключей.
- Не входит: трейсы answerer'ов (`sec4-untrusted-input`), метрики и OTel-экспорт сверх
  существующих спанов.

## Решения по ходу

- Аудит — не лог: он append-only, отделён ролью/правами и не содержит содержимого
  документов, только идентификаторы и объёмы.
- Отказ записи аудита не отменяет операцию в профиле A (best-effort, как `audit.jsonl`
  сегодня) и отменяет в профиле B (роль `ocrrag_audit`, запись в транзакции) — выбор
  фиксируется env и проверяется тестом.
- Redaction — один фильтр на root logger, а не правки в каждом месте: новое лог-сообщение
  защищено по построению.

## DoD

- Тесты 19–20 из плана; `make check` зелёный; формат `GET /audit` для ключей не сломан.
- Статус F-13 обновлён в `docs/SECURITY.md`; раздел в `docs/API.md`.
