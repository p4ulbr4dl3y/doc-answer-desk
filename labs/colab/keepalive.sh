#!/bin/bash
# Colab culls a free runtime after ~90 min without browser interaction; a cell ping resets it.
# Cheap insurance: one `true` per ten minutes keeps the GPU and costs nothing.
#
# The account matters: `colabx sh` without `-a` talks to whichever account is *current*, and the
# GPU may be held by another one. On 5 Nov the ping went to `alt` while the job ran on `kathryn`
# and woke a session that had nothing to do with the run.
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
ACC=${ACC:-kathryn}
colabx -a "$ACC" sh 'true' --timeout 90 >/dev/null 2>&1
exit 0
