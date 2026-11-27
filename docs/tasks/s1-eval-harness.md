---
id: s1-eval-harness
owner: session-1
scope:
  - packages/eval/**
  - configs/experiments/**
  - docs/experiments/**
  - Makefile
depends_on: [s1-core]
status: done
dod:
  - metrics-registry
  - golden-dataset-schema
  - snapshot-and-regression-gate
  - runs-on-fakes-in-ci
---

# s1-eval-harness: метрики, датасеты, гейт регрессии

## Цель
Любое изменение пайплайна (модель, чанкер, prompt, k) проверяется числом, а не мнением.
Отдельный пакет `packages/eval`, зависит только от core.

## Метрики
retrieval: `recall@k`, `mrr@k`, `ndcg@k`; ответ: `citation_precision`, `citation_recall`,
`exact_match`, `token_f1`, `refusal_correct`; операционные: `p50_ms`, `p95_ms`, `pages_per_s`.
Реестр метрик: имя -> функция(predictions, dataset) -> float, с версией.

## Датасет
JSONL, по строке на вопрос: `id, query, relevant_chunk_ids[], relevant_doc_ids[],
reference_answer?, must_refuse?`. Хранится вне репо (приватные документы), в репо — схема
и синтетический набор для CI.

## Гейт
Снапшот метрик в `docs/experiments/<date>-<slug>.json`; `make eval` падает, если
recall@10 или citation_precision упали больше чем на 2 п.п. против baseline.

## DoD
`make eval` на фейках зелёный в CI, снапшот пишется, регрессия ловится тестом.

## Решения

- **Метрики только retrieval.** Ответчика в пайплайне нет, поэтому `citation_*`, `exact_match`,
  `token_f1`, `refusal_correct` определить не на чем: они требуют `reference_answer`.
  `Prediction` уже несёт `document_ids`, так что doc-level метрики работают. Answer-метрики
  добавляются в тот же реестр вместе с ответчиком, без изменения схемы датасета.
- **Версия метрики, не всего реестра.** `Metric.version` меняется только при изменении
  определения; снапшот хранит версию каждого скора, гейт отказывается сравнивать разные версии
  и требует перегенерировать baseline. Молчаливого переопределения «хуже» не бывает.
- **`queries_fingerprint` инвалидирует baseline, labels - нет.** Смена `max_tokens`/`overlap`
  переименовывает чанки, но вопросы остаются те же, поэтому метки в датасете едут за
  перечанкингом, а baseline сравнивается по текстам вопросов и версиям метрик.
- **Span-датасет без разметки.** Вопросы строятся из префиксов блоков OCR (80-240 символов,
  без `<`), релевантность = чанки, содержащие спан. Это измеряет находимость связного
  фрагмента, а не качество ответа; золотой набор с человеческой разметкой кладётся в тот же
  JSONL и проходит тот же путь.
- **CI гоняет настоящий путь.** `--smoke` подменяет только модель и хранилище
  (`smoke`-эмбеддер + `FakeStore`), OCR replay и `layout`-чанкер настоящие, поэтому гейт
  ловит регрессии чанкера, порядка чтения и сборки пайплайна.
- **Порог безразмерный:** `DROP_TOLERANCE = 0.02` (2 п.п.), как в `docs/CONVENTIONS.md`.

## Результат

| DoD | Где |
|---|---|
| `metrics-registry` | `packages/eval/src/ocrrag_eval/metrics.py`: `recall@10`, `recall@40`, `doc_recall@10`, `mrr@10`, `ndcg@10`, у каждой метрики версия |
| `golden-dataset-schema` | `dataset.py`: `Question`/`Dataset`/`Prediction`, JSONL round-trip, `build_span_dataset` |
| `snapshot-and-regression-gate` | `snapshot.py`: `Snapshot`, `compare`, `EvalRegression`; `make eval` = run + gate |
| `runs-on-fakes-in-ci` | `make eval`: 7 документов, 33 чанка, 53 вопроса, гейт против `packages/eval/tests/data/eval-baseline.json`; `tests/test_gate.py` проверяет и совпадение, и падение |

Что появилось:

- `ocrrag_eval run --spec ... --corpus ... --out ...` собирает пайплайн, ингестит записанный
  корпус, строит span-вопросы (или читает `--dataset`), ретривит и пишет снапшот;
- `ocrrag_eval gate --baseline ... --current ...` падает с кодом 2 на просадке > 2 п.п.;
- `configs/experiments/smoke.yaml` (CI: replay + layout + smoke + fake) и
  `replay-giga.yaml` (real: replay + layout + giga + pgvector);
- `runner.run_eval` - общий путь для CLI и теста, чтобы зелёный тест доказывал что-то про
  `make eval`, а не про свою копию логики.

A/B `overlap` 60 против 120 закрыт на подвыборке 30 документов
(`docs/experiments/2026-10-29-eval-overlap-ab.md`): разницы нет, все Δ < 1 п.п., CI накрывает
ноль, при этом 60 даёт 484 чанка вместо 506. Дефолт 120 качеством не оправдан; это решение о
цене, а не о качестве.

Что нашёл реальный прогон (и что исправлено):

- `DimMatch` проверял `store.dim` до `setup()`: любой спек с pgvector падал (в `main` уже
  исправлено фазами правил, `529911a`);
- повторяющийся в документе спан давал дубликат id уже после ингеста;
- 8 из 700 страниц подвыборки (27 из 2569 на полном корпусе) отбрасываются парсером целиком
  из-за одного лишнего `<FORK>` - кандидат на терпимость, не исправлено;
- namespace включает `tokenizer_path`, то есть машинно-локальную настройку - не исправлено;
- эмбеддинги не кешируются, повторный прогон платит заново - отдельная задача.

Что осталось за рамками: полный корпус (100 документов), золотой набор с человеческой разметкой
и answer-метрики (нужен ответчик).
