#!/usr/bin/env bash
# A finding on a very long line (minified code) must still be reported. The
# excerpt came from `echo | head -c 60`: head stops early, echo dies of SIGPIPE,
# and `set -e` ended the hook with exit 141 and no output.
set -euo pipefail
rc=0
out=$(python3 -c 'import json; print(json.dumps({"tool_name": "Write", "tool_input": {"file_path": "/tmp/x.js", "content": "// a seamless integration " + "x" * 400000 + "\n"}}))' \
      | bash templates/safety/hooks/slop-scan.sh) || rc=$?
[ "$rc" -eq 0 ] || { echo "FAIL: exit $rc on a 400 KB line"; exit 1; }
python3 - "$out" <<'PY' || { echo "FAIL: the finding or its 60-character excerpt is wrong: ${out:0:300}"; exit 1; }
import json, sys
msg = json.loads(sys.argv[1])["systemMessage"]
line = "// a seamless integration " + "x" * 400
assert '1 — marketing-voice: "%s"' % line[:60] in msg, msg[:300]
PY
echo "PASS: a finding on a 400 KB line is reported with a 60-character excerpt"
