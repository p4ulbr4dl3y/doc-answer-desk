---
id: s1-colab-eval
owner: session-1
scope:
  - scripts/eval_colab.py
  - scripts/colab_eval_remote.py
  - docs/bench/colab-eval.md
  - docs/experiments/2026-10-31-colab-eval.md
  - docs/tasks/s1-colab-eval.md
status: done
dod:
  - one-command-run-on-t4-with-real-embedder-and-pgvector
  - no-docker-no-model-download-on-the-host
  - long-run-survives-colab-exec-timeout
  - artifacts-and-failure-reason-land-locally
  - e2e-run-green-on-packages-eval-tests-data
---

# s1-colab-eval: прогон eval на GPU в Colab

## Почему

`replay-giga` требует живой сервер эмбеддингов и Postgres с `pgvector`, а эмбеддинг на CPU
стоит ~17 минут на конфигурацию из 25-30 (`docs/experiments/2026-10-29-eval-overlap-ab.md`).
Локального GPU нет, docker в Colab нет, а `colab exec` рвёт долгие ячейки. Нужен способ
запускать тот же харнесс на T4 одной командой.

## Что сделано

- `scripts/colab_eval_remote.py` - раннер в VM: бандлы, `uv sync --python 3.12`,
  `pgserver` в venv, llama.cpp CUDA-сборка + GGUF, патч спека под живой DSN, `ocrrag_eval run`,
  `status.json` с причиной любого падения и метриками успеха.
- `scripts/eval_colab.py` - локальный оркестратор: preflight, бандл рабочего дерева и корпуса
  через `git ls-files`, сессия, detached-запуск, опрос через файловый API Colab, сбор
  снапшота, предсказаний, скоров и транскрипта, остановка VM.
- Реранкер и агент: второй `llama-server --rerank` на 8090 с GGUF, который едет с ноутбука
  (файловый API Colab не берёт 154 MiB одним телом - грузится частями по 32 MiB и сверяется
  по sha256); инъекция адреса, модели, ключа, заголовка `x-opencode-session` и `extra_body`
  ответчика в спек; ключ в скачанный спек не попадает.
- `docs/bench/colab-eval.md` - рецепт, флаги и грабли.

## Проверено

- E2E на `packages/eval/tests/data`: 7 документов, 49 страниц, 33 чанка, 14 вопросов,
  recall@10 1.0, 3.3 с на GPU.
- `--embed-cache`: первый прогон 47 попаданий/47, второй - `hit_rate 1.0` и 2 с.
- `subset30` + 156 вопросов dev + реранк на T4: 296 с, recall@10 0.9173, doc_recall@10 0.9762
  (`docs/experiments/2026-10-31-colab-eval.md`).
- Агентный спек на T4: 12 вопросов - 117 с, `citation_recall` 0.944, $0.021; 10 «трудных»
  вопросов - 96 с, `refusal_correct` 0.9, $0.014.
- `make check` (ruff, pyright, arch, docs-check) зелёный.
