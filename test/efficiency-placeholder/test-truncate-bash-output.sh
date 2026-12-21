#!/usr/bin/env bash
# The pro-tier truncate-bash-output.sh hook replaces long Bash output through
# hookSpecificOutput.updatedToolOutput, the only form Claude Code applies.
# Before this test existed the hook echoed a modified copy of its input, which
# Claude Code ignores: a live run showed Claude still reading all 500 lines.
set -euo pipefail

hook="$PWD/templates/token-efficiency/pro/truncate-bash-output.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

payload() {  # $1 = number of stdout lines
    python3 -c '
import json, sys
n = int(sys.argv[1])
print(json.dumps({"hook_event_name": "PostToolUse", "tool_name": "Bash",
                  "tool_input": {"command": "seq"},
                  "tool_response": {"stdout": "\n".join(str(i) for i in range(1, n + 1)),
                                    "stderr": "", "interrupted": False}}))
' "$1"
}

run() {  # stdin = payload; prints hook stdout
    CLAUDE_PROJECT_DIR="$tmp" bash "$hook"
}

# Under the cap: no output at all, so Claude reads the original.
out=$(payload 10 | CLAUDE_BASH_MAX_LINES=80 run)
[ -z "$out" ] || { echo "FAIL: under-cap call printed output: $out"; exit 1; }

# Over the cap: the documented shape, first and last lines kept, a marker
# naming the full log, and the log holding everything.
out=$(payload 500 | CLAUDE_BASH_MAX_LINES=80 run)
echo "$out" | jq -e '.hookSpecificOutput.hookEventName == "PostToolUse"' >/dev/null \
    || { echo "FAIL: no hookSpecificOutput.hookEventName"; echo "$out" | head -c 300; exit 1; }
stdout=$(echo "$out" | jq -r '.hookSpecificOutput.updatedToolOutput.stdout')
[ "$(echo "$stdout" | head -1)" = "1" ] || { echo "FAIL: first line not kept"; exit 1; }
[ "$(echo "$stdout" | tail -1)" = "500" ] || { echo "FAIL: last line not kept"; exit 1; }
lines=$(echo "$stdout" | wc -l)
[ "$lines" -le 41 ] || { echo "FAIL: $lines lines returned for a cap of 80 (want <= 41)"; exit 1; }
echo "$out" | jq -e '.hookSpecificOutput.updatedToolOutput.interrupted == false' >/dev/null \
    || { echo "FAIL: other tool_response fields not carried over"; exit 1; }
log=$(echo "$stdout" | grep -o 'full log: [^]]*' | cut -d' ' -f3)
[ -f "$log" ] || { echo "FAIL: marker names no existing log file"; exit 1; }
grep -qx 250 "$log" || { echo "FAIL: log does not hold the full output"; exit 1; }

# A payload past the 128 KiB per-argument limit still truncates.
out=$(payload 40000 | CLAUDE_BASH_MAX_LINES=80 run)
[ "$(echo "$out" | jq -r '.hookSpecificOutput.updatedToolOutput.stdout' | tail -1)" = "40000" ] \
    || { echo "FAIL: large payload not truncated"; exit 1; }

# A non-numeric cap (the form's "disabled") and unparseable input are no-ops.
out=$(payload 500 | CLAUDE_BASH_MAX_LINES=disabled run)
[ -z "$out" ] || { echo "FAIL: disabled cap still truncated"; exit 1; }
out=$(echo "not json" | CLAUDE_BASH_MAX_LINES=80 run)
[ -z "$out" ] || { echo "FAIL: unparseable input printed output"; exit 1; }

echo "PASS: truncate-bash-output emits updatedToolOutput, keeps head + tail, logs the rest"
