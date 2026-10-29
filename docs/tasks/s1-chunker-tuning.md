---
id: s1-chunker-tuning
owner: session-1
scope:
  - labs/**
  - packages/plugin-chunker-layout/**
  - docs/experiments/**
  - docs/tasks/s1-chunker-tuning.md
depends_on: [s1-chunker-connector, s1-ocr-unlimited]
status: doing
dod:
  - corpus-audit-reading-order
  - corpus-audit-block-collapse
  - grid-with-exact-token-count
  - chosen-defaults-with-numbers
  - worst-20-chunks-reviewed
  - make-check-green
---

# s1-chunker-tuning: тюнинг чанкера на реальном корпусе

## Цель
Выбрать размеры и политику нарезки по цифрам на записанном корпусе, а не по интуиции.
Хендофф: `~/HANDOFF-chunking.md`.

## Порядок работ
1. Аудит корпуса: порядок чтения, коллапс блоков, реальный счёт токенов, политика таблиц.
   Без него сетка меряет качество перемешанного текста.
2. Сетка `max_tokens × overlap × drop_types` с точным токенайзером и ограничениями
   (p95 размера, orphan, покрытие).
3. Выбранные дефолты + обоснование цифрами, разбор 20 худших чанков, тест на найденный баг.

## DoD
`make check` зелёный, отчёт в `docs/experiments/` воспроизводим (корпус, модель, флаги).
