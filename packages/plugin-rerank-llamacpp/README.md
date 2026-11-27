# plugin-rerank-llamacpp

Кросс-энкодер-реранкер поверх локального `llama-server --rerank` с GGUF-весами.
Без torch и sentence-transformers: один бинарник и один формат весов на все роли пайплайна.

Порт: `reranker@1` (`ocrrag_core.ports.Reranker`), entry point `ocrrag.reranker:llamacpp`.
Модель по умолчанию: `sshalimov04/ru-reranker-edge-150m` (ModernBERT-base, 149M, Apache-2.0).

## Что делает

`rerank(query, hits, opts) -> list[Hit]`: режет вход на батчи по `batch` документов,
спрашивает `/v1/rerank`, сортирует по скору в убывание, ставит `score_kind="rerank"`
и `source="llamacpp:<model>"`, возвращает `top_n`.

Сортировка на клиенте, а не на сервере: так равные скоры сохраняют порядок входа, и
повторный вызов на том же входе даёт тот же ранжинг (это проверяет conformance).

Скор остаётся логитом CLS-головы: масштаб не нормализуется и не превращается в sigmoid.
`score_kind` и существует для того, чтобы такие скоры нельзя было сравнивать с cosine.

## Сервер

```bash
llama-server -m edge150m-Q8_0.gguf --rerank --pooling rank \
  -c 3072 -b 8192 -ub 3072 -ngl 99 --port 8090
```

`-ub` должен покрывать суммарное число токенов документов в одном запросе. При дефолтном
`-ub 512` сервер отвечает `500 input (N tokens) is too large to process`, и плагин
поднимает `PermanentError` с подсказкой про флаги, а не ретраит.

`-c` — это не «побольше, чтобы точно влезло». llama.cpp заводит KV-кеш и буферы внимания от
`-c` для любой модели, включая двунаправленный энкодер, которому кеш не нужен ни для чего;
поэтому лишний контекст оплачивается на каждом запросе. Замер: один и тот же запрос из 4
фрагментов — 11.2 с при `-c 8192` и 0.45 с при `-c 3072`, а 40 фрагментов — 11.8 с и 4.6 с.
Контекст считается от `max_hit_chars`: 3200 символов таблицы из одних чисел — это 2480
токенов, реальное худшее окно — 1377. Меньше 3072 брать нельзя: при `-c 2048` длинная
таблица обрезается молча. Разбор и цифры — ADR-0066.

## Конфиг

```yaml
reranker: {plugin: llamacpp, config: {base_url: "http://127.0.0.1:8090", model: "ru-reranker-edge-150m", batch: 8}}
```

| поле | по умолчанию | смысл |
|---|---|---|
| `base_url` | `http://127.0.0.1:8090` | адрес `llama-server --rerank` |
| `model` | `ru-reranker-edge-150m` | имя GGUF для `Hit.source` |
| `batch` | `8` | документов на один HTTP-запрос |
| `timeout_s` | `120.0` | таймаут запроса |
| `api_key` | `""` | `Authorization: Bearer`, если сервер закрыт ключом |

## Ошибки

| ситуация | класс |
|---|---|
| transport error, 5xx, 408/425/429 | `TransientError` - ядро ретраит |
| 4xx, битый JSON, чужое число скоров, дубль/выход индекса за диапазон, NaN в скоре | `PermanentError` |
| `500 ... too large to process` | `PermanentError` с подсказкой про `-b/-ub` |

## Проверки

```bash
uv run pytest -q packages/plugin-rerank-llamacpp            # unit + conformance, без сети
OCRRAG_RERANK_GGUF=~/rrk-lab/edge150m-Q8_0.gguf \
  uv run pytest -q -m integration packages/plugin-rerank-llamacpp/tests/test_live_rerank.py -s
```

Unit-тесты идут через `httpx.MockTransport`: контракт порта проверяется без сервера,
live-тест поднимает настоящий `llama-server` и пропускается, если бинарника или GGUF нет.

## Известное качество

nDCG@10 на RuBQReranking: 0.839 против 0.844 у `bge-reranker-v2-m3` при 149M против 568M
параметров. Q8_0 GGUF (162 МБ) против fp32: nDCG@10 совпадает, Spearman по скорам 0.998.
