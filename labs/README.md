# Лаборатория

В `labs/` остались решение хакатона «ИИкузница» и инструменты локальных стендов.

- [hackathon-ii-kuznitsa/](hackathon-ii-kuznitsa/README.md) — решение кейса Службы качества
  ГК Софтлайн: [демо на защите](hackathon-ii-kuznitsa/DEMO.md) и
  [прогон на реальной модели](hackathon-ii-kuznitsa/EVAL_REAL_MODEL.md). Стенд одной командой:
  `make demo` или `bash labs/hackathon-ii-kuznitsa/demo.sh`.
- `mlx_rig.sh` + `mlx_servers.py` — локальный MLX-стенд (embed `:8098`, rerank `:8090`,
  answerer `:8081`, OCR `:8099`): `bash labs/mlx_rig.sh check` / `up` / `down`.
- `fetch_prod.sh` — вернуть GGUF-модели и артефакты стенда одной командой:
  `bash labs/fetch_prod.sh`.

Пути моделей и артефактов — [реестр артефактов](../docs/artifacts.md); подключение стенда
к пайплайну — [configs/pipeline/mac-mlx.yaml](../configs/pipeline/mac-mlx.yaml).
