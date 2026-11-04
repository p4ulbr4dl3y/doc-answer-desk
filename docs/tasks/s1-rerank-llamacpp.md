---
id: s1-rerank-llamacpp
owner: session-1
scope:
  - packages/plugin-rerank-llamacpp/**
  - docs/tasks/s1-rerank-llamacpp.md
depends_on: [s1-core, s1-embed-giga]
status: doing
dod: [conformance-reranker, edge150m-live, make-check-green, plugin-without-torch]
---

# s1-rerank-llamacpp: кросс-энкодер-реранкер на llama.cpp

## Цель
У порта `reranker@1` появляется первая настоящая реализация: локальный `llama-server --rerank`
с GGUF-весами `sshalimov04/ru-reranker-edge-150m` (ModernBERT-base, 149M, Apache-2.0).
Тот же рантайм, что у embedder'а: один бинарник и один формат весов на весь пайплайн, без torch.

## Почему edge-150m
nDCG@10 на RuBQReranking 0.839 против 0.844 у `bge-reranker-v2-m3` при 149M против 568M
параметров. Проигрыш в качестве в пределах шума, выигрыш в памяти и латентности - для
on-device сценария это правильный размен.

## Решения
- Плагин модельно-нейтральный: `model` - это строка конфига и `Hit.source`, а не ветка кода.
  Переход на bge-m3 в GGUF не требует правок плагина.
- Сортировка на клиенте, а не на сервере: равные скоры сохраняют порядок входа, поэтому
  повторный вызов на том же входе даёт тот же ранжинг (требование conformance).
- Скор не нормализуется: это логит CLS-головы, помеченный `score_kind="rerank"`, чтобы его
  нельзя было сравнить с cosine. `top_n` режет уже отсортированный список.
- Ошибки: transport и 5xx/408/425/429 - `TransientError`; 4xx, битый ответ, неверное число
  скоров, дубль/выход индекса, NaN - `PermanentError`. Отдельно `500 ... too large to process`
  распознаётся как ошибка флага сервера с подсказкой про `-b/-ub`, а не как повод ретраить.

## Сервер (важно)
```
llama-server -m edge150m-Q8_0.gguf --rerank --pooling rank \
  -c 3072 -b 8192 -ub 3072 -ngl 99
```
`-ub` должен покрывать суммарное число токенов документов в одном запросе: при дефолтном
`-ub 512` сервер отвечает `500 input (N tokens) is too large to process`.
`-c` считается от `max_hit_chars`, а не берётся с запасом: лишний контекст платится на каждом
запросе (ADR-0066).

## Проверки
- unit + conformance на `httpx.MockTransport`: запрос, батчи, порядок, обрезка, коды ошибок;
- live-тест поднимает настоящий `llama-server`, пропускается без бинарника или GGUF;
- `make check` зелёный; Q8_0 против fp32: nDCG@10 совпадает, Spearman по скорам 0.998.

## Не входит
- выбор модели в `configs/pipeline/default.yaml` и перевод ADR-0005 из `proposed` -
  остаётся отдельным решением по baseline;
- генератор и гибридный retrieve: скоуп только `reranker`;
- бенч латентности против baseline: числа live-прогона снимались на загруженном хосте и
  как отчётные не годятся.
