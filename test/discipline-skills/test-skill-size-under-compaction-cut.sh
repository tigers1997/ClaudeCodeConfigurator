#!/usr/bin/env bash
# Every shipped SKILL.md under templates/ (the forked discipline skills, the
# bundled commands, /cross-review) stays under 20,000 bytes. After a
# compaction Claude Code re-attaches each invoked skill cut off at 20,000
# characters, so text past that point is gone for the rest of the session
# (upstream superpowers v7.0.1: a session lost SDD's five-round fix-loop limit
# and ran 18 rounds). Upstream guards the same line in
# tests/skill-size/test-skill-size.sh; this catches a local edit or a sync
# that pushes a skill back over it (/verify-setup was 22,947 bytes until it
# was trimmed). Bytes are an upper bound on characters, so passing here
# passes the real cut-off.
set -euo pipefail

limit=20000
fail=0
while IFS= read -r -d '' f; do
    size=$(tr -d '\r' < "$f" | wc -c)  # LF bytes, as scaffolded; a CRLF checkout adds one per line
    if [ "$size" -ge "$limit" ]; then
        echo "FAIL: $f is $size bytes (limit $limit) — move sections into references/"
        fail=1
    fi
done < <(find templates -name SKILL.md -print0)

[ "$fail" -eq 0 ] || exit 1
echo "PASS: every SKILL.md under templates/ is under $limit bytes"
