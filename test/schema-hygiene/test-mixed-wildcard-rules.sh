#!/usr/bin/env bash
# No shipped permission rule mixes `*` with a trailing `:*`. Claude Code reads
# `:*` as the legacy prefix form and matches what precedes it literally, so
# `Bash(az * delete:*)` never matched: a live run let `az group delete` through
# that deny rule, and `Bash(az * delete *)` refused it. --check runs
# find_mixed_wildcard_rules(); this pins that it is clean on the templates and
# that it fires on a planted rule, including one in a `.json.example`,
# but not on a file-rule path glob.
set -euo pipefail

python3 - <<'EOF'
import json, pathlib, sys, tempfile
sys.path.insert(0, '.')
import configure

assert configure.find_mixed_wildcard_rules() == [], configure.find_mixed_wildcard_rules()

real = configure.TEMPLATE_DIR
with tempfile.TemporaryDirectory() as d:
    p = pathlib.Path(d) / "mod" / "settings-patch.json"
    p.parent.mkdir()
    p.write_text(json.dumps({"permissions": {
        "deny": ["Bash(az * delete:*)", "Bash(sudo:*)", "Bash(curl * | sh *)"],
        "allow": ["Bash(git log:*)", "Read(./cache/*/sha256:*)"]}}))
    # A shipped .example is scanned too: users copy its rules into settings.
    (p.parent / "settings.local.json.example").write_text(json.dumps({"permissions": {
        "allow": ["PowerShell(Get-* -Path:*)"]}}))
    configure.TEMPLATE_DIR = pathlib.Path(d)
    try:
        got = configure.find_mixed_wildcard_rules()
    finally:
        configure.TEMPLATE_DIR = real
# File-rule path globs keep their literal colon; only Bash/PowerShell rules count.
assert sorted(got) == [("templates/mod/settings-patch.json", "Bash(az * delete:*)"),
                       ("templates/mod/settings.local.json.example", "PowerShell(Get-* -Path:*)")], got
print("PASS: no shipped rule mixes * with :*, and a planted one is caught")
EOF
