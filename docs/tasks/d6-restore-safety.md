---
id: d6-restore-safety
owner: arena
scope:
  - scripts/backup.sh
  - scripts/restore.sh
  - scripts/INVENTORY.md
  - tests/test_backup_restore_scripts.py
  - docs/multi-node.md
  - docs/audits/2026-11-10-deployment-static.md
  - docs/tasks/d6-restore-safety.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: [d5-deploy-static-review]
status: review
dod:
  - preflight-before-stopping-services
  - backup-preflight-unique-private-pairs-and-failure-cleanup
  - absolute-and-relative-backup-paths-handled
  - restore-scope-and-unexpected-existing-data-addressed
  - failure-paths-tested-without-production
  - disposable-postgres-and-compose-restore-validated
---

# d6: безопасность и воспроизводимость восстановления

Статическая [сверка](../audits/2026-11-10-deployment-static.md) выявила ограничения
скриптов backup/restore. Определить семантику полного или частичного восстановления,
улучшить preflight и обработку путей; сценарии с уничтожением данных проверять только в
отдельной одноразовой среде. Выполнены preflight, исправление пути и тесты с подставным
Docker. Семантика остаётся частичным восстановлением поверх содержимого, а не точной заменой; в документации
требуется проверенный чистый target. Проверка с одноразовыми PostgreSQL и Compose не
проводилась, поэтому карточка остаётся `doing`.

Проверка 2026-11-10 на Python 3.11.2: 14 тестов с подставным Docker и временными
файлами, `bash -n`, `make check` (2 skip, 1 xfail). Перед остановкой проверяются
пароли, gzip/tar и список дампа; это не проверка всех данных архива или безопасности
его содержимого. Новый restore с реальной БД и Docker не запускался.

Следующий шаг 2026-11-10: backup создаёт приватные временные файлы и уникальные пары,
публикуя их после проверок. 25 изолированных тестов с фейковыми Docker/pg_restore
прошли; настоящий backup/restore остаётся непроверенным. Публикация пары не атомарна,
запись БД и файлов не согласована общей точкой снимка.

Сверка 2026-11-12: все 25 юнит/мок тестов `tests/test_backup_restore_scripts.py` зелёные. На хосте отсутствует демон docker (`docker: command not found`), статус переведён в `review` для финальной валидации на стенде с Docker.
