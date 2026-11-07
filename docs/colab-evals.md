# Евалы на арендованном GPU (Colab)

Мера, ради которой это написано: та же модель на T4 считает промпт в 9.5 раза быстрее Mac и
генерирует в 2.4 раза быстрее (числа в разделе 6), поэтому длинный стенд переезжает на карту, а
Mac остаётся тем, чем должен быть - машиной, которая запускает клиент и держит корпус.

Три роли в стенде, и они расходятся по машинам по-разному:

| роль | что это | где живёт |
|---|---|---|
| модели | `llama-server` с GGUF ответчика/искателя | карта (T4) |
| среда | Postgres+pgvector, эмбеддер, реранкер, `deep_env_server.py` | либо Mac (`:9101`), либо карта |
| клиент | `labs/deep_rollout_eval.py` и обучение | Mac (схема A) или карта (схема B) |

Схема A - модели на карте, клиент на Mac через SSH-туннель. Годится для стендов по готовым окнам
(`--mode answer`: строка уже несёт свой контекст, тул-коллов нет). Схема B - всё внутри бокса
(`labs/colab/deep_env.sh`), без NAT в пути; она нужна там, где на каждый шаг приходится поиск
(GRPO, сбор трейсов): туннель стоит ~20 с на поиск, и это не стоимость сети, а стоимость ночи.

## Что уже лежало в репозитории

`scripts/eval_colab.py` (+ `eval_colab_suite.py`, `colab_eval_remote.py`) - это **другой** стенд и
другая задача: полный пайплайн по спеке (`ocrrag_eval`: OCR-replay → IR → поиск → ответы). На боксе
живут эмбеддер, реранкер и `pgserver` с pgvector, бандл (worktree + корпус + токенизатор) уезжает
один раз, обратно едет снапшот; SSH-туннеля там нет вообще, а CLI - официальный `colab`.

Эта страница - про **стенды ответчика**: готовые окна уже лежат в строках (`--mode answer`),
на карте только `llama-server` с GGUF, клиент остаётся на Mac, модели приезжают с HF, CLI - `colabx`.
Общий у двух путей только мотив: карта считает быстрее Mac. Задача «прогнать спеку целиком» -
это `scripts/eval_colab.py`, и дальше читать здесь нечего.

## 0. Быстрый старт (схема A, всё проверено на T4)

```bash
colabx -a pb up --gpu T4                                  # аккаунт: свой GPU на каждый профиль
colabx -a pb env --llamacpp                               # прелюд + готовый CUDA-бинарь, ~750 МБ
colabx -a pb job start labs/colab/serve_gguf.py --name serve -- \
    --model /content/models/v9/LFM3-1.7B-plain-Q4_K_M.gguf --port 8083 --tag b12192
bash labs/colab/tunnel.sh                                 # Mac :8083 -> бокс :8083
.venv/bin/python labs/deep_rollout_eval.py \
    --rows ~/.cache/ocrrag/sft/dataset/plain-v9/val-trl.jsonl --mode answer \
    --endpoint http://127.0.0.1:8083 --url http://127.0.0.1:9101 \
    --token-file ~/.cache/ocrrag/deep-trace/env.token --out /tmp/eval-search/plain-v9-val-T4.jsonl
```

Модели при этом надо сперва привезти на бокс - раздел 3. Живучесть сеанса - раздел 1.

## 1. Сеанс и аккаунт

Один Google-аккаунт = один профиль CLI = свой HOME (`~/.colabx/accounts/<acc>/home`) и своя
карта. `-a pb` принимается в любой команде; `colabx account use <acc>` меняет профиль по
умолчанию. Проверка живого сеанса - `colabx -a pb status --jobs`.

Free-tier снимает сеанс за ~90 мин без обращения к нему. Лечится поллером: `keepalive.sh`
дёргает пустую ячейку; жёсткий лимит сеанса и перехват мощности он не отменяет, поэтому
`/content` (бинарь, модели, данные) - это вещь на один сеанс, а не хранилище.

```bash
ACC=pb bash labs/colab/keepalive.sh        # раз в 10 мин, из cron/поллера
```

`labs/colab/lib.sh` - для долгих шагов: `detach NAME LOCAL_SCRIPT` поднимает скрипт на боксе
отцепленным, `await_job NAME` опрашивает раз в 45 с. `colabx job wait` держит локальный вызов
и пиннит ядро на всё время ожидания (в `lib.sh` это расписано).

## 2. Бинарь llama.cpp

Готовый бинарь, никогда сборка из исходников: на боксе 2 vCPU, сборка с CUDA - это час работы за
то, что лежит в релизе.

```bash
colabx -a pb env --llamacpp                          # тег по умолчанию (COLABX_LLAMACPP_TAG)
COLABX_LLAMACPP_TAG=b12192 colabx -a pb env --llamacpp
```

Ловушка, которая стоила отдельного прогона: **пинутый тег может не знать архитектуру внутри
файла**. На теге `b11925` (2026-10-27) GGUF‑конвертация LFM3 падает с
`error loading model: unknown model architecture: 'lfm3'` - поддержка пришла в апстрим позже.
Тег `b12192` грузит те же файлы (`lfm3 1.7B Q4_K - Medium` в `llama-bench`).

Второй слой той же ловушки: `COLABX_LLAMACPP_TAG` читает и прелюд (`TAG`, `CUDA`), и он же
зашит в `/content/.colabx/prelude.py` на момент `env`. На уже поднятом боксе старый прелюд
останется со старым тегом, поэтому в скрипте надёжнее `llamacpp(tag="b12192")`, а не переменная.

Проверка, что CUDA вообще жива (иначе всё тихо уезжает на 2 vCPU):

```bash
colabx -a pb sh '<bindir>/llama-cli --list-devices | tail -2'   # ждём CUDA0: Tesla T4
```

`env --llamacpp` кладёт рядом и `cudart-*`; если `LD_LIBRARY_PATH` собран без каталога cudart,
`--list-devices` печатает `(none)` и ошибок не будет. В свежих сборках нет `-no-cnv`
(`invalid argument`), а `--reasoning-preserve` включён по умолчанию.

## 3. Модели и строки: откуда брать

С бокса - напрямую с HF, не с Mac: домашний канал отдаёт 600 МБ за две минуты, LAN до служебной
машины мерилась в 23 КБ/с. Токен кладём файлом, `snapshot_download` - только `allow_patterns`
(`hf download --include` на образе разбирает второй паттерн как имя файла).

Что где лежит (всё под `p4ulbr4dl3y/`):

| репозиторий | тип | что внутри для стенда |
|---|---|---|
| `ocrrag-deep-stand` | dataset | `gguf/LFM3-1.7B-{,-v2-,-v11-}Q4_K_M.gguf`, `env/spec-stand.yaml`, `env/eval_chunks.{sql,csv.gz}`, `data/val-full.jsonl`, `val-answerable-22.jsonl`, `val-empty-30.jsonl` |
| `ocrrag-deep-env` | dataset | `gguf/edge150m-Q8_0.gguf`, `gguf/parts/emb-part-00…08`, `stand/hybrid-trained.jsonl`, `plain-v9-trl/*`, `search-v9/*`, `pg/eval_chunks.*` |
| `ocrrag-lfm3-plain-gguf-v9` | model | `LFM3-1.7B-plain-{Q4_K_M,Q8_0,F16}.gguf` (ответчик v9) |
| `ocrrag-lfm3-plain-gguf-v7` | model | те же три для v7 |
| `ru-reranker-edge-150m-GGUF`, `giga-embeddings-instruct-480M-0826-GGUF` | model | реранкер и эмбеддер |

```python
import os, pathlib
from huggingface_hub import snapshot_download

tok = pathlib.Path("/content/.hf_token").read_text().strip()
os.environ["HF_TOKEN"] = tok
snapshot_download("p4ulbr4dl3y/ocrrag-lfm3-plain-gguf-v9", allow_patterns=["*Q4_K_M.gguf"],
                  local_dir="/content/models/v9", token=tok, max_workers=8)
snapshot_download("p4ulbr4dl3y/ocrrag-deep-stand", repo_type="dataset",
                  allow_patterns=["gguf/*", "env/*", "data/val-*.jsonl"],
                  local_dir="/content/models/stand", token=tok, max_workers=8)
```

Гигабайт уезжает за ~10-15 с. `repo_type="dataset"` обязателен для `deep-stand`/`deep-env`,
иначе 404. GGUF обученного искателя отдельным репозиторием не опубликован: для гибридного
стенда он не нужен (окна уже в `stand/hybrid-trained.jsonl`), для нового поиска его придётся
собрать из адаптера `ocrrag-lfm3-deep-search-sft`.

## 4. Схема A: модели на карте, клиент на Mac

Сервер - отцепленной задачей (`job start` принимает **локальный** файл, аргументы после `--`):

```bash
colabx -a pb job start labs/colab/serve_gguf.py --name serve -- \
    --model /content/models/v9/LFM3-1.7B-plain-Q4_K_M.gguf --port 8083 --ctx 16384 --tag b12192
colabx -a pb sh 'curl -sf http://127.0.0.1:8083/health'      # {"status":"ok"}
```

`--jinja` в этом скрипте не косметика: без шаблона сервер не читает `chat_template_kwargs`,
LFM3 уходит в `enable_thinking=true` по умолчанию, ответчик тратит бюджет на размышления
(а с коротким `--max-new` возвращает пустую строку), и меряется уже не тот пайплайн, который
развёрнут. `guard_thinking` в `deep_rollout_eval.py` такие строки отказывается гонять без
`--allow-thinking`, и это правильный отказ.

Туннель - `labs/colab/tunnel.sh`: `colabx` не умеет пробрасывать порты, но CLI под ним умеет -
`colab ssh --proxy-mode` это OpenSSH `ProxyCommand`, поэтому весь туннель это `ssh -N -L`.
Две детали, каждая из которых даёт `connection refused`:

* HOME профиля: у каждого аккаунта свой `~/.colabx/accounts/<acc>/home`, и он владеет сеансом;
  скрипт берёт путь из `~/.colabx/accounts.json`, а не угадывает;
* в этом HOME нет `~/.ssh`, поэтому без `--identity` CLI падает с
  `no SSH public key found in ~/.ssh/` (наружу уходит только публичная половина).

Одна сессия держит **один** SSH-мост: вторая попытка получает `HTTP 429
Already-active SSH session`. Протухший мост от прошлого запуска снимается
`bash labs/colab/tunnel.sh stop` (или `pkill -f 'colab_cli.cli ssh --proxy-mode'`).

Клиент после этого обычный: `--endpoint http://127.0.0.1:8083`, среда - где лежит корпус
(на Mac `--url http://127.0.0.1:9101`). Локальный порт 8083 может быть занят своим Metal-сервером
той же модели - это ровно тот случай, для которого есть `PORT=18083 REMOTE=8083`.

Если нужен не один ответчик, а весь стенд из трёх моделей (`base`, `v2`, `v11` на портах
8081/8082/8083), это `labs/colab/stand_up.py` - он тянет GGUF из `ocrrag-deep-stand`, поднимает
по серверу на модель и печатает лестницу VRAM и один замер на развёрнутом контексте. Оговорка
из его же шапки: среды он не поднимает - той нужен корпус и решение, где корпус живёт.

## 5. Схема B: всё внутри бокса

`labs/colab/deep_env.sh` доводит бокс до полного стенда: кладёт на него `labs`+`packages`,
ставит плагины (`pip install -e --no-deps`, OCR-плагины снимаются - они тянут paddle на 2 vCPU),
поднимает Postgres+pgvector (в apt его нет, собирается из исходников v0.8.0), разворачивает
`eval_chunks.sql` + CSV (сверка: ровно 2397 строк), поднимает эмбеддер (`-ub 8192`) и реранкер
(`--pooling rank -ub 3072`), пишет спек `deep-box.yaml` со всеми локальными адресами, стартует
`deep_env_server.py` и заканчивает живым поиском. Границы этой схемы и почему она повторяет
прод (`тот же postgres с тем же pgvector`, `deep_env_parity.py` сверяет стенды) расписаны в
шапке самого скрипта.

Клиент в этой схеме живёт там же, где среда: `tar czf /tmp/x.tgz labs`, `colabx put`,
распаковка, `PYTHONPATH=$(ls -d /content/packages/*/src | tr '\n' ':')`. Дальше
`labs/deep_rollout_eval.py` вызывается с `--endpoint http://127.0.0.1:8083 --url http://127.0.0.1:9101`
и ни один пакет не покидает бокс.

Схема B сегодня не перепроверялась (последний прогон - 2026-11-08, ночь перед SFT plain v9);
схема A проверена целиком - от `env --llamacpp` до 351 строки стенда.

## 6. Числа: что даёт переезд

Один и тот же файл `LFM3-1.7B-plain-Q4_K_M.gguf` (v9), те же строки, один и тот же клиент.

| мерка | T4 (CUDA) | Mac M2 (Metal) | раз |
|---|---|---|---|
| prompt eval, ток/с | 4173-4242 | 429-473 | ~9.5× |
| generation, ток/с | 106-107 | 39-50 | ~2.4× |
| `llama-bench` pp512 | 2688-3270 | - | - |
| `llama-bench` tg128 | 141-143 | - | - |
| p50 на строке стенда (351 строка val) | **2.4 с**, p95 3.1 с | ~10.4 с (тот же файл) | ~4-5× |

Замеры `llama-bench`: `-ngl 99 -fa 1 -p 512 -n 128 -r 3 --no-warmup`. Первый прогон на карте
платит PTX JIT (минуты, выглядит как зависание) - поэтому `prelude.warmup()` до всяких замеров.

Строка про p50 - это полный стенд `plain-v9 val` (351 вопрос, `--mode answer`), а не микро-замер:
на карте `p50 2.4 с`, на Mac тот же файл `p50 ~10.4 с`. Ускорение на уровне строки скромнее, чем по
токенам, потому что строка - это не только генерация: HTTP к серверу среды, сборка окна, метрики.

### Совпадает ли карта с Mac

Тот же GGUF, те же строки, `temperature=0`, один и тот же сервер среды (`spec_sha256 050c39d3…`),
оба прогона на 351 строке `plain-v9 val`. На пересечении первых 168 строк:

| что сравнивали | совпало |
|---|---|
| ответы байт в байт | 155 / 168 |
| флаг «отказ/ответ» | 167 / 168 |

Расхождения - не сэмплинг (`temperature=0` = жадный разбор на обоих боксах), а численная разница
ядер: Q4_K_M распаковывается и суммируется на CUDA и Metal по-разному, близкие логиты
переворачиваются, дальше генерация расходится. В 11 случаях расходятся формулировки при том же
смысле, в 2 - само число (строка `«Изменение / С начала апреля 2025 г., %»`: Mac отдаёт значение
`2 471`, карта - `−2,6`), в 1 Mac ответил, а карта отказала.

Вывод для планирования прогонов: **один эксперимент - один бокс**. Переносить числа с Mac на T4 и
обратно внутри одного сравнения нельзя, различие бэкендов даёт ~8 % расхождений на уровне строки.
Это не поломка стенда: вопросы, окна, промпт и метрики те же, различается только арифметика кванти.

На уровне **агрегатов** боксы сходятся точно: гибридные 44 строки на T4 дали ровно те же шесть
метрик, что на Mac - `over_decline` 0.727, `refusal_right` 0.818, `citation_rate` 0.227,
`number_recall` 0.116, `mean_reward` −0.068, 6 ответов из 22 и 4 ложных из 22. Значит агрегат
переносится, а решения по отдельным строкам - нет: строки чинить и сравнивать надо на одном боксе.

## 7. Грабли, за которые уже заплачено

* `job start` берёт **локальный** файл; `job start --name X 'python /content/x.py'` падает с
  `FileNotFoundError: 'python /content/x.py'`. Аргументы - после `--`.
* `colabx sh` возвращает JSON-конверт, а не stdout команды: для shell-логики нужен
  `txt()`/`jq` (в `deep_env.sh` есть готовый `txt`).
* `colabx job wait` держит локальный вызов активным циклом; для долгих шагов - `lib.sh detach`+
  `await_job`.
* Порты поднимать и снимать через `lsof -ti:$port -sTCP:LISTEN` - без `-sTCP:LISTEN` в список
  попадают клиенты, и `kill` снимает свой же сервер.
* Флаги модели считаются частью стенда: эмбеддеру `-ub 8192` (чанк таблицы ~2151 токен), иначе
  первый же реальный поиск падает на физическом батче; реранкеру `--pooling rank`.
* Квантизация KV-кэша на T4 не нужна: цена - шестикратная скорость генерации.
* Один GPU на аккаунт; пять профилей (`alt`, `extra`, `personal`, `kathryn`, `pb`) - это пять
  шансов получить карту, но `/content` у каждого свой.
* `-no-cnv` больше нет, `--no-webui` есть, `--jinja` обязателен.

Числа конкретного прогона (SFT plain v9: setup, гибрид-22, val 351) - в
`docs/experiments/2026-11-09-plain-v9-sft.md`.
