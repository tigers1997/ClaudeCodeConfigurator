#!/usr/bin/env bash
# The pro-tier truncate-bash-output.sh hook replaces long Bash output through
# hookSpecificOutput.updatedToolOutput, the only form Claude Code applies.
# Before this test existed the hook echoed a modified copy of its input, which
# Claude Code ignores: a live run showed Claude still reading all 500 lines.
set -euo pipefail

hook="$PWD/templates/token-efficiency/pro/truncate-bash-output.sh"
# A space in the path: the marker's log path must survive it.
tmp_root=$(mktemp -d)
tmp="$tmp_root/with space"
mkdir -p "$tmp"
trap 'rm -rf "$tmp_root"' EXIT

payload() {  # $1 = stdout lines, $2 = stderr lines (default 0), $3 = stderr text if no lines
    python3 -c '
import json, sys
n, m = int(sys.argv[1]), int(sys.argv[2])
err = "\n".join("e%d" % i for i in range(1, m + 1)) if m else sys.argv[3]
print(json.dumps({"hook_event_name": "PostToolUse", "tool_name": "Bash",
                  "tool_input": {"command": "seq"},
                  "tool_response": {"stdout": "\n".join(str(i) for i in range(1, n + 1)),
                                    "stderr": err, "interrupted": False}}))
' "$1" "${2:-0}" "${3:-}"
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
[ "$lines" -le 80 ] || { echo "FAIL: $lines lines returned for a cap of 80"; exit 1; }
echo "$out" | jq -e '.hookSpecificOutput.updatedToolOutput.interrupted == false' >/dev/null \
    || { echo "FAIL: other tool_response fields not carried over"; exit 1; }
log=$(echo "$stdout" | sed -n 's/^\.\.\. \[truncated .* lines; full log: \(.*\)\]$/\1/p')
[ -f "$log" ] || { echo "FAIL: marker names no existing log file"; exit 1; }
grep -qx 250 "$log" || { echo "FAIL: log does not hold the full output"; exit 1; }

# Both streams long: the combined result, markers included, stays within the
# cap (41 + 41 at a cap of 80 used to come back as 82 lines).
out=$(payload 41 41 | CLAUDE_BASH_MAX_LINES=80 run)
total=$(echo "$out" | jq -r '.hookSpecificOutput.updatedToolOutput | .stdout, .stderr' | wc -l)
[ "$total" -le 80 ] || { echo "FAIL: 41+41 lines came back as $total at a cap of 80"; exit 1; }

# A stream that is not cut keeps its exact string, CRLF and all.
out=$(payload 500 0 $'failed\r\n' | CLAUDE_BASH_MAX_LINES=80 run)
echo "$out" | jq -e '.hookSpecificOutput.updatedToolOutput.stderr == "failed\r\n"' >/dev/null \
    || { echo "FAIL: untouched stderr was rewritten"; exit 1; }

# UTF-8 survives under any locale (the payload is decoded as bytes).
out=$(python3 -c 'import json; print(json.dumps({"tool_response": {"stdout": "\n".join(["café"] * 200), "stderr": ""}}))' \
    | LC_ALL=C PYTHONIOENCODING= CLAUDE_BASH_MAX_LINES=80 run)
[ "$(echo "$out" | jq -r '.hookSpecificOutput.updatedToolOutput.stdout' | head -1)" = "café" ] \
    || { echo "FAIL: UTF-8 output mangled"; exit 1; }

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
