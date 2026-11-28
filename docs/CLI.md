# CLI

`ocrrag` — локальный инструмент оператора: он работает на той же машине, что и индекс,
собирает пайплайн в процессе и не обращается к HTTP API ocrrag. При этом плагины
могут обращаться по HTTP к внешним моделям и к другим сервисам. Причина простая: когда сервис лежит или
плагин не импортируется, именно тогда и нужно посмотреть, что в индексе и о чём спрашивали.
Решения: ADR-0072 (терминал как контракт), ADR-0027 (`k` и `candidates` на `ask`),
ADR-0045/0048 (окно считает сервер), ADR-0065 (фильтры корпуса на сервере).

## Законы

1. **stdout — только результат.** Ответ, JSON-объект, список — и ничего больше.
   Прогресс, шаги, подсказки и сводка — в stderr. `ocrrag ask ... | pbcopy` даёт ответ.
2. **Наррация молчит в pipe.** Строка статуса рисуется только на терминале; цвет только
   на терминале, `NO_COLOR` и `TERM=dumb` его выключают.
3. **У каждой команды есть `--json`**, и форма этого JSON — контракт: golden-тесты в
   `apps/cli/tests/test_cli*.py` падают при изменении полей. Смена формы — ADR и
   `version`.
4. **Коды возврата:** `0` — сделано, `1` — среда отказала, `2` — так нельзя,
   `130` — прервано. Батч возвращает `1`, если упал хоть один элемент.
5. **Ни один флаг не теряется.** `apps/cli/tests/test_cli_flags.py` проверяет, что каждый
   разобранный аргумент доходит до use case.
6. **Деструктивное спрашивает.** Без `--yes` и без терминала удаление — это `2`.
7. **Имена ресурсов те же, что в HTTP**: `documents`, `sources`, `sessions`.

## Команды

| команда | что делает | ключевые флаги |
|---|---|---|
| `index [PATH...]` | ингест файлов, папок или корпуса коннектора | `--source URI`, `--dry-run`, `--fail-fast`, `--keep-going` |
| `search QUERY` | ранжированные фрагменты без ответчика | `-k/--limit`, `--candidates`, `--max-per-document`, `--document`, `--attr` |
| `ask QUERY` | ответ с цитатами, живым потоком | `--session`, `--sessions`, `-k`, `--candidates`, `--max-per-document`, `--document`, `--attr`, `--show-steps`, `--show-hits`, `--no-stream`, `--jsonl` |
| `documents [list\|show\|chunks\|pages\|delete\|reindex\|reread\|meta]` | корпус: читать, переименовать, переиндексировать, удалить | `list`: `--limit`, `--after`, `--query`, `--sort`, `--origin`, `--attr`; `delete`: `--yes`; `reread`: `--page`; `meta`: `--title`, `--attr`, `--unset` |
| `sources [list\|scan]` | что видит коннектор и что изменилось | — |
| `sessions [list\|show\|rename\|rm]` | журнал диалогов, **без спеки** | `list`: `--limit`, `--before`, `--query`; `show`: `--limit`, `--before`; `rm`: `--yes` |
| `doctor` | разрешённые пути, идентичность пайплайна, доступные режимы | — |

Глобальные флаги принимаются до и после команды: `--spec PATH`, `--json`, `-q/--quiet`,
`-v/--verbose`, `--no-color`, `--version`.

Без подкоманды `documents`, `sources` и `sessions` ведут себя как `list`.

## Поток ответа

- Дельты текста идут в stdout по мере генерации; шаги и фрагменты — в stderr и только по
  `--show-steps` / `--show-hits` (`-v` включает оба).
- `--no-stream` ждёт ответ целиком; текст печатается один раз в конце.
- `--jsonl` отдаёт тот же ход событиями: `step`, `hits`, `delta`, `answer` — один словарь
  с SSE-транспортом API.
- Вердикты ответчика (`refused`, `truncated`, `escalation`, `grounding: auto`) печатаются
  отдельной строкой, а не выводятся из формулировки.

## Контракт JSON

Успех — один объект на stdout:

```json
{"version": 1, "command": "search", "namespace": "corpus_v1_...", "hits": [...]}
```

Ошибка — один объект на stderr, stdout пуст:

```json
{"version": 1, "error": {"kind": "config", "message": "no pipeline spec: ..."}}
```

`kind`: `config` (код `2`), `runtime` (код `1`), `interrupted` (код `130`).

## Где смотреть

`--spec` → `OCRAG_SPEC` → `./configs/pipeline/default.yaml`. Дефолтный спек не содержит
ответчика: для `ask` выберите спек с answerer, например `configs/pipeline/plain.yaml`,
и настройте его зависимости. Индексируйте и спрашивайте с совместимыми спеками;
`doctor --spec ...` показывает доступные режимы. Журнал: `--sessions` →
`OCRAG_SESSIONS` → `data/sessions`. Если ничего не найдено, ошибка перечисляет всё, что
пробовали. `ocrrag doctor` печатает абсолютные пути всех корней (`sessions`, `uploads`,
`pages`) и `modes` — что этот пайплайн вообще умеет: спека без ответчика говорит
`modes: search, index-paths`, а `ask` на ней отвечает «нет стадии answerer».

## Чего в CLI нет

`keys`, `jobs`, редактор страниц и `serve` — это поверхность сервера и веба. Локальный
CLI не притворяется HTTP-клиентом: он не знает про токены (это `LOCAL_PRINCIPAL`,
полные права на этой машине) и не дублирует очередь заданий.

## Тесты

| файл | что держит |
|---|---|
| `test_cli.py` | коды возврата, два потока, JSON, сессии, `doctor`, ошибки |
| `test_cli_stream.py` | дельты, `--no-stream`, `--show-steps/hits`, `--jsonl`, футер |
| `test_cli_flags.py` | каждый флаг доходит до use case (регрессия `ask --session --limit`) |
| `test_cli_documents.py` | корпус: список, показ, чанки, страницы, удаление, meta, reindex, reread |
| `test_cli_sessions.py` | журнал без спеки: страницы, курсор, транскрипт, rename, rm |
| `test_cli_config.py` | приоритет `--spec`/`OCRAG_SPEC`/дефолта, `--version`, `--help` |
| `test_cli_console.py` | статус только на TTY, цвет, JSON-ошибки, подтверждение |
| `test_cli_render.py` | окно из ответа сервера, имена документов, вердикты |

## Проверка форматов

`uv run python -m ocrrag_eval formats --corpus data/golden/formats` запускает
проверку синтетического корпуса; `--out report.json` сохраняет JSON-отчёт. Без OCR
проверяются распознавание типа и рендеринг растров, но не качество их текста.

Чтобы измерить OCR, подключите установленный и настроенный плагин `ocr@2`, например:

```bash
uv run python -m ocrrag_eval formats --corpus data/golden/formats \
  --ocr-plugin unlimited --ocr-settings '{"base_url":"http://127.0.0.1:8099"}' \
  --out .eval/format-ocr.json
```

Для автоматического контроля можно задать `--max-cer`, `--max-wer`, `--min-cell-f1`,
`--min-bbox-iou`: пороги применяются только к OCR-страницам с соответствующей разметкой,
выходной код при нарушении — 2. Без заданных порогов качество лишь измеряется, а не
оценивается как достаточное. Неизмеренное значение — `null`; подробности и ограничения —
в [отчёте](https://github.com/p4ulbr4dl3y/doc-answer-desk/blob/diploma/docs/experiments/2026-11-11-format-fidelity.md).
