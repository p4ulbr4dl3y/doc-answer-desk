# Тесты и проверки

Тесты распределены между `packages/*/tests`, `apps/*/tests`, `services/tests` и этим
каталогом. Здесь находятся общепроектные проверки, `e2e/` и `security/`; у web также есть
свои тесты в `apps/web/`. Маркеры и пути поиска pytest заданы в `pyproject.toml`.

| Команда | Что запускает / что требуется |
|---|---|
| `make check` | Python-зависимости, lint, архитектурные и size-проверки, typecheck, `make test` и docs-check; не включает web, integration или e2e |
| `make test` | pytest без маркеров `integration`, `bench`, `e2e`; пакеты workspace устанавливаются через `make deps` |
| `make e2e` | Python e2e; в CI используется герметичный сценарий с fake-плагинами |
| `make test-integration` | integration-тесты с bootstrap PostgreSQL; требуются доступная БД и `psql`, отдельным live-тестам нужны внешние endpoints |
| `make test-all` | полный `pytest -q`; внешние зависимости и поведение пропусков зависят от тестов и окружения |
| `make eval` | детерминированная smoke-оценка и сравнение с baseline, без модели и БД |
| `make bench` | необязательные benchmark-тесты, не PR-гейт |
| `make ui-check` | Node-зависимости, генерация типов, дизайн / границы / размер, форматирование, lint, типы, тесты и сборка web |
| `make ui-e2e` | Playwright chromium; необходим браузер и Node-окружение |

**Внимание:** integration-тесты запускайте только на отдельной одноразовой тестовой БД.
`make test-integration` выполняет `scripts/db_roles.sql`, а
`apps/api/tests/test_schema_bootstrap.py` содержит `DROP TABLE ... CASCADE` в контексте
подключённой БД. Проверьте все тестовые DSN до запуска; production и общая БД не подходят.

Точный состав и команды — в `Makefile`; CI определён в `.github/workflows/ci.yml`.
Python-проект требует 3.11+, для Python-команд нужен `uv`; web требует Node/npm. Не
трактуйте пропущенные live-тесты как доказательство работы реальных сервисов. Лаборатория
`labs/` не входит в `testpaths` pytest по умолчанию и исключена из обычной проверки Ruff.
