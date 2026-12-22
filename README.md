# ClaudeCodeConfigurator

[![check](https://github.com/tigers1997/ClaudeCodeConfigurator/actions/workflows/check.yml/badge.svg)](https://github.com/tigers1997/ClaudeCodeConfigurator/actions/workflows/check.yml)

Headless CLI that generates Claude Code project scaffolding — `CLAUDE.md`, `.claude/settings.json`, hooks, subagents, skills, per-task MCP profiles, optional GitHub Action — from an interactive intake form. Built for a single developer working in a git-enabled workflow on Linux, macOS, or WSL.

## Requirements

**For running `cc-configure`:**
- **Python 3.8+** — stdlib only, no pip dependencies
- **git** — used by the installer and (later) by generated hooks / statusline
- **bash** — the shipped hook scripts and `./claude-ctx` wrapper all use `#!/usr/bin/env bash`
- **curl** — only for the one-shot install command
- **Claude Code 2.1.304–2.1.354** — the templates are designed for **2.1.354** (frozen at 2.1.310 on 2026-10-26, moved to 2.1.354 on 2026-12-21 for the 5.6 models; `CLAUDE_CODE_COMPAT` in `config_schema.py`), and nothing they rely on fails silently from 2.1.304 up; `--hook-shell powershell` needs 2.1.309. The configurator runs a preflight check and prints a `[ VERSION WARNINGS ]` block below the minimum (project skills vanish after compaction before 2.1.304, Windows hooks fail open without Git Bash before 2.1.299, the guards' `onFailure` is ignored before 2.1.295) and one informational line above 2.1.354: newer releases are expected to work, and the project no longer tracks Claude Code release by release — file an issue naming your version if something misbehaves. The settings keys the configurator writes actively validate against the published SchemaStore schema (last synced to 2.1.220), with one deliberate exception: the guards' hook `onFailure` (2.1.295) is not in that schema yet, so an editor validating `settings.json` against its `$schema` flags it until SchemaStore syncs; other newer keys ship only as comment stubs in `settings.local.json.example`. Each release states its compat range in `CHANGELOG.md`.

**Generated projects need, depending on which modules you enable:**
- **`ui`** — `python3` + `git` (used by `statusline.sh` and the last-prompt variant)
- **`git-workflow`** — whichever formatters/checkers you've selected: typically `prettier`, `ruff`, `gofmt`, `rustfmt`, `tsc`, or `eslint`. The format-on-write hook auto-detects which to invoke based on file extension; missing tools fail silently for that file type. The Stop hook additionally needs **`jq` *or* `python3`** to hand its check report to Claude — it prefers jq, falls back to python3, and says so on stderr if neither is installed rather than dropping the report.
- **`safety`** — standard POSIX tools (`grep`, `tr`, etc.). The package-availability gate also uses **`jq`**, and bounds each probe with `timeout` (GNU coreutils) or `gtimeout` where present — without a timeout binary the probe simply runs unbounded, and without `jq` the gate stands down rather than guessing.
- **`token-efficiency-pro`** — standard POSIX tools (`awk`, `tail`, `wc`)
- **`mcp`** — `npx` (Node) or `uvx` (Python) depending on which MCP servers you enable; `./claude-ctx` wrapper needs `bash` and the `claude` CLI on PATH
- **`codex-cli`** — the `codex` CLI on PATH for `/cross-review` (`npm install -g @openai/codex`; `docs/codex-setup.md` covers install, provider and pinning), plus `bash` and `git` for its script. The optional PR workflow needs a `CODEX_API_KEY` repository secret and GitHub-hosted Ubuntu runners.
- **`stack-microsoft-data`** — for `scripts/validate.sh`, each tier needs its own tool and is skipped when the tool is absent: the **.NET 10 SDK** (the TMDL parse, and `pac` as the pinned local tool via `dotnet tool restore`), **Node 20+** (the PBIR validator, fetched at a pinned version by `npx`), and `uv` (the Python tier). `--strict`, which the generated CI workflow uses, turns a skipped tier into a failure.

## Platform support

| Platform | Status |
| --- | --- |
| **Linux** (Debian/Ubuntu/Arch/Fedora/…) | Primary target. Everything works out of the box. |
| **macOS** (12+) | Works, and exercised in CI (`portability (macos-latest)`). Bash 3.2 from the system is sufficient — no shipped script uses a bash 4+ construct. GNU `timeout` isn't present by default, so the `safety` package-availability gate runs its probes unbounded unless you have coreutils (`brew install coreutils` gives `gtimeout`, which the hook also accepts). |
| **Windows** | Claude Code 2.1.120+ runs natively on Windows — when Git Bash is absent, Claude Code falls back to PowerShell as its shell tool. The `.sh` hook scripts this project ships still need a bash interpreter, so every shipped hook entry declares `"shell": "bash"` (honored by Claude Code 2.1.81+): with Git for Windows installed the hooks run under Git Bash even when Claude Code's own shell tool fell back to PowerShell, and without it Claude Code prompts to install Git Bash instead of failing silently (and since 2.1.299 a guard hook with no Git Bash fails closed rather than letting the call through). For a Windows machine with no Git Bash at all, `--hook-shell powershell` installs PowerShell variants of the six core hooks (`block-dangerous-bash`, `scan-secrets`, `format-on-write`, `stop-run-checks`, `pre-compact-snapshot`, `microbit-enforcer`) and sets `"shell": "powershell"` on just those entries — the rest stay bash, since they're Linux/macOS-shaped anyway (apt/brew probing, jq-driven drift diffing). That path needs Claude Code 2.1.309 or later: before it, a hook run in PowerShell did not block on exit 2, and the preflight warns on an older build. WSL remains the option that gets you everything. The template directory uses `dot-claude/` (rewritten to `.claude/` at install) so the templates browse and sync cleanly on filesystems and tools that special-case dotfiles. Scaffolding from Windows is exercised in CI (`portability (windows-latest)`): generated files are written with LF on every platform and the scaffold appends a `.gitattributes` block pinning it, so a Windows-authored `.claude/` still runs on a teammate's Linux/macOS checkout. Git can't carry the executable bit the same way — after your first `git add`, run `git update-index --chmod=+x claude-ctx` (the generated `CLAUDE.md` says so too). |

## Install

One-shot:

```bash
curl -sL https://raw.githubusercontent.com/tigers1997/ClaudeCodeConfigurator/main/install.sh | bash
```

Manual:

```bash
git clone https://github.com/tigers1997/ClaudeCodeConfigurator.git ~/.cc-configurator
ln -sf ~/.cc-configurator/configure.py ~/.local/bin/cc-configure
chmod +x ~/.cc-configurator/configure.py
# ensure ~/.local/bin is on $PATH
```

Then do the one-time machine setup in [`docs/11-getting-started.md` § Once per machine](docs/11-getting-started.md#once-per-machine): background updates off, auto mode out of the Shift+Tab cycle, plan mode prompting, the VS Code extension pinned. That is the half of the discipline profile a repository cannot pin.

## Use

> First time? See [`docs/11-getting-started.md`](docs/11-getting-started.md) for the two end-to-end walkthroughs (brand-new project with `superpowers` brainstorming first, or existing-project retrofit with `/retrofit`).

From any project directory:

```bash
cc-configure                               # quick mode (6 questions)
cc-configure --detailed                    # full 55-field intake (v1 behavior)
cc-configure --persona solo-newer --yes    # one-shot for newer coders
cc-configure --persona small-team --yes    # one-shot, team kit
cc-configure --persona small-team --yes --harness gemini   # also serve Gemini CLI via a shared AGENTS.md
cc-configure --persona small-team --yes --harness codex --codex-ci   # Codex as cross-vendor reviewer + PR workflow
cc-configure --persona small-team --yes --stack microsoft-data   # Fabric / Power BI / Power Platform: validators, rules, SPEC.md
cc-configure --yes                         # reuse existing .claude-config.json
cc-configure --dry-run                     # preview without writing
cc-configure --whats-new                   # what a re-run would pick up (reads .claude/.cc-manifest.json)
cc-configure --help                        # full flags
```

Quick mode asks **six questions**: persona, project name, stack preset, other AI harnesses (picking Codex adds one follow-up: the PR review workflow), repo URL, license. The persona pre-picks modules + flags + sensible defaults; documentation fields default to bracketed `[TODO: ...]` placeholders the user fills in later.

### Personas

| Persona | Pre-picks |
|---|---|
| `solo-newer` | `core / safety / git-workflow / token-efficiency (basic) / commands (curated) / mcp (context7)`; documentation fields default to `[TODO:]` placeholders; "Solo on main, squash-merge" branch strategy |
| `solo-experienced` | + `token-efficiency (pro) / commands (rigorous) / ui` (today's de-facto default; `rigorous` adds `/investigate` + `/plan-eng-review` on top of the `full` skill set) |
| `small-team` | `solo-experienced` + `multi-agent / github-actions`; trunk-based default |
| `library-author` | `core / safety / git-workflow / commands (full) / github-actions`; MIT default |
| `custom` | nothing pre-picked; lands in `--detailed` |

All non-`custom` personas pre-set `safety.slop_scan = true` (warn-mode PostToolUse hook flagging filler / marketing / hedging / em-dash patterns) and `safety.discipline = true` (the flag's own default too, so a bare `--modules core,safety` scaffold gets it): the committed `settings.json` pins Manual as the starting mode, turns fork mode off and turns the task-tracking tools back on, which is the session shape Claude Code had before auto mode became its default in 2.1.284. See [`docs/05`](docs/05-safety-permissions.md#starting-mode-the-classifier-and-the-discipline-profile).

Answers persist to `.claude-config.json` in the project; re-runs with `--yes` reuse them. Existing v1 `.claude-config.json` files (no `persona` field) load unchanged and behave as `persona: custom`.

### Legacy flag compatibility

`--preset balanced|aggressive|relaxed` and the legacy module names (`commands-core`, `agents`, `lockdown`, `token-efficiency-pro`) continue to work. Each emits a line in a new `[ DEPRECATED ]` block showing the v3.0 migration. Slated for removal in v3.0.

**Retrofit safety (Tier 2, since v1.2.0).** When you run `cc-configure` against a project that already has Claude Code state, the default behavior is **non-destructive**:

- **Structured assets** (`.claude/settings.json`, `.mcp.json`) are **deep-merged**. Your customizations win on collisions; the configurator's additions layer on top. Output: a `[ MERGED ]` block summarizes per-file what was preserved vs added.
- **`CLAUDE.md`** follows `--claude-md` (default `append`):
  - `append` — merge our value-add sections (`## Working with Claude`, `## Claude Code behavior rules`, `## Token efficiency rules`) into your existing CLAUDE.md, preserving everything else verbatim. Idempotent on re-runs (won't double-append).
  - `skip` — your version untouched; ours staged at `.claude-retrofit/incoming/CLAUDE.md`.
  - `overwrite` — your version replaced, original backed up to `*.bak-<ts>`.
- **Files that already match this version** are left alone in every mode, `--force` included: no rewrite, no backup, no staged copy. `[ UNCHANGED ]` counts them, so running the same version twice changes only the saved answers and the manifest. A script counts as matching only with LF line endings and its execute bit, because without them it does not run.
- **Other file-based assets** (skills, agents, rules, hooks) that differ follow `--on-collision` (default `skip`):
  - `skip` — your version stays untouched; ours is staged at `.claude-retrofit/incoming/<original-path>` for manual review.
  - `rename` — both coexist: your `review/` stays put, ours installs as `review-cc/`.
  - `overwrite` — your file is replaced, original backed up to `*.bak-<ts>`.
- A `[ COLLISIONS ]` block lists what happened, and `.claude-retrofit/REPORT.md` records the full set with diff coordinates.
- `--force` is a kill-switch: skip the merge AND the collision strategy entirely; just overwrite every existing file that differs, with `.bak-<ts>` backups (the pre-Tier-2 behavior).
- **Pristine + version-controlled?** If your `.claude/` is unmodified configurator output committed to git, `--on-collision overwrite --no-backup` is the cleaner upgrade — `git diff` is your review, `git checkout` your undo, and there's no `.claude-retrofit/` staging tree or `.bak-*` litter (both now gitignored anyway). The structured-asset deep-merge still runs, so settings survive. Stick with the default `skip` whenever `.claude/` may hold uncommitted local edits.
- `--dry-run` shows the full would-be-written list (`+` for net-new, `~` for merged) without writing anything.

**Resolving staged conflicts.** Two paths after a retrofit run:

- **Manual** — diff each pair from `.claude-retrofit/REPORT.md` and decide per file. Section examples + the bigger triage discipline ("what belongs in CLAUDE.md vs. elsewhere") are in [`docs/09-retrofit-guide.md`](docs/09-retrofit-guide.md).
- **Guided** — run `/retrofit` in a Claude Code session. The skill walks the report one entry at a time, shows the diff, offers five choices per entry (Keep / Replace / Merge / Rename / Skip), and applies your decision with backups. Ships in `commands-core` so it's available right after the scaffold completes. It fetches nothing: to bring in a newer version, run `git -C ~/.cc-configurator pull`, then `cc-configure` in the project, then `/retrofit`.


## Stack presets

The Tech-stack section leads with a **stack preset** picker. Selecting one prefills downstream defaults — package manager, test runner, formatter, typechecker, build tool, and the entire Commands cheatsheet — *before* those fields are prompted.

| Preset | Stack |
| --- | --- |
| `Node + TypeScript (pnpm)` | TS 5 / Node 20 / Next.js 15 / pnpm / vitest / tsc / prettier |
| `Node + JavaScript (npm)` | JS / Node 20 / Express / npm / vitest / prettier |
| `Python (uv)` | Python 3.12 / FastAPI / uv / pytest / ruff / mypy |
| `Python (poetry)` | Python 3.12 / FastAPI / poetry / pytest / black / mypy |
| `Python (pip + venv)` | Python 3.12 / FastAPI / pip / pytest / black / mypy |
| `Go` | Go 1.22 / stdlib net/http / `go mod` / `go test` / gofmt / `go vet` |
| `Rust` | Rust 1.82 / axum / cargo / rustfmt / clippy |
| `Microsoft data & BI (Fabric / Power BI / Power Platform)` | A stack **type**, not just a language: DAX / Power Query M / Power Fx / PySpark, with its own validators, rules, `SPEC.md` and review checklist. Also turns on the `stack-microsoft-data` module (below). See [`docs/13`](docs/13-stack-types.md). |
| `Custom / keep current` | No-op — leave every downstream field as shown |

Picking `Python (uv)` flips `cmd_test` from `pnpm test` to `uv run pytest`, etc. Override individual fields after the preset if needed. `--stack <slug>` (`node-ts`, `python-uv`, `go`, `microsoft-data`, ...) picks one non-interactively and answers quick mode's third question.

## Modules

There are 16 modules; legacy IDs (`commands-core`, `agents`, `token-efficiency-pro`, `lockdown`) still translate to their post-v1.6.0 homes.

| Module | What it installs |
| --- | --- |
| **core** (required) | `CLAUDE.md` populated from your answers, `.claude/settings.json`, `.gitignore` additions. `CLAUDE.md` includes a "Working with Claude" collaboration section (task classification / slot-machine / commit-as-you-go / self-sufficient loops / spec-driven restart). |
| **safety** | PreToolUse hooks (block dangerous bash + scan Write/Edit for secrets + gate `apt\|brew\|dnf\|yum\|pacman\|apk install` for packages not in any configured repo, with structured denial listing available siblings + detected installed version); `permissions.disableBypassPermissionsMode: "disable"` hard-blocks `--dangerously-skip-permissions`. Sub-flags: `lockdown` (sets `DISABLE_UPDATES=1` — blocks autoupdates AND manual `claude update`; for air-gapped / enterprise environments); `slop_scan` (PostToolUse hook on Write/Edit/NotebookEdit flagging filler / marketing-voice / hedging / em-dash patterns; `slop_scan_action=warn\|block`, `slop_scan_density` and `slop_scan_imports` opt-in); `discipline` (default on: writes `permissions.defaultMode: "default"`, `CLAUDE_CODE_FORK_SUBAGENT=0` and `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` so sessions start in Manual mode with the file-tool hooks in the loop, reviewer subagents returning inside the turn, and a visible task list; `discipline_mode=default\|acceptEdits\|inspect`, `discipline_strict` adds `disableAutoMode: "disable"`). All non-`custom` personas pre-set `slop_scan=true` action=warn and `discipline=true`. |
| **git-workflow** | PostToolUse formatter on Write/Edit, Stop hook running typecheck / lint / tests. |
| **token-efficiency** | Path-scoped `.claude/rules/` starters + PreCompact snapshot hook. `tier` flag: `basic` (default) ships discipline rules + snapshot only; `pro` adds bash-output truncation hook + always-loaded discipline rules. |
| **commands** | Slash commands + agents + microbits. `subset` flag (linear ordering: `curated ⊂ full ⊂ rigorous`): **`curated`** = 3 essential skills (`/plan`, `/commit`, `/verify-setup`) + the `code-reviewer` agent. **`full`** (default) = 9 workflow skills (adds `/review-branch`, `/ship`, `/sync-docs`, `/check-context`, `/session-retro`, `/retrofit`) + 4 agents (`code-reviewer`, `test-runner`, `doc-writer`, `security-auditor`) + 4 discipline microbits (`/freeze`, `/unfreeze`, `/guard`, `/careful`) + the `microbit-enforcer.sh` PreToolUse hook. **`rigorous`** = `full` + `/investigate` + `/plan-eng-review`, the rigor skills that embed `templates/commands/_patterns/` cross-cutting blocks (confidence gate, independent verification, no-fix-without-investigation, AI-slop detection). **Naming note:** a project skill wins its name against Claude Code's built-ins (verified on CC 2.1.241). `/review-branch` is deliberately *not* called `review`, because CC 2.1.223 made `/review` the alias of the bundled `/code-review` and taking that name would hide Claude Code's multi-agent reviewer. `/plan` does still shadow the built-in plan-mode shortcut — plan mode remains reachable with Shift+Tab, so this is a name clash rather than a lost capability; rename the skill if you'd rather keep the shortcut. The `security-auditor` frontmatter wires Sonatype's dependency-management MCP (`https://mcp.guide.sonatype.com/mcp`) scoped to that agent — active only when it runs, so ~0 baseline context cost. Set `SONATYPE_TOKEN` env var to enable ([generate a token](https://guide.sonatype.com/settings/tokens)). |
| **mcp** | `.mcp.json` generated from selected servers, plus **per-task profiles** (`.mcp.research.json`, `.mcp.frontend.json`, `.mcp.minimal.json`) and an executable `./claude-ctx` wrapper that launches Claude with `--mcp-config <profile> --strict-mcp-config`. Since tool search defers MCP schemas by default, profiles are about **which servers connect** — startup time, auth prompts, blast radius — not about reclaiming context: measured on CC 2.1.245, four servers × 12 tools cost **+696 tokens deferred vs +14,328 eagerly loaded** (`alwaysLoad: true`). See [`docs/04`](docs/04-subagents-mcp-orchestration.md#what-mcp-actually-costs). |
| **multi-agent** | Path-scoped `multi-agent-guardrails.md` (5-scenario "when not to parallel" list plus the runtime caps to design around), `/merge-worktrees` skill, `/infinite` skill, `parallel-generator` subagent. `/infinite` is scoped to its one good case — N variants of a single spec into disjoint slots; Claude Code's own dynamic workflows are the better tool for staged or merge-heavy fan-out, and the skill says so up front. |
| **github-actions** | `.github/workflows/claude.yml` pinned to `anthropics/claude-code-action@v1`. Triggers on `@claude` mentions in issues, PR comments, and PR reviews. |
| **ui** | Custom status line (project \| branch \| model \| ctx% \| OS+tool-version chip like `deb13 · pg17 · node20 · py3.13`; optionally effort + thinking indicators when 2.1.119+ is running), `statusline-last-prompt.sh` variant, and a "plan" output style. Sub-flag: `no_version_chip` omits the chip (sets `CC_STATUSLINE_NO_VERSION_CHIP=1`) for narrow terminals or privacy. |
| **recommend-plugins** | Drops `docs/recommended-plugins.md` — a stack-aware list of official Claude Code plugins worth considering (always-recommended set + stack-specific picks computed from your form answers). Reference doc; refreshes on every `cc-configure` run. See [`docs/10-plugin-ecosystem.md`](docs/10-plugin-ecosystem.md) for how plugins relate to the configurator. |
| **experiments-memory** | Opt-in only. Lazy-loaded `memory/experiments/CLAUDE.md` defines a 5-section format (hypothesis/setup/result/conclusion/follow-ups) for logging experiments. Zero context cost until Claude reads files in that folder. |
| **agents-md** | Opt-in (`--harness agents-md`, or quick-mode question 4). Serves other agent tools from one shared file: `AGENTS.md` holds the harness-neutral project memory (commands, style, testing, **Agent roles**, **Code Review Rules**) that Codex CLI, Cursor, Copilot's agent, Zed, Windsurf, Amp, Aider and others read directly, and `CLAUDE.md` becomes a bridge whose first line is `@AGENTS.md` plus the Claude Code specifics. Claude Code reads `AGENTS.md` only when no `CLAUDE.md` exists, so the import is what shares it. A Claude-only scaffold is unchanged. `--check` fails if the two templates drift from `core/CLAUDE.md` or `AGENTS.md` renders over 20 KiB (Codex truncates its AGENTS.md chain at 32 KiB). See [`docs/12-multi-harness.md`](docs/12-multi-harness.md). |
| **gemini-cli** | Opt-in (`--harness gemini`; depends on `agents-md`). A `GEMINI.md` that imports `AGENTS.md`, because Gemini CLI reads `GEMINI.md` by default and `AGENTS.md` only when `context.fileName` lists it. |
| **codex-cli** | Opt-in (`--harness codex`; depends on `agents-md`). Pairs Claude Code with OpenAI's Codex CLI as an **independent reviewer** from another model family. Writes `docs/codex-setup.md` (the user-level `~/.codex` config for OpenAI or Azure/Microsoft Foundry, `review` and `bulk` profile files, a smoke test, version pinning, known caveats). A repository cannot set a Codex provider, so no `.codex/config.toml` is shipped. Flag **`cross_review`** (default on) adds `/cross-review`: a script runs `codex exec --sandbox read-only --ephemeral` over the branch diff and Claude re-checks each finding against the code; Codex calls are `ask` rules because repository content leaves the machine. Flag **`holdout_ci`** (`--codex-ci`, default off) adds `.github/workflows/holdout-review.yml` on `openai/codex-action`, SHA-pinned, read-only, same-repo PRs only, review rules read from the base commit, one advisory comment updated in place; needs a `CODEX_API_KEY` secret (`docs/holdout-review.md` lists what it does and does not protect against). Model names (`codex_review_model`, `codex_bulk_model`) are form fields: on Azure `model` is your deployment name. |
| **stack-microsoft-data** | Turned on by the `Microsoft data & BI` stack preset (`--stack microsoft-data`; depends on `agents-md`), for a repository that *is* Microsoft Fabric / Power BI / Power Platform source. `scripts/validate.sh` validates offline in tiers: `models` (TMDL structure, parsed by Microsoft's own `TmdlSerializer` on the .NET 10 SDK), `report` (PBIR schema, through Microsoft's validator at a pinned version), `solution` (`pac solution pack`, whose exit-0 "components are not defined" message is treated as the failure it is), `repo` (`.platform` identity: a copied item that keeps its `logicalId` fails, as do tracked Power BI cache files; hardcoded environment coordinates warn: Dataverse, workspace, tenant and XMLA URLs) and `python`. A tier whose tool is missing prints `SKIP`, one that ran and found a problem prints `FAIL`, `--changed` keeps the Stop hook quiet and fast, and `--strict` makes a skip fail. **It does not validate DAX or M**, and the generated `docs/microsoft-data-stack.md` says so. Also writes four path-scoped rules (TMDL, PBIR, Fabric items, Power Platform), `SPEC.md` (the contract that Fabric, the model, the reports and Power Platform share), `ruff.toml` and `.prettierignore` so the format hook leaves Fabric and solution sources alone, a settings patch (validators allowed; `pac`, `fab`, `az` ask; deletes denied), review rules spliced into `AGENTS.md`, and Microsoft MCP toggles (Learn on; Azure, Fabric and Power BI Modeling opt-in, pinned, read-only where the server has the flag). Flag **`ci_validate`** (default on) adds `.github/workflows/validate.yml`: read-only, SHA-pinned, `validate.sh --strict` on pull requests. Added to an existing repository, it warns when your `ruff.toml`, `.prettierignore` or `.config/dotnet-tools.json` lacks the lines the stack needs, and when its `ruff.toml` would shadow `[tool.ruff]` in `pyproject.toml`. See [`docs/13`](docs/13-stack-types.md). |

## Token-efficiency presets

The legacy `--preset` flag (slated for removal in v3.0 — use `--persona` instead) maps to one of three bundles:

- **Balanced** (recommended): discipline rules on, bash cap 80 lines, sonnet default.
- **Aggressive**: strict caps (40 lines), haiku-first subagents, `effort: low` stamped directly into `/check-context`, `/verify-setup`, `/sync-docs`, `/session-retro` frontmatter.
- **Relaxed**: most rules off — correctness over cost.

Individual toggles can be overridden after picking a preset. Personas (the v2.x replacement) bundle these defaults together with module / form-value picks; see [Personas](#personas).

## Preflight checks

Before scaffolding, `cc-configure` runs five non-blocking checks and prints a warning block for each that fires:

- **`[ VERSION WARNINGS ]`** — compares `claude --version` against the declared `CLAUDE_CODE_COMPAT` range. Warns below min, informs above tested-up-to.
- **`[ SCHEMA WARNINGS ]`** — verifies the generated `settings.json`'s `$schema` matches `https://json.schemastore.org/claude-code-settings.json`. Claude Code silently drops the entire settings file on schema drift, so this guards the exact regression class that originally motivated this project.
- **`[ HOOK WARNINGS ]`** — flags hooks on high-frequency events (`PreToolUse`/`PostToolUse`/`PostToolUseFailure`) whose entrypoint is a heavy interpreter (`uv`, `python`, `node`, `poetry`, `npm`, `npx`, `pnpm`, `bun`, `deno`, `ruby`, `java`, `go`). Each call adds hundreds of ms.
- **`[ MODULE WARNINGS ]`** — currently: if the `github-actions` module is selected, verifies the target dir is a git repo with a GitHub remote; otherwise the Action will never trigger.
- **`[ ENV WARNINGS ]`** — when an MCP server (or an agent that scopes one) is enabled but its required env var isn't set, surfaces it before scaffolding so the silent-never-connected failure mode happens never. Currently checks `GITHUB_TOKEN` (if `mcp_github` is enabled) and `SONATYPE_TOKEN` (if `commands` is selected — `security-auditor` scopes the Sonatype MCP).

Additional informational blocks render when their condition fires: **`[ DESIGN DETECTED ]`** (target dir already has design output — Next-steps printer adapts), **`[ APPLIED ]`** (persona + final module list with active flag values), **`[ DEPRECATED ]`** (legacy `--preset` / `--modules` aliases used), **`[ NOTICE ]`** (one-time persona prompt for v1 configs), **`[ PLACEHOLDERS ]`** (lists every `[TODO:]` field), **`[ NEXT STEPS ]`** (tailored tips), and **`[ MERGED ]` / `[ UNCHANGED ]` / `[ COLLISIONS ]`** for retrofit runs (see [Use](#use) for retrofit-safety semantics; `.claude-retrofit/REPORT.md` records what happened).

All five preflight checks are silent on a clean default scaffold; informational blocks are silent unless their condition fires.

## Flags

```
--dir DIR               Target project directory (default: .)
--config FILE           Load answers from a JSON file; skip prompts
--detailed              Run the full 55-field interactive intake (v1 behavior).
                        Default is 6-question quick mode.
--persona NAME          Persona pre-pick: solo-newer | solo-experienced |
                        small-team | library-author | custom. Combine with
                        --yes for fully non-interactive scaffolding.
--preset PRESET         balanced | aggressive | relaxed (deprecated; slated
                        for removal in v3.0 — use --persona instead).
--modules M1,M2,...     Comma-separated module IDs. Legacy IDs (lockdown,
                        token-efficiency-pro, commands-core, agents) still
                        accepted; each emits a [ DEPRECATED ] line.
--harness LIST          Agent tools to serve besides Claude Code, comma-
                        separated: agents-md | gemini | codex. Replaces the
                        saved harness set ("claude-code" or "none" = Claude
                        Code only); other modules are untouched. Adds
                        AGENTS.md as the shared source of truth and makes
                        CLAUDE.md a bridge that imports it. See
                        docs/12-multi-harness.md.
--stack NAME            Stack preset, by slug or full name: node-ts | node-js |
                        python-uv | python-poetry | python-pip | go | rust |
                        microsoft-data | custom. Prefills the stack's commands
                        and design answers; microsoft-data also turns on the
                        stack-microsoft-data module. See docs/13-stack-types.md.
--codex-ci              Also write .github/workflows/holdout-review.yml (Codex
                        reviews each same-repo PR, advisory only). Needs
                        --harness codex and a CODEX_API_KEY repo secret; see
                        docs/holdout-review.md.
--yes                   Accept defaults / saved config
--dry-run               Preview without writing (informational only — bypasses
                        the retrofit-abort behavior)
--no-backup             Don't back up overwritten files (only relevant with --force)
--on-collision=MODE     How to handle file-based assets (skills, agents,
                        rules, hooks) that differ from ours; files that
                        already match are left alone. MODE is one of:
                          skip      (default) preserve yours; stage ours to
                                    .claude-retrofit/incoming/ for review.
                          rename    install ours alongside as <name>-cc; both
                                    coexist; nothing of yours is touched.
                          overwrite replace yours; original backs up to *.bak-<ts>.
                        Structured assets (.claude/settings.json, .mcp.json) are
                        always deep-merged regardless of this flag. CLAUDE.md
                        uses --claude-md.
--claude-md=MODE        How to handle CLAUDE.md collisions. MODE is one of:
                          append    (default) merge our value-add sections
                                    (## Working with Claude / ## Claude Code
                                    behavior rules / ## Token efficiency rules)
                                    into your existing CLAUDE.md, preserving
                                    everything else. Idempotent on re-runs.
                          skip      stage ours to .claude-retrofit/incoming/.
                          overwrite replace yours; original backs up.
--force                 Kill-switch: skip the deep-merge AND the collision
                        strategy. Every existing file that differs is
                        overwritten with .bak-<ts> (the pre-Tier-2 behavior).
                        Implies --on-collision=overwrite.
--hook-shell SHELL      bash (default) or powershell. powershell installs the
                        .ps1 variants of the hooks that have one and sets
                        "shell": "powershell" on those entries; hooks without a
                        .ps1 sibling stay bash. For Windows machines with no
                        Git Bash. Persists to .claude-config.json.
--write-index           Regenerate templates/INDEX.md from MODULES (maintainer
                        tool; --check fails when the committed index is stale).
--save-config FILE      Save answers to FILE (plus scaffolding)
--save-config-only FILE Save answers only, no scaffolding
--check                 Static validation of templates + MODULES (CI gate);
                        exits 0 on clean, 1 on any failure
```

## Repo layout

```
configure.py        # the CLI
config_schema.py    # modules + form fields + stack presets
install.sh          # installer
templates/          # raw source for every file the CLI writes
docs/               # 14-part knowledge base (00-overview → 13-stack-types;
                    #  07-backlog.md is gitignored as local-only roadmap)
```

## Customizing templates

Everything the CLI writes lives under `templates/`. Edit freely, re-run `cc-configure` in a project, and the changes flow through.

To add a new module: create `templates/my-module/…`, add an entry to `MODULES` in `config_schema.py`, add a path rule to `target_path_for()` if the routing isn't covered by the defaults. Declare `dependsOn: ["other-module"]` if your module references primitives shipped by another (e.g. `commands-core` depends on `agents`).

After editing, validate your changes:

```bash
python3 configure.py --check
```

The same check runs in CI on every push and PR (`.github/workflows/check.yml`). It walks `MODULES` + every template file and verifies: paths resolve, JSON parses, bash scripts pass `bash -n`, SKILL.md / agent frontmatter has `name:` and `description:`, `dependsOn:` references are valid.

**Path conventions** the CLI rewrites at install time:

- `templates/*/dot-claude/*` → `.claude/*` (workaround for environments that block dotfolder creation)
- `templates/*/dot-github/*` → `.github/*`
- `templates/mcp/mcp.json` → `.mcp.json`
- `templates/mcp/profiles/mcp.<name>.json` → `.mcp.<name>.json` at repo root
- `templates/mcp/servers-cookbook.md` → `docs/mcp-servers.md`

## Contributing

All changes go through a PR with a CLA, automated AI code review, and CI. See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the full process; [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) and [`SECURITY.md`](SECURITY.md) cover conduct and vulnerability reporting respectively.

## Acknowledgments

Portions of this project were informed by the MIT-licensed companion code in [PacktPublishing/Agentic-Coding-with-Claude-Code](https://github.com/PacktPublishing/Agentic-Coding-with-Claude-Code) (© 2026 Packt). In particular:

- `templates/ui/statusline-last-prompt.sh` adapts the transcript-reading pattern demonstrated in that repo's `Chapter08/statusline.py`.
- The multi-agent guardrails in `templates/multi-agent/dot-claude/rules/multi-agent-guardrails.md` reorganize and extend a taxonomy first presented by Eden Marco in *Agentic Coding with Claude Code* (Packt, 2026).

Additional patterns were distilled from the MIT-licensed [garrytan/gstack](https://github.com/garrytan/gstack) (© 2026 Garry Tan). No gstack files are vendored; the configurator translates the patterns into its own voice. In particular:

- The cross-cutting prompt blocks under `templates/commands/_patterns/` (confidence gate, independent verification, no-fix-without-investigation, AI-slop detection) and the `/investigate` and `/plan-eng-review` rigor skills distill methodology demonstrated in gstack's rigor command set.
- The four discipline microbits (`/freeze`, `/unfreeze`, `/guard`, `/careful`) and their PreToolUse enforcer adapt the marker-file discipline pattern from gstack.
- The `security-auditor` agent's confidence gate (≥8), false-positive exclusion list, concrete-exploit requirement, and lightweight STRIDE checklist are distilled from gstack's `/cso` security-review skill.
- The `slop-scan` PostToolUse hook in `templates/safety/` adapts the AI-slop pattern catalog from gstack.

The `discipline-skills` module ships a curated 7-skill subset (brainstorming, writing-plans, executing-plans, verification-before-completion, using-git-worktrees, subagent-driven-development, finishing-a-development-branch) forked from the MIT-licensed [obra/superpowers](https://github.com/obra/superpowers) v7.1.0 plugin by Jesse Vincent (© 2025 Jesse Vincent). The skill bodies are lightly edited: bare cross-references replace `superpowers:`-prefixed ones, the visual-companion section is stripped from brainstorming, the final whole-branch review in `subagent-driven-development` and `executing-plans` points at the configurator's `code-reviewer` subagent instead of the upstream `requesting-code-review` template (we don't ship that skill), `executing-plans` states its test-first rule inline and points at `/investigate` instead of loading upstream's `test-driven-development` and `systematic-debugging` skills, and a short SessionStart bootstrap that names the seven skills replaces the upstream `using-superpowers` injection. See `templates/discipline-skills/LICENSE` for the upstream MIT notice and `templates/discipline-skills/SYNC.md` for the maintainer-internal sync workflow.

The configurator, its modules, the preflight-check architecture (`--check` / `check_schema_url` / `check_hook_weight` / `check_github_remote`), the stack-preset system, and all other scaffolding are original work.

## License

**GNU Affero General Public License v3.0** (AGPL-3.0) — see `LICENSE`.

The configurator switched from MIT to AGPL-3.0 to close the SaaS-loophole used to fork copyleft projects into closed managed services (the "MongoDB on AWS" pattern). Self-hosting and use in open-source projects remain free; closed-source or commercial managed-service use requires a separate license.

Carve-out: `templates/discipline-skills/` remains under the **MIT License** (© 2025 Jesse Vincent), forked from the MIT-licensed [obra/superpowers](https://github.com/obra/superpowers) v7.1.0 plugin. The MIT terms travel with those files when users install the module into their own projects. See `NOTICE` for the full bundled-license breakdown and `templates/discipline-skills/LICENSE` for the upstream MIT notice.

Past releases tagged before this commit remain available under the MIT license they shipped under; the AGPL-3.0 terms apply to all subsequent code.
