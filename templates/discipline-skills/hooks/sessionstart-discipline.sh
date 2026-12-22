#!/usr/bin/env bash
# cc-configure discipline-skills SessionStart bootstrap.
# Injects a short priming message that names the seven shipped discipline
# skills and tells the model to invoke them via the Skill tool. Their
# descriptions are already in the skill listing, so it does not repeat them.
# It runs on startup, /clear and compaction (the matcher in config_schema.py),
# so every line here is paid again after each compaction.
#
# Skip rule: if the upstream `superpowers` plugin is installed, its own
# SessionStart hook already does heavier priming — skip to avoid duplicate
# instructions.
#
# Failure discipline: never break session start. Any unexpected condition
# (missing tool, unreadable file) → exit 0 silently.
set -uo pipefail

# Suppress when the upstream superpowers plugin is also installed (any
# marketplace), since its own SessionStart hook handles priming. Glob covers
# the official marketplace, obra/superpowers-marketplace, and any future
# distribution path under ~/.claude/plugins/cache/<marketplace>/superpowers.
shopt -s nullglob
for d in "${HOME:-/nonexistent}/.claude/plugins/cache"/*/superpowers; do
    if [ -d "$d" ]; then
        shopt -u nullglob
        exit 0
    fi
done
shopt -u nullglob

# Bootstrap text (Claude Code injects this verbatim into the session).
read -r -d '' BOOTSTRAP <<'BOOTSTRAP_EOF' || true
# Discipline skills installed

Seven discipline skills are in this session's skill listing: brainstorming, writing-plans, executing-plans, subagent-driven-development, using-git-worktrees, verification-before-completion, finishing-a-development-branch. When one's description matches the task, invoke it with the Skill tool before the substantive response. Process skills (brainstorming, writing-plans, executing-plans, verification-before-completion) come before implementation skills (subagent-driven-development, using-git-worktrees, finishing-a-development-branch).
BOOTSTRAP_EOF

# JSON-escape using bash parameter substitution (single C-level pass per op).
escape_for_json() {
    local s="$1"
    s="${s//\\/\\\\}"
    s="${s//\"/\\\"}"
    s="${s//$'\n'/\\n}"
    s="${s//$'\r'/\\r}"
    s="${s//$'\t'/\\t}"
    printf '%s' "$s"
}

BOOTSTRAP_ESCAPED=$(escape_for_json "$BOOTSTRAP")

# Emit the platform-appropriate JSON.
# Claude Code reads hookSpecificOutput.additionalContext.
# Cursor reads additional_context (snake_case).
# Copilot CLI + SDK reads additionalContext (top-level).
if [ -n "${CURSOR_PLUGIN_ROOT:-}" ]; then
    printf '{\n  "additional_context": "%s"\n}\n' "$BOOTSTRAP_ESCAPED"
elif [ -n "${CLAUDE_PROJECT_DIR:-}" ] && [ -z "${COPILOT_CLI:-}" ]; then
    printf '{\n  "hookSpecificOutput": {\n    "hookEventName": "SessionStart",\n    "additionalContext": "%s"\n  }\n}\n' "$BOOTSTRAP_ESCAPED"
else
    printf '{\n  "additionalContext": "%s"\n}\n' "$BOOTSTRAP_ESCAPED"
fi

exit 0
