# Инвентаризация scripts

Статический обзор файлов в `scripts/` на срезе `2c7ce5a`, 2026-11-10. Команды здесь
**не запускались** для проверки окружений или внешних систем. Входы и побочные эффекты
приведены для навигации, а не как исчерпывающая спецификация; перед запуском смотрите код,
`Makefile` и основную инструкцию. Индивидуальный владелец инструментов не установлен.

## Проверки и генераторы

| Файлы | Вход / запуск | Результат и побочные эффекты |
|---|---|---|
| `make_format_golden_docs.py`, `format_golden_manifest.py` | `uv run python scripts/make_format_golden_docs.py` | перезаписывает синтетические fixtures и manifest в `data/golden/formats/` |
| `arch_check.py` | Python workspace, код и правила; `make arch`, `make arch-scope` | проверка архитектуры и scope; scope зависит от Git base/staged state |
| `size_check.py`, `size_baseline.json` | исходники, baseline; `make size` | проверяет лимиты; `make size-baseline` перезаписывает baseline |
| `web_size_check.py`, `web_size_baseline.json` | код web и baseline; `make web-size` | проверяет лимиты; `make web-size-baseline` перезаписывает baseline |
| `web_boundary_check.py` | исходники web; `make web-boundary` | проверяет границы, цель запускает и тесты проверки |
| `design_check.py`, `design_rules.py` | код web и правила; `make design` | проверка дизайн-ограничений |
| `docs_check.py` | документы, метаданные задач, порты; `make docs-check` | проверяет документы; `make docs-index` перезаписывает `docs/tasks/README.md` и `docs/OPEN_TASKS.md` |
| `export_openapi.py` | установленные зависимости API, схема приложения; часть `make ui-types` | выводит OpenAPI в stdout; цель `make` пишет `apps/web/openapi.json` и генерирует типы |
| `export_wire_vocab.py` | исходники с wire vocabulary; `make ui-types` или `--check` | по умолчанию записывает `apps/web/src/lib/wire.ts`; `--check` проверяет его актуальность |
| `commit_lint.py` | сообщения/аргументы от commit-msg hook | валидирует формат заголовка; см. `.pre-commit-config.yaml` |
| `pin_image_digests.py` | сеть к реестрам и Compose/Dockerfiles | по умолчанию **переписывает** ссылки на образы; `--list` выводит список, `--check` проверяет. Сверить с [планом безопасности](../docs/plans/security.md) |

Эти файлы или их результаты используются локальными проверками и/или CI; см. `Makefile`
и `.github/workflows/ci.yml`. Не все проверки выполняются каждой целью.

## Эксплуатация

| Файлы | Вход / среда | Результат и побочные эффекты |
|---|---|---|
| `db_roles.sql` | `psql`, операторские права, парольные переменные, целевой PostgreSQL | создаёт/изменяет роли, схемы, права и структуру; выполняется до запуска production и также в `make test-integration` |
| `backup.sh` | запущенный одноузловой Compose, `.env`, роль администратора, Docker, `pg_restore` и `tar` на хосте | создаёт проверенную пару с общим ID в целевом каталоге; требует hard links и приватной защиты каталога и копий; снимки DB и файлов не атомарны |
| `restore.sh` | Compose, `.env`, dump и архив данных | **разрушительная операция**: останавливает сервисы и частично восстанавливает данные поверх цели; сначала прочитать [порядок восстановления](../docs/multi-node.md) и проверить цель и копии |

Эти скрипты привязаны к `docker-compose.yml`; инструкции и границы их применения — в
[multi-node.md](../docs/multi-node.md), а не в таблице выше. `make test-integration`
должен использовать только отдельную одноразовую тестовую БД: см. предупреждение в
[tests/README.md](../tests/README.md).

## Вычисления в Colab

| Файлы | Вход / среда | Результат и побочные эффекты |
|---|---|---|
| `eval_colab.py` | Colab CLI, сессия GPU, корпус, токенизатор и pipeline spec | пакует и загружает код/корпус, запускает удалённый eval, скачивает результаты и по умолчанию останавливает VM; может потребовать ключ для ответчика |
| `eval_colab_suite.py` | те же сервисы, список заданий и наборы | запускает suite, пишет результаты в `.eval/colab/suite/`; `--write-baseline` может обновить baseline в `data/golden/baselines/` |
| `colab_eval_remote.py` | удалённое окружение, подготовленный bundle и аргументы orchestrator | bootstrap скачивает модели/ПО и запускает серверы, eval пишет статус и результаты; скрипт не предназначен для ручного запуска |

Это отдельный eval полного пайплайна, не `labs/colab/eval.sh`. См. вводную часть
[инструкции Colab](../docs/colab-evals.md). До запуска проверяйте конфиденциальность
загружаемого корпуса, права на внешнюю площадку и стоимость.
