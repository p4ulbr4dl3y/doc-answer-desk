#!/bin/bash
# Which account holds the live session: prints `-a ACCOUNT -s SESSION`, or nothing and exit 1.
#
# Sessions live in a per-account registry. `colabx status` only ever shows the current account's
# sessions, and `colabx -s NAME sh ...` under the wrong account answers `exit_code 127` with empty
# output - which the watchdog read as "the session is gone" and answered by rebuilding the world:
# it tore down a healthy T4 that had just started training on another account, and the two of them
# spent a quarter of an hour killing each other's sessions.
#
# Usage: CXFLAGS=$(labs/colab/who.sh) || exit 2
set -u
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
WANT=${SESSION:-lfm3}

accounts() {
  timeout 60 colabx account ls 2>/dev/null | python3 -c 'import json,sys
print(" ".join(a["account"] for a in json.load(sys.stdin)["accounts"]))' 2>/dev/null
}

live_of() {  # account -> space separated live session names
  timeout 90 colabx -a "$1" status 2>/dev/null | python3 -c 'import json,sys
d = json.load(sys.stdin)
print(" ".join(list(d.get("live") or {})))' 2>/dev/null
}

# The account that worked last time first: it is the one most likely to be live.
LAST="$(cat "$HOME/.cache/ocrrag/colab/last-account" 2>/dev/null || true)"
ALL="$(accounts)"
ORDER="$ALL"
case " $ALL " in
  *" $LAST "*) ORDER="$LAST $(printf '%s' "$ALL" | tr ' ' '\n' | grep -vx "$LAST" | tr '\n' ' ')" ;;
esac
for acct in $ORDER; do
  case " $(live_of "$acct") " in
    *" $WANT "*) printf -- '-a %s -s %s' "$acct" "$WANT"; exit 0 ;;
  esac
done
exit 1
