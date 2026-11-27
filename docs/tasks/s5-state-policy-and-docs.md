---
id: s5-state-policy-and-docs
owner: arena
scope:
  - docs/adr/0076-frozen-local-backends.md
  - docs/ARCHITECTURE.md
  - docs/CONVENTIONS.md
  - docs/plans/state-in-services.md
  - scripts/arch_check.py
  - services/src/ocrrag_services/journal.py
  - apps/api/src/ocrrag_api/edge.py
  - docs/tasks/s1-state-lib-fsutil.md
  - docs/tasks/s2-state-lib-pgstate.md
  - docs/tasks/s3-state-jobs-to-services.md
  - docs/tasks/s4-state-keys-to-services.md
  - docs/tasks/s5-state-policy-and-docs.md
  - docs/tasks/README.md
depends_on: [s4-state-keys-to-services]
status: done
dod:
  - adr-0076-accepted
  - arch037-in-gate
  - docs-index-fresh
  - no-new-docs-errors
  - plan-closed
---

# s5-state-policy-and-docs: политика, ADR-0076, правило ARCH037

## Зачем

Переезд (s3/s4) сам по себе не фиксирует границу: без решения и линтера `apps/api`
снова научится импортировать внутренности служб через полгода.

## Границы

- Входит: ADR-0076 (состояние приложения — в `services`; локальные бэкенды frozen;
  перенос local→pg только идемпотентным импортом; три узких протокола); правило
  `ARCH037` в `scripts/arch_check.py` (приложение импортирует только фасад подсистемы,
  не субмодули; зарегистрировано, вписано в `docs/ARCHITECTURE.md`); строка про
  durability в слоях `docs/ARCHITECTURE.md`; правило в `docs/CONVENTIONS.md`; убран
  мёртвый `ImportError`-фолбэк `ocrrag-session-pg` в `services/journal.py`; план
  `state-in-services.md` переведён в «закрыто»; `docs/tasks/README.md` пересобран.
- Не входит: переписывание исторических ADR и старых task-файлов под новые пути
  (append-only, `docs/adr` и записи фаз прошлых работ не трогаем); расширение
  `ARCH037` до symbol-level (не выражается AST-ом, приватность имён — `__all__` + ревью).

## Решения по ходу

- `ARCH037` намеренно про *модули*, не про символы: `from ocrrag_services.jobs import
  _load` линтер не запретит, и это осознанный компромисс, записанный в ADR-0076 §6.
- Мелкие drive-by фиксы, вызванные ошибками гейта: `_warned` в `edge.py` аннотирован
  `Final[set[str]]` (ARCH009; mutable-by-design warn-once реестр, перепривязки нет);
  `AssertionError`-пути заменены явными ошибками (s2); `except Exception: pass` в
  best-effort счётчике keys — на debug-лог; порядок `from __future__` исправлен в трёх
  файлах, где вставка корневого импорта ядра легла выше future-import (store.py,
  keys/pg.py, keys/pg_schema.py) — ловился коллекцией pytest.
- `uv.lock`: `uv lock` под CPython ≥ 3.12 в песочнице невозможен (сеть до GitHub
  Releases закрыта, 3.12 отсутствует); файл пополнен двумя членами workspace
  (`lib-fsutil`, `lib-pgstate`) и их блоками метаданных; к pgstate добавлено ребро
  `psycopg[binary]` (ARCH028 — `sync_probe` импортирует драйвер лениво). Валидация:
  `uv lock --check` в копии под 3.11 после нормировки `requires-python` — exit 0
  ("Resolved 117 packages"). Строгая сверка под 3.12/3.13 — в CI (`uv sync`).
- `lib-pgstate` получил хард-зависимость `psycopg[binary]>=3.2,<4` (как session-pg и
  plugin-store-pgvector): `dsn_policy` остаётся дешёвым модулем, но один bootstrap без
  драйвера бессмысленен, а extra превращала бы `sync_probe` в обещание, которого
  вызывающий не обязан исполнять. `ARCH028` так и требует — extra тоже считается.
- `probe.py` больше не вписывает текст драйверской ошибки в `ConfigError` — только имя
  класса: сообщения psycopg могут цитировать DSN, а фейл-клозд граница не должна
  утаскивать секрет в логи и API-ответы. Вековая "утекавшая" проверка
  `test_the_error_never_prints_the_password` чинилась двумя правками: отказ dsn_policy
  переформулирован ("shorter than" → "under … long", сама подстрока выпадала ложно —
  слово "short" внутри), текст драйвера из пробника исключён вовсе.
- `scripts/size_baseline.json`: единственное перенесённое значение —
  `scripts/arch_check.py` 1857 → 1889 (+32 строки, ровно новый ARCH037: реестр правил
  и есть его дом; `size-check` сам подсказывает этот выход: "only when the growth is
  the point"). Долг `pipeline.py` (503>500), `types.py` (581>578), `testing/__init__.py`
  (753>723) остаётся чужим — не тронут. Прочие baseline-записи не изменялись.
- Дополнительно после переезда закрылись пре-экзистентные падения: `arch_check_is_clean`
  (на HEAD — 6 нарушений) и парсинг дерева: `session-pg/tests/test_log.py` переименован
  в `test_pg_log.py` (коллизия basename с session-jsonl ломала collection под pytest 9).
- Дубликаты номеров старых ADR (0067×2, 0068×2, 0069×2, 0070×2, 0071×2) — 5 ошибок
  `docs_check.py`, существующих на HEAD до этой фазы; не переименовывались (append-only,
  чужие таски). ADR-0076 использует свежий номер.
- `uv.lock`: `uv lock` под CPython ≥ 3.12 в песочнице невозможен (сеть до GitHub
  Releases закрыта, 3.12 отсутствует); файл пополнен двумя членами workspace
  (`lib-fsutil`, `lib-pgstate`) и их блоками метаданных (тестировано `uv lock --check`
  в копии под 3.11 после нормировки `requires-python`: «Resolved 117 packages», exit 0).
  В CI (`uv sync`) lock будет сверяться с pyproject на 3.12/3.13.

## Проверено (2026-11-08)

- `scripts/arch_check.py` на копии с `requires-python = ">=3.11"`: **0 нарушений**
  (на HEAD — 6; на этапе сразу после переезда — 14, устранены здесь). Правило ARCH037
  покрыто синтетическим тестом `test_apps_import_the_services_facade_not_its_insides`
  (по образцу ARCH036) и участвует в `test_every_rule_is_exercised_by_a_test`.
- Полный прогон pytest в той же копии (свежий резолв под 3.11): **17 failed** —
  множество, все 17 воспроизводятся на чистой копии HEAD один в один (проверено
  поимённо; пути двух тестов изменились после переезда: `test_jobs_recovery`,
  `test_dsn_policy`). Падений сверх HEAD нет; попутно починены пять пре-экзистентных
  (3× `test_arch_rules`, `test_arch_check_is_clean`, `test_the_error_never_prints_the_password`).
- `size-check`: 4 нарушения на HEAD → **3** (ждали `keys.py 537>500`; ушло переносом и
  разрезанием keys). Оставшиеся три — чужой долг (`pipeline.py`, `types.py`,
  `testing/__init__.py`), не трогались.
- `docs_check.py`: exit 1, ровно 5 ошибок — дублирующиеся номера ADR (0067×2, 0068×2,
  0069×2, 0070×2, 0071×2); все существовали на HEAD, не переименованы (append-only).
  Падения "README is stale" на HEAD после `--write-index` исчезло — индекс пересобран
  и скопирован обратно; новые ошибки от этой фазы: ноль.
- `uv.lock`: `uv lock --check` в копии под 3.11 — exit 0 (после нормировки
  `requires-python`; в репозитории остаётся `>=3.12`).
- `make ui-check` не перезапускался: `openapi.json`/`schema.d.ts` не трогались, дифф
  публичных моделей пуст по построению.
