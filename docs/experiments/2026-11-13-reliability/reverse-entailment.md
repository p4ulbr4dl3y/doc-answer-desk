# Reverse entailment probe

Дата: 2026-11-13. Ветка: `feat/reverse-entailment`.

## Вопрос

Поддерживает ли цитируемый фрагмент **сам ответ**, а не только вопрос? Проверка
тем же `ru-reranker-edge-150m`, но в обратном направлении:
`answer -> cited chunk`. Это дешёвая проверка entailment без новой модели.

Предзарегистрированные гейты:

- OOD AUC ≥ 0.80;
- OOD refusal ≥ 0.95;
- near-miss refusal ≥ 0.90;
- дополнительных false refusal ≤ 5%, при общем false refusal answerable ≤ 5%.

## Метод

- Источник: `semantic-probe.rows.jsonl` (уже посчитан `question -> answer/cite`) и
  те же `rv2_chunks`.
- Для каждого ответа: `reverse_max/min/mean` — оценки reranker с **текстом
  ответа в роли query** и цитируемыми чанками в роли documents.
- `combined_max = min(question_support, reverse_max)`;
  `combined_mean = min(question_support, reverse_mean)`.
- Порог выбора — только dev: максимум пойманных false answers при ≤6 ложных
  отказах на 132 answerable. OOD в выборе порога не участвовал.
- AUC: `P(score false answer < score supported answer)`.

## Результат

| Сигнал | OOD AUC | dev AUC | dev caught | dev FP | OOD caught | clean FP |
|---|---:|---:|---:|---:|---:|---:|
| `reverse_max` | 0.802 | 0.483 | 2/30 | 1 | 4/14 | 11/357 |
| `reverse_min` (primary) | 0.802 | 0.571 | 5/30 | 6 | 8/14 | 18/357 |
| `reverse_mean` | 0.805 | 0.536 | 4/30 | 6 | 8/14 | 26/357 |
| `combined_max` | 0.944 | 0.696 | 6/30 | 6 | 13/14 | 24/357 |
| `combined_mean` | 0.941 | 0.697 | 7/30 | 2 | 13/14 | 11/357 |

`reverse_min` проходит AUC-порог 0.80 только впритык и при рабочем пороге даёт
6 дополнительных false refusal на dev: с уже существующими 6 получается
12/138 = 8.7%, гейт 5% провален.

Лучший компромисс — `combined_mean`:

- OOD: поймано 13/14, refusal **60/61 = 0.984**; но
- dev: +2 false refusal, итого 8/138 = **0.058** — выше 5%;
- near-miss: поймано 7/30, refusal 77/100 = **0.77** — ниже 0.90;
- clean: 11/357 = 0.031.

Если убрать дополнительные dev false refusal полностью (`0 FP`), тот же
`combined_mean` ловит только 5/14 OOD, refusal 52/61 = **0.852**. Точки,
которая одновременно держит false refusal ≤5% и даёт OOD ≥0.95, нет.

## Решение

**Reverse entailment отклонён как отдельный прод-гейт.** Направление
`answer -> citation` действительно несёт сигнал (OOD AUC 0.94), но:

- reverse-only AUC едва 0.80 и не отделяет near-miss;
- combined-вариант упирается в trade-off: 0.984 OOD стоит 5.8% false refusal,
  а 0% дополнительных отказов даёт только 0.852 OOD;
- near-miss остаётся 0.77.

Порог не подкручиваю. Следующий шаг — **NLI/entailment-модель** (mDeBERTa/NLI
или аналог) на парах «цитата → ответ», а не ещё один режим того же reranker.
До этого column selector для таблиц можно проверить независимо: он лечит
`table exact`, а не OOD.

## Артефакты

- `reverse_probe.py` — offline probe и кэш;
- `runs/reverse-probe.json` — AUC, пороги, operating points;
- `runs/reverse-probe.rows.jsonl` — ответы и сигналы;
- `data/cache/retrieval-v2/semantic.sqlite` — общий rerank-кэш, не коммитится.
