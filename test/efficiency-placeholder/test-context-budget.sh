#!/usr/bin/env bash
# Context budget of the small-team persona scaffold (the most skills of the
# personas, without --harness options): what every turn
# pays before any work starts. docs/06 sets the targets — CLAUDE.md under 200
# lines, no subagent description over ~50 words — and the skill listing is
# capped here so it cannot creep up unnoticed. User-run commands carry
# `disable-model-invocation: true`, which keeps their descriptions out of the
# model's skill listing (a live run on Claude Code 2.1.310 listed none of them
# as invocable) and closes the /unfreeze route to Claude lifting a freeze.
# Raise a ceiling only together with docs/06 and a CHANGELOG line saying why.
set -euo pipefail

target=$(mktemp -d)
trap 'rm -rf "$target"' EXIT
python3 configure.py --persona small-team --yes --dir "$target" >/dev/null

python3 - "$target" <<'EOF'
import pathlib, re, sys
root = pathlib.Path(sys.argv[1])

def frontmatter(p):
    m = re.match(r"---\n(.*?)\n---\n", p.read_text(encoding="utf-8"), re.S)
    return m.group(1) if m else ""

def words(fm):
    # A plain one-line value, or a block scalar (`>`, `|`, `>-` ...) whose
    # indented continuation lines are counted too. A missing description fails.
    lines = fm.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"description:\s*(.*)$", line)
        if not m:
            continue
        value = m.group(1).strip()
        if re.fullmatch(r"[>|][+-]?", value):
            body = []
            for cont in lines[i + 1:]:
                if cont[:1] not in (" ", "\t") and cont.strip():
                    break
                body.append(cont)
            value = " ".join(body)
        return len(value.split())
    raise AssertionError("no description: line in frontmatter")

USER_RUN = {"retrofit", "verify-setup", "freeze", "unfreeze", "guard", "careful",
            "sync-docs", "check-context", "session-retro"}
MAX_CLAUDE_MD_LINES = 200
MAX_AGENT_DESC_WORDS = 50
MAX_SKILL_DESC_WORDS = 450

lines = len((root / "CLAUDE.md").read_text(encoding="utf-8").splitlines())
assert lines < MAX_CLAUDE_MD_LINES, f"CLAUDE.md is {lines} lines (target < {MAX_CLAUDE_MD_LINES})"

skills = {p.parent.name: frontmatter(p) for p in (root / ".claude/skills").glob("*/SKILL.md")}
hidden = {n for n, fm in skills.items() if re.search(r"^disable-model-invocation:\s*true\s*$", fm, re.M)}
assert USER_RUN <= set(skills), sorted(USER_RUN - set(skills))
assert hidden == USER_RUN, f"hidden {sorted(hidden)} != user-run {sorted(USER_RUN)}"
listed = sum(words(fm) for n, fm in skills.items() if n not in hidden)
assert listed <= MAX_SKILL_DESC_WORDS, f"model-invocable skill descriptions total {listed} words (cap {MAX_SKILL_DESC_WORDS})"

for a in (root / ".claude/agents").glob("*.md"):
    w = words(frontmatter(a))
    assert w <= MAX_AGENT_DESC_WORDS, f"agent {a.stem} description is {w} words (cap {MAX_AGENT_DESC_WORDS})"

print(f"PASS: context budget — CLAUDE.md {lines} lines; {len(skills) - len(hidden)} model-invocable "
      f"skills, {listed} description words; {len(hidden)} user-run skills hidden")
EOF
