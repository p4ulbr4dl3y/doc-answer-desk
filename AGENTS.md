# ocrrag — agent entry point

OCR-RAG пайплайн с плагинной архитектурой. Ядро (`packages/core`) не знает про OCR-движки, БД и UI.

## Читать в этом порядке
1. `docs/CONVENTIONS.md` — git, тесты, код, зависимости, доки, CI, правила сессий. **Обязательно.**
2. `docs/tasks/<свой-id>.md` — scope и DoD твоей задачи.
3. `docs/contracts/ports@2.md` (для `store` — `docs/contracts/ports@10.md`) + `packages/core/src/ocrrag_core/ports.py` — контракты.
4. `docs/adr/` — принятые решения.
5. `docs/ARCHITECTURE.md` — fitness functions (ARCH0xx): что линтер запретит.
6. Правишь `apps/web` — `docs/DESIGN.md`: законы интерфейса и чек-лист (`make design`).
7. Правишь auth, роуты, загрузку, стор или compose — `docs/SECURITY.md`: границы доверия, контроли и реестр находок.
8. Гоняешь стенд на арендованном GPU (Colab T4) — `labs/hackathon-ii-kuznitsa/EVAL_REAL_MODEL.md`: сеанс и аккаунт, пресет, модели, туннель к Mac, грабли.
9. Локальный стек на Mac (MLX + llama.cpp) — `labs/mlx_rig.sh` + `configs/pipeline/mac-mlx.yaml`.

Полная навигация по документации и каталогам — `docs/README.md`.

## Карта
```
packages/core/          IR, порты, registry, pipeline, conformance  (владелец: S1)
packages/lib-*/         общий код без портов: форматы, транспорты
packages/plugin-*/      реализации портов (владелец: автор плагина)
apps/{cli,api}/         адаптеры поверх services
configs/pipeline/       yaml-описание пайплайна
docs/{contracts,adr,tasks}/
```

## Законы
- Контракт = код + fixture + conformance. Аддитивное поле с дефолтом меняется прямо, с тестом; ломающее — с ADR.
- Ядро не импортирует плагины/адаптеры. Плагин не импортирует другой плагин.
- Порт = `Protocol`, не ABC. Данные = pydantic `frozen`, `extra="forbid"`.
- Каждый плагин проходит conformance своего порта.
- Свой worktree, свой scope, свой `git add <paths>`.
- Архитектуру проверяет `make arch`, а не ревьюер. Нарушил ARCH0xx → чини код, не линтер.
- Безопасность fail-closed: новый путь закрыт, проверка права — в use case, секрет не попадает в лог/трейс/спеку. Новый публичный путь, scope, плагин или секрет → строка в `docs/SECURITY.md` + негативный тест.

## Команды
```
make check    # lint + arch + size + types + unit + conformance + docs-check  (перед PR)
make arch     # scripts/arch_check.py (--list: все правила и коды)
make size     # scripts/size_check.py — справочно, не входит в make check
make test-all # + integration + e2e
make bench    # необязательные bench-тесты (тайминги не PR-гейт)
make eval     # качество на golden-set
```

## Mac MLX стек
Модели и MLX-venv лежат вне репозитория: `MLX_PY` (default `/Users/yegor/.local/share/ocrrag-mlx/bin/python`),
`MLX_MODELS` (default `/Users/yegor/.cache/ocrrag/mlx`), `CHAT_MODEL` (default `$MLX_MODELS/Qwen3-1.7B-MLX-8bit`, сервер — `mlx_lm.server`; GGUF путь
тоже поддержан: `*.gguf` уходит в `llama-server`).
`/tmp` чистится -> стенд падает. MLX-модели и пути — `docs/artifacts.md`; GGUF вернуть
`bash labs/fetch_prod.sh`. OCR гибридный: Paddle на CPU + Unlimited-OCR-2 на MLX.

```bash
bash labs/mlx_rig.sh check                                           # только отчёт, не стартует
bash labs/mlx_rig.sh up                                              # :8098 embed MLX, :8090 rerank MLX
                                                                     # :8081 answerer llama.cpp, :8099 ocr MLX
bash labs/mlx_rig.sh down
uv run ocrrag-api --spec configs/pipeline/mac-mlx.yaml --port 8000   # backend API (или с OCRAG_AUTH=token)
npm run dev --prefix apps/web                                        # web UI (:5173 -> :8000)
uv run ocrrag ask "<вопрос>" --spec configs/pipeline/mac-mlx.yaml    # CLI ask
```

`mac-mlx.yaml` повторяет прод-выбор: hybrid retrieval (BM25 + Giga, RRF-60) + реранкер
`top_n=15`; store — локальный pgvector (`mac_chunks`), DSN по умолчанию `localhost:5432/ocrrag`.
`/readyz` проверяет store, но не модельные endpoints — их состояние смотри `mlx_rig.sh check`.

## Windows + CUDA стек
Те же три модели, что в пресете Colab, на `llama-server` с CUDA; API на живых моделях и веб:
`powershell -ExecutionPolicy Bypass -File labs/win_stand.ps1 up|status|down` (пути к
`llama-server.exe` и GGUF - `OCRAG_LLAMA_SERVER`, `OCRAG_GGUF_DIR`). Сервисы - отдельные
процессы с логами в `~/.local/ocrrag-stand/logs`. `make demo` на заглушке работает и в Git Bash.
Postgres-бэкенды на Windows идут через selector loop (`ocrrag_lib_pgstate.loop`).

## Production: Colab T4 + локальный Mac
Развёрнутая спека — `configs/pipeline/production-colab.yaml`: три модели RAG-стека на T4
(Gemma 4 E2B it, Giga-Embeddings, реранкер), Postgres + Paddle + Unlimited-OCR-2 на Mac.
Ответчик — `gemma-4-E2B-it` на `max_tokens: 1200` (обоснование — `docs/PRODUCTION_STACK.md` §1).

```bash
colab claim -s rag --gpu T4 -p rag-stack-gemma4   # T4 + :8081 gemma, :8098 Giga, :8090 rerank
colab forward -s rag -i ~/.ssh/id_ed25519_colab 18081:8081 18090:8090 18098:8098
bash labs/mlx_rig.sh ocr                         # только OCR-VLM :8099 (нужен для ingest)
uv run ocrrag-api --spec configs/pipeline/production-colab.yaml --port 8021
colab stop -s rag                                # закончил — гаси T4, она тратит юниты
```

Store — локальный Postgres на `postgresql://localhost:5432/ocrrag` (peer auth, таблица
`chunks`); `OCRAG_STORE_DSN` переопределяет DSN из спеки. Прод-паритет по параметрам: `thinking: auto`, `max_tokens: 1200`,
`max_hits: 8`, сэмплинг 0.7 / 0.8 / 20; retrieval hybrid (BM25 + Giga, RRF-60) + реранкер
`top_n=15`. Уже занятую сессию поднимает `colab preset apply rag-stack-gemma4 -s <сессия>`;
туннель без `-i` падает с `Permission denied (publickey)`. Ручки пресета и грабли — `labs/hackathon-ii-kuznitsa/EVAL_REAL_MODEL.md`.
Compose-контур (`production.yaml.example`) остаётся альтернативой и не описывает эту топологию.

