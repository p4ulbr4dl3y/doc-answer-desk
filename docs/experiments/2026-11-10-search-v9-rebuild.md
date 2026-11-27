# search v9 пересобран: набор, который проходит свои же гейты (10 ноября)

**Гипотеза.** `search-v9` был принят 9 ноября по `deep_preflight --shape search` PASS 9/9 и по
отчёту, где `tools_sha256` и `search_k` стояли `null` с пометкой `unique: true`. Оба зелёных
сигнала ничего не значили: preflight для формы `search` строковые гейты **не выполняет** - он
делегирует их сборщику (`deep_preflight.py:379`), а сборщик проверяет только то, что сам
породил. Значит, набор надо читать как мир, из которого он взят: у мерджера не было ни одного
гейта на доказательство, ни одной проверки identity по факту, и кап читал поле, которого в
поставке нет.

## Что нашёл аудит (до правок)

| № | находка | масштаб |
|---|---|---|
| 1 | кап сортировал по `item[1]["id"]`, а id живёт в `meta.id` -> ключ константа -> stable sort -> префикс файла | `stop` из `fact-elsewhere` 385 -> **44** (11 %), `stop-after-search` 33 % -> 6 % |
| 2 | identity читалась из `meta`, полей там нет -> `null` при `unique: true` | 4 из 4 ключей |
| 3 | схема тула в строках `k maximum: 6`, дефолт плагина `search_k: 8` | расхождение сервинга и обучения |
| 4 | `stop`, у которого эталон не читается ни в одном фрагменте промпта | **85** строк (учили ложной остановке) |
| 5 | `meta.fact_in_prompt` врал: флаг из plain-набора, а не из промпта искателя | 200 строк |
| 6 | `give-up` спрашивает про документ, который в живом индексе **есть** | 111 строк, 33 документа |

Пункт 6 не чинится данными: метка «здесь ничего нет» верна только в мире, где документ вырезан
(`labs/deep_negative_rows.py`, `exclude_documents` у стенда). Поэтому строка теперь несёт это
явно (`excluded_document`), а не притворяется, что корпус пуст.

## Что починено

`labs/merge_sets.py`:

* **кап** - `row_id(row)` читает `meta.id`, ключ сидированный; тест `test_a_cap_picks_by_seed_and_not_by_file_order`
  падает на старом коде и проходит на новом;
* **identity** - `tools_sha256` считается по `row["tools"]`, `search_k` читается из
  `k.maximum` схемы (`identity_value`); строка, чья схема не совпадает с заявленной в её же
  `meta`, выбывает (`tools-mismatch`);
* **доказательство** - четыре новых гейта: `stop-without-fact` (эталон не читается в промпте),
  `stop-without-source-chunk` (названного чанка нет на экране), `give-up-own-document` (свой
  документ на экране), `search-with-reference` (ищет то, что уже показано), плюс пара
  противоречий `give-up-without-unanswerable` / `stop-in-unanswerable-world`;
* **`fact_in_prompt`** пересчитывается по доставленному промпту, объявленное значение остаётся
  рядом (`fact_in_prompt_declared`) - на числе, которое здесь не мерили, больше не гейтят;
* **`_split`** синхронизируется с файлом при записи: на первой поставке эти два ответа на один
  вопрос расходились у 91 строки;
* **строка без id** - не строка (`no-row-id`): кап, дедуп и `mix.jsonl` держатся на id;
* `--expect-tools-sha256` / `--expect-search-k` роняют сборку, если схема в строках не та,
  которую шлёт сервер.

`packages/plugin-answerer-agent/.../settings.py`: дефолт `search_k` 8 -> **6**, чтобы дефолт
плагина совпадал с единственной прослеженной схемой (`1ef2b14b…`). `configs/pipeline/agent.yaml`
задаёт 8 явно - режим ответа не тронут.

`labs/search_set_audit.py` - новый чек готового набора (identity, форма трейса, сплиты,
доказательства, `--db` сверяет чанк с его документом в `metal_chunks`). Это то, что preflight
для `search` не делает.

## Пересборка (дословно)

```
.venv/bin/python labs/merge_sets.py --shape search \
    --base ~/.cache/ocrrag/sft/dataset/searcher-v2 \
    --out ~/.cache/ocrrag/sft/dataset/search-v9 --cap stop=760 --seed 0 \
    --expect-tools-sha256 1ef2b14b4a8328abb51bc9b88470f8971f8647d22e4a28e6cc75b2e454541c5c \
    --expect-search-k 6
.venv/bin/python labs/search_set_audit.py --dir ~/.cache/ocrrag/sft/dataset/search-v9 \
    --db postgresql://yegor@127.0.0.1:5432/ocrrag
uv run --with jinja2 --with tokenizers --with transformers \
    python labs/deep_preflight.py --dir ~/.cache/ocrrag/sft/dataset/search-v9 --shape search --window 27904
```

| | было (9 ноября) | стало |
|---|---:|---:|
| строк | 1496 | **1496** |
| train / val / test | 961 / 258 / 277 | 958 / 259 / 279 |
| `stop` | 760 | 760 |
| `stop` `fact-in-window` / `fact-elsewhere` | 716 / **44** | **508 / 252** |
| `stop` после поиска | 6 % | **33 %** |
| `search` | 625 | 625 |
| `give-up` | 111 | 111 |
| документов | 54 | 54 |

Отброшено на пересборке: `cap-stop` 297, `stop-without-fact` **83**, `give-up-with-evidence` 24,
`stop-without-source-chunk` 11; `fact-in-prompt-corrected` 311 (в основном `search`, где
объявленный флаг из plain-набора просто не про этот экран).

Смысл цифры 33 %: кап теперь выбирает строки, а не голову файла. Доля «остановка после поиска»
была 6 % не потому, что таких строк мало, а потому что их вымывал префикс.

## Проверки

| что | результат |
|---|---|
| `search_set_audit` (identity / shape / splits / evidence) | **PASS 4/4**, с `--db` тоже |
| `deep_preflight --shape search` | PASS 9/9, окно max 21539 при 27904, p50 2249, parity 40/40 |
| `tests/test_merge_sets.py` | 21 (было 11): кап, четыре гейта доказательства, identity из схемы, `fact_in_prompt`, `no-row-id` |
| identity в `report.json` | `index_hash ba85939c…`, `template efbd14b2…`, `tools 1ef2b14b…`, `search_k 6`, все `unique` |

`report.json` теперь пишет `serving: {tools_sha256, search_k}` - то, что сервер обязан слать,
чтобы набор оставался верным.

## Состояние гейтов на HEAD `256fa1d` (не мои)

`make check` красный и без этих правок: `arch` - 25 нарушений в `apps/api` и
`packages/session-pg`, `size` - `apps/api/src/ocrrag_api/keys.py` 537 строк вне baseline,
`typecheck` - 17 ошибок в `apps/api/routes/auth.py` и `scripts/pin_image_digests.py`, `pytest`
падает на сборе из-за двух `test_log.py` без `__init__.py`. Локально: `tests` +
`packages/plugin-answerer-agent/tests` - всё зелёное, кроме `test_size_check` (тот же baseline).
Правки этой сессии этими гейтами не затронуты и их не чинят.

## Пределы, которые остались

* **`give-up` 7.4 %** - предел материала, не решение; поднимать только новой коллекцией.
* **Мир `give-up`** воспроизводится лишь при `exclude_documents`; в проде такого рычага нет, и
  до его появления эти строки учат «сдаться» на корпусе, где документ есть. Записано в мете
  каждой строки, а не только в отчёте.
* **`fact_in_prompt`** теперь честен по промпту искателя, но он не значит «факт в окне
  ответчика» - это разные окна.
* SFT на тех же трейсах даёт форму финала, а не критерий: критерий живёт в reward
  (`docs/plans/grpo-deep-policy.md`).

## Артефакты

`p4ulbr4dl3y/ocrrag-deep-env` (dataset): `search-v9/` - пересобранный набор (`train/val/test`,
`mix`, `report.json`, `build-report.json`, `audit.txt`), `search-v9-truncated/` - прежняя
поставка 9 ноября, оставленная как есть: она была сломана капом, и её надо видеть, а не помнить.

## Дальше

1. Выбрать baseline для `search44` (v1 / v2 / обученный) **до** SFT, иначе результат не с чем
   сравнить.
2. Запуск: `DATA=search-v9 LENS=27904 CARDS=2 ACCUM=4 bash labs/kaggle/sft_run.sh` (~120 шагов,
   ~2 ч, 63 с/шаг на 2xT4).
