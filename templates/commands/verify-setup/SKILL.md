---
name: verify-setup
description: Audit the current .claude/ configuration against best practices — CLAUDE.md size, rule-file scoping, MCP overhead, schema URL drift, orphan local settings, scaffold-vs-git bootstrap hygiene. Complement to /check-context (which covers token cost); this covers the shape of the setup itself.
disable-model-invocation: true
{{effort_frontmatter}}allowed-tools: Read Grep Glob Bash(wc:*) Bash(jq:*) Bash(test:*) Bash(cat:*) Bash(grep:*) Bash(find:*) Bash(git:*)
---

# Verify the Claude Code setup

Audit the current project's `.claude/` directory. Produce a checklist report. Do **not** write fixes without asking — surface findings and let the user decide.

## Checks

### 1. CLAUDE.md size
- Read `CLAUDE.md` (repo root). Count lines. If its first line is `@AGENTS.md` (the `agents-md` module's bridge), count `AGENTS.md` too: the import loads it at every session start, so the cap applies to both files together.
- `≤ 200` → ✓ within soft cap
- `201–300` → ⚠ over soft cap; recommend moving path-specific content to `.claude/rules/*.md`
- `> 300` → ✗ significantly bloated; suggest specific section candidates to split off

### 2. Path-scoped rules
- `ls .claude/rules/*.md` (if directory exists).
- Each file needs `paths:` frontmatter; without it the rule is always loaded. Flag `paths: "**"` too — that belongs in `CLAUDE.md`.
- If `.claude/rules/` is empty but `CLAUDE.md > 150 lines`, recommend introducing path-scoped rules.

### 3. Settings schema URL
- Read `.claude/settings.json`. Parse as JSON.
- `$schema` must equal `https://json.schemastore.org/claude-code-settings.json`.
- Any other value or a missing key → ✗; a file that doesn't parse as JSON → ✗ fatal (settings ignored entirely).

### 4. MCP overhead + drift

**Count check (always runs):**
- If `.mcp.json` exists, count entries under `mcpServers` that aren't `//`-prefixed.
- `0–1` → ✓ | `2–3` → info | `4+` → ⚠ (recommend per-task profiles via `./claude-ctx`).
- Also report whether per-task `.mcp.<profile>.json` files exist.

**Drift check (runs only if `.claude/.cc-manifest.json` exists):**
- Parse `manifest_version`. If ≠ `1` → `[ - ] Drift: manifest v{N}, this skill is v1; skipping drift narrative` and fall back to count-only.
- Compute `added = current ∖ baseline` and `removed = baseline ∖ current`.
- Both empty → `[ ✓ ] Drift: 0 changes since baseline ({written_at}).`
- Otherwise → `[ ⚠ ] Drift: {N} changes since baseline ({written_at}).` Then for each added server, emit a sub-block (see below). For each removed server, one sub-bullet (name only — removals don't undermine efficiency).

**For each ADDED server, the sub-block covers:**

1. **What it is** — name + purpose inferred from `command + args` ("unknown" if unclear).
2. **Cost class** — qualitative session-start token + latency impact.
3. **Supply-chain nudge** — for a registry package (`npx [-y] <pkg>[@<ver>]` → npm, `uvx <pkg>[@<ver>]` → PyPI; skip local paths), **recommend vetting it with the Sonatype MCP tools (`getComponentVersion`, `getLatestComponentVersion`, `getRecommendedComponentVersions`) before keeping it**, and flag `@latest` / unpinned versions.
4. **Profile fit** — task-specific servers (build tool, UI-only, research-only) belong in `.mcp.<profile>.json`, not the always-loaded `.mcp.json`.

**Plan of attack:** accept the new baseline with `cc-configure --retrofit`, or remove the added entries from `.mcp.json`; vet new servers with Sonatype first.

**Edge cases:** no manifest and no `.mcp.json` → `[ - ] Drift: no baseline, no MCPs`; manifest but no `.mcp.json` → removals only; `.mcp.json` but no manifest → `[ ⚠ ] Drift: no baseline recorded (project predates drift monitor) — run cc-configure --retrofit to establish baseline.`

### 4b. Stack drift

**Runs only if** `manifest_version ≥ 2` and `stack_manifests` field is present in the manifest.

- Parse `stack_manifests` → baseline set.
- Probe repo root for the 7 known filenames (`package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`, `Gemfile`, `pom.xml`, `build.gradle`) → current set.
- Both equal → `[ ✓ ] Stack drift: 0 changes since baseline ({written_at}).`
- Otherwise → `[ ⚠ ] Stack drift: {N} changes since baseline.` Then one line per change, e.g. `+ pyproject.toml` → "Python added; re-run cc-configure for its patterns (uv, pytest, ruff)", `- package.json` → "Node removed; Stop-hook checks that use pnpm/npm/yarn now skip silently — re-run cc-configure".

**Plan of attack:** accept the new baseline with `cc-configure --retrofit`, or restore / remove the manifest.

### 4c. Command alignment

**Runs only if** `check_commands` field is present in the manifest (i.e., v2+ manifest).

- For each `{kind: binary}` entry, look up the expected manifest via the same `manifest_for()` table that `stop-run-checks.sh` uses (pnpm/npm/yarn/bun → `package.json`, uv/poetry/pip → `pyproject.toml`, cargo → `Cargo.toml`, go → `go.mod`, bundle/gem → `Gemfile`, mvn → `pom.xml`, gradle → `build.gradle`). Binaries outside this map (tsc, pytest, ruff, eslint, …) have no guard and are skipped silently.
- **Pre-bootstrap skip:** if the expected manifest was not in the baseline `stack_manifests` either, skip — the stack isn't bootstrapped yet (typical right after `cc-configure` on an empty dir), as in `stop-run-checks.sh`'s manifest-missing rule.
- All commands have backing → `[ ✓ ] Command alignment: configured tools match current stack.`
- Mismatches → `[ ⚠ ] Command alignment: {N} configured checks have no stack backing.` Per mismatch list: `{kind}: {binary} needs {expected manifest}, but it's not present.` Suggest a replacement based on whichever stack manifest IS present (e.g., if `pyproject.toml` is present and `pnpm test` was configured, suggest `uv run pytest` / `pytest`).

**Plan of attack:** re-run cc-configure to pick stack-appropriate commands, or edit `.claude-config.json` and re-run `cc-configure --retrofit`.

### 5. Hook weight
- Read `.claude/settings.json`, walk `hooks.PreToolUse`, `hooks.PostToolUse`, `hooks.PostToolUseFailure`.
- Flag a command whose first token's basename is `uv`, `python`, `python3`, `node`, `poetry`, `npm`, `npx`, `pnpm`, `bun`, `deno`, `ruby`, `java` or `go`: an interpreter on a per-tool event adds hundreds of ms per call.

### 6. Local settings discipline
- If `.claude/settings.local.json` exists, confirm it's covered by `.gitignore`.
- `.claude-config.json` tracked by git → ⚠ (safe to commit, but it clutters diffs).

### 7. Orphan primitives
- A skill's `agent:` naming an agent that is neither built in (`Plan`, `Explore`, `general-purpose`) nor in `.claude/agents/` or `~/.claude/agents/` → broken reference.
- `.claude/skills/*/SKILL.md` without `name:` or `description:` frontmatter → invalid.

### 8. Repo URL placeholder
- Read `CLAUDE.md`. Find the `**Repo:**` line.
- Value starts with `[TODO:` (placeholder never filled in) or equals the pre-v2.4 default `git@github.com:user/repo.git` → ⚠; edit the line.
- Anything else, or the line is absent → ✓.

### 9. Claude Code gitignore block
- Read `.gitignore` at repo root.
- The sentinel `# --- Claude Code ---` must be present: the block under it keeps `settings.local.json`, `.claude/logs/`, transient state and `.claude-config.json` out of commits.
- Missing sentinel, or no `.gitignore` → ⚠ (recommend `cc-configure --retrofit` to re-append, or restore manually from `templates/core/.gitignore.append`).

### 10. Nested `.git/` discipline
- `find . -mindepth 2 -maxdepth 4 -type d -name .git` to locate vendored / wrapper / cloned-upstream repos inside this project.
- Each match's parent directory must be in `.gitignore` (else `git status` treats it as a submodule or untracked tree) → ⚠ with the path; suggest adding it above the `# --- Claude Code ---` block.
- None present → `[ - ]` skipped.

### 11. Scaffold committed
- Only if `.git/` exists at repo root (else `[ - ]` skipped — covered by `[ NEXT STEPS ]` at scaffold time).
- `git ls-files --error-unmatch CLAUDE.md .claude/settings.json` — both files must be tracked.
- Either untracked → ⚠ (the scaffold was never committed; collaborators will not see it). Tracked → ✓.

### 12. Discipline-skills duplication

- Skip unless `.claude/skills/_LICENSE-discipline-skills.md` exists (the configurator's `discipline-skills` module is installed).
- Upstream plugin installed if `ls -d ~/.claude/plugins/cache/*/superpowers 2>/dev/null` matches (any marketplace name).
- **Neither installed:** `[ - ] Discipline skills: module not installed`.
- **Only the configurator's module:** `[ ✓ ] Discipline skills: configurator's curated 7 (no upstream overlap).`
- **Only upstream superpowers:** `[ - ] Discipline skills: upstream superpowers plugin in use (configurator's module not installed).`
- **Both installed:** `[ ⚠ ] Discipline skills: BOTH installed — your /skills menu has 7 forked skills + 14 upstream skills with the same names. The configurator's SessionStart bootstrap auto-suppresses, but skill invocations may resolve to either copy depending on namespace.` Suggest: pick one — either `cc-configure --retrofit` without `discipline-skills` to drop the fork, or `/plugin uninstall superpowers` to drop the upstream.

### 13. Superseded `/review` skill

- Skip unless BOTH `.claude/skills/review/SKILL.md` and `.claude/skills/review-branch/SKILL.md` exist.
- Older scaffolds shipped the skill as `review`; since Claude Code 2.1.223 `/review` is the bundled `/code-review`'s alias, and the leftover project skill hides it. The configurator never deletes files it wrote, so an upgraded project keeps both.
- **Both present:** `[ ⚠ ] Superseded skill: .claude/skills/review/ is left over from an older scaffold and shadows the bundled /review (alias of /code-review). The replacement is .claude/skills/review-branch/. Delete the old directory: rm -rf .claude/skills/review`
- **Only `review-branch/`:** `[ ✓ ] Skills: no superseded /review shadow.`
- Neither, or only `review/` (project predates the rename and hasn't been re-scaffolded) → `[ - ]` skipped.

### 14. Starting mode pinned

- Read `.claude/settings.json` → `permissions.defaultMode`.
- Since Claude Code 2.1.284 a session with no configured mode starts in auto mode, which routes edits through `sed` and heredocs that the scaffold's Write/Edit hooks never see. The safety module's discipline profile writes `"default"` here.
- `default`, `acceptEdits` or `plan` → `[ ✓ ] Starting mode: <value> (pinned in .claude/settings.json)`.
- `auto` or `bypassPermissions` → `[ ✗ ] Starting mode: <value> is ignored from project and local settings (since 2.1.257) — sessions start in Claude Code's built-in default instead; set it in ~/.claude/settings.json or use default / acceptEdits / plan here.`
- Absent → `[ ⚠ ] Starting mode: none pinned — sessions start in auto mode on Claude Code ≥ 2.1.284; re-run cc-configure (safety.discipline) or add permissions.defaultMode: "default".`
- When pinned, add one line: VS Code ignores a project's starting mode and uses `claudeCode.initialPermissionMode` (user settings) or `~/.claude/settings.json`.

### 15. Discipline env vars

- Skip (`[ - ]`) unless the safety module is installed (`.claude/hooks/block-dangerous-bash.sh` exists) and `.claude-config.json` does not set `module_flags.safety.discipline` to `false`.
- Read `.claude/settings.json` → `env`. Expect `CLAUDE_CODE_FORK_SUBAGENT` = `"0"` (fork mode off, so Claude waits for `code-reviewer` in the turn) and `CLAUDE_CODE_ENABLE_TODO_TOOLS` = `"1"` (task tools back on the 5-generation models).
- Both present → `[ ✓ ] Discipline env: fork mode off, task tools on`.
- Either missing → `[ ⚠ ] Discipline env: <name> missing from settings.env → re-run cc-configure, or add it by hand`. If Claude Code's env-vars reference now lists either as user/managed-only (project `env` lost `TMPDIR`, `OTEL_*` and others in 2026), say so and point at `~/.claude/settings.json`.

### 16. Account skill sync

- Since Claude Code 2.1.275, claude.ai account skills sync into terminal sessions (`~/.claude/skills/synced/`) and share the per-turn skill listing (1% of the context window); on overflow Claude Code drops descriptions, the text project skills trigger on.
- `ls ~/.claude/skills/synced/` empty or absent → `[ ✓ ] Account skill sync: no account skills in the listing`.
- Non-empty, and `syncClaudeAiSkills: false` is set in `~/.claude/settings.json` or `.claude/settings.local.json` → `[ ✓ ] Account skill sync: off (N synced copies will be trashed at next start)`.
- Non-empty and sync still on → `[ ⚠ ] Account skill sync: N synced skills share the listing with this project's skills → set syncClaudeAiSkills: false (and syncClaudeAiPlugins: false) in ~/.claude/settings.json or .claude/settings.local.json`. Both keys are honored from user, local or managed scope only — never suggest the committed `.claude/settings.json`.

### 17. Machine lock (user scope)

- Three locks only a machine-level file can hold: the background updater, auto mode via Shift+Tab, and the auto-mode classifier in plan mode. Read `~/.claude/settings.json` (`%USERPROFILE%\.claude\settings.json` on Windows), one line per lock. Managed settings can carry the same keys; if `claude doctor` already reports auto-updates disabled, say where from instead of warning.
- `env.DISABLE_AUTOUPDATER` = `"1"` (or `env.DISABLE_UPDATES` = `"1"`) → `[ ✓ ] Auto-updates: off (DISABLE_AUTOUPDATER in ~/.claude/settings.json)`. Otherwise → `[ ⚠ ] Auto-updates: on — Claude Code updates itself off the designed-for version; add env.DISABLE_AUTOUPDATER: "1" to ~/.claude/settings.json, confirm with claude doctor`. The old `autoUpdates` key in `~/.claude.json` does not count.
- `disableAutoMode` = `"disable"` (top level or under `permissions`) → `[ ✓ ] Auto mode: removed from the Shift+Tab cycle`. Otherwise → `[ ⚠ ] Auto mode: one Shift+Tab away — set disableAutoMode: "disable" in ~/.claude/settings.json (or discipline_strict in the project)`.
- `useAutoModeDuringPlan` = `false` → `[ ✓ ] Plan mode: prompts for shell commands`. Otherwise → `[ ⚠ ] Plan mode: the auto-mode classifier approves shell commands silently — set useAutoModeDuringPlan: false in ~/.claude/settings.json or .claude/settings.local.json` (user, local or managed scope only; never the committed `.claude/settings.json`).
- File absent → the three ⚠ lines, each starting `no ~/.claude/settings.json —`. Full setup: docs/11 § Once per machine.

### 18. Cross-harness instructions

- Skip (`[ - ]`) unless `AGENTS.md` exists at the repo root.
- Claude Code reads `AGENTS.md` only when no `CLAUDE.md` exists (2.1.277+), so a repo that shares instructions with other harnesses needs a `CLAUDE.md` whose first line is `@AGENTS.md`. Read `CLAUDE.md`:
  - A line that is exactly `@AGENTS.md` → `[ ✓ ] AGENTS.md bridge: CLAUDE.md imports AGENTS.md`.
  - `CLAUDE.md` absent → `[ ✓ ] AGENTS.md only: Claude Code falls back to it because there is no CLAUDE.md`.
  - `CLAUDE.md` present without that line → `[ ⚠ ] AGENTS.md bridge: CLAUDE.md does not import AGENTS.md, so Claude Code never reads it → add @AGENTS.md as the first line of CLAUDE.md once duplicated facts are merged`.
- Codex concatenates `AGENTS.md` files from the repo root down to the working directory and silently truncates the chain at 32768 bytes (`project_doc_max_bytes`). Size the root file with `wc -c AGENTS.md`: over 32768 → `[ ✗ ] AGENTS.md budget: N bytes; Codex drops the rest of the chain at 32768 → trim, or move directory-specific detail into nested AGENTS.md files`; over 24576 → `[ ⚠ ] AGENTS.md budget: N bytes, under 8 KiB left for nested files`; otherwise `[ ✓ ] AGENTS.md budget: N of 32768 bytes`.
- `GEMINI.md` exists → it must contain a line `@./AGENTS.md`, or `.gemini/settings.json` must list `AGENTS.md` under `context.fileName`; otherwise `[ ⚠ ] Gemini CLI: GEMINI.md does not import AGENTS.md, and Gemini CLI reads GEMINI.md, not AGENTS.md, by default`. Otherwise `[ ✓ ] Gemini CLI: reads AGENTS.md`.

### 19. Codex setup (user scope)

- Skip (`[ - ]`) unless `docs/codex-setup.md` or `.claude/skills/cross-review/SKILL.md` exists. Codex reads its providers and profiles from `$CODEX_HOME` (default `~/.codex`; `%USERPROFILE%\.codex` on Windows), which a repository cannot set, so this check reads the user-level files.
- Read `~/.codex/config.toml` (`Grep` for a line starting `[profiles.` or `profile =`). Since Codex 0.134.0, `--profile` no longer reads those: it errors while they remain. Found → `[ ✗ ] Codex profiles: ~/.codex/config.toml still uses the removed [profiles.*] form → move each profile to ~/.codex/<name>.config.toml with top-level keys (docs/codex-setup.md § 3)`.
- `~/.codex/review.config.toml` exists → `[ ✓ ] Codex review profile: ~/.codex/review.config.toml`. Absent → `[ ⚠ ] Codex review profile: none, so /cross-review uses your default Codex model → create ~/.codex/review.config.toml (docs/codex-setup.md § 3)`. Codex accepts a profile name with no file, so a typo in the file name looks like success.
- `.github/workflows/holdout-review.yml` exists → add one line `[ - ] Holdout review workflow: needs the CODEX_API_KEY secret (and on Azure CODEX_RESPONSES_ENDPOINT, a secret in a public repository, and the CODEX_REVIEW_MODEL variable); this check cannot see repository secrets`.

## Output format

```
PROJECT /absolute/path/here

[ ✓ ] CLAUDE.md: 130 lines (soft cap 200)
[ ⚠ ] Path-scoped rules: none found, CLAUDE.md is 180 lines → consider splitting frontend/backend/tests rules
[ ✓ ] Settings schema: https://json.schemastore.org/claude-code-settings.json
[ ⚠ ] MCP: 4 servers loaded globally — consider per-task profiles (./claude-ctx research, etc.)
[ ✓ ] Stack drift: 0 changes since baseline (2026-05-21T00:00:00Z)
[ ⚠ ] Command alignment: 1 configured check has no stack backing — test (pnpm needs package.json)
[ ⚠ ] Repo URL: still the [TODO:] placeholder — fill in CLAUDE.md line 11
[ ⚠ ] Gitignore block: `# --- Claude Code ---` sentinel missing → run `cc-configure --retrofit`
[ ⚠ ] Scaffold committed: .claude/settings.json untracked → `git add .claude/ && git commit`
[ ✓ ] Starting mode: default (pinned in .claude/settings.json)
[ ⚠ ] Account skill sync: 31 synced skills share the listing with this project's skills → set syncClaudeAiSkills: false in ~/.claude/settings.json
[ ✓ ] Auto-updates: off (DISABLE_AUTOUPDATER in ~/.claude/settings.json)
[ ⚠ ] Auto mode: one Shift+Tab away — set disableAutoMode: "disable" in ~/.claude/settings.json
[ ✓ ] AGENTS.md bridge: CLAUDE.md imports AGENTS.md
[ ⚠ ] Codex review profile: none, so /cross-review uses your default Codex model

Suggested next actions:
1. Extract frontend-specific rules from CLAUDE.md (lines 45–78) into .claude/rules/frontend.md with paths: "src/frontend/**"
2. Create .mcp.research.json + .mcp.frontend.json profiles; use ./claude-ctx for scoped sessions.
3. Edit CLAUDE.md line 11 to replace [TODO:] with the real repo URL.
4. Add disableAutoMode: "disable" to ~/.claude/settings.json (docs/11 § Once per machine).
```

Each row: `[ ✓ | ⚠ | ✗ | - ]`, the check name, the finding in one line, in check order. A check that defines several rows (e.g. 17) reports each; the example shows a subset.

## When to skip a check

- Unless a check says otherwise: a missing dir whose contents it reads → `[ - ]` with a one-line reason; a missing file it is about → `[ ✗ ]` only if required (`.claude/settings.json`), else `[ - ]`.

Don't pad the report with commentary. Every line either reports a finding or proposes a concrete action. If everything is clean, say so in one sentence and stop.
