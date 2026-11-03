#!/bin/bash
# Ship the labs code to the VM. The tarball is disposable, so it stays in /tmp - unlike the run
# artifacts, which must not (a reboot wiped every GGUF and every eval jsonl once).
cd "$(dirname "$0")/../.." || exit 1
tar czf /tmp/labs-current.tgz labs
ls -la /tmp/labs-current.tgz | awk '{print "packed", $5, "bytes"}'
