---
id: opt-in-error-reports
owner: arena
scope:
  - services/src/ocrrag_services/error_reports.py
  - apps/api/src/ocrrag_api/routes/error_reports.py
  - apps/api/src/ocrrag_api/routes/ask.py
  - apps/api/src/ocrrag_api/wiring.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/tests/
  - apps/web/src/components/
  - apps/web/src/api/
  - apps/web/e2e/
  - apps/web/openapi.json
  - scripts/db_roles.sql
  - docs/API.md
  - docs/SECURITY.md
  - docs/tasks/opt-in-error-reports.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: []
status: done
dod:
  - explicit-consent-and-minimal-payload
  - scoped-review-and-delete
  - no-session-content-or-exception-message-in-reports
  - stream-error-and-request-correlation
  - privacy-and-retention-documented
  - backend-and-browser-tests
---

# Добровольные сообщения об ошибках

Сообщения об ошибках независимы от отзывов об ответах и не отправляются автоматически.
Они доступны при PostgreSQL backend сессий; права просмотра и удаления — `feedback:read`.
Данные и отсутствие автоматического срока хранения описаны до отправки и в API/security
документации. Существующие логи плагинов не считаются очищенными от чувствительных данных.
