# Searcher v2: 1911 решений из 1409 отказов (8 ноября)

**Гипотеза.** Если учить не ответу, а решению «искать / остановиться / сдаться», то из уже
оплаченных plain-отказов можно собрать набор, где каждое действие проверяемо, а не оценивается
похожестью текста. Три корзины должны дать три разных поведения на одном и том же индексе:
`fact-in-window` -> `finish_search(found=true)` без поиска, `fact-elsewhere` -> настоящий
`search_documents`, `corpus-empty` -> `finish_search(found=false)`.

## Установка (дословно)

Стенд: Colab T4 (`jennifer/rerank`), PG 16.15, namespace
`doc2seek-distill_uocr2-q4km-ru-v2-20261106_giga_1024_ba85939c` (2611 чанков / 60 документов).
Учитель — `opencode-go` / `deepseek-v4.1-flash`, `reasoning_effort=low`; plain-вопросы — те же
3271 сырых записи, что и в `searcher_prepare` (`records_seen 3271` -> `questions_kept 1409`).

```
colabx -a jennifer -s rerank sh 'bash labs/colab/searcher_setup.sh'
colabx -a jennifer -s rerank job start labs/colab/searcher_servers.py --name searcher-servers
colabx -a jennifer -s rerank sh 'cd /content/ocrrag && bash labs/colab/searcher_run.sh'
```

Внутри `searcher_run.sh`:

* `fact-in-window` — детерминированные трейсы, без вызовов учителя (766);
* `fact-elsewhere` — `deep_traces.py deep-only --splits train,val,test --shard 0 --concurrency 8 --retries 3`
  на 508 вопросах;
* `corpus-empty` — `deep_traces.py fresh … --concurrency 4 --exclude-row-document` на 135 вопросах;
* merge трёх наборов -> `searcher_balance.py --val-share 0.15` ->
  `deep_preflight.py --shape search --window 25856`.

Код на VM — `41b0dd3e301d7dc0bdd907d2855492a4e3c7a9c0`; в локальной ветке после фикса `mix.id`
(ниже) — `afa62da`. Один `index_hash`, один `template_sha256`, один `tools_sha256`, `search_k=6`:

```
index_hash        ba85939c41bcec2ee55ef11ff8a28915fa952ac5fe17f8317807d4de87549d42
template_sha256   efbd14b2c54af192bc5dad9868ebacac8eb4671a562a6586e3dafc3e702087c4
tools_sha256      1ef2b14b4a8328abb51bc9b88470f8971f8647d22e4a28e6cc75b2e454541c5c
search_k          6
```

## Числа

Входные корзины (после `searcher_prepare`): 766 `fact-in-window`, 508 `fact-elsewhere`,
135 `corpus-empty`; документов 54.

| набор | трейсов | строк | stop | search | give-up | документов |
|---|---:|---:|---:|---:|---:|---:|
| fact-in-window | 766 | 766 | 766 | 0 | 0 | 51 |
| fact-elsewhere | 508 | 803 | 385 | 418 | 0 | 49 |
| corpus-empty | 135 | 342 | 0 | 207 | **135** | 36 |
| **merge** | **1409** | **1911** | **1151** | **625** | **135** | **54** |

Merge до балансировки: train 1347 / val 206 / test 358; после переноса пяти целых документов:
**train 1231 / val 322 / test 358**, `val` **16.85%** (target 287), документов в двух сплитах
**0**, val-документов 10. `dropped.jsonl` merge пуст: пять гейтов (provenance, shape, dedupe,
split, weight) прошли без исключений; капы не применялись (`seed 0`).

Отрендерено и проверено 1911 из 1911 строк: train+val — 1553 рендера, test — ещё 358, расхождений
с `transformers` **0**. Полный `preflight` (train+val): max 21539 при окне 25856, под окном
**100%**, p50 2165, сумма 5.87 М; thinking 0, копий 0, сирот 0, пересечений split 0, английских
открытий 0. Логи: `logs/preflight.log`, `logs/test-parity.json`.

### Что отбросили сборщики

`fact-elsewhere` (508 трейсов -> 803 строки): `over_search_states 56`,
`stop_without_evidence 114`, `give_up_on_answerable 9`, `queries-shape 2`.
`corpus-empty` (135 -> 342): `over_search_states 109`; все 135 вопросов получили терминальный
`finish_search(found=false)`, потому что `--exclude-row-document` вырезает документ вопроса из
каждого хита до записи наблюдения.

### DoD

| требование | факт |
|---|---:|
| строк >= 1200 | **1911** |
| `stop` >= 500 | **1151** |
| `search` >= 500 | **625** |
| `give-up` >= 100 | **135** |
| документов >= 40 | **54** |
| `val` >= 15% | **16.85%** |
| один `index_hash` / `template` / `tools` / `search_k` | да |
| 100% рендер LFM3 | **1911/1911** |
| `report.json` + `dropped.jsonl` | да (merge dropped пуст) |

## Дефекты, найденные по ходу

1. **Provenance брала не тот шаблон.** `deep_traces._provenance()` хэшировала старый
   `configs/experiments/replay-giga-deep-trace.yaml`, а сборщик ждал
   `labs/searcher_spec.tmpl.yaml`. 447 трейсов `fact-elsewhere` ушли в `skipped.stale_template`;
   в отчёте осталось 95 строк. Починено: шаблон читается из `DEEP_TRACE_TEMPLATE`, в `meta`
   пишется `template_path`; 447 трейсов перетегированы `0318…` -> `efbd…` (бэкап
   `/content/searcher/traces/fact-elsewhere.pre-template-fix.jsonl`), после чего набор стал 803.
2. **`corpus-empty` нельзя было собрать старым `fresh`.** Флаг `--exclude-file` сервера
   вырезал документ, но новый вопросный проход шёл без него. `fresh` получил
   `--exclude-row-document`: `document_id` строки кладётся в `ContextVar`, обёртки
   `filtered_search`/`filtered_search_many` не пропускают хиты этого документа, токен
   ставится и сбрасывается на каждой строке. Это фильтр рига, не поле продового конфига.
3. **`mix.id` писался как `null`.** В merged-строках id лежит в `meta.id`, а sidecar брал
   `row["id"]`; после слияния `mix.jsonl` не мог сопоставить источник, `by_source_split`
   схлопнулся в `merged`, а `searcher_balance` не перенёс split в mix. Починено в
   `merge_searcher_sets.py` (`row["id"] or meta.id`); финальные `mix.jsonl` и `report.json`
   пересобраны из `meta.bucket`/`meta.id`, SHA в `SHA256SUMS` уже от исправленных файлов.
4. **`corpus-empty`: 28 из 342 строк с `found_verbatim`.** Собственный документ вопроса изъят,
   но эталонный текст 28 раз встретился в наблюдениях другого документа (дубль текста в корпусе).
   Цель там всё равно принудительно `found=false`, поэтому строки учат отказу на вопросе, где
   другой документ мог бы ответить. Это не блокер для SFT-формы, но **следующий аудит**:
   либо вырезать все документы с тем же текстом, либо убрать эти 28 строк и добрать `give-up`.
5. **`fact-elsewhere`: 374/803 строк с `found_by_source_chunk`.** Остальные `stop`-строки
   опираются на мягкое покрытие/доказательство; `stop_without_evidence` уже отсёк 114. Для
   обучения решению это нормально, для метрики покрытия — нет: стенд должен считать острый
   `source_chunk_id`, а не текст.

## Вердикт

Набор **принят** как SFT-база для искателя: 1911 строк, все три поведения, 54 документа,
`val` 16.85%, единая identity и полный рендер. Это не оценка качества модели — стенд
before/after на Q4_K_M ещё не прогнан; число выше — только DoD датасета.

Опубликовано в `p4ulbr4dl3y/ocrrag-searcher`: `dataset/searcher-v2/` (train/val/test, report,
mix, dropped, preflight, per-source reports, SHA256SUMS) и
`traces/searcher-v2-new-traces.tgz` (fact-elsewhere + corpus-empty трейсы).
Локальная копия — `~/.cache/ocrrag/sft/dataset/searcher-v2`.

**Что дальше.** (1) Аудит 28 `corpus-empty` с текстовым совпадением. (2) Стенд before/after на
Q4_K_M: остановка на покрытом окне, поиск на `fact-elsewhere`, отказ на `corpus-empty`.
(3) Firebat plain-run остановлен 2026-11-07 16:39 UTC и выгружен: 1752 records,
`ocrrag-plain-data-source/runs/20261107T103332Z-sft/`. В searcher-v2 он не входит; новые вопросы —
только новым `run_id` после `searcher_prepare`.
