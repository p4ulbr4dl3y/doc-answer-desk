#!/usr/bin/env python3
"""Publish every artifact that is not reproducible, so the Mac can hold none of them.

What is worth uploading and what is not:

- **adapters** are the only thing that cannot be recomputed: a training run is hours of GPU, and
  the checkpoints on the hub keep the whole history. Publishing the best checkpoint at the repo
  root, with a card, is what makes a repo readable instead of a pile of numbered directories.
- **GGUF quants** are a minute of CPU from F16, but the F16 is a merge + convert from the adapter,
  so F16 is the boundary: keep the quants for the versions that were scored (so a number in the
  docs can be re-measured), and let F16 be rebuilt.
- **merged HF models** are ten seconds of `merge_and_unload` from the adapter - never worth storing.
- **the base model** is `LiquidAI/LFM3-1.7B` - public, never worth storing.
- **the reranker's HF form** is `sshalimov04/ru-reranker-edge-150m` - public. Its GGUF is a local
  conversion, so that one is uploaded.

    uv run python labs/publish_artifacts.py            # do it
    uv run python labs/publish_artifacts.py --dry-run  # say what would go where
"""

from __future__ import annotations

import argparse
import pathlib

from huggingface_hub import HfApi, hf_hub_download

HOME = pathlib.Path.home() / ".cache/ocrrag"
LORA = HOME / "lfm3" / "v7-adapter"  # the staging dir the v7 card was written into
USER = "p4ulbr4dl3y"
KEEP = [
    "adapter_config.json",
    "adapter_model.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "chat_template.jinja",
]

SCORES = """| artifact | structured | over-decline | refusal on empty | cited | similarity |
figures outside the window | p50 |
|---|---|---|---|---|---|---|
| v3 Q8_0 | 108/108 | 1/64 (2%) | 38/44 (86%) | 63/63 | 0.59 | 1 | 16.0 s |
| v6 Q8_0 | 108/108 | 26/64 (41%) | 37/44 (84%) | 38/38 | 0.63 | 0 | 15.4 s |
| v7 Q8_0 | 108/108 | 2/64 (3%) | 42/44 (95%) | 62/62 | 0.63 | 0 | 9.1 s |
| v7 Q4_K_M | 108/108 | 3/64 (5%) | 42/44 (95%) | 61/61 | 0.60 | 0 | 11.2 s |"""

ADAPTER_CARD = """---
base_model: LiquidAI/LFM3-1.7B
library_name: peft
tags: [ocrrag, russian, grounded-answering]
language: [ru]
---

# ocrrag plain answerer, {tag}

LoRA-адаптер к `LiquidAI/LFM3-1.7B` для ответчика `plain`: ответ по показанным фрагментам с
цитатой-идентификатором либо типизированный отказ `{{"answer": str, "refusal": bool}}`.

- лучший `{ckpt}` ({note})
- данные: `{data}`
- системное сообщение: то, на котором учили, 2530 символов, sha256 `5449aca38687225a`,
  `enable_thinking=False`

## Числа на общем тесте 108/44

{extra}

Полная история замеров - `docs/experiments/2026-11-02-lfm3-plain-adapter.md` в репозитории ocrrag.
"""


def adapter(tag: str, repo: str, ckpt: str, note: str, data: str, extra: str) -> None:
    """Put the best checkpoint's adapter at the repo root, so the repo has a face."""
    api = HfApi()
    stage = HOME / "lfm3" / f"{tag}-adapter-card"
    stage.mkdir(parents=True, exist_ok=True)
    for name in KEEP:
        src = hf_hub_download(f"{USER}/{repo}", f"{ckpt}/{name}")
        (stage / name).write_bytes(pathlib.Path(src).read_bytes())
        print(f"  {tag}: {name}")
    (stage / "README.md").write_text(
        ADAPTER_CARD.format(tag=tag, ckpt=ckpt, note=note, data=data, extra=extra), encoding="utf-8"
    )
    url = api.upload_folder(
        folder_path=str(stage),
        repo_id=f"{USER}/{repo}",
        repo_type="model",
        commit_message=f"{tag}: the best checkpoint at the root, with its card",
    )
    print(f"  {repo}: {getattr(url, 'commit_url', url)}")


GGUF_CARD = """# ocrrag plain answerer, LFM3-1.7B + LoRA {tag} (GGUF)

Grounded extractive answerer for the `plain` plugin of ocrrag: reads a window of retrieved chunks
and either answers with `[chunk_id]` citations, or refuses in prose when the window does not hold
its fact. Tags up to v7 refused with a JSON verdict instead -
`docs/experiments/2026-11-09-plain-v9-stand.md`.

- adapter: `{USER}/ocrrag-lfm3-plain-lora-{tag}`
- prompt: the one the rows were built with - v9 is 2437 chars, sha256 `36a0d43a601f8318`; every tag
  up to v7 was 2530 chars, sha256 `5449aca38687225a` (the JSON verdict). `enable_thinking=False`
  is required in every row, and `llama-server` needs `--jinja`: the LFM3 template defaults thinking
  on, and with thinking on the model spends 512 tokens and returns an empty answer.

| file | size | for |
|---|---|---|
| `LFM3-1.7B-plain-Q4_K_M.gguf` | 1.02 GiB | CPU deployment (the customer artifact) |
| `LFM3-1.7B-plain-Q8_0.gguf` | 1.72 GiB | Metal/GPU |

## Measured on the same 108-row test (64 answerable / 44 empty)

{scores}

Latency is not comparable across versions: the v3 and v6 runs shared the machine with three stand
models, the v7 runs did not.
"""


def gguf(tag: str, repo: str, folder: pathlib.Path, names: list[str]) -> None:
    api = HfApi()
    api.create_repo(f"{USER}/{repo}", repo_type="model", private=False, exist_ok=True)
    api.upload_file(
        path_or_fileobj=(GGUF_CARD.format(tag=tag, USER=USER, scores=SCORES)).encode(),
        path_in_repo="README.md",
        repo_id=f"{USER}/{repo}",
        repo_type="model",
        commit_message="card",
    )
    for name in names:
        print(f"  {tag}: {name} ({(folder / name).stat().st_size / 2**30:.2f} GiB)")
        api.upload_file(
            path_or_fileobj=str(folder / name),
            path_in_repo=name,
            repo_id=f"{USER}/{repo}",
            repo_type="model",
            commit_message=f"add {name}",
        )


DATA_CARD = """# ocrrag plain answerer: учитель, окна и все генерации датасета

Здесь то, что стоило денег: ответы `deepseek-v4.1-flash` на ~2400 платных чанков (`runs/`,
`calls.jsonl`, `records.jsonl`, `windows.jsonl`, `errors.jsonl`) и все промежуточные сборки
`dataset/`, из которых получились опубликованные `ocrrag-lfm3-plain-data-v*`.

Опубликованные train/val/test лежат отдельно и в чистом виде; здесь - источник, включая
`plain-v2-merged-final-fixed.jsonl` (2530 строк, одно системное сообщение, sha256
`5449aca38687225a`) и `-rejected.jsonl` (583 строки, `usable: false` - метка, не удаление).

```
uv run hf download p4ulbr4dl3y/ocrrag-plain-data-source --repo-type dataset \
  --local-dir ~/.cache/ocrrag/sft
```
"""

WORK_CARD = """# `~/work`: архив стендовых каталогов

Здесь лежит то, что три недели экспериментов оставили на маке вне обслуживаемого контура:
модели OCR-движка, снятого с пайплайна, конверсии реранкера разных ревизий, прогоны корпусного
аудита и калибровочный корпус для imatrix. Структура каталогов сохранена.

Что чем закрыто в доках ocrrag и что из этого не обслуживается - 
`docs/artifacts.md`.

```
uv run hf download p4ulbr4dl3y/ocrrag-work-archive --repo-type dataset --local-dir ~/work-archive
```
"""

RERANKER_CARD = """# ru-reranker-edge-150m, GGUF

`GGUF` конверсия `sshalimov04/ru-reranker-edge-150m` (ModernBERT, cross-encoder для русского),
сделанная локально для llama.cpp `--rerank`.

| file | size | for |
|---|---|---|
| `edge150m-Q8_0.gguf` | 155 MiB | llama.cpp `--rerank --pooling rank` |

`-c` нужно подбирать под самый длинный фрагмент, а не по умолчанию: на 8192 четыре фрагмента
стоили 11.2 с, на 3072 - 0.45 с, при отклонении в числе не более 0.0014
(`docs/adr/0066-rerank-context-sized-to-fragment.md`).
"""


def work(dry: bool) -> None:
    """Archive the stand directories that the pipeline does not serve. Everything keeps its path."""
    root = pathlib.Path.home() / "work"
    parts = ["corpus", "calib", "backup", "hf", "pages", "ngram-ab"]
    api = HfApi()
    if not dry:
        api.create_repo(
            f"{USER}/ocrrag-work-archive", repo_type="dataset", private=True, exist_ok=True
        )
        api.upload_file(
            path_or_fileobj=WORK_CARD.encode(),
            path_in_repo="README.md",
            repo_id=f"{USER}/ocrrag-work-archive",
            repo_type="dataset",
            commit_message="what this is",
        )
        api.upload_large_folder(
            repo_id=f"{USER}/ocrrag-work-archive",
            repo_type="dataset",
            folder_path=str(root),
            allow_patterns=[f"{p}/**" for p in parts],
            ignore_patterns=["**/__pycache__/**", "**/.DS_Store", "**/*.sqlite"],
        )
    for p in parts:
        size = sum(f.stat().st_size for f in (root / p).rglob("*") if f.is_file()) / 2**30
        print(f"  {p}: {size:.2f} GiB")


def data(dry: bool) -> None:
    """Archive the teacher's answers and every dataset generation: the only paid artifact here."""
    root = pathlib.Path.home() / ".cache/ocrrag/sft"
    api = HfApi()
    if not dry:
        api.create_repo(
            f"{USER}/ocrrag-plain-data-source", repo_type="dataset", private=True, exist_ok=True
        )
        api.upload_file(
            path_or_fileobj=DATA_CARD.encode(),
            path_in_repo="README.md",
            repo_id=f"{USER}/ocrrag-plain-data-source",
            repo_type="dataset",
            commit_message="what this is",
        )
        api.upload_large_folder(
            repo_id=f"{USER}/ocrrag-plain-data-source",
            repo_type="dataset",
            folder_path=str(root),
            allow_patterns=[
                "runs/**",
                "dataset/**",
                "pairs*/**",
                "sufficiency/**",
                "*.jsonl",
                "*.json",
            ],
            ignore_patterns=["**/__pycache__/**", "**/.DS_Store", "*.sqlite"],
        )
    size = (
        sum(
            f.stat().st_size
            for f in root.rglob("*")
            if f.is_file() and f.suffix != ".sqlite" and "__pycache__" not in str(f)
        )
        / 2**30
    )
    print(f"  sft: {size:.2f} GiB")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only", default="", help="adapter3,adapter6,gguf6,f16,reranker")
    args = parser.parse_args()
    steps = (
        args.only.split(",") if args.only else ["adapter3", "adapter6", "gguf6", "f16", "reranker"]
    )
    api = HfApi()

    if "adapter3" in steps:
        print("--- lora-v3: адаптер из checkpoint-150 в корень")
        print("  (лучший по eval 0.19417; числа уже в карточке gguf)")
        if not args.dry_run:
            adapter(
                "v3",
                "ocrrag-lfm3-plain-lora-v3",
                "checkpoint-150",
                "best eval_loss 0.19417",
                "p4ulbr4dl3y/ocrrag-lfm3-plain-data-v2",
                "v3: переспрос 2%, отказ 86%, выдуманных цифр 1.",
            )

    if "adapter6" in steps:
        print("--- lora-v6: адаптер из checkpoint-280 в корень")
        if not args.dry_run:
            adapter(
                "v6",
                "ocrrag-lfm3-plain-lora-v6",
                "checkpoint-280",
                "best eval_loss 0.19410",
                "p4ulbr4dl3y/ocrrag-lfm3-plain-data-v6",
                "v6: переспрос 41% - это оказалось порчей меток отказа,\n"
                "а не свойством модели; v7 на чистых метках даёт 3% при 95% отказа.",
            )

    if "gguf6" in steps:
        print("--- gguf-v6: Q8_0 и Q4_K_M")
        if not args.dry_run:
            gguf(
                "v6",
                "ocrrag-lfm3-plain-gguf-v6",
                HOME / "lfm3" / "v6-gguf",
                ["LFM3-1.7B-plain-Q8_0.gguf", "LFM3-1.7B-plain-Q4_K_M.gguf"],
            )

    if "f16" in steps:
        print("--- gguf-v7: F16 (чтобы переквантование не требовало merge)")
        if not args.dry_run:
            api.upload_file(
                path_or_fileobj=str(HOME / "lfm3" / "v7-gguf" / "LFM3-1.7B-plain-F16.gguf"),
                path_in_repo="LFM3-1.7B-plain-F16.gguf",
                repo_id=f"{USER}/ocrrag-lfm3-plain-gguf-v7",
                repo_type="model",
                commit_message="add F16",
            )

    if "work" in steps:
        print("--- ~/work: архив стендовых каталогов (кроме llama.cpp-conv)")
        work(args.dry_run)

    if "data" in steps:
        print("--- sft: ответы учителя и все генерации датасета")
        data(args.dry_run)

    if "reranker" in steps:
        print("--- ru-reranker-edge-150m-GGUF: Q8_0")
        if not args.dry_run:
            api.create_repo(f"{USER}/ru-reranker-edge-150m-GGUF", repo_type="model", exist_ok=True)
            api.upload_file(
                path_or_fileobj=RERANKER_CARD.encode(),
                path_in_repo="README.md",
                repo_id=f"{USER}/ru-reranker-edge-150m-GGUF",
                repo_type="model",
                commit_message="card",
            )
            api.upload_file(
                path_or_fileobj=str(HOME / "stack" / "models" / "edge150m-Q8_0.gguf"),
                path_in_repo="edge150m-Q8_0.gguf",
                repo_id=f"{USER}/ru-reranker-edge-150m-GGUF",
                repo_type="model",
                commit_message="add Q8_0",
            )

    print("готово")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
