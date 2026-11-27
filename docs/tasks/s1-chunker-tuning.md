---
id: s1-chunker-tuning
owner: session-1
scope:
  - labs/**
  - packages/plugin-chunker-layout/**
  - docs/experiments/**
  - docs/tasks/s1-chunker-tuning.md
depends_on: [s1-chunker-connector, s1-ocr-unlimited]
status: done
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

## Результат

| DoD | Где |
|---|---|
| `corpus-audit-reading-order` | `docs/experiments/2026-10-29-chunker-audit.md`; порядок выдачи не равен порядку чтения на 29.1% страниц, поэтому `reading_order=geometry` (XY-cut) |
| `corpus-audit-block-collapse` | там же: 319 таблиц и 123 блока длиннее 800 токенов, максимум 9856; отсюда ADR-0007 |
| `grid-with-exact-token-count` | `docs/experiments/2026-10-29-chunker-grid.md` + `.json`: 24 конфигурации (300/500/800/1200 × 0/60/120 × split on/off) |
| `chosen-defaults-with-numbers` | `800/120/24` оставлены: 0 oversize, 0 orphan, 2968 чанков, `dup=1.10`; 500 стоит +73% чанков, 1200 не имеет измеренного выигрыша |
| `worst-20-chunks-reviewed` | `docs/experiments/2026-10-29-chunker-worst.json`; 20 чанков разобраны в отчёте сетки, два бага исправлены (`fa4bc84`, `7d0903f`) |
| `make-check-green` | зелёный |

Что изменилось в коде:

- `reading_order=geometry` по умолчанию (`ed4d6b9`), битый bbox теряет только bbox (`f1e6f88`);
- жёсткий бюджет чанка (`a274b39`, ADR-0007): блок, превышающий `max_tokens`, режется по
  структурным границам, части помечаются `attrs["split"]`;
- тег-безопасный рез неразбираемых таблиц и отказ от потери ячеек (`fa4bc84`);
- «одна часть» от структурного реза не принимается, если блок остался oversize (`7d0903f`).

Overlap 120 помечен как `needs more data`: сетка измерила только цену (+6.8% токенов против 0),
выигрыш в качестве требует retrieval-метрики (`s1-eval-harness`). 60 — кандидат A/B.

Инструменты воспроизведения: `labs/corpus_io.py`, `labs/chunker_grid.py`, `labs/chunker_worst.py`.
