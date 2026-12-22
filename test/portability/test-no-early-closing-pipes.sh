#!/usr/bin/env bash
# No fixture may pipe into `grep -q`. It stops reading at the match, the writer
# dies of SIGPIPE, and under pipefail the match comes back as a failure: a test
# that fails now and then on a busy machine, or one that misses the text it
# forbids. Write `grep -q PATTERN <<<"$out"` (docs/05, "Hook writing rules").
set -euo pipefail

hits=$(grep -rnE --include='*.sh' '\|[[:space:]]*(LC_ALL=C )?grep +-[A-Za-z]*q' test | grep -vE '^[^:]+:[0-9]+:[[:space:]]*#' || true)
[ -z "$hits" ] || { echo "FAIL: these pipe into grep -q:"; echo "$hits"; exit 1; }
echo "PASS: no fixture pipes into grep -q"
