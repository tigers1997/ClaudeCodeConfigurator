#!/usr/bin/env bash
# The PreCompact snapshot hook runs git under the hook timeout. A plain
# `git status` or `git diff` that finds stale stat data rewrites .git/index
# under .git/index.lock, and a git that gets SIGKILL mid-write leaves the lock
# behind, which blocks the user's next commit. The hook's git calls must leave
# the index alone, and its "Files changed since HEAD" section must still list a
# tracked edit. The user's status.branch and color.ui settings must not show in
# the snapshot.
set -euo pipefail

# Start from git's defaults: a git hook running this suite exports GIT_DIR,
# GIT_INDEX_FILE and the like, and GIT_OPTIONAL_LOCKS=0 would hide the control.
# shellcheck disable=SC2046
unset $(git rev-parse --local-env-vars) GIT_OPTIONAL_LOCKS

hook="$PWD/templates/token-efficiency/hooks/pre-compact-snapshot.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
repo="$tmp/repo"
g() { git -C "$repo" -c user.name=t -c user.email=t@example.com -c commit.gpgsign=false -c core.hooksPath=/dev/null "$@"; }
git init -q "$repo"
g symbolic-ref HEAD refs/heads/topic
printf 'a\n' > "$repo/f.txt"
printf 'a\n' > "$repo/g.txt"
g add -f -- f.txt g.txt   # -f: a global ignore rule must not skip the inputs
g commit -qm init
g config status.branch true
g config color.ui always
# f.txt: stale stat data only. g.txt: a real edit the snapshot must report.
python3 -c 'import os, sys, time; t = time.time() + 5; os.utime(sys.argv[1], (t, t))' "$repo/f.txt"
printf 'b\n' > "$repo/g.txt"
digest() { python3 -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$repo/.git/index"; }

before=$(digest)
out=$(printf '{"session_id":"s1"}' | CLAUDE_PROJECT_DIR="$repo" bash "$hook")
[ "$out" = '{"suppressOutput": true}' ] || { echo "FAIL: hook output changed: $out"; exit 1; }
[ "$(digest)" = "$before" ] || { echo "FAIL: the snapshot hook rewrote .git/index, so one of its git calls takes the index lock"; exit 1; }

snap=$(ls "$repo"/.claude/logs/compact-*.md)
if grep -qE "^## .*topic|$(printf '\033')" "$snap"; then echo "FAIL: status.branch or color.ui shows in the snapshot: $(cat -v "$snap")"; exit 1; fi
changed=$(awk '/^## Files changed since HEAD/{f=1; next} /^## /{f=0} f' "$snap")
printf '%s\n' "$changed" | grep -qE '^ ?M +g\.txt$' || { echo "FAIL: 'Files changed since HEAD' does not list g.txt; got: $changed"; exit 1; }
if printf '%s\n' "$changed" | grep -q 'f\.txt'; then echo "FAIL: a stat-only change was listed as changed: $changed"; exit 1; fi

# Control: in this setup a plain `git diff` does rewrite the index, so the
# check above can fail. -c: a global diff.autoRefreshIndex=false would stop it.
g -c diff.autoRefreshIndex=true diff --name-status >/dev/null
[ "$(digest)" != "$before" ] || { echo "FAIL: control: a plain git diff left .git/index unchanged; the setup no longer makes the index stale"; exit 1; }

echo "PASS: the pre-compact snapshot lists the tracked edit and leaves .git/index unchanged"
