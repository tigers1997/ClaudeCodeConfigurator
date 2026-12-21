#!/usr/bin/env bash
# Scaffolding with the discipline-skills module installs all 7 skill dirs
# at .claude/skills/ + the bootstrap hook at .claude/hooks/ + the LICENSE
# attribution + the SessionStart hook registration in settings.json.
set -euo pipefail

tmp=$(mktemp -d)
trap "rm -rf $tmp" EXIT

# solo-experienced persona includes discipline-skills by default.
python3 configure.py --persona solo-experienced --yes --dir "$tmp" >/dev/null

# 7 skill dirs each with SKILL.md
for skill in brainstorming writing-plans executing-plans verification-before-completion using-git-worktrees subagent-driven-development finishing-a-development-branch; do
    [ -f "$tmp/.claude/skills/$skill/SKILL.md" ] \
        || { echo "FAIL: missing $tmp/.claude/skills/$skill/SKILL.md"; exit 1; }
done

# LICENSE attribution
[ -f "$tmp/.claude/skills/_LICENSE-discipline-skills.md" ] \
    || { echo "FAIL: missing LICENSE attribution"; exit 1; }
grep -q "Jesse Vincent" "$tmp/.claude/skills/_LICENSE-discipline-skills.md" \
    || { echo "FAIL: LICENSE missing upstream copyright"; exit 1; }

# Bootstrap hook
[ -f "$tmp/.claude/hooks/sessionstart-discipline.sh" ] \
    || { echo "FAIL: missing bootstrap hook"; exit 1; }
[ -x "$tmp/.claude/hooks/sessionstart-discipline.sh" ] \
    || { echo "FAIL: bootstrap hook not executable"; exit 1; }

# SessionStart hook wired in settings.json
jq -e '.hooks.SessionStart[] | .hooks[] | select(.command | contains("sessionstart-discipline.sh"))' \
    "$tmp/.claude/settings.json" >/dev/null \
    || { echo "FAIL: bootstrap hook not registered in settings.json"; exit 1; }

# Supporting prompt files for skills that have them
[ -f "$tmp/.claude/skills/brainstorming/builder-check-prompt.md" ] \
    || { echo "FAIL: missing brainstorming/builder-check-prompt.md"; exit 1; }
for sub in implementer-prompt.md task-reviewer-prompt.md re-review-prompt.md; do
    [ -f "$tmp/.claude/skills/subagent-driven-development/$sub" ] \
        || { echo "FAIL: missing subagent-driven-development/$sub"; exit 1; }
done

# v7.0.1 moved SDD's later sections into references/, read from disk at the
# step that needs them, so SKILL.md stays under the compaction cut-off.
for ref in batching branch-guard cannot-verify final-review fix-loop handling-reports preflight resuming; do
    [ -f "$tmp/.claude/skills/subagent-driven-development/references/$ref.md" ] \
        || { echo "FAIL: missing subagent-driven-development/references/$ref.md"; exit 1; }
done

# v6.0.0 added bash scripts (no .sh extension) used by SDD's file-handoff flow;
# v6.0.3 added sdd-workspace, v7.0.2 sdd-repo, and v6.4.1 executing-plans'
# task-start / task-done (which call SDD's scripts by relative path).
# All must ship executable so the controller can invoke them directly.
for script in subagent-driven-development/scripts/review-package \
              subagent-driven-development/scripts/task-brief \
              subagent-driven-development/scripts/sdd-workspace \
              subagent-driven-development/scripts/sdd-repo \
              executing-plans/scripts/task-start \
              executing-plans/scripts/task-done; do
    [ -f "$tmp/.claude/skills/$script" ] \
        || { echo "FAIL: missing $script"; exit 1; }
    [ -x "$tmp/.claude/skills/$script" ] \
        || { echo "FAIL: $script not executable"; exit 1; }
done

echo "PASS: scaffold installs all skills, hook, LICENSE, and settings registration"
