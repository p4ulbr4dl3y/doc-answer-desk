---
id: s1-state-lib-fsutil
owner: arena
scope:
  - packages/lib-fsutil/pyproject.toml
  - packages/lib-fsutil/src/ocrrag_lib_fsutil/__init__.py
  - packages/lib-storage/pyproject.toml
  - packages/lib-storage/src/ocrrag_lib_storage/uploads.py
  - packages/lib-storage/tests/test_uploads.py
  - packages/lib-layout/pyproject.toml
  - packages/lib-layout/src/ocrrag_lib_layout/layouts.py
  - packages/session-jsonl/pyproject.toml
  - packages/session-jsonl/src/ocrrag_session_jsonl/log.py
  - services/pyproject.toml
  - apps/api/pyproject.toml
  - docs/tasks/s1-state-lib-fsutil.md
  - docs/tasks/README.md
depends_on: []
status: done
dod:
  - one-private-fs-module
  - importers-rewired
  - size-budget
  - docs-index-fresh
---

# s1-state-lib-fsutil: один `private_fs` вместо четырёх копий

## Зачем

Файловые примитивы приватного состояния (права `0600`/`0700`, атомарная замена,
`open_private`) были скопированы в `lib-storage`, `session-jsonl`, `lib-layout` и
`apps/api`; api-копия дополнительно несла `write_private_text`. Копии уже расходились
по деталям; «общий модуль побольше» невозможен (session-jsonl не может зависеть от
lib-storage — тот тянет Pillow). Необходим отдельный leaf-lib без зависимостей.

## Границы

- Входит: новый workspace-пакет `ocrrag-lib-fsutil` (stdlib-only, hatchling, ARCH025:
  dir = project = module); `ensure_private_dir`/`ensure_private_file`/`open_private_fd`/
  `open_private`/`write_private_text`, `FILE_MODE`/`DIR_MODE`; перевод импортёров;
  удаление локальных копий; `git mv`-прецедент для api-копии → `ocrrag_lib_fsutil`.
- Не входит: любые изменения семантики записи (порядок write/fsync/replace сохранён
  байт-в-байт); pg-bootstrap (это s2); перенос кода (s3/s4).

## Решения по ходу

- Поведение файловой системы не менялось ни в одной точке: атомарная запись через
  temp-файл + `os.replace`, права с момента создания (`os.open` с mode), `fsync` файла
  перед rename. Единственная унификация — одна реализация на всех.
- Тесты переезжали точечно: `test_uploads.py` импортирует `ocrrag_lib_fsutil.open_private`.

## Проверено (2026-11-08)

- В этой песочнице нет CPython ≥ 3.12 (uv не может скачать managed Python; GitHub
  Releases недоступны по политике сети), поэтому проверка шла в копии репозитория с
  `requires-python = ">=3.11"`; репозиторий остаётся на `>=3.12`.
- Полный непомеченный прогон в копии: **21 failed / 2015 passed**, те же 21 падение,
  что и на чистом HEAD `c344dbc` (среди них 4 pre-existing `test_ask_stream*` и
  `test_jobs_recovery`, см. s3); новых падений — ноль.
- `grep -rn "private_fs" --include='*.py'` показывает только `ocrrag_lib_fsutil`.
