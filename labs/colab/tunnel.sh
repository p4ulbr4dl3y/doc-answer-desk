#!/usr/bin/env bash
# Mac side of the eval rig: localhost:<port> -> 127.0.0.1:<port> on the Colab box.
#
#   bash labs/colab/tunnel.sh            # 8083, then says whether the port answers
#   PORT=18083 ACC=pb SESSION=main-t4 bash labs/colab/tunnel.sh
#   bash labs/colab/tunnel.sh stop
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
STATE=${STATE:-$HOME/.cache/ocrrag/colab-tunnel}
# The CLI's own interpreter: the proxy command imports `colab_cli`, which the project venv has not.
COLAB_PY=${COLAB_PY:-$HOME/.local/share/uv/tools/google-colab-cli/bin/python}

stop() {
    [ -f "$STATE/ssh.pid" ] || { echo "нет pid-файла: туннель не поднимали"; return 0; }
    pid=$(cat "$STATE/ssh.pid")
    # No `setsid` here: it is a Linux tool and this half lives on macOS. `nohup` is enough - the
    # tunnel must outlive the call that started it, not the shell session.
    kill -TERM "$pid" 2>/dev/null
    # ssh ends its ProxyCommand with SIGHUP, but only once it gets to run: sweep the children too,
    # or the next start finds the port still held by an orphaned proxy.
    pkill -TERM -P "$pid" 2>/dev/null || true
    rm -f "$STATE/ssh.pid"
    echo "туннель остановлен (pid $pid)"
}

[ "${1:-}" = "stop" ] && { stop; exit 0; }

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

env HOME="$home" nohup ssh \
    -o "ProxyCommand=$COLAB_PY -m colab_cli.cli ssh --proxy-mode -s $SESSION --identity $KEY" \
    -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
    -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
    -i "$KEY" -N -L "$PORT:127.0.0.1:$REMOTE" root@colab-runtime \
    >"$STATE/ssh.log" 2>&1 </dev/null &
echo $! >"$STATE/ssh.pid"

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
