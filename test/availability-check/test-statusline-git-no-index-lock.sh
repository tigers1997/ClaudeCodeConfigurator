#!/usr/bin/env bash
# statusline.sh runs `git status` under a 2-second timeout. A plain status that
# finds stale stat data rewrites .git/index under .git/index.lock, and a git
# killed mid-write leaves the lock behind, which blocks the user's next commit.
# --no-optional-locks makes status skip that rewrite.
set -euo pipefail

SL="$PWD/templates/ui/statusline.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
repo="$tmp/repo"
g() { git -C "$repo" -c user.name=t -c user.email=t@example.com -c commit.gpgsign=false "$@"; }
git init -q "$repo"
printf 'a\n' > "$repo/f.txt"
g add f.txt
g commit -qm init
# Stale stat data: f.txt's mtime no longer matches its index entry.
python3 -c 'import os, sys, time; t = time.time() + 5; os.utime(sys.argv[1], (t, t))' "$repo/f.txt"
digest() { python3 -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$repo/.git/index"; }

before=$(digest)
printf '{"model":{"display_name":"Opus"},"cwd":"%s"}' "$repo" \
  | CLAUDE_PROJECT_DIR="$repo" CC_STATUSLINE_NO_VERSION_CHIP=1 bash "$SL" >/dev/null 2>&1
[ "$(digest)" = "$before" ] || { echo "FAIL: statusline.sh rewrote .git/index, so its git status takes the index lock"; exit 1; }

# Control: in this setup a plain `git status` does rewrite the index, so the
# check above can fail.
g status --porcelain >/dev/null
[ "$(digest)" != "$before" ] || { echo "FAIL: control: a plain git status left .git/index unchanged; the setup no longer makes the index stale"; exit 1; }

echo "PASS: statusline.sh's git status leaves .git/index alone (no index lock)"
