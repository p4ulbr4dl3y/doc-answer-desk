# ocrrag

Платформа OCR-RAG с плагинной архитектурой: ядро не знает про OCR-движки, векторные БД и UI.
В репозитории также лежит решение хакатона «ИИкузница» — ассистент Службы качества ГК
Софтлайн: ответы только по действующим регламентам со ссылкой на пункт, уточняющий диалог
на межрегламентной развилке и эскалация в Службу качества вместо выдуманного ответа.

## Хакатон: быстрый запуск

```sh
make demo
# или: bash labs/hackathon-ii-kuznitsa/demo.sh
```

Стенд поднимает API и веб без GPU: по умолчанию отвечает детерминированный стаб, `--live URL`
переключает те же экраны на живую модель. Сценарий защиты на 5 минут —
[DEMO.md](labs/hackathon-ii-kuznitsa/DEMO.md), прогон 56 сценариев на `gemma-4-E2B-it` (T4) —
[EVAL_REAL_MODEL.md](labs/hackathon-ii-kuznitsa/EVAL_REAL_MODEL.md), состав каталога и
артефактов — [README решения](labs/hackathon-ii-kuznitsa/README.md). Golden-set —
`data/golden/kuznitsa-v1.jsonl`; прогон и метрики воспроизводит
`scripts/eval_kuznitsa.py` (протокол и команды — в
[EVAL_REAL_MODEL.md](labs/hackathon-ii-kuznitsa/EVAL_REAL_MODEL.md)).

## Платформа

```
packages/core/     IR, порты, registry, pipeline, conformance   (владелец: S1)
packages/plugin-*/ реализации портов
apps/{cli,api}/    адаптеры поверх services
configs/pipeline/  пайплайн как данные (yaml)
labs/              решение хакатона и локальные стенды
docs/              CONVENTIONS, contracts, adr, tasks
```

Требования для разработки: Python 3.11+ и `uv`; Docker-образ использует Python 3.12.

Навигация по документации и каталогам: [docs/README.md](docs/README.md).

Для разработки: `AGENTS.md` → `docs/CONVENTIONS.md` → контракты затронутых
портов: `docs/contracts/ports@2.md`, для хранилища — `docs/contracts/ports@10.md`.

```
make check     # lint + arch + size + types + unit + conformance + docs-check
make test-all  # + integration + e2e
make bench     # необязательные bench-тесты; тайминги не PR-гейт
```

## CLI

`ocrrag` собирает пайплайн в процессе и работает на машине с индексом — без сервера.

```
ocrrag index data/corpus --spec configs/pipeline/plain.yaml   # ингест
ocrrag ask "кто подписал акт" --spec configs/pipeline/plain.yaml --show-hits -v
ocrrag search "штраф" --spec configs/pipeline/plain.yaml -k 5 --json
ocrrag documents list --spec configs/pipeline/plain.yaml
ocrrag sessions show s-1                                     # журнал, спек не нужен
ocrrag doctor --spec configs/pipeline/plain.yaml              # пути, идентичность, режимы
```

Пример использует один и тот же спек с ответчиком и требует настроенных внешних
сервисов, базы и предварительного ингеста. Дефолтный `default.yaml` ответчика не содержит;
проверить режимы можно командой `doctor`. Не все спеки совместимы по индексу.

Контракт (потоки, коды возврата, JSON, конфигурация): `docs/CLI.md`;
решение — `docs/adr/0072-a-terminal-is-a-contract.md`.

## Продакшн

Для production сначала создайте `.env`, `tokens.txt` и `configs/pipeline/production.yaml`
по примерам и настройте секреты, endpoints моделей и доверенные прокси. Шаблон модели и
Compose-профиль не гарантируют совпадения весов; для нескольких узлов нужны доступные
каждой реплике model endpoints. Дождитесь готовности DB, затем выполните операторский
bootstrap ролей/схем (он меняет существующую БД; для миграции сначала нужен план и backup):

```sh
docker compose -f docker-compose.yml up -d --wait db
set -a; . ./.env; set +a
docker compose -f docker-compose.yml exec -T \
  -e OCRAG_ADMIN_PASSWORD -e OCRAG_STORE_PASSWORD -e OCRAG_STATE_PASSWORD \
  -e OCRAG_KEYS_PASSWORD -e OCRAG_AUDIT_PASSWORD db \
  psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 < scripts/db_roles.sql
docker compose -f docker-compose.yml up -d --build
```

Для локального dev `docker-compose.override.yml` публикует DB только на loopback; production
запускайте с явным `-f docker-compose.yml`, как выше. Полная инструкция —
`docs/multi-node.md` → «Быстрый старт». Решение — `docs/adr/0073-production-topology.md`.

## Безопасность

Модель угроз, границы доверия, реестр находок и контроли — `docs/SECURITY.md`;
как сообщить об уязвимости — `SECURITY.md`. Решения —
`docs/adr/0074-security-hardening.md` и `docs/adr/0075-tenancy-row-acl.md`.
Контроли и критерии готовности — `docs/SECURITY.md` §§5–7.
Перед публичным деплоем обязателен чек-лист профиля B из `SECURITY.md`.
