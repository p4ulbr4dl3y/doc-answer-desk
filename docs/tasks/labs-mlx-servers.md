---
id: labs-mlx-servers
owner: session-mlx
scope:
  - labs/mlx_servers.py
  - labs/mlx_rig.sh
  - labs/stand.py
  - packages/plugin-embed-llamacpp/**
  - packages/plugin-rerank-llamacpp/tests/test_live_rerank.py
  - docs/tasks/labs-mlx-servers.md
  - docs/tasks/README.md
  - docs/experiments/2026-11-08-mlx-stand.md
  - docs/experiments/2026-11-08-mlx-quants.md
  - docs/SECURITY.md
status: review
dod:
  - two-servers-for-missing-shapes
  - rig-up-down-check
  - plugins-live-tests-over-mlx
  - stand-eval-numbers
  - security-row
---

# labs-mlx-servers: три Metal-модели за теми же портами

## Scope

Перенос стендовой тройки (эмбеддер, реранкер, ответчик) с GGUF/llama.cpp на MLX без
правок спеки: плагины говорят по HTTP, значит достаточно, чтобы на :8098/:8090/:8081
слушали процессы, отвечающие в тех же формах.

Выбранные веса (замеры - `docs/experiments/2026-11-08-mlx-quants.md`):

| стадия | артефакт | почему |
|---|---|---|
| embedder | `mlx-giga-bf16` (933 M) | 8.0 d/s против 6.4 у q8, дрейф 0 |
| reranker | `mlx-rerank-fp16` (290 M) | побитово как HF, 34 мс/пара |
| answerer | `mlx-lfm3-8bit` (1.8 G) | +0.5% PPL, decode 1.7x к bf16 |

## Что делаем

1. `labs/mlx_servers.py` - два сервера, которых нет в MLX: `POST /v1/embeddings` в форме
   плагина `giga` и `POST /v1/rerank` для `plugin-rerank-llamacpp`.
2. `labs/mlx_rig.sh` - поднять/погасить тройку, проверить каждый слой.
3. Опциональное поле `model` в `GigaSettings` (для прямого подключения к
   `giga-embeddings-mlx serve`), с оговоркой про namespace в докстроке.

## Почему не «просто поменять base_url»

- `giga-embeddings-mlx serve` требует поле `model` в теле и отдаёт 404 при несовпадении,
  а плагин посылает только `input`.
- Добавить `model` в конфиг стадии нельзя без смены namespace: `index_hash` хеширует
  `stage.config` целиком, поэтому лишний ключ = другой ns = пустой store и полный
  реиндекс. Индекс `metal_chunks` (`...-20261028_giga_1024_539ccb02`, 2397 чанков)
  обязан остаться тем же.
- Эндпоинта `/v1/rerank` в MLX нет ни у одного пакета.

## DoD

- [x] Тройка поднята, `/health` у всех трёх, `/v1/rerank` и `/v1/embeddings` отвечают.
- [x] Живые integration-тесты плагинов гоняются против MLX-серверов (`OCRRAG_EMBED_URL`,
      `OCRRAG_RERANK_URL`).
- [x] `labs/stand_eval.py` на `ocrrag-api` с MLX-тройкой: числа в
      `docs/experiments/2026-11-08-mlx-stand.md`.
- [x] В `docs/SECURITY.md` - строка про labs-серверы (loopback, без ключа) в находке F-15.
- [~] `make check` в этом worktree: мои файлы чистые (`ruff`, `ruff format`, тесты
      `plugin-embed-llamacpp`), но гейт красный на main и здесь по чужому долгу -
      `ruff format --check` (17 файлов), `size` (`packages/core`), `typecheck`
      (`services/`), `test` (нужны `~/.cache/ocrrag/sft/dataset/*`), `docs-check`
      (дубли id в `docs/adr/0061…0071`). Всё это проверено на `main` без моих правок.
- [ ] Конверсия v9-адаптера в MLX и прогон `make eval` - отдельным шагом.

## Границы

Не трогаем: `packages/core`, контракты, `configs/pipeline/*` (спека стенда рендерится
`labs/stand.py` из `labs/sft_spec.tmpl.yaml` и остаётся прежней).
