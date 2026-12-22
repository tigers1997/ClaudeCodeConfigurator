#!/usr/bin/env bash
# --check runs `bash -n` over the shipped scripts.
#   1. With no bash on PATH that check cannot run, which is not the same as
#      failing: one warning, and --check still passes.
#   2. A script that does not parse is reported once, by its template path and
#      without the absolute path bash puts in front of its message.
set -euo pipefail

BROKEN="templates/safety/hooks/zz-bash-probe-fixture.sh"
cleanup() { rm -f "$BROKEN"; }
trap cleanup EXIT

out=$(python3 - <<'PY'
import sys
sys.path.insert(0, ".")
import configure
configure.shutil.which = lambda name: None
sys.exit(configure.run_check())
PY
) || { echo "FAIL: a missing bash must warn, not fail the check"; echo "$out"; exit 1; }
[ "$(grep -c 'shell syntax validation skipped' <<<"$out")" = 1 ] \
    || { echo "FAIL: expected exactly one warning about the skipped validation:"; echo "$out"; exit 1; }
echo "  no bash on PATH: one warning, --check passes"

printf 'if true; then\n  echo hi\n' > "$BROKEN"
rc=0; out=$(python3 configure.py --check 2>&1) || rc=$?
cleanup
[ "$rc" = 1 ] || { echo "FAIL: --check exited $rc on a script that does not parse"; exit 1; }
line=$(grep "zz-bash-probe-fixture" <<<"$out") || { echo "FAIL: the broken script was not reported"; exit 1; }
case "$line" in
  *"$PWD"*) echo "FAIL: absolute path in the report: $line"; exit 1 ;;
  *"ERR $BROKEN: bash syntax error: "*"unexpected end of file"*) ;;
  *) echo "FAIL: unexpected report: $line"; exit 1 ;;
esac

echo "PASS: --check reports shell syntax errors and only warns when it cannot look for them"
