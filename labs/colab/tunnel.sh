#!/usr/bin/env bash
# Mac side of the eval rig: localhost:<port> -> 127.0.0.1:<port> on the Colab box.
#
#   bash labs/colab/tunnel.sh            # 8083, then says whether the port answers
#   PORT=18083 ACC=pb SESSION=main-t4 bash labs/colab/tunnel.sh
#   bash labs/colab/tunnel.sh reverse    # box's 9101 -> this Mac's 9101 (corpus stays here)
#   bash labs/colab/tunnel.sh stop
#
# Forward mode is for a stand that runs on the Mac against a model on the card (scheme A in
# `docs/colab-evals.md`). Reverse mode is for a stand that runs *on the box*, which is what a
# search-mode stand wants: the model and the client share the card, while the corpus, the embedder
# and the reranker stay on the Mac - the seam a comparison run has to keep off the measured side.
#
# `colabx` has no port-forward command, but the CLI under it ships one: `colab ssh --proxy-mode`
# is an OpenSSH ProxyCommand bridge, so a plain `ssh -N -L` over it is the whole tunnel - no
# cloudflared, no public URL, and the eval client keeps the deployed pipeline's numbers.
#
# Two details, each worth an hour of "connection refused":
#   * one Google account = one CLI profile = its own HOME (`~/.colabx/accounts/<acc>/home`).
#     Point HOME there, or the proxy command talks to another account's session;
#   * that HOME has no `~/.ssh`, so the identity lookup dies with "no SSH public key found in
#     ~/.ssh/" unless `--identity` names a real key. Only the public half is sent to the runtime.
set -uo pipefail

ACC=${ACC:-pb}
SESSION=${SESSION:-main-t4}
PORT=${PORT:-8083}
# `REMOTE` differs from `PORT` only when the local port is taken - by a Metal server of the same
# model, usually, which is exactly the side-by-side a comparison run wants.
REMOTE=${REMOTE:-$PORT}
KEY=${KEY:-$HOME/.ssh/id_ed25519_github}
ROOT=${ROOT:-$HOME/.colabx}
DIRECTION=${DIRECTION:-forward}
STATE=${STATE:-$HOME/.cache/ocrrag/colab-tunnel}
REVERSE_PORT=${REVERSE_PORT:-9101}
REVERSE_TARGET=${REVERSE_TARGET:-9101}
# The CLI's own interpreter: the proxy command imports `colab_cli`, which the project venv has not.
COLAB_PY=${COLAB_PY:-$HOME/.local/share/uv/tools/google-colab-cli/bin/python}

stop() {
    # Both directions share one SSH bridge per runtime: leaving the other one up is how the next
    # start gets `HTTP 429 Already-active SSH session` and an hour of confusion.
    for dir in "$STATE" "$HOME/.cache/ocrrag/colab-tunnel" "$HOME/.cache/ocrrag/colab-tunnel-reverse"; do
        [ -f "$dir/ssh.pid" ] || continue
        pid=$(cat "$dir/ssh.pid")
        # No `setsid` here: it is a Linux tool and this half lives on macOS. `nohup` is enough - the
        # tunnel must outlive the call that started it, not the shell session.
        kill -TERM "$pid" 2>/dev/null
        # ssh ends its ProxyCommand with SIGHUP, but only once it gets to run: sweep the children too,
        # or the next start finds the port still held by an orphaned proxy.
        pkill -TERM -P "$pid" 2>/dev/null || true
        rm -f "$dir/ssh.pid"
        echo "туннель остановлен (pid $pid, $dir)"
    done
    return 0
}

[ "${1:-}" = "stop" ] && { stop; exit 0; }
[ "${1:-}" = "reverse" ] && { DIRECTION=reverse; STATE=$HOME/.cache/ocrrag/colab-tunnel-reverse; }

for path in "$COLAB_PY" "$KEY"; do
    [ -e "$path" ] || { echo "нет $path" >&2; exit 2; }
done
mkdir -p "$STATE"

# The profile home comes from the account registry, not from a guess: `default` maps to the real
# HOME and every other profile to its own directory, and the tunnel must follow whichever one owns
# the GPU session.
home=$(python3 -c 'import json,sys
reg = json.load(open(sys.argv[1]))
print(reg["profiles"].get(sys.argv[2], {}).get("home", ""))' "$ROOT/accounts.json" "$ACC" 2>/dev/null)
[ -n "$home" ] || home="$ROOT/accounts/$ACC/home"
[ -d "$home" ] || { echo "нет HOME профиля $ACC: $home" >&2; exit 2; }

stop >/dev/null 2>&1

# One flag, two directions. Forward: the Mac reaches the card's server. Reverse: the box reaches
# this Mac's corpus, which is the only way a search-mode stand can live next to the model it drives.
# A plain flags string, not an array: under `set -u` bash 3.2 dies on an empty array expansion,
# and tests/test_colab_scripts.py exists because that bug once cost a night.
if [ "$DIRECTION" = "reverse" ]; then
    FORWARD="-R $REVERSE_PORT:127.0.0.1:$REVERSE_TARGET"
else
    FORWARD="-L $PORT:127.0.0.1:$REMOTE"
fi

env HOME="$home" nohup ssh \
    -o "ProxyCommand=$COLAB_PY -m colab_cli.cli ssh --proxy-mode -s $SESSION --identity $KEY" \
    -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
    -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
    -i "$KEY" -N $FORWARD root@colab-runtime \
    >"$STATE/ssh.log" 2>&1 </dev/null &
echo $! >"$STATE/ssh.pid"

if [ "$DIRECTION" = "reverse" ]; then
    # The forward probe would ask the Mac's own :9101 - the very environment being forwarded - so it
    # would pass with the tunnel dead. Ask the box instead, through the CLI.
    sleep 5
    if colabx -a "$ACC" -s "$SESSION" sh "curl -sf -m 5 http://127.0.0.1:$REVERSE_PORT/health" \
        2>/dev/null | grep -qE 'ok|env'; then
        echo "обратный туннель: $SESSION:$REVERSE_PORT -> этот Mac:$REVERSE_TARGET (pid $(cat "$STATE/ssh.pid"))"
        exit 0
    fi
    echo "бокс не видит обратный туннель на :$REVERSE_PORT: см. $STATE/ssh.log" >&2
    tail -3 "$STATE/ssh.log" >&2 2>/dev/null
    exit 1
fi

open=0
for _ in $(seq 1 30); do
    if (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then open=1; break; fi
    sleep 2
done
if [ "$open" = 1 ]; then
    echo "туннель: http://127.0.0.1:$PORT -> $SESSION:$REMOTE (acc=$ACC, pid $(cat "$STATE/ssh.pid"))"
    exit 0
fi
echo "порт $PORT не отвечает: смотри $STATE/ssh.log и 'colabx -a $ACC job ls'" >&2
tail -3 "$STATE/ssh.log" >&2 2>/dev/null
# One runtime keeps one SSH bridge: the CLI answers a second one with HTTP 429, and the stale
# bridge is usually an earlier tunnel whose local end was killed without the remote noticing.
if grep -q '429\|Already-active' "$STATE/ssh.log"; then
    echo "на $SESSION уже висит SSH-мост: убей прошлый (bash labs/colab/tunnel.sh stop;\n" \
         "   или pkill -f 'colab_cli.cli ssh --proxy-mode') и повтори" >&2
fi
exit 1
