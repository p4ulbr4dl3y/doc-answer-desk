# Scripts: проверки и операционные команды

Запускайте команды из корня репозитория. Для стандартных проверок предпочтителен `make`:
он задаёт нужные параметры и зависимости. Файлы этой директории используются также в CI,
тестах и инструкциях: не перемещайте их без обновления всех вызовов.
Подробные входы и побочные эффекты — в [инвентаре](INVENTORY.md).

| Назначение | Файлы | Как использовать |
|---|---|---|
| Архитектура | `arch_check.py` | `make arch`, `make arch-scope` |
| Лимит размеров | `size_check.py`, `size_baseline.json`, `web_size_check.py`, `web_size_baseline.json` | `make size`, `make web-size`; baseline меняйте только осознанно |
| Документация | `docs_check.py` | `make docs-check`; индекс задач генерируется `make docs-index` |
| Дизайн и границы web | `design_check.py`, `design_rules.py`, `web_boundary_check.py` | `make design`, `make web-boundary`; также используются в `make ui-check` |
| Контракты web | `export_openapi.py`, `export_wire_vocab.py` | `make ui-types` и `make ui-check`; генерируют файлы клиента |
| Сообщения коммитов | `commit_lint.py` | см. `.pre-commit-config.yaml` и правила проекта |
| Образы контейнеров | `pin_image_digests.py` | сверить назначение и параметры скрипта с [планом безопасности](../docs/plans/security.md) перед изменением образов |
| PostgreSQL bootstrap | `db_roles.sql` | операторская команда; порядок и права — в [multi-node.md](../docs/multi-node.md) |
| Backup / restore | `backup.sh`, `restore.sh` | [инструкция и ограничения](../docs/multi-node.md); **restore перезаписывает схемы и данные**, сначала проверьте окружение и резервные копии |
| Оценка Colab | `eval_colab.py`, `eval_colab_suite.py`, `colab_eval_remote.py` | отдельный стенд; [инструкция Colab](../docs/colab-evals.md) отличает его от `labs/colab/` |

Команды могут требовать Python 3.11+, `uv`, Node, Docker, PostgreSQL или внешние сервисы.
Состав проверок и их зависимости описаны в [tests/README.md](../tests/README.md),
`Makefile` и `.github/workflows/ci.yml`; наличие цели не означает, что она запускалась
в текущем окружении.
