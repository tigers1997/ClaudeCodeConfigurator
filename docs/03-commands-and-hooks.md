# Slash commands & lifecycle hooks

These are the two automation primitives. Commands are *invoked*; hooks are *triggered*. Know which is which.

## Slash commands (a.k.a. skills)

As of 2026, custom slash commands are merged into the skills system. Both work: `.claude/commands/<name>.md` (legacy) and `.claude/skills/<name>/SKILL.md` (preferred). Same frontmatter, same behavior. Skills win when both exist.

### Anatomy

```markdown
---
name: review
description: Code-review the current branch against main
argument-hint: "[optional focus]"
allowed-tools: Read Grep Glob Bash(git diff:*)
context: fork
agent: code-reviewer
---

# Review

Focus: $ARGUMENTS

...instructions Claude follows...
```

Frontmatter fields worth knowing:
- `description` — when Claude should auto-offer the skill (plus what the user sees with `/`).
- `argument-hint` — autocomplete hint.
- `allowed-tools` — tools usable without per-call approval while the skill runs.
- `context: fork` — run the skill in a forked subagent (own context window). Great for expensive skills that would bloat the main conversation.
- `agent:` — which subagent type when forking (e.g., `Explore`, `Plan`, or one of your own).
- `paths` — glob(s) that auto-activate the skill (model-invoked only).
- `model` / `effort` — override per-skill.

### Argument substitution

- `$ARGUMENTS` — the whole string.
- `$0`, `$1` … — indexed args, shell-quoted (`/foo "a b" c` → `$0="a b"`, `$1="c"`).
- `$name` — named args defined in the `arguments` frontmatter field.
- `${CLAUDE_SKILL_DIR}`, `${CLAUDE_SESSION_ID}` — always available.

### Inline bash with `!`

Inline: `` !`git diff --staged` `` — runs at skill-expansion time, output replaces the placeholder before Claude sees the prompt. Multi-line: fenced block ```` ```! ````.

Great for injecting live repo state into the prompt. The `/review-branch` and `/commit` skills in the template library use this.

### Starter kit

- `/plan` — forces a structured plan before edits. Shadows Claude Code's built-in `/plan` (the plan-mode shortcut) — a project skill wins by name; Shift+Tab still enters plan mode.
- `/review-branch` — code review against main via the `code-reviewer` agent. Named `review-branch`, not `review`, on purpose: CC 2.1.223 made `/review` the alias of the bundled `/code-review`, and a project skill of that name wins it (verified on 2.1.241), which would hide Claude Code's multi-agent reviewer behind this simpler one. Both are available now — `/code-review` for the deep pass, `/review-branch` for the quick one.
- `/commit` — Conventional Commits from staged diff.
- `/ship` — full pre-push gauntlet.
- `/sync-docs` — update `CLAUDE.md` / rules from recent work.

Each is in `templates/commands/<name>/SKILL.md`.

## Hooks

Hooks are scripts that run on Claude Code lifecycle events. They're deterministic — they don't depend on the model's judgment. That's the whole point: use hooks for things that must always happen.

### The event surface

Claude Code fires 31 documented events (`code.claude.com/docs/en/hooks`). The ones that matter most day-to-day:

| Event | When it fires | Common use |
|---|---|---|
| `SessionStart` | Session starts; `matcher` filters on the source: `startup`, `resume`, `clear`, `compact`, `fork` (2.1.214+ — forks used to report `resume`) | Inject current git status, prune logs |
| `UserPromptSubmit` | User presses Enter | Log prompts, reject disallowed patterns |
| `PreToolUse` | Before any tool call | Block dangerous bash, scan for secrets |
| `PostToolUse` | After a tool call succeeds | Format files, run fast checks |
| `Stop` | Claude finishes responding | Run tests/lint, summarize |
| `PreCompact` | Before context compression | Snapshot session state to disk |
| `SessionEnd` | Session terminates | Flush logs, send a summary |
| `InstructionsLoaded` | When CLAUDE.md loads | Debug which files are in context |
| `WorktreeCreate` | Before worktree creation | Abort if conditions wrong (only event where nonzero exit code blocks) |
| `DirectoryAdded` | After `/add-dir` registers another working directory (2.1.219+) | Re-run drift/stack checks for the new tree |

### Handler types

- `command` — shell command. JSON on stdin, decisions via exit code + stdout. The workhorse.
- `http` — POST to a URL. Use when your hook needs to call an external service.
- `prompt` — single-turn LLM evaluation. Expensive; use sparingly.
- `agent` — spawn a subagent. Experimental.

### Exit-code contract

- `0` = success. Stdout may or may not inject context (depends on event).
- `2` = **block**. Stderr is shown to Claude as an error. Stops the action.
- Any other non-zero = non-blocking error. Transcript shows the error; execution continues. A policy hook must `exit 2` — the hooks reference says so in bold, and the microbit enforcer exited 1 until the fix of 2026-10, so `/freeze` and `/guard` were advisory for every release before it.
- `onFailure: "block"` (CC 2.1.295+) turns the third case into a block for that hook: a hook that cannot start (missing script or interpreter), times out, exits with a code other than 0 or 2, or prints JSON that fails validation refuses the action. The shipped `PreToolUse` guards — `block-dangerous-bash`, `scan-secrets`, `microbit-enforcer` — carry it; the package-availability gate and the `PostToolUse` formatters stay fail-open on purpose, and the field has no effect on `Stop`. On Windows without Git Bash, 2.1.299+ already treats any exit other than 0 or 2 from a `PreToolUse` hook as a block, `onFailure` or not.

**Exception**: on `WorktreeCreate`, any non-zero aborts.

### Decision JSON (preferred over raw exit codes)

For fine-grained control on `PreToolUse`:

```json
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "deny",
    "permissionDecisionReason": "Blocked: rm -rf pattern"
  }
}
```

Values for `permissionDecision`: `allow`, `deny`, `ask`, `defer`. Precedence across hooks: **deny > defer > ask > allow**.

On `Stop`/`SubagentStop`, two payload surfaces matter for the shipped hooks:

- **Input** (stdin JSON) includes `background_tasks` and `session_crons` arrays on Claude Code 2.1.145+ — they distinguish "session is done" from "session is paused waiting for background work". `stop-run-checks.sh` skips its pass while `background_tasks` is non-empty and runs at the real stop instead.
- **Output** can return `hookSpecificOutput.additionalContext` — feedback injected for Claude's next turn without being labeled a hook error (officially supported on Claude Code 2.1.163+). On `Stop` that field always **continues the turn**: it rides the same loop protections as `decision: "block"` (the `stop_hook_active` input and the 8-consecutive-continuation cap, which resets whenever Claude calls a tool), so a Stop hook that emits it on success starts an idle turn on every stop. `stop-run-checks.sh` therefore emits it only for a failing check, and only on a first stop; when `stop_hook_active` is `true` (this stop ends a turn a Stop hook already continued) a still-red run goes out as a top-level `systemMessage` instead, which the user sees and which ends the turn. An all-clear run emits nothing.

Hooks have no controlling terminal (`/dev/tty` is unavailable), so a hook that wants to ring a bell or fire a desktop notification returns the escape sequence in the JSON `terminalSequence` field instead (Claude Code 2.1.141+; allowlisted to OSC `0`/`1`/`2`/`9`/`99`/`777` + BEL). `slop-scan.sh` uses an OSC 9 notification this way; set `SLOP_SCAN_PING=0` in the settings `env` block to silence it.

### Starter hooks

From `templates/`:

- **safety** — `block-dangerous-bash.sh`, `scan-secrets.sh` (both PreToolUse).
- **git-workflow** — `format-on-write.sh` (PostToolUse), `stop-run-checks.sh` (Stop).
- **token-efficiency** — `pre-compact-snapshot.sh` (PreCompact).

### Wiring in settings.json

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "shell": "bash",
            "command": "\"$CLAUDE_PROJECT_DIR\"/.claude/hooks/block-dangerous-bash.sh",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

The `$CLAUDE_PROJECT_DIR` env var is always set to the project root — use it instead of relative paths. Quote it for Windows compatibility.

### Matcher semantics (changed in 2026)

- Matchers are exact-match sets separated by `|`. Hyphenated names (`code-reviewer`, `mcp__brave-search`) exact-match since 2.1.195; before that they were unanchored regexes (`code-reviewer` also fired for `senior-code-reviewer` — anchor as `^code-reviewer$` on older versions).
- Comma-separated matchers (`"Bash,PowerShell"`) work since 2.1.191; on earlier versions they silently never fired. The shipped templates use `|`.
- A hook `if:` condition with a single-segment directory pattern (`Edit(src/**)`) matches only `<cwd>/src` since 2.1.214; write `Edit(**/src/**)` for any depth. `deny`/`ask` permission rules keep their any-depth match.

### Defaults and caps

- Default timeouts: 600s command, 30s prompt, 60s agent. Shipped: 10 s on the three `PreToolUse` guards (the microbit enforcer was 5 s; under `onFailure: "block"` a timeout is a block, and a cold Git Bash start under antivirus can take longer), 30 s formatter, 120 s Stop hook, 15 s PreCompact. A retrofit raises a timeout that still holds the shipped 5 s and backfills `onFailure`; a timeout you tuned stays.
- Injected context (additionalContext, systemMessage, stdout) capped at 10,000 chars.
- Multiple hooks per event run in parallel. Identical commands are deduplicated.
- `disableAllHooks: true` in user settings (`~/.claude/settings.json`) turns off a project's hooks, the shipped guards included, since CC 2.1.353: it wins over the project's `.claude/settings.json`, though not over `.claude/settings.local.json`. Before 2.1.353 the project file won.
- `shell`: every shipped command hook declares `"shell": "bash"` (CC 2.1.81+; the key is in the settings schema). Without it, a Windows session with no Git Bash defaults hooks to PowerShell and the `.sh` entrypoint dies on a parser error; with it, Claude Code resolves Git for Windows directly and prompts to install it when missing. To drop the bash dependency entirely, scaffold with `--hook-shell powershell`: the six hooks that ship a `.ps1` sibling install as PowerShell and get `"shell": "powershell"` on their own entries, while the rest stay bash. Two Windows details the generated command handles, both found by running it on a stock box:

- Windows ships execution policy `Restricted`, so naming a `.ps1` directly fails with *"running scripts is disabled on this system"*. The command spawns PowerShell with `-ExecutionPolicy Bypass`, which applies only to that child process — it doesn't change machine policy. Prefer `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and simplify the command if you'd rather not pay the extra process on `PreToolUse`.
- A wrapping `powershell -Command` collapses any non-zero child exit to `1`, which would turn a `PreToolUse` **block** (exit 2) into a mere non-blocking error. The command ends with `; exit $LASTEXITCODE` to preserve it.
- `--hook-shell powershell` needs Claude Code **2.1.309 or later**: before it, a hook run in PowerShell did not block on exit 2 and a `"shell": "powershell"` guard let the call through when Git for Windows was missing, so the safety hooks looked installed and enforced nothing. The preflight prints its own warning on an older build. Since 2.1.299 a hook with no `shell` fails closed without Git Bash.

### Debugging hooks

- `/hooks` shows what's registered and where it came from (User/Project/Local/Plugin).
- Use the `InstructionsLoaded` hook to log what's in context.
- Write to a file in your hook as well as stdout during development — the transcript only shows the first line of stderr on non-blocking errors.

## When to use which

| Need | Tool |
|---|---|
| A reusable prompt you invoke by name | Slash command / skill |
| A deterministic check that must always happen | Hook |
| A prompt that runs isolated from main context | Skill with `context: fork` |
| A deterministic check that depends on model output | PostToolUse hook + targeted diff parsing |
| A multi-turn specialist | Subagent (see next doc) |
