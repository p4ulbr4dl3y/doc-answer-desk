#!/bin/bash
# Colab culls a free runtime after ~90 min without browser interaction; a cell ping resets it.
# Cheap insurance: one `true` per ten minutes keeps the GPU and costs nothing.
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
colabx sh 'true' --timeout 90 >/dev/null 2>&1
exit 0
