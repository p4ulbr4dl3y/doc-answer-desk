# Инвентаризация лаборатории

Срез дерева `2c7ce5a` и документальных правок от 2026-11-10. Это статический обзор,
не подтверждение работы, безопасности или актуальности файлов: команды, GPU и внешние
сервисы в ходе этой инвентаризации не запускались. У каждой точки ниже статус
**требует проверки перед применением**; отдельный ответственный для них в репозитории
не установлен. Наличие внешней ссылки или исторического результата не доказывает, что
инструмент используется сейчас. Пути не переносились.

## Точки входа с известными ссылками и рисками

| Точка входа / роль | Входы и среда | Результат и побочные эффекты | Контекст |
|---|---|---|---|
| `mlx_rig.sh` — локальный стенд | Apple Silicon, внешнее MLX-окружение и модели; переменные `MLX_PY`, `MLX_MODELS`, пути/порты моделей | `up` запускает серверы, пишет логи/PID; `down` посылает сигналы и при отсутствии PID может остановить процесс по порту; `check` проверяет сервисы | [AGENTS](../AGENTS.md), `configs/pipeline/mac-mlx.yaml` |
| `mlx_servers.py` — серверы embed/rerank | MLX, модели и аргументы, задаваемые ригом | серверные процессы с HTTP-портами | `mlx_rig.sh`, [задача](../docs/tasks/labs-mlx-servers.md) |
| `metal_rig.sh` — Metal-стенд | локальный `llama-server`, GGUF и порты | запускает embed/rerank-процессы; загрузка моделей требует ресурсов | [реестр артефактов](../docs/artifacts.md) |
| `fetch_prod.sh` — получение GGUF | сеть, `uv`, Hugging Face; `TAG`, при необходимости `--force` | скачивает и записывает локальные модели; `--force` повторно скачивает; комментарий про v9 фиксирует конкретный стенд, не универсальную production-рекомендацию | [реестр артефактов](../docs/artifacts.md), [выбор модельного стека](../docs/PRODUCTION_STACK.md) |
| `clean_disk.sh` — очистка Mac | локальные `$HOME/.cache/ocrrag`, `$HOME/work`, инструменты shell | без `--yes` показывает список, с `--yes` удаляет перечисленные файлы; встроенная проверка процессов не заменяет проверку резервных копий | [описание и восстановление](../docs/artifacts.md) |
| `publish_artifacts.py` — публикация | `huggingface_hub`, доступ к целевому Hub и локальные файлы/адаптеры | без `--dry-run` публикует артефакты во внешние репозитории; сначала проверить назначение, данные и права | [реестр артефактов](../docs/artifacts.md) |
| `colab/eval.sh` — стенд ответчика | Mac, `colabx`, GPU-сессия, исходники и строки локально или на Hub | загружает исходники/данные, запускает процессы и задачи, забирает результаты; расходует GPU и сеть | [инструкция Colab](../docs/colab-evals.md) |
| `colab/stand.sh` — прогон внутри бокса | строки, модельный сервер и окружение уже доступны в Colab | запускает клиентов, пишет результаты по `--out`; сверять параметры с отчётом | [инструкция Colab](../docs/colab-evals.md) |
| `colab/tunnel.sh` — SSH-туннель | Mac, SSH-ключ, клиент Colab, зарегистрированный профиль/сессия | запускает/останавливает SSH-процесс и пишет PID; сверить профиль, порты и сеть | [инструкция Colab](../docs/colab-evals.md) |
| `colab/recover.sh` — восстановление обучения | `colabx`, профили аккаунтов, run-конфигурация и сеть | **останавливает все сессии всех перечисленных аккаунтов** перед восстановлением; может запустить новую GPU-сессию. Не запускать на общих аккаунтах | `colab/run.env`, [инструкция Colab](../docs/colab-evals.md) |
| `kaggle/run.sh` — пилот | `kagglex`, Kaggle/HF credentials, GPU, входы и параметры из окружения | создаёт локальный kernel с HF-токеном в тексте и отправляет его; **даже `DRY=1` создаёт файл с токеном**. Нужна проверка секретов, доступа и удаления временных файлов до использования | `kaggle/deep_pilot.py`, `kaggle/run.sh` |
| `orpo/run_colab_orpo.sh` — запуск обучения | Colab CLI, GPU, данные ORPO, HF-токен (есть fallback на `~/.zshrc`) | загружает скрипт и данные, запускает обучение и передачу токена, может публиковать адаптер | [ORPO README](orpo/README.md) |
| `orpo/prepare_pairs.py` — подготовка пар | golden set, файлы predictions и кэш чанков или PostgreSQL; Python workspace | генерирует JSONL и может записывать кэш; выходной файл открывается на запись | [ORPO README](orpo/README.md) |
| `orpo/train_orpo_qwen3.py` — обучение | GPU и внешние зависимости обучения, датасет и модель | пишет модель/адаптер; при настройке Hub может публиковать | [ORPO README](orpo/README.md) |
| `orpo/merge_lora.py` — объединение весов | базовая модель и адаптер локально или на Hub, зависимости для моделей | сохраняет объединённые веса в выбранный каталог, может скачать данные | [ORPO README](orpo/README.md), [модельный стек](../docs/PRODUCTION_STACK.md) |

Особенно осторожно с исходными данными: скрипты могут загружать документы, строки,
результаты или секреты на удалённые сервисы. Перед любым запуском проверяйте входы,
назначение, права, стоимость, команды и фактический код. В лаборатории могут быть и
другие команды с аналогичными эффектами — таблица не является полным security-аудитом.

## Полный перечень для дальнейшего разбора

Ниже перечислены отслеживаемые Git файлы из указанного среза. Группы образованы по
пути/префиксу имени, **не** по фактическому статусу или безопасности; файлы без обзора
не считаются неиспользуемыми. Инструкции по результатам и командам могут быть в
[экспериментах](../docs/experiments/README.md), [планах](../docs/plans/) и вызовах других
скриптов. Перед удалением требуется анализ всех ссылок и зависимостей.

### colab/ (48)

`colab/after_training.sh`, `colab/attn_mask.py`, `colab/attn_probe.py`, `colab/attn_slide.py`, `colab/deep_env.sh`, `colab/deep_grpo.sh`, `colab/deep_loop.sh`, `colab/deep_probe.sh`, `colab/deep_pulse.sh`, `colab/deep_sft.sh`, `colab/deep_status.sh`, `colab/env_artefacts.sh`, `colab/env_llama.sh`, `colab/env_restore.sh`, `colab/env_stub.py`, `colab/eval.sh`, `colab/eval_v7.sh`, `colab/get_model.py`, `colab/gradcheck.py`, `colab/keepalive.sh`, `colab/lib.sh`, `colab/night.sh`, `colab/pack.sh`, `colab/probe.py`, `colab/pull_adapter.py`, `colab/pulse.sh`, `colab/recover.sh`, `colab/resume.py`, `colab/run.env`, `colab/run.v7.env`, `colab/searcher_bootstrap.sh`, `colab/searcher_run.sh`, `colab/searcher_servers.py`, `colab/searcher_setup.sh`, `colab/searcher_smoke.sh`, `colab/serve_gguf.py`, `colab/smoke.py`, `colab/snap.py`, `colab/soak_loop.sh`, `colab/stand.sh`, `colab/stand_up.py`, `colab/tail_job.sh`, `colab/tick.sh`, `colab/tunnel.sh`, `colab/wait_gpu_sft.sh`, `colab/watch.sh`, `colab/watch_loop.sh`, `colab/who.sh`

### corpus_* (7)

`corpus_audit.py`, `corpus_io.py`, `corpus_v2.py`, `corpus_v2_chunks.py`, `corpus_v2_ingest.py`, `corpus_v2_qauto.py`, `corpus_v2_questions.py`

### deep_* (33)

`deep_corpus_export.py`, `deep_corpus_parity.py`, `deep_env_client.py`, `deep_env_parity.py`, `deep_env_server.py`, `deep_eval.py`, `deep_fact.py`, `deep_finish.sh`, `deep_gguf_parity.py`, `deep_grpo_reward_smoke.py`, `deep_grpo_smoke.py`, `deep_grpo_train.py`, `deep_hits_check.py`, `deep_lint.py`, `deep_negative_rows.py`, `deep_preflight.py`, `deep_render_check.py`, `deep_render_parity.py`, `deep_replay.py`, `deep_retrieval_oracle.py`, `deep_reward.py`, `deep_reward_check.py`, `deep_rollout_eval.py`, `deep_rows.py`, `deep_search_reward.py`, `deep_search_rft.py`, `deep_search_rows.py`, `deep_sft.py`, `deep_shards.sh`, `deep_stand_compare.py`, `deep_t4_probe.py`, `deep_traces.py`, `deep_v2_rows.py`

### golden_* (7)

`golden_check.py`, `golden_finalize.py`, `golden_packets.py`, `golden_probe.py`, `golden_rank.py`, `golden_refusals.py`, `golden_verify.py`

### kaggle/ (7)

`kaggle/deep_pilot.py`, `kaggle/probe.sh`, `kaggle/run.sh`, `kaggle/sft_probe.py`, `kaggle/sft_run.sh`, `kaggle/sft_train.py`, `kaggle/watch.sh`

### lfm3_* (10)

`lfm3_best.py`, `lfm3_compact.py`, `lfm3_eval.py`, `lfm3_export.py`, `lfm3_figures.py`, `lfm3_finish.sh`, `lfm3_gguf.py`, `lfm3_report.py`, `lfm3_sft.py`, `lfm3_window.py`

### orpo/ (7)

`orpo/README.md`, `orpo/data/chunks_cache.json`, `orpo/data/orpo_pairs.jsonl`, `orpo/merge_lora.py`, `orpo/prepare_pairs.py`, `orpo/run_colab_orpo.sh`, `orpo/train_orpo_qwen3.py`

### plain_* (5)

`plain_from_deep.py`, `plain_from_deep_window.py`, `plain_set_audit.py`, `plain_v10.py`, `plain_v8.py`

### rr_* (4)

`rr_fleet.sh`, `rr_probe.py`, `rr_sweep.sh`, `rr_sweep_real.sh`

### searcher_* (6)

`searcher_balance.py`, `searcher_identity.py`, `searcher_prepare.py`, `searcher_spec.py`, `searcher_spec.tmpl.yaml`, `searcher_stop_traces.py`

### sft_* (15)

`sft_batch_probe.py`, `sft_build.py`, `sft_cache.py`, `sft_lint.py`, `sft_merge.py`, `sft_one.py`, `sft_prompt_fix.py`, `sft_rebuild_negatives.py`, `sft_refusal_audit.py`, `sft_repack.py`, `sft_repair.py`, `sft_report.py`, `sft_rig.py`, `sft_runs.py`, `sft_spec.tmpl.yaml`

### sufficiency_* (7)

`sufficiency_data.py`, `sufficiency_eval.py`, `sufficiency_live.py`, `sufficiency_probe.py`, `sufficiency_sft.py`, `sufficiency_stack.py`, `sufficiency_threshold.py`

### прочие файлы в labs/ (49)

`agy_quota.py`, `agy_quota_watch.sh`, `agy_shim.py`, `agy_watch.sh`, `answer_subset.py`, `best_of_n.py`, `chunker_grid.py`, `chunker_worst.py`, `clean_disk.sh`, `collect_stats.py`, `eval_prompt_modes.py`, `eval_rewrite_formats.py`, `f2_env_tunnel.sh`, `facts.py`, `fb_rerank_split.sh`, `fb_stand.sh`, `fetch_prod.sh`, `giga_refusal_probe.py`, `hard_slice.py`, `hybrid_rows.py`, `lexical_bm25.py`, `lexical_marginal.py`, `mac_rerank_tunnel.sh`, `merge_searcher_sets.py`, `merge_sets.py`, `metal_rig.sh`, `mlx_rig.sh`, `mlx_servers.py`, `ocr_quality.py`, `paired_bootstrap.py`, `prompt_parts.py`, `prompt_regression.py`, `publish_artifacts.py`, `question_multi_probe.py`, `refusal_probe.py`, `rerank_split.py`, `retrieval_v2.py`, `reward_delta.py`, `rewrite_rollout_eval.py`, `rs_select.py`, `search_set_audit.py`, `stand.py`, `stand_eval.py`, `stealth_probe.py`, `table_cell_gate.py`, `table_cells.py`, `table_text.py`, `teacher_ab.py`, `teacher_compare.py`

Всего в срезе: 205 отслеживаемых файлов. Этот перечень не обновляется автоматически.
