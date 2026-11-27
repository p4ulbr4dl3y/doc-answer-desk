#!/bin/bash
# Free the Mac from everything the pipeline does not serve.
#
# The list is explicit on purpose: a script that decides for itself what is "not needed" is how a
# paid artifact disappears. Each entry here has a line in `docs/artifacts.md` saying where it went.
#
#   bash labs/clean_disk.sh          # показать, что будет удалено, и сколько это весит
#   bash labs/clean_disk.sh --yes    # удалить
#
# Refuses to run while the stand or an evaluation is alive: a llama-server holds the GGUF open, and
# deleting under it turns a working rig into a 500 on request one.
set -u
cd "$(dirname "$0")/.." || exit 1
CACHE=$HOME/.cache/ocrrag
WORK=$HOME/work
DO=${1:-}

if [ "$DO" != "--yes" ]; then
  echo "режим просмотра; удалять - с --yes"
fi

if [ "$DO" = "--yes" ]; then
  # Not "any llama-server": the stand's embedder and reranker are supposed to be up, and they hold
  # files we keep. Refuse only when a server holds a file this script deletes, or when a run is live.
  doomed="/lfm3/gguf/|/lfm3/v4-gguf/|/lfm3/v6-gguf/|/lfm3/base/|/lfm3/v7-gguf/F16|/lfm3/v9-gguf/F16|/lfm3/adapter"
  busy=$(pgrep -fl "llama-server" | rg -N "$doomed" | head -1)
  [ -z "$busy" ] && busy=$(pgrep -f "lfm3_eval|publish_artifacts|sufficiency_eval" | head -1)
  if [ -n "$busy" ]; then
    echo "ОТКАЗ: живой процесс держит удаляемый файл: $busy" >&2
    exit 1
  fi
fi

CACHE_LIST="
lfm3/base
lfm3/gguf
lfm3/v4-gguf
lfm3/v6-gguf
lfm3/v7-gguf/merged
lfm3/v7-gguf/LFM3-1.7B-plain-F16.gguf
lfm3/v9-gguf/merged
lfm3/v9-gguf/LFM3-1.7B-plain-F16.gguf
lfm3/adapter
lfm3/v7-adapter
lfm3/v3-adapter-card
lfm3/v6-adapter-card
stack/models/edge150m-hf
stack/models/edge150m-f16.gguf
sft/runs
"

WORK_LIST="
models
llama.cpp-uocr2
corpus
calib
backup
hf
pages
ngram-ab
"

freed=0
for rel in $CACHE_LIST; do
  path="$CACHE/$rel"
  [ -e "$path" ] || continue
  size=$(du -sk "$path" | cut -f1)
  printf '  %8s MiB  %s\n' "$((size / 1024))" "$path"
  freed=$((freed + size))
  [ "$DO" = "--yes" ] && rm -rf "$path"
done

for name in "$CACHE"/sft/dataset/*; do
  [ -e "$name" ] || continue
  case "$(basename "$name")" in
    plain-v2-merged-final-fixed.jsonl|plain-v2-merged-final-rejected.jsonl) continue ;;
  esac
  size=$(du -sk "$name" | cut -f1)
  printf '  %8s MiB  %s\n' "$((size / 1024))" "$name"
  freed=$((freed + size))
  [ "$DO" = "--yes" ] && rm -rf "$name"
done

for rel in $WORK_LIST; do
  path="$WORK/$rel"
  [ -e "$path" ] || continue
  size=$(du -sk "$path" | cut -f1)
  printf '  %8s MiB  %s\n' "$((size / 1024))" "$path"
  freed=$((freed + size))
  [ "$DO" = "--yes" ] && rm -rf "$path"
done

printf '\nвсего %s GiB\n' "$((freed / 1048576))"
[ "$DO" = "--yes" ] || echo "ничего не удалено"
[ "$DO" = "--yes" ] && echo "вернуть прод: bash labs/fetch_prod.sh"
exit 0
