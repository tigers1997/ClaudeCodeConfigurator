#!/usr/bin/env bash
# Which failures may let a missing package through?
#   - None that happens while the hook explains a denial: a tool it asks for the
#     installed version, a log it cannot write, a long list of similar names that
#     `head` closes early. Each of these used to reach the ERR trap, which allows.
#   - A failed search for similar names does. dnf, yum and pacman exit 1 for an
#     unknown name and for a repository they cannot read, so the hook cannot tell.
set -euo pipefail

HOOK="$PWD/templates/safety/hooks/check-package-availability.sh"
command -v jq >/dev/null 2>&1 || { echo "SKIP: jq not on PATH"; exit 0; }

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/plain" "$tmp/badlog/.claude/logs/availability-check.log"

# Stubs: no manager has the package. dnf and apt-cache list $SIBLINGS similar names.
# With none, dnf exits 1 and apt-cache 0, as the real ones do; $BROKEN makes both
# fail outright. pg_config is installed but failing.
cat > "$tmp/bin/dnf" <<'STUB'
#!/usr/bin/env bash
case "$*" in
  "-q list "*)
    [ "${SIBLINGS:-0}" -gt 0 ] || exit 1
    echo "Available Packages"
    for ((i = 1; i <= SIBLINGS; i++)); do echo "python3-module-$i.noarch 1.0-1 fedora"; done ;;
  *) exit 1 ;;
esac
STUB
cat > "$tmp/bin/apt-cache" <<'STUB'
#!/usr/bin/env bash
[ -z "${BROKEN:-}" ] || exit 100
[ "$1" = search ] || exit 0
for ((i = 1; i <= ${SIBLINGS:-0}; i++)); do echo "python3-module-$i - a module"; done
STUB
# apk: nothing is installed, and the repositories have nodejs.
cat > "$tmp/bin/apk" <<'STUB'
#!/usr/bin/env bash
[ "$1" = search ] && echo nodejs || exit 1
STUB
printf '#!/usr/bin/env bash\nexit 1\n' > "$tmp/bin/pg_config"
chmod +x "$tmp/bin/"*

run() { # <wanted exit> <case> <directory> <command> [ENV=value]...
  local want=$1 label=$2 dir=$3 cmd=$4 rc=0
  shift 4
  (cd "$dir" && printf '{"tool_name":"Bash","tool_input":{"command":"%s"}}' "$cmd" \
    | env "$@" PATH="$tmp/bin:$PATH" bash "$HOOK" >/dev/null 2>"$tmp/err") || rc=$?
  [ "$rc" -eq "$want" ] || { echo "FAIL: $label: exit $rc, wanted $want"; head -c 600 "$tmp/err"; exit 1; }
}
eight_names() {
  [ "$(grep -o 'python3-module-' "$tmp/err" | wc -l | tr -d ' ')" = 8 ] || { echo "FAIL: the denial should name 8 similar packages"; head -c 600 "$tmp/err"; exit 1; }
}

run 2 "a few similar packages"           "$tmp/plain"  "dnf install python-99" SIBLINGS=3
run 2 "a failing pg_config"              "$tmp/plain"  "dnf install postgresql-9" SIBLINGS=3
run 2 "a decision log it cannot write"   "$tmp/badlog" "dnf install python-99" SIBLINGS=3
run 2 "a long list of similar packages"  "$tmp/plain"  "dnf install python-99" SIBLINGS=20000
eight_names
run 2 "a long list from apt"             "$tmp/plain"  "apt install python-99" SIBLINGS=20000
eight_names
run 2 "apt works and has nothing like it" "$tmp/plain" "apt install no-such-pkg"

for cmd in "dnf install no-such-pkg" "dnf install @development-tools" "dnf install perl(JSON)"; do
  run 0 "$cmd, nothing similar" "$tmp/plain" "$cmd"
  grep -q 'not gating' "$tmp/err" || { echo "FAIL: $cmd: passed without a note"; cat "$tmp/err"; exit 1; }
  ! grep -q 'DENIED' "$tmp/err" || { echo "FAIL: $cmd: says DENIED but passes"; cat "$tmp/err"; exit 1; }
done
run 0 "an apt cache that cannot be read" "$tmp/plain"  "apt install htop" BROKEN=1
run 0 "an apk package not installed yet" "$tmp/plain"  "apk add nodejs"

echo "PASS: a missing package is denied whatever fails while the hook explains why, and passes with a note when the search for similar names fails"
