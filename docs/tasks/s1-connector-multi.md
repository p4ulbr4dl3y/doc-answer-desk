---
id: s1-connector-multi
owner: arena
scope:
  - docs/tasks/s1-connector-multi.md
  - packages/plugin-connector-multi/**
  - tests/test_multi_connector_files.py
depends_on: [s1-chunker-connector]
status: review
dod:
  - conformance-connector-green
  - cross-mount-traversal-refused
  - adr-0089
  - make-check-green
---

# s1-connector-multi: несколько источников за одной стадией `connector`

## Цель
Читать корпус из нескольких мест одним пайплайном, не меняя порт `connector@2`, ядро и
адаптеры. Решение и альтернативы — ADR-0089.

## Что сделано
- `packages/plugin-connector-multi`: плагин `multi`, точки `{name, plugin, config}`,
  `uri = <name>/<uri вложенного коннектора>`; вложенные коннекторы находятся по entry
  points `ocrrag.connector`.
- Отказы: дубль имени, имя не из одного сегмента, пустой список, `multi` в `multi`,
  чужой порт или версия протокола, неизвестный плагин, `uri` без точки.
- Жизненный цикл: `aclose()` закрывает все точки, неудачный `setup()` — уже открытые.
- `tests/test_multi_connector_files.py`: два настоящих корня `files` через entry points,
  граница корня держится против `uri`, называющего соседнюю точку.

## Вне scope
- `configs/pipeline/*.yaml` не меняются: дефолт остаётся одним корнем `files`.
- Параллельный обход точек и режим «пропустить недоступную точку».

## DoD
`check_connector` зелёный на плагине и на связке с `files`, `make check` зелёный.
