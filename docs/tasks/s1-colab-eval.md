---
id: s1-colab-eval
owner: session-1
scope:
  - scripts/eval_colab.py
  - scripts/colab_eval_remote.py
  - docs/bench/colab-eval.md
  - docs/tasks/s1-colab-eval.md
status: doing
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
  `status.json` с причиной любого падения.
- `scripts/eval_colab.py` - локальный оркестратор: preflight, бандл рабочего дерева и корпуса
  через `git ls-files`, сессия, detached-запуск, опрос через файловый API Colab, сбор
  снапшота и лога, остановка VM.
- `docs/bench/colab-eval.md` - рецепт и грабли.

## Проверено

- E2E на `packages/eval/tests/data`: 7 документов, 49 страниц, 33 чанка, 14 вопросов,
  recall@10 1.0, 3.3 с на GPU.
- `--embed-cache`: первый прогон 47 попаданий/47, второй - `hit_rate 1.0` и 2 с.
- `make check` (ruff, pyright, arch, docs-check) зелёный.
