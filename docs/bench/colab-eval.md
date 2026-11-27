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

### Набор задач в одной сессии

Одна задача - один спек. Если задач несколько (baseline, трудный срез, ответы), гонять
`eval_colab.py` по разу дорого: bootstrap (llama.cpp, `uv sync`, прогрев, 162 MiB реранкера)
платится каждый раз, а квота T4 - дефицит. Для набора есть `scripts/eval_colab_suite.py`:

```bash
uv run python scripts/eval_colab_suite.py --dry-run
uv run python scripts/eval_colab_suite.py --reuse --keep-session
uv run python scripts/eval_colab_suite.py --only c-hard-v2-dense,d-hard-v2-hybrid
uv run python scripts/eval_colab_suite.py --write-baseline   # после намеренного изменения
```

Задачи описаны в `configs/experiments/quality-suite.yaml`; имя задачи - ключ артефактов и
baseline (`data/golden/baselines/<name>.json`), поэтому переименование намеренно ломает
сравнение. В VM один Postgres и одна пара серверов, но у каждой задачи своя таблица в store
и свой `results/<name>/`; `status.json` переписывается после каждой задачи, и локальный
опрос печатает вердикт сразу, а не в конце. Артефакты: `.eval/colab/suite/` (`results/`,
`status.json`, `progress.json`, `run.log`, `bootstrap-hard-v2.json`).

Если прогон умер по квоте, `progress.json` содержит завершённые задачи, а `--only` позволяет
доиграть остаток в другой сессии, не повторяя сделанное.

### Нарезка задач и склейка

Сессия на этом тарифе живёт 15-30 минут, а один агентный вопрос стоит 30-60 с: задача на
60 вопросов не успевает никогда. Поэтому у задачи может быть поле `slices: N` - оркестратор
режет её датасет на N кусков и запускает их как обычные задачи (`f-dev60-agent-s00`,
`f-dev60-agent-s01`, ...), каждая со своей таблицей и своим `results/<name>/`. Куски
круговые (`rows[i::N]`), а не подрядные: в обоих answer-датасетах хвост целиком состоит из
отказов, и подрядный кусок падает с `metric is undefined: no question carries relevance`.
Умершая сессия оставляет сделанные куски, следующий прогон идёт по остатку через `--only`.

```bash
# доиграть остаток в новой сессии
uv run python scripts/eval_colab_suite.py --only f-dev60-agent-s03,f-dev60-agent-s04
# склеить куски в одну метрику по всему срезу (локально, без модели и без GPU)
uv run python scripts/eval_colab_suite.py --merge e-hard-v2-agent
```

`--merge` складывает `predictions.jsonl`, `scores.jsonl`, `answer-scores.jsonl`,
`trace.jsonl` и разрешённые датасеты кусков по порядку и пересчитывает снапшот через
`ocrrag_eval score`. Каждая метрика - среднее по вопросам, поэтому склейка даёт то же
число, что один прогон на весь срез; `merge.json` рядом хранит и метрики каждого куска,
чтобы расхождение было видно.

### Реранкер и агент

Спек сам решает, что поднимать: если в нём есть стадия `reranker`, оркестратор грузит GGUF
реранкера, и раннер поднимает второй `llama-server` на `--rerank-port` (8090). GGUF
`ru-reranker-edge-150m` сконвертирован локально и публичного HF-репозитория не имеет,
поэтому файл едет с ноутбука (по умолчанию `~/rrk-lab/edge150m-Q8_0.gguf`, переопределяется
`--rerank-model`), а не скачивается в VM.

```bash
# retrieval на golden-set: 156 вопросов dev, реранк на T4
uv run python scripts/eval_colab.py \
  --corpus ~/work/corpus/distill-ocr/subset30 \
  --tokenizer ~/models/gguf/tokenizer-giga.json \
  --spec configs/experiments/replay-giga-dense-rerank.yaml \
  --dataset data/golden/distill-subset30-v1.jsonl --split dev \
  --embed-cache /tmp/opencode/embed-cache.sqlite \
  --out .eval/colab/retrieval

# агентный спек: 12 вопросов, ответчик - удалённый OpenAI-compatible endpoint
uv run python scripts/eval_colab.py \
  --corpus ~/work/corpus/distill-ocr/subset30 \
  --tokenizer ~/models/gguf/tokenizer-giga.json \
  --spec configs/experiments/replay-giga-agent-window.yaml \
  --dataset data/golden/distill-subset30-v1.jsonl --split dev --questions 12 \
  --answers --trace \
  --embed-cache /tmp/opencode/embed-cache.sqlite \
  --out .eval/colab/agent --timeout-min 180
```

`--dataset` без `--questions` берёт файл целиком; `--questions N` режет его ровным шагом,
чтобы короткий срез не оказался тридцатью вопросами одного документа. `--answers` передаёт
`--answers` в харнесс и добавляет `--answer-scores-out`; `--trace` добавляет `--trace-out`.

Ключ ответчика берётся из `--answerer-key` или `~/.local/share/opencode/auth.json`
(`opencode-go.key`), уходит в VM только в командной строке запуска, а скачанный
`spec.eval.yaml` содержит `<redacted>`: в бандл репозитория и в артефакты ключ не попадает.
`--dry-run` тоже печатает его замаскированным.

Reasoning выключается через `extra_body: {thinking: {type: disabled}}` в стадии ответчика
(поле `extra_body` есть и в `ChatClient`, и в `AgentSettings`). Без этого шлюз отвечает
`reasoning_content`, и на пробе «скажи ок» выходит 38/13 токенов против 12/2.

Артефакты в `--out` (по умолчанию `.eval/colab`, каталог в `.gitignore`): `snapshot.json`,
`status.json`, `spec.eval.yaml` (фактический спек с подставленным DSN, без ключа), `run.log`,
плюс `predictions.jsonl`, `scores.jsonl` и, при `--answers`, `answer-scores.jsonl` и
`trace.jsonl`.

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

- `bootstrap` (системный python): распаковать бандлы (репозиторий пере-распаковывается
  каждый раз: `--reuse` не должен молча исполнять код прошлой попытки), `uv python install 3.12`,
  `uv sync --all-packages --python 3.12`, `uv pip install pgserver` в venv, скачать
  llama.cpp CUDA-сборку и GGUF эмбеддера, поднять `llama-server` (и второй - реранкера, если
  в спеке есть эта стадия), прогреть оба, передать управление `.venv/bin/python`;
- `eval`: `pgserver.get_server()` поднимает Postgres 16.2 с расширением `vector`, спек
  патчится (эндпоинты эмбеддера/реранкера/ответчика, `dsn` стора), запускается
  `python -m ocrrag_eval run`. Всё, включая падение, пишется в `status.json`; после успеха
  туда же попадают `namespace`, `questions` и метрики, поэтому итог видно без разбора снапшота.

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
# эмбеддер
llama-server -m giga-embeddings-480m-0826-q8_0.gguf \
  --host 127.0.0.1 --port 8098 --embeddings --pooling mean \
  -c 8192 -np 1 -b 8192 -ub 8192

# реранкер: тот же бинарник, другой режим; -ub должен покрывать batch * 512 токенов
llama-server -m edge150m-Q8_0.gguf \
  --host 127.0.0.1 --port 8090 --rerank --pooling rank \
  -c 8192 -np 1 -b 8192 -ub 8192
```

- прогрев разный: эмбеддер дёргает `/v1/embeddings`, реранкер - `/v1/rerank` с одним
  документом. Оба сервера переживают один рестарт, если b12015 рвёт соединение с первым запросом.

- первый запрос после загрузки платит JIT PTX для `sm_75` (сборка идёт как `75-virtual`):
  ~8 с, дальше миллисекунды. Прогрев делается до старта таймера и повторяется один раз,
  если b12015 рвёт соединение с самым первым запросом;
- `-b/-ub 2048` с дефолтными четырьмя слотами роняли сервер на первом же запросе.

## Замеры

Полные цифры, команды и артефакты - `docs/experiments/2026-10-31-colab-eval.md` (накладные
расходы) и `docs/experiments/2026-11-01-colab-quality-suite.md` (набор из 7 задач: retrieval
baseline на полном корпусе, `hard-v2`, ответы, бутстрэп). Здесь - время накладных расходов,
чтобы понимать, чего стоит один прогон.

| Что | Значение |
|---|---|
| создание сессии T4 / повторный вход в существующую | ~10-20 с / ~2 с |
| bootstrap тёплой VM (распаковка, `uv sync`, рестарт двух серверов, прогрев) | 34 с |
| bootstrap холодной VM (llama.cpp 174 MiB + cudart 566 MiB + GGUF 496 MiB + `uv sync` + прогрев) | 129 с |
| upload реранкера 154 MiB частями по 32 MiB | ~1.5 мин |
| eval на `packages/eval/tests/data` (33 чанка, 14 вопросов) | 3.3 с GPU против ~30 с на CPU |
| тот же прогон с `--embed-cache` (47 текстов, второй запуск) | 2 с, `hit_rate 1.0` |
| `subset30`: 541 чанк, 156 вопросов dev, реранк, **тёплый** кеш | 296 с, `recall@10 0.9173` |
| `subset30`: то же, **пустой** кеш (697 текстов эмбеддится на T4) | 343 с, метрики те же |
| агент: 12 вопросов dev | 117 с, $0.021 на ответчике |
| агент: 10 трудных вопросов dev | 96 с, $0.014 |

Разница тёплого и холодного прогона - 47 с: это эмбеддинг 697 текстов (541 чанк + 156
запросов) на T4. Для сравнения, на CPU эмбеддинг 518 чанков занимал 6 мин 40 с
(`2026-10-30-golden-retrieval.md`), а полный прогон с реранком - до 49 мин 50 с
(`2026-10-30-chunker-table-headers.md`, там же оговорка, что в это время входит общая
очередь реранкера). На T4 эмбеддинг схлопывается в секунды, но парсинг replay-страниц,
чанкинг и `pgvector` остаются на CPU VM, поэтому выигрыш - «минуты вместо десятков минут»,
а не на порядок.

## Грабли

- **`colab upload` не берёт 154 MiB.** Файловый API отвечает `400 Bad Request` на тело
  такого размера; 32 MiB проходят. Поэтому GGUF режется на части, части грузятся по
  отдельности и сшиваются короткой ячейкой в VM; `sha256` сшитого файла сверяется с локальным.
  На канале Colab это ~15-20 с на часть, весь GGUF - около полутора минут.
- **Один бинарник, два сервера.** Эмбеддер и реранкер - это один и тот же `llama-server`
  с разными флагами, поэтому `pkill -f llama-server` перед стартом второго убивает первый.
  Убивать надо только процесс своего порта: `pgrep -f '[l]lama-server.*--port 8090'`.
  `--reuse` это не лечит: после рестарта сломанный сервер остаётся мёртвым, и eval падает
  на первом же `embeddings transport error`.
- **Python 3.13 не подходит.** В Colab теперь 3.13, а у `pgserver` 0.1.4 колёса только до
  `cp312`. Поэтому venv в VM создаётся `uv sync --python 3.12`, иначе `uv pip install pgserver`
  падает на резолве.
- **Вердикт живёт в `status.json`, а не в коде возврата.** `run.exit` появляется после
  статуса, но `colab download` на занятой VM иногда отвечает ошибкой, и тогда наивный опрос
  видит «exited 0 без статуса» при статусе на диске. Поэтому опрос (`_wait`) при появлении
  `run.exit` повторяет загрузку и, если файловый API молчит, читает статус ячейкой; перед
  запуском старые `status.json`/`run.exit` удаляются в VM, иначе `--reuse` вернёт вердикт
  прошлой попытки.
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
- **Агентный прогон GPU не ускоряет.** Ответчик - удалённый OpenAI-compatible endpoint,
  T4 ускоряет только эмбеддинг и реранк; время хода определяет провайдер. Зато подготовка
  индекса на T4 дешевле, а `--embed-cache` убирает эмбеддинг и из повторных прогонов.
- **Харнесс пишет артефакты только в конце.** Убитая сессия теряет и предсказания, и
  потраченный бюджет провайдера: срез из `--questions` для агентных замеров - не роскошь.
  В режиме набора (`--jobs`) это смягчено: `status.json` и `results/<name>/` обновляются
  после каждой задачи, но незавершённая задача всё равно теряет свой ход.
