#!/usr/bin/env bash
# llama.cpp inside the box: the CUDA tarball unpacked *over* the CPU build, then the two paths.
#
# `colabx env --llamacpp` unpacks a CPU build and, next to it, a CUDA tarball with the same
# directory name. Unpacking the second over the first is what puts `libggml-cuda.so` in place:
# without it `--list-devices` prints `(none)`, every search lands on two vCPU, and one call takes
# minutes. That unpack is 1.8 GB, and as one `sh` call it wedges the client exactly like the
# tarball extraction did - so it is idempotent here and runs as a job.
#
# `cudart-*` matches the directory *and* the tarball next to it, and the space between them makes
# LD_LIBRARY_PATH one bogus path: llama.cpp then starts without CUDA and prints no error. Only the
# directory, and only the first one.
set -uo pipefail

cd /content/.colabx/llama || { echo "нет /content/.colabx/llama" >&2; exit 1; }
target=$(ls -d llama-b*/ | head -1)
target=${target%/}
[ -n "$target" ] || { echo "нет каталога llama-b*" >&2; exit 1; }

if [ ! -f "$target/libggml-cuda.so" ]; then
    tar xzf llama-b*-bin-ubuntu-cuda-*.tar.gz || exit 1
fi
[ -f "$target/libggml-cuda.so" ] || { echo "нет libggml-cuda.so в $target" >&2; exit 1; }

cudart=$(ls -d /content/.colabx/llama/cudart-*/ | head -1)
binary=$(readlink -f "$target/llama-server")
[ -x "$binary" ] || { echo "нет $binary" >&2; exit 1; }

mkdir -p /content/logs
printf '%s\n%s\n' "$binary" "${cudart%/}" >/content/logs/llama-paths.txt
cat /content/logs/llama-paths.txt
