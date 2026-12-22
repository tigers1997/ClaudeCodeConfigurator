#!/usr/bin/env bash
# macOS and native Windows are not supported. Both entry points say so and stop
# before they write anything; on Linux the installer links the clone.
set -euo pipefail

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

for platform in darwin win32; do
    rc=0
    out=$(python3 - "$platform" "$tmp/project" 2>&1 <<'PY'
import sys
sys.path.insert(0, ".")
platform, target = sys.argv[1:]
import configure
sys.platform = platform
sys.argv = ["cc-configure", "--persona", "solo-newer", "--yes", "--dir", target]
configure.main()
PY
    ) || rc=$?
    [ "$rc" = 2 ] || { echo "FAIL: configure.py on $platform exited $rc, wanted 2"; echo "$out"; exit 1; }
    grep -q "Linux only" <<<"$out" || { echo "FAIL: no reason given on $platform: $out"; exit 1; }
    [ ! -e "$tmp/project" ] || { echo "FAIL: configure.py wrote to the target on $platform"; exit 1; }
done
echo "  configure.py refuses darwin and win32 and writes nothing"

# The installer, with a stub `git` that records its calls and a stub `uname`.
mkdir -p "$tmp/bin" "$tmp/home" "$tmp/clone/.git"
printf '#!/bin/sh\necho "$*" >> "%s/git.log"\n' "$tmp" > "$tmp/bin/git"
printf '#!/bin/sh\necho "$FAKE_UNAME"\n' > "$tmp/bin/uname"
chmod +x "$tmp/bin/git" "$tmp/bin/uname"
cp configure.py config_schema.py "$tmp/clone/"
install() { HOME="$tmp/home" PATH="$tmp/bin:$PATH" FAKE_UNAME="$1" bash install.sh "$tmp/clone" 2>&1; }

rc=0; out=$(install Darwin) || rc=$?
[ "$rc" = 1 ] && grep -q "Linux only" <<<"$out" || { echo "FAIL: install.sh on Darwin: exit $rc, $out"; exit 1; }
[ ! -e "$tmp/git.log" ] && [ ! -e "$tmp/home/.local" ] || { echo "FAIL: install.sh acted before refusing Darwin"; exit 1; }

out=$(install Linux) || { echo "FAIL: install.sh failed on Linux: $out"; exit 1; }
[ "$(readlink "$tmp/home/.local/bin/cc-configure")" = "$tmp/clone/configure.py" ] \
    || { echo "FAIL: cc-configure is not a link to the clone"; exit 1; }
"$tmp/home/.local/bin/cc-configure" --help >/dev/null || { echo "FAIL: the linked cc-configure does not run"; exit 1; }
echo "  install.sh refuses Darwin before it touches anything, and links the clone on Linux"

echo "PASS: Linux only, and both entry points say so"
