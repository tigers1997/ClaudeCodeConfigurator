#!/usr/bin/env bash
# Context budget of the small-team persona scaffold (the most skills of the
# personas, without --harness options): what every turn pays before any work
# starts. docs/06 sets the targets — CLAUDE.md under 200 lines, no subagent
# description over ~50 words — and the scaffold's own CLAUDE.md rule keeps
# skill + subagent descriptions under ~500 words together. The discipline
# SessionStart bootstrap (paid again after every compaction) is capped too, so
# none of these can creep up unnoticed. User-run commands carry
# `disable-model-invocation: true`, which keeps their descriptions out of the
# model's skill listing (a live run on Claude Code 2.1.310 listed none of them
# as invocable) and closes the /unfreeze route to Claude lifting a freeze.
# Raise a ceiling only together with docs/06 and a CHANGELOG line saying why.
set -euo pipefail

target=$(mktemp -d)
trap 'rm -rf "$target"' EXIT
python3 configure.py --persona small-team --yes --dir "$target" >/dev/null

# CURSOR_PLUGIN_ROOT / COPILOT_CLI switch the hook to another JSON shape; clear them.
ctx=$(HOME="$target" CLAUDE_PROJECT_DIR="$target" CURSOR_PLUGIN_ROOT= COPILOT_CLI= \
      bash "$target/.claude/hooks/sessionstart-discipline.sh" </dev/null)

python3 - "$target" "$ctx" <<'EOF'
import json, pathlib, re, sys
root = pathlib.Path(sys.argv[1])

def frontmatter(p):
    m = re.match(r"---\n(.*?)\n---\n", p.read_text(encoding="utf-8"), re.S)
    return m.group(1) if m else ""

def words(fm):
    # The description line plus every indented continuation line, so plain,
    # quoted and block-scalar values (`>`, `|-`, `>2`, `> # note`) are all
    # counted in full; an indented `#` line after a plain value is a YAML
    # comment, not text. A missing description fails.
    lines = fm.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"description:(.*)$", line)
        if not m:
            continue
        value = m.group(1).strip()
        block = bool(re.fullmatch(r"[>|][0-9+-]*\s*(#.*)?", value))
        if block:
            value = ""
        for cont in lines[i + 1:]:
            if cont.strip() and cont[:1] not in (" ", "\t"):
                break
            if not block and cont.strip().startswith("#"):
                continue
            value += " " + cont
        return len(value.split())
    raise AssertionError("no description: line in frontmatter")

for sample, expected in [("description: a b c\nmodel: x", 3),
                         ("description: >2\n   one two\n   three\nmodel: x", 3),
                         ("description: a b\n  c d\ntools: x", 4),
                         ("description: | # note\n  one\n\n  two\n", 2),
                         ("description: a b\n  # a comment, not text\ntools: x", 2)]:
    assert words(sample) == expected, (sample, words(sample))

USER_RUN = {"retrofit", "verify-setup", "freeze", "unfreeze", "guard", "careful",
            "sync-docs", "check-context", "session-retro"}
MAX_CLAUDE_MD_LINES = 200
MAX_AGENT_DESC_WORDS = 50
MAX_TOTAL_DESC_WORDS = 500
MAX_BOOTSTRAP_CHARS = 800

lines = len((root / "CLAUDE.md").read_text(encoding="utf-8").splitlines())
assert lines < MAX_CLAUDE_MD_LINES, f"CLAUDE.md is {lines} lines (target < {MAX_CLAUDE_MD_LINES})"

skills = {p.parent.name: frontmatter(p) for p in (root / ".claude/skills").glob("*/SKILL.md")}
hidden = {n for n, fm in skills.items() if re.search(r"^disable-model-invocation:\s*true\s*$", fm, re.M)}
assert USER_RUN <= set(skills), sorted(USER_RUN - set(skills))
assert hidden == USER_RUN, f"hidden {sorted(hidden)} != user-run {sorted(USER_RUN)}"
listed = sum(words(fm) for n, fm in skills.items() if n not in hidden)

agents = sorted((root / ".claude/agents").glob("*.md"))
agent_words = 0
for a in agents:
    w = words(frontmatter(a))
    assert w <= MAX_AGENT_DESC_WORDS, f"agent {a.stem} description is {w} words (cap {MAX_AGENT_DESC_WORDS})"
    agent_words += w
total = listed + agent_words
assert total <= MAX_TOTAL_DESC_WORDS, (f"skill + agent descriptions total {total} words "
                                       f"({listed} + {agent_words}; cap {MAX_TOTAL_DESC_WORDS})")

boot = json.loads(sys.argv[2])["hookSpecificOutput"]["additionalContext"]
assert len(boot) <= MAX_BOOTSTRAP_CHARS, f"discipline bootstrap is {len(boot)} chars (cap {MAX_BOOTSTRAP_CHARS})"

print(f"PASS: context budget — CLAUDE.md {lines} lines; {len(skills) - len(hidden)} model-invocable "
      f"skills and {len(agents)} agents, {total} description words ({listed} + {agent_words}); "
      f"{len(hidden)} user-run skills hidden; bootstrap {len(boot)} chars")
EOF
