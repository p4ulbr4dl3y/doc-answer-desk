# Eval на T4 в Colab

Как прогнать `ocrrag_eval` с настоящим эмбеддером и `pgvector` на GPU, не собирая локальный
GPU и не поднимая docker. Скрипт: `scripts/eval_colab.py` (локальный оркестратор) +
`scripts/colab_eval_remote.py` (раннер внутри VM).

## Зачем

В пайплайне тяжёлые стадии - HTTP-клиенты к `llama-server`, поэтому в VM достаточно трёх
вещей: сервера эмбеддингов на T4, Postgres с `pgvector` и самого харнесса. Транспорт наружу
не нужен: корпус и снапшот ходят через `colab upload/download`, а не через ssh-туннель
(туннель в тестах давал 0.65 MiB/s и превращал каждый батч в секунду ожидания).

Смысл появляется, когда эмбеддинг реально пересчитывается - смена модели или чанкера.
Для A/B на одном корпусе дешевле `--embed-cache`.

## Запуск

```bash
# проверка на маленьком корпусе из репозитория (~40 с после прогрева VM)
uv run python scripts/eval_colab.py \
  --corpus packages/eval/tests/data --spans-per-document 2

# рабочий прогон
uv run python scripts/eval_colab.py \
  --corpus ~/work/corpus/distill-ocr/subset30 \
  --tokenizer ~/models/gguf/tokenizer-giga.json \
  --spans-per-document 5 \
  --embed-cache /tmp/opencode/subset30.sqlite \
  --out .eval/colab
```

Полезные флаги: `--reuse` (не пересоздавать сессию, сохранить venv и модели), `--keep-session`
(не гасить VM после успеха), `--timeout-min` (по умолчанию 120), `--dry-run` (только план).

Артефакты в `--out` (по умолчанию `.eval/colab`, каталог в `.gitignore`): `snapshot.json`,
`status.json`, `spec.eval.yaml` (фактический спек с подставленным DSN), `run.log`.

При падении сессия **не** гасится: `--reuse` переиспользует тёплую VM, разбор - по `run.log`.
После успеха VM останавливается автоматически.

## Что делает оркестратор

1. Preflight: `colab` в PATH, токен в `~/.config/colab-cli/token.json`, корпус и спек на месте.
2. Бандл: `git ls-files -z -co --exclude-standard` - рабочее дерево как его видит git
   (включая незакоммиченные правки, без `.venv`), плюс корпус и токенизатор.
3. Сессия: `colab new --gpu T4`, если её нет; существующая берётся только с `--reuse`.
4. Запуск: скрипт раннера копируется в `/content/eval` и стартует **detached**
   (`setsid nohup`). Ячейка `colab exec` не должна жить дольше клиентского таймаута.
5. Опрос: раз в 30 с скачиваются `run.log` и `status.json` через файловый API Colab.
   Ядро VM в опросе не участвует - подвисший kernel не должен останавливать прогон.
6. Сбор: снапшот, `status.json`, фактический спек, лог; затем `colab stop`.

## Что делает раннер в VM

Две стадии, обе - один и тот же файл:

- `bootstrap` (системный python): распаковать бандлы, `uv python install 3.12`,
  `uv sync --all-packages --python 3.12`, `uv pip install pgserver` в venv, скачать
  llama.cpp CUDA-сборку и GGUF, поднять `llama-server`, прогреть, передать управление
  `.venv/bin/python`;
- `eval`: `pgserver.get_server()` поднимает Postgres 16.2 с расширением `vector`, спек
  патчится (`base_url` эмбеддера, `dsn` стора), запускается `python -m ocrrag_eval run`.
  Всё, включая падение, пишется в `status.json`.

`pgserver` ставится в venv на месте и не попадает ни в `pyproject.toml`, ни в `uv.lock`:
это Colab-специфика, а не зависимость репозитория.

## Проверенный рецепт llama.cpp

- релиз `b12015`, архив `llama-b12015-bin-ubuntu-cuda-12.8-x64.tar.gz` (174 MiB);
- рядом нужен `cudart-llama-b12015-bin-ubuntu-cuda-12.8-x64.tar.gz` (566 MiB): RUNPATH
  бинарников - `$ORIGIN`, поэтому `libcudart.so.12`, `libcublas.so.12`, `libcublasLt.so.12`
  копируются в каталог с бинарниками, иначе `--list-devices` молча печатает `(none)`;
- архив с бинарниками плоский и распаковывается в `llama-b12015/`, архив cudart - в
  собственный каталог `cudart-llama-.../`;
- флаги сервера:

```bash
llama-server -m giga-embeddings-480m-0826-q8_0.gguf \
  --host 127.0.0.1 --port 8098 --embeddings --pooling mean \
  -c 8192 -np 1 -b 8192 -ub 8192
```

- первый запрос после загрузки платит JIT PTX для `sm_75` (сборка идёт как `75-virtual`):
  ~8 с, дальше миллисекунды. Прогрев делается до старта таймера и повторяется один раз,
  если b12015 рвёт соединение с самым первым запросом;
- `-b/-ub 2048` с дефолтными четырьмя слотами роняли сервер на первом же запросе.

## Замеры

| Что | Значение |
|---|---|
| создание сессии T4 | ~8-20 с |
| загрузка llama.cpp + cudart + GGUF в VM | ~25 с (13-75 MiB/s из HF и GitHub) |
| `uv sync` + `pgserver` | ~7 с (с кешем Colab) |
| модель загружена, health 200 | ~50-60 с |
| прогрев (JIT PTX) | ~8 с |
| eval на `packages/eval/tests/data` (7 док., 49 стр., 33 чанка, 14 вопросов) | 3.3 с GPU против ~30 с на CPU |
| тот же прогон с `--embed-cache` (47 текстов, второй запуск) | 2 с, `hit_rate 1.0` |

Для сравнения: `subset30` на CPU - ~25-30 мин на конфигурацию, из них эмбеддинг ~17 мин.
На T4 эмбеддинг схлопывается в секунды, но парсинг replay-страниц и чанкинг остаются на CPU,
так что ждать общего ускорения больше чем в 2-3 раза не стоит.

## Грабли

- **Python 3.13 не подходит.** В Colab теперь 3.13, а у `pgserver` 0.1.4 колёса только до
  `cp312`. Поэтому venv в VM создаётся `uv sync --python 3.12`, иначе `uv pip install pgserver`
  падает на резолве.
- **`colab exec` - не для долгих ячеек.** Дольше клиентского таймаута ячейка рвётся, а
  фоновый процесс, унаследовавший stdout ячейки, вешает следующие вызовы. Отсюда detached
  запуск и опрос через файлы, а не через kernel.
- **Один SSH-слот на рантайм.** `colab ssh` и IDE одновременно не подключить; на прогон
  это не влияет, потому что ssh не используется.
- **Namespace снапшота.** `replay-giga` даёт `distill-ocr_uocr2-...`, поэтому GPU-прогон
  нельзя гейтить против `packages/eval/tests/data/eval-baseline.json` из CI - нужен свой
  снапшот и своё сравнение.
- **Недетерминизм GPU.** Float-редукции на CUDA не побитово повторяемы, ranking может
  дрогнуть на границе top-k. Для точных A/B - один и тот же `--embed-cache`.
- **Docker в Colab нет** - только `pgserver` (или внешняя БД).
- **Сессия эфемерна.** Долгие прогоны (>нескольких часов) и «сервинг на T4» - не сюда.
