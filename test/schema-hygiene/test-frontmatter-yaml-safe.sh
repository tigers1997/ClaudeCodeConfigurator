#!/usr/bin/env bash
# No shipped free-text frontmatter value is one YAML cannot read as written.
# An unquoted value with `: ` in it is a second mapping indicator, so the block
# fails to parse; ` #` starts a comment, so the rest of the value is dropped; a
# value that starts with `#` is read as empty. A trimmed /plan-eng-review
# description (`... implementation: hidden assumptions`) did the first.
# --check runs find_unsafe_frontmatter_values(); this pins that it is clean on
# the templates, fires on planted values (continuation lines and
# {{placeholders}} included), and leaves quoted values and typed keys alone.
set -euo pipefail

python3 - <<'EOF'
import pathlib, sys, tempfile
sys.path.insert(0, '.')
import configure

assert configure.find_unsafe_frontmatter_values() == [], configure.find_unsafe_frontmatter_values()

real = configure.TEMPLATE_DIR
with tempfile.TemporaryDirectory() as d:
    root = pathlib.Path(d)
    def put(rel, fm):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("---\n" + fm + "---\nbody\n", encoding="utf-8")
    put("mod/colon/SKILL.md", "name: colon\ndescription: Review a plan: hidden assumptions\n")
    put("mod/hash.md", "name: hash\ndescription: Runs check #12 for you\n")
    put("mod/empty.md", "name: empty\ndescription: # release checks\n")
    put("mod/cont/SKILL.md", "name: cont\ndescription: first line\n  second: line\nmodel: opus\n")
    put("mod/slot/SKILL.md", "name: slot\ndescription: Review {{project_name}}: identify risks\n")
    put("mod/good/SKILL.md",
        "name: good\ndescription: \"Quoted: fine # too\"\nargument-hint: <file> [--fast]\n"
        "paths: [\"src/**\"]\nallowed-tools: Read Bash(git log:*)\nmodel: `opus`\n"
        "disable-model-invocation: true # user-run only\n{{effort_frontmatter}}tools: Read\n")
    put("mod/plain.md", "name: plain\ndescription: See https://example.com/a#b, then\n  wrap onto a second line.\n")
    configure.TEMPLATE_DIR = root
    try:
        got = configure.find_unsafe_frontmatter_values()
    finally:
        configure.TEMPLATE_DIR = real
assert sorted(got) == [("templates/mod/colon/SKILL.md", "description"),
                       ("templates/mod/cont/SKILL.md", "description"),
                       ("templates/mod/empty.md", "description"),
                       ("templates/mod/hash.md", "description"),
                       ("templates/mod/slot/SKILL.md", "description")], got
print("PASS: no shipped frontmatter value breaks YAML, and planted ones are caught")
EOF
