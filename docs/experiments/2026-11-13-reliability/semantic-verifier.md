# Semantic verifier probe

Дата: 2026-11-13. Ветка: `feat/semantic-verifier`.

## Вопрос

Может ли кросс-энкодер `ru-reranker-edge-150m` отделить ответ, который опирается
на цитируемый фрагмент, от ответа вне корпуса — без нового retrieval и без
подбора порогов под OOD? Предзарегистрированный критерий:

- OOD AUC ≥ 0.80;
- false answers на OOD 14 → ≤ 7;
- дополнительных false refusal ≤ 5%.

## Метод

- Взяты уже готовые ответы: `dev-gate` (238), `ood.gate2` (61),
  `clean.qwen` (464); refused-ответы не перепроверяются.
- Для каждого ответа считались оценки reranker:
  - `answer` — вопрос ↔ текст ответа без `[chunk_id]`;
  - `cite_max`, `cite_min`, `cite_mean` — вопрос ↔ каждый цитируемый чанк;
  - `support = min(answer, cite_max)` — основная пара;
  - `answer_plus_cite = answer + cite_max` — контрольная.
- Текст цитат брался из `rv2_chunks` namespace `..._2b02488c`.
- Порог выбирался **только на dev**: максимум пойманных false answers при
  false refusal ≤ 5% (≤ 6 из 132 answerable). OOD в выборе порога не участвовал.
- AUC считается как `P(score false answer < score supported answer)`; чем выше,
  тем лучше разделение. Для OOD отрицательными были answerable-ответы clean.

## Результат

| Сигнал | OOD AUC (vs clean) | dev AUC |
|---|---:|---:|
| `answer` | 0.699 | 0.813 |
| `cite_max` | 0.951 | 0.648 |
| `cite_min` | 0.956 | 0.690 |
| `cite_mean` | 0.958 | 0.678 |
| `support` | **0.945** | 0.704 |
| `answer_plus_cite` | 0.958 | 0.811 |

Ссылки на цитаты отделяют OOD гораздо лучше текста ответа. Основной `support`
на dev-пороге `-4.79`:

- OOD: поймано **8 из 14** false answers; осталось 6. OOD refusal
  **55/61 = 0.902** [0.802, 0.954] — цель 0.95 не достигнута.
- dev: поймано 5 из 30 false answers; near-miss refusal 75/100 = 0.75.
- Clean: **10 из 357** answerable стали отказами, 0.028 [0.015, 0.051].
- Dev: добавлено 2 отказа на answerable table; итого 8/138 = **0.058**
  [0.030, 0.110], это уже выше гейта 5%.

Альтернативы на том же dev-пороге:

| Сигнал | dev caught | dev FP | OOD caught | clean FP |
|---|---:|---:|---:|---:|
| `support` | 5/30 | 2 | 8/14 | 10/357 |
| `cite_max` | 2/30 | 1 | 8/14 | 7/356 |
| `cite_mean` | 4/30 | 4 | **13/14** | 17/356 |
| `answer_plus_cite` | 10/30 | 5 | 10/14 | 17/357 |

`cite_mean` почти закрывает OOD (13/14), но платит 4 ложными отказами на dev и
17 на clean; суммарный dev false refusal становится 10/138 = 0.072. Это не
проходит общий гейт. `support` — лучший компромисс, но и он даёт 0.058.

## Решение

**Semantic reranker — реальный сигнал (AUC 0.95), но один его недостаточно.**
В прод по умолчанию не включаю:

- OOD 0.902 ниже цели 0.95;
- dev false refusal 5.8% — выше 5%;
- near-miss 0.75 — гейт 0.90 не пройден;
- 6 OOD false answers остаются, включая ответы с лексическим покрытием
  вопроса, но неверной цитатой.

Порог не подкручиваю. Следующий шаг — NLI/entailment вопрос↔ответ или
композитный гейт, который использует semantic score только там, где coverage
уже высокий; это отдельный probe. Порог и OOD нельзя смешивать в одном
наборе для настройки.

## Артефакты

- `semantic_probe.py` — offline probe, кэш оценок;
- `runs/semantic-probe.json` — AUC, порог и альтернативы;
- `runs/semantic-probe.rows.jsonl` — по одному ответу на строку;
- `data/cache/retrieval-v2/semantic.sqlite` — кэш rerank, не коммитится.
