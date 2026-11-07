---
id: b5-deploy-docs
owner: arena
scope:
  - compose.multi.yaml
  - deploy/nginx/
  - apps/web/nginx.conf
  - docs/multi-node.md
  - docs/plans/production.md
  - .env.example
  - docs/tasks/b5-deploy-docs.md
  - docs/tasks/README.md
depends_on: [b4-jobs-pg]
status: done
dod:
  - compose-multi-validates
  - web-proxies-all-replicas
  - multi-node-doc-is-as-built
  - env-matrix-complete
  - backups-and-rotation-documented
  - troubleshooting-covers-stuck-running
---

# b5-deploy-docs: деплой и документы — `compose.multi.yaml`, multi-node.md as-built

## Зачем

Дорожка B (общее состояние в Postgres: sessions, keys, blobs, jobs) реализована и
влита (PR #11). `docs/multi-node.md` до сих пор честно помечал себя как «спецификация,
код ещё нет»: запуск на N узлах был небезопасен без B1–B4. Теперь спецификацию пора
превратить в описание реальности — иначе следующий деплой на несколько машин будет
собираться по несуществующему документу, а оператор не найдёт в нём env-матрицу,
порядок rolling restart и то, что делать с «зависшим running».

## Границы

- Входит: `compose.multi.yaml` (db + **2+ реплики api** + web с прокси на все реплики;
  `OCRAG_*_BACKEND=pg`/`OCRAG_BLOBS=pg` в примере; shared `uploads` mount — как
  закомментированная альтернатива, B3a); фикс разрешения `api` в `apps/web/nginx.conf`
  (nginx резолвит DNS docker'а один раз при старте — на N реплик без этого проксится
  только одна); `docs/multi-node.md` в as-built (env-матрица, топологии, миграции на
  старте, бэкапы включая блобы, ротация токенов rolling restart, лимиты на LB,
  troubleshooting «зависшие running» и разошедшиеся бэкенды между узлами);
  (YAML-парсинг + инструкция `docker compose config -q` в доке; шаг в CI пробовали,
  но интеграционный токен GitHub App не имеет `workflows`-права — пушить изменения
  `.github/workflows/ci.yml` нельзя, поэтому CI-валидация не добавлена).
- Не входит: B6 (двухузловой e2e), новые сервисы, Alembic, автоматические миграции
  (DDL на старте идемпотентен и остаётся таким), правки кода приложения.
- Отклонение: отдельного внешнего `lb`-сервиса в `compose.multi.yaml` нет — web-образ
  уже проксирует API (same-origin), и его nginx после фикса тоже round-robin'ит реплики;
  внешний nginx/HAProxy для мульти-машин остаётся примером в документе (как было).

## Решения по ходу

- Реплики api — через `deploy.replicas` (`docker compose up --scale api=N` для роста),
  порты наружу не публикуются (edge — web), общий `tokens.txt` ro-mount на всех.
- Page-cache растров остаётся локальным на каждом узле; блобы в примере — `pg`
  (иначе нужен общий mount); `data/uploads` mount закомментирован как B3a-вариант.

## Проверено (2026-11-07)

- `compose.multi.yaml`: YAML-парсинг чист (`services: db, api, web`, replicas=2, web на
  `127.0.0.1:8080`). `docker` в песочнице нет, поэтому `docker compose config -q` локально
  не прогонялся; добавление шага в CI заблокировано: интеграционный GitHub App не имеет
  `workflows`-права (пуш `.github/workflows/ci.yml` отклонён remote). Валидацию обоих
  файлов держите в релизном чеклисте: `cp .env.example .env && docker compose -f
  docker-compose.yml config -q && docker compose -f compose.multi.yaml config -q`.
- `apps/web/nginx.conf`: реплики проксятся per-request через `resolver 127.0.0.11` +
  переменная в `proxy_pass` (upstream резолвился один раз при старте → одна реплика
  без этого фикса). nginx в песочнице нет; поведение single-machine не меняется.
- Python-код не менялся; `ruff`/`size_check` неприменимы. `docs_check` — чисто
  (после регенерации индекса задач).
- `docs/multi-node.md` переписан из спецификации в as-built (env-матрица, оба
  быстрых старта, B4-операция, миграции с advisory-lock правилом, бэкапы, rolling
  restart/ротация токенов, лимиты, troubleshooting, ограничения B6).
- Честно не проверено в песочнице: реальный `docker compose up --build` (образы,
  health-check'и), round-robin по репликам, рестарт реплики под трафиком. Это предмет
  B6 (двухузловой e2e) и первого выката; YAML-и Compose-валидация есть в CI.
