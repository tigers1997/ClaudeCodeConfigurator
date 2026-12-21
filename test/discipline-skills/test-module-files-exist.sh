#!/usr/bin/env bash
# All files declared in the discipline-skills module's paths list exist
# on disk. Catches drift between config_schema.py and the templates dir.
set -euo pipefail

paths=(
    "templates/discipline-skills/LICENSE"
    "templates/discipline-skills/brainstorming/SKILL.md"
    "templates/discipline-skills/brainstorming/builder-check-prompt.md"
    "templates/discipline-skills/writing-plans/SKILL.md"
    "templates/discipline-skills/executing-plans/SKILL.md"
    "templates/discipline-skills/executing-plans/scripts/task-start"
    "templates/discipline-skills/executing-plans/scripts/task-done"
    "templates/discipline-skills/verification-before-completion/SKILL.md"
    "templates/discipline-skills/using-git-worktrees/SKILL.md"
    "templates/discipline-skills/subagent-driven-development/SKILL.md"
    "templates/discipline-skills/subagent-driven-development/implementer-prompt.md"
    "templates/discipline-skills/subagent-driven-development/task-reviewer-prompt.md"
    "templates/discipline-skills/subagent-driven-development/re-review-prompt.md"
    "templates/discipline-skills/subagent-driven-development/references/batching.md"
    "templates/discipline-skills/subagent-driven-development/references/branch-guard.md"
    "templates/discipline-skills/subagent-driven-development/references/cannot-verify.md"
    "templates/discipline-skills/subagent-driven-development/references/final-review.md"
    "templates/discipline-skills/subagent-driven-development/references/fix-loop.md"
    "templates/discipline-skills/subagent-driven-development/references/handling-reports.md"
    "templates/discipline-skills/subagent-driven-development/references/preflight.md"
    "templates/discipline-skills/subagent-driven-development/references/resuming.md"
    "templates/discipline-skills/subagent-driven-development/scripts/review-package"
    "templates/discipline-skills/subagent-driven-development/scripts/task-brief"
    "templates/discipline-skills/subagent-driven-development/scripts/sdd-workspace"
    "templates/discipline-skills/subagent-driven-development/scripts/sdd-repo"
    "templates/discipline-skills/finishing-a-development-branch/SKILL.md"
    "templates/discipline-skills/hooks/sessionstart-discipline.sh"
)

missing=0
for p in "${paths[@]}"; do
    if [ ! -f "$p" ]; then
        echo "FAIL: missing $p"
        missing=$((missing + 1))
    fi
done

[ "$missing" -eq 0 ] || exit 1

# Also assert the schema's paths list matches this test's expected list exactly.
schema_count=$(python3 -c "
import config_schema
for m in config_schema.MODULES:
    if m['id'] == 'discipline-skills':
        print(len(m['paths']))
        break
")
[ "$schema_count" = "${#paths[@]}" ] || {
    echo "FAIL: schema declares $schema_count paths, test expects ${#paths[@]}"
    exit 1
}

echo "PASS: all ${#paths[@]} discipline-skills files exist + schema count matches"
