# NLI entailment probe

Дата: 2026-11-13. Ветка: `feat/nli-entailment`.

## Вопрос

Может ли готовый multilingual NLI-классификатор заменить reranker в проверке
поддержки: `premise = цитируемый фрагмент`, `hypothesis = ответ`? Если фрагмент
влечёт ответ, ответ заземлён; если нет — отказ. Проверка дешёвая, без обучения
на домене.

Предзарегистрированные гейты:

- OOD AUC ≥ 0.80;
- OOD refusal ≥ 0.95;
- near-miss refusal ≥ 0.90;
- дополнительных false refusal ≤ 5%, общий false refusal answerable ≤ 5%.

## Метод

- Модель: `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` (multilingual XNLI),
  fp16, max 512 токенов; labels `{0: entailment, 1: neutral, 2: contradiction}`.
- Пары: 885 цитат из `semantic-probe.rows.jsonl`; гипотеза — текст ответа.
- Ноль-shot, порог выбирается только на dev: максимум пойманных false answers
  при ≤5% ложных отказов на answerable.
- Два режима:
  1. **whole chunk** — весь чанк как premise;
  2. **row/sentence** — чанк режется на строки таблиц (с заголовком) или
     предложения/абзацы; для каждой цитаты берётся max по сегментам, затем max
     по цитатам. 7052 пары.

Сегментация не использует словарь корпуса: только `<tr>`, `<th>`, `<td>` и
границы предложений.

## Результат

| Режим | сигнал | OOD AUC | dev AUC | dev caught | OOD refusal | dev false refusal | near-miss |
|---|---|---|---:|---:|---:|---:|---:|
| whole chunk | `nli_mean` (primary) | 0.634 | 0.634 | 1/30 | 0.803 | 0.080 | 0.710 |
| whole chunk | `nli_max` | 0.617 | 0.619 | 1/30 | 0.803 | 0.072 | 0.710 |
| row/sentence | `nli_max` (primary) | **0.675** | **0.545** | 1/30 | **0.787** | **0.065** | **0.710** |
| row/sentence | `nli_mean` | 0.684 | 0.555 | 1/30 | 0.787 | 0.065 | 0.710 |

Ни один вариант не ловит OOD-ложные ответы: +1 отказ из 14. Порог на dev
поймал 1 из 30 ложных ответов и при этом добавил 3–4 ложных отказа. Резка на
строки не помогла: NLI видит похожую лексику/формат и считает entailment
высоким даже для неверной строки/документа.

## Решение

**NLI отклонён.** Готовый zero-shot NLI измеряет перефраз, а не правильность
числа/строки: OOD AUC 0.675 < 0.80, ловит 1/14, near-miss 0.71, false refusal
6.5%. Это не вопрос порога или длины контекста — row-level разбиение ухудшило
dev AUC. Обученный на evidence кросс-энкодер может быть отдельным
экспериментом, но ещё один zero-shot NLI не нужен.

Следующий рычаг — **column selector внутри найденного чанка** (структурный:
год/период/единица/заголовок колонки), он лечит table exact, а не OOD. OOD
остаётся за semantic reranker или будущим обученным verifier.

## Артефакты

- `nli_probe.py` — пары whole chunk и анализ;
- `nli_row_analyze.py` — анализ row/sentence;
- `runs/nli-scores.jsonl` — 885 whole-chunk скоров;
- `runs/nli-row-scores.jsonl` — 7052 row/sentence скоров;
- `runs/nli-probe.*`, `runs/nli-row-probe.*` — метрики;
- `runs/nli-pairs.jsonl`, `runs/nli-row-pairs.jsonl` — 10.8 MB, gitignored,
  пересобираются скриптами.
