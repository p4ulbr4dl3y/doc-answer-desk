# ocrrag

OCR-RAG с плагинной архитектурой: ядро не знает про OCR-движки, векторные БД и UI.

```
packages/core/     IR, порты, registry, pipeline, conformance   (владелец: S1)
packages/plugin-*/ реализации портов
apps/{cli,api}/    адаптеры поверх services
configs/pipeline/  пайплайн как данные (yaml)
docs/              CONVENTIONS, contracts, adr, tasks
```

Начало работы: `AGENTS.md` -> `docs/CONVENTIONS.md` -> `docs/contracts/ports@2.md`.

```
make check     # lint + arch + size + types + unit + conformance + docs-check
make test-all  # + integration + e2e
make bench     # optional bench tests; timings are not a PR gate
```

## CLI

`ocrrag` собирает пайплайн в процессе и работает на машине с индексом — без сервера.

```
ocrrag index data/corpus --spec configs/pipeline/paddle.yaml   # ингест
ocrrag ask "кто подписал акт" --show-hits -v                   # ответ и его доказательства
ocrrag search "штраф" -k 5 --json                              # только ретрив
ocrrag documents list                                          # что в индексе
ocrrag sessions show s-1                                       # журнал, спек не нужен
ocrrag doctor                                                  # пути, идентичность, режимы
```

Контракт (потоки, коды возврата, JSON, конфигурация): `docs/CLI.md`;
решение — `docs/adr/0072-a-terminal-is-a-contract.md`.

## Продакшн

`docker compose up -d --build` поднимает Postgres+pgvector, API и web одной командой
(нужны `.env`, `tokens.txt` и `configs/pipeline/production.yaml` — все три из примеров,
см. `docs/multi-node.md` → «Быстрый старт»). Решение — `docs/adr/0073-production-topology.md`,
полный план (вторая машина, общее состояние в Postgres) — `docs/plans/production.md`.

## Безопасность

Модель угроз, границы доверия, реестр находок и контроли — `docs/SECURITY.md`;
как сообщить об уязвимости — `SECURITY.md`. Решения —
`docs/adr/0074-security-hardening.md` и `docs/adr/0075-tenancy-row-acl.md`,
план закрытия по дорожкам — `docs/plans/security.md` (таски `sec0`…`sec9`).
Перед публичным деплоем обязателен чек-лист профиля B из `SECURITY.md`.
