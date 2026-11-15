---
id: j5-hygiene
owner: arena
scope:
  - docs/plans/jobs.md
  - docs/tasks/j5-hygiene.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
  - services/src/ocrrag_services/jobs/registry.py
depends_on: [j4-journal-v6]
status: doing
dod: [unit, docs-check]
---

# j5: гигиена — то, что видно оператору

Основание: `docs/plans/jobs.md` §4 (j5). Долг, который не виден пользователю: симптом
закрыт в j2, домен на диске — в j4. Здесь только то, что дешево и нужно, когда очередь
перестаёт помещаться в голову.

## Что делается

- Логи: принятая задача пишется одной строкой `job submitted domain=… kind=… id=…`
  (`_admit` в `jobs/registry.py`). Домен и вид — словарь леджера (ADR-0122), поэтому
  оператор отличает ждущий документ от ждущего человека, не открывая строку. Субъект
  в лог не попадает: кто именно спросил — это строка, а не журнал.

## Что сознательно отложено

- **`Job` с payload-вариантом.** Сейчас модель — набор optional-полей, из которых
  заполнена одна группа; `kind` — каскад if в `model.py`. Замена на сумму
  (`IngestPayload | TurnPayload`) — это правка модели, `_dump`/`_load`, фабрик в
  `registry.submit`/`turns.py`, юнит-операций и всех тестов, читающих `job.upload_id` и
  подобное. Ничего не чинит и меняет ~половину `services/tests/jobs_*`, поэтому идёт
  отдельным таском, когда рядом появится третья группа полей, а не сейчас.
- Метрики `jobs_pending{domain}` — у сервиса нет экспортёра метрик; появятся вместе с ним,
  тогда же и лейбл `domain`.
