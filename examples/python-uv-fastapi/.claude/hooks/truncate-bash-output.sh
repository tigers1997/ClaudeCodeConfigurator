#!/usr/bin/env bash
# PostToolUse on Bash — truncate long stdout/stderr before Claude sees it.
# Full output is written to .claude/logs/ so Claude can `tail` it if needed.
# Cap via CLAUDE_BASH_MAX_LINES env (default 80); a non-numeric value turns
# it off.
#
# The replacement goes back as hookSpecificOutput.updatedToolOutput (Claude
# Code 2.1.121+); that is the only form that changes what Claude reads.
# Printing a modified copy of the input JSON, as this hook did before, is
# ignored. Each stream keeps its first and last lines: errors and test
# summaries usually sit at the end. Under the cap, the hook prints nothing.
set -eu

MAX_LINES="${CLAUDE_BASH_MAX_LINES:-80}"
case "$MAX_LINES" in ''|*[!0-9]*) cat >/dev/null; exit 0 ;; esac
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-.}"
LOG_DIR="$PROJECT_DIR/.claude/logs"

# The payload arrives on stdin and goes to python3 the same way: passed as an
# argument, a payload over 128 KiB (the Linux per-argument limit) would fail
# on exactly the output this hook exists for.
python3 -c '
import json, os, sys, time

log_dir, max_lines = sys.argv[1], int(sys.argv[2])

try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)

tr = data.get("tool_response") or data.get("toolResponse")
if not isinstance(tr, dict):
    sys.exit(0)
stdout = tr.get("stdout") or ""
stderr = tr.get("stderr") or ""
out_lines = stdout.splitlines()
err_lines = stderr.splitlines()

if len(out_lines) + len(err_lines) <= max_lines:
    sys.exit(0)

os.makedirs(log_dir, exist_ok=True)
ts = time.strftime("%Y%m%d-%H%M%S")
log_file = os.path.join(log_dir, f"bash-{ts}-{os.getpid()}.log")
with open(log_file, "w") as f:
    f.write("=== STDOUT ===\n")
    f.write(stdout)
    f.write("\n=== STDERR ===\n")
    f.write(stderr)

keep = max(max_lines // 2, 2)

def trunc(lines, label):
    if len(lines) <= keep:
        return "\n".join(lines)
    head = keep // 2
    tail = keep - head
    omitted = len(lines) - keep
    marker = f"... [truncated {omitted} {label} lines; full log: {log_file}]"
    return "\n".join(lines[:head] + [marker] + lines[-tail:])

updated = dict(tr)
updated["stdout"] = trunc(out_lines, "stdout")
updated["stderr"] = trunc(err_lines, "stderr")

print(json.dumps({"hookSpecificOutput": {
    "hookEventName": "PostToolUse",
    "updatedToolOutput": updated,
}}))
' "$LOG_DIR" "$MAX_LINES"
