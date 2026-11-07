#!/usr/bin/env bash
# The corpus lives on firebat, the rollout client lives on a GPU host elsewhere: this is the
# hop that lets them meet without exposing either machine.
#
#   Mac --(forward)--> firebat:9101     the search tool server, loopback only
#   f2  --(reverse)--> Mac:9101         so f2 can see the tool server as 127.0.0.1:9201
#   f2  socat :443 -> 127.0.0.1:9201    the public door, open only to whoever holds the token
#
# Two ssh processes and one socat, all renewed in a loop, because a tunnel that dies at 3 a.m.
# turns a GRPO run into an empty reward signal rather than an error.
#
# The door is on 443 and not 9101 because the provider drops inbound traffic to every port
# except the ones a web server would use: 443 answers from outside, 9101 and 8080 do not.
set -uo pipefail

FIREBAT="${FIREBAT:-firebat-ip}"
JUMP="${JUMP:-f2}"
TOOL_PORT="${TOOL_PORT:-9101}"         # on firebat
PUBLIC_PORT="${PUBLIC_PORT:-443}"      # on f2

say() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*"; }

keep() {
  local name="$1"
  shift
  while true; do
    "$@" >/dev/null 2>&1
    say "$name died, restarting"
    sleep 3
  done
}

keep "forward->firebat" ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 \
  -o ServerAliveCountMax=3 -L "127.0.0.1:$TOOL_PORT:127.0.0.1:$TOOL_PORT" "$FIREBAT" &
keep "reverse<-f2" ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 \
  -o ServerAliveCountMax=3 -R "127.0.0.1:9201:127.0.0.1:$TOOL_PORT" "$JUMP" &

sleep 6
# The socat lives on f2 and starts from a script there, not from this command line. Two attempts
# to start it inline failed the same way: `pkill -f` matches the shell that is running it, so the
# command killed itself before socat was born - once with the bare pattern, once because the same
# line also contained the `socat ...` it was about to run. A separate script has neither problem.
ssh -o BatchMode=yes "$JUMP" "/root/env-door.sh $PUBLIC_PORT" >/dev/null 2>&1
say "public door: http://$(ssh -o BatchMode=yes "$JUMP" 'hostname -I' | awk '{print $1}'):$PUBLIC_PORT"

wait
