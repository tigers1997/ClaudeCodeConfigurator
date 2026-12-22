#!/usr/bin/env bash
# PreCompact hook — writes a summary of the session before compaction
# so you have a durable record of what was done even after compression.
set -uo pipefail

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"
LOG_DIR="$PROJECT_DIR/.claude/logs"
mkdir -p "$LOG_DIR"

TS="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$LOG_DIR/compact-$TS.md"

INPUT="$(cat)"
SESSION="$(printf '%s' "$INPUT" | python3 -c 'import json,sys;print(json.load(sys.stdin).get("session_id",""))')"

# --no-optional-locks: the hook runs under a timeout, and a git that gets
# SIGKILL while it holds .git/index.lock leaves the file behind, which blocks
# the next commit. `git diff` takes that lock even with the flag, so the tracked
# changes come from `git status`, which also compares against HEAD.
# --porcelain and --no-color keep the user's status.branch and color.ui settings
# out of the snapshot.
{
  echo "# Pre-compact snapshot $TS"
  echo
  echo "session_id: $SESSION"
  echo
  echo "## Git status"
  git --no-optional-locks -C "$PROJECT_DIR" status --porcelain 2>/dev/null || true
  echo
  echo "## Recent commits (this session window)"
  git --no-optional-locks -C "$PROJECT_DIR" log --no-color --since='6 hours ago' --oneline 2>/dev/null || true
  echo
  echo "## Files changed since HEAD"
  git --no-optional-locks -C "$PROJECT_DIR" status --porcelain --untracked-files=no 2>/dev/null || true
} > "$OUT"

# Emit minimal JSON — don't inject heavy context.
echo "{\"suppressOutput\": true}"
exit 0
