#!/usr/bin/env bash
# Once a package is known to be missing the install is denied, whatever happens
# while the hook writes its explanation. A lookup that exits non-zero, a log it
# cannot write, or a pipe that `head` closes early used to reach the ERR trap,
# which allows the command.
set -euo pipefail

HOOK="$PWD/templates/safety/hooks/check-package-availability.sh"
command -v jq >/dev/null 2>&1 || { echo "SKIP: jq not on PATH"; exit 0; }

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/plain" "$tmp/badlog/.claude/logs/availability-check.log"

# Stub dnf: no package exists. It lists $SIBLINGS similar names, or exits 1 when
# there are none. Stub pg_config: installed but failing.
cat > "$tmp/bin/dnf" <<'STUB'
#!/usr/bin/env bash
case "$*" in
  "info "*) exit 1 ;;
  "-q list "*)
    [ "${SIBLINGS:-0}" -gt 0 ] || exit 1
    echo "Available Packages"
    for ((i = 1; i <= SIBLINGS; i++)); do echo "python3-module-$i.noarch 1.0-1 fedora"; done ;;
esac
STUB
printf '#!/usr/bin/env bash\nexit 1\n' > "$tmp/bin/pg_config"
chmod +x "$tmp/bin/dnf" "$tmp/bin/pg_config"

denied() { # <case> <package> <directory> [ENV=value]
  local label=$1 pkg=$2 dir=$3 rc=0
  shift 3
  (cd "$dir" && printf '{"tool_name":"Bash","tool_input":{"command":"dnf install %s"}}' "$pkg" \
    | env "$@" PATH="$tmp/bin:$PATH" bash "$HOOK" >/dev/null 2>"$tmp/err") || rc=$?
  [ "$rc" -eq 2 ] || { echo "FAIL: $label: exit $rc, wanted 2 (deny)"; head -c 600 "$tmp/err"; exit 1; }
}
denied "a few similar packages"         python-99    "$tmp/plain"  SIBLINGS=3
denied "no similar package"             no-such-pkg  "$tmp/plain"
denied "a failing pg_config"            postgresql-9 "$tmp/plain"  SIBLINGS=3
denied "a decision log it cannot write" python-99    "$tmp/badlog" SIBLINGS=3
denied "a long list of similar packages" python-99   "$tmp/plain"  SIBLINGS=20000
[ "$(grep -o 'python3-module-' "$tmp/err" | wc -l | tr -d ' ')" = 8 ] || { echo "FAIL: the denial should name 8 similar packages"; head -c 600 "$tmp/err"; exit 1; }

echo "PASS: a missing package is denied even when a lookup fails while the hook explains why"
