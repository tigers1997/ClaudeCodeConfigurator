#!/usr/bin/env bash
# No fixture may pipe into `grep -q`. It stops reading at the match, the writer
# dies of SIGPIPE, and under pipefail the match comes back as a failure: a test
# that fails now and then on a busy machine, or one that misses the text it
# forbids. Write `grep -q PATTERN <<<"$out"`; docs/05 has the background.
# `| head` has the same fault. It is fine where nobody checks the exit status,
# which this test cannot tell, so it does not look for it.
set -euo pipefail

python3 - "$(dirname "$0")/.." <<'PY'
import re, sys
from pathlib import Path

pipe = re.compile(r"""(?<!\|)\|(?!\|)[\s\\]*           # one pipe; the command may follow on the next line
                      (?:\w+=\S*\s+)*grep              # LC_ALL=C grep
                      (?:\s+-[\w-]+)*?\s+(?:-\w*q\w*|--quiet|--silent)\b""", re.X)
bad = [
    "echo x | grep -q y", "echo x | LC_ALL=C grep -qE y", "echo x | grep -F -q y",
    "echo x | grep --quiet y", "echo x |\n  grep -q y", "echo x \\\n  | grep -q y", "echo x | grep -Eqi y",
]
good = ["grep -q y <<<x", "true || grep -q y f", "echo x | grep -c y", "echo x | grep -E 'a -q b'"]
assert all(map(pipe.search, bad)) and not any(map(pipe.search, good)), "the pattern is wrong"

scripts = sorted(Path(sys.argv[1]).glob("*/*.sh"))
assert len(scripts) > 100, "found %d fixtures: is this the test directory?" % len(scripts)
hits = []
for f in scripts:
    # Blank out comments and keep the line count.
    text = re.sub(r"(?m)^[ \t]*#.*$", "", f.read_text(encoding="utf-8"))
    if f.name != "test-no-early-closing-pipes.sh":
        hits += ["%s/%s:%d" % (f.parent.name, f.name, text.count("\n", 0, m.start()) + 1) for m in pipe.finditer(text)]
if hits:
    sys.exit("FAIL: these pipe into grep -q:\n" + "\n".join(hits))
PY
echo "PASS: no fixture pipes into grep -q"
