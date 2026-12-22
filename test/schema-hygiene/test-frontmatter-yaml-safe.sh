#!/usr/bin/env bash
# No shipped frontmatter value is one YAML cannot read as written. An unquoted
# value with `: ` in it is a second mapping indicator, so the block fails to
# parse; ` #` starts a comment, so the rest of the value is dropped. A trimmed
# /plan-eng-review description (`... implementation: hidden assumptions`) did
# the first. --check runs find_unsafe_frontmatter_values(); this pins that it
# is clean on the templates, fires on planted values, and leaves quoted, flow
# and colon-without-space values alone.
set -euo pipefail

python3 - <<'EOF'
import pathlib, sys, tempfile
sys.path.insert(0, '.')
import configure

assert configure.find_unsafe_frontmatter_values() == [], configure.find_unsafe_frontmatter_values()

real = configure.TEMPLATE_DIR
with tempfile.TemporaryDirectory() as d:
    root = pathlib.Path(d)
    (root / "mod" / "bad").mkdir(parents=True)
    (root / "mod" / "bad" / "SKILL.md").write_text(
        "---\nname: bad\ndescription: Review a plan: hidden assumptions\n---\nbody\n", encoding="utf-8")
    (root / "mod" / "agent.md").write_text(
        "---\nname: agent\ndescription: Runs check #12 for you\nmodel: `opus`\n---\n", encoding="utf-8")
    (root / "mod" / "good").mkdir()
    (root / "mod" / "good" / "SKILL.md").write_text(
        "---\nname: good\ndescription: \"Quoted: fine # too\"\npaths: [\"src/**\"]\n"
        "allowed-tools: Read Bash(git log:*)\nsee-also: https://example.com/a#b\n"
        "{{effort_frontmatter}}tools: Read\n---\n", encoding="utf-8")
    configure.TEMPLATE_DIR = root
    try:
        got = configure.find_unsafe_frontmatter_values()
    finally:
        configure.TEMPLATE_DIR = real
assert sorted(got) == [("templates/mod/agent.md", "description"),
                       ("templates/mod/agent.md", "model"),
                       ("templates/mod/bad/SKILL.md", "description")], got
print("PASS: no shipped frontmatter value breaks YAML, and planted ones are caught")
EOF
