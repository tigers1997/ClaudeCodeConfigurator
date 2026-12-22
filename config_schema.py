"""
Shared configuration schema for the headless Claude Code project configurator.
Consumed by configure.py. No external dependencies — pure stdlib data.
"""

# ---- module definitions ----
# Each module is a bundle of files + optional settings patches.
# File paths are resolved relative to ./templates/ in the repo root.
MODULES = [
    {
        "id": "core",
        "title": "Core scaffolding",
        "required": True,
        "description": "CLAUDE.md template (populated from the intake form), .claude/settings.json with balanced permissions, .gitignore additions.",
        "paths": [
            "core/CLAUDE.md",
            "core/dot-claude/settings.json",
            "core/dot-claude/settings.local.json.example",
        ],
        "gitignoreSource": "core/.gitignore.append",
        "gitattributesSource": "core/.gitattributes.append",
    },
    {
        "id": "safety",
        "title": "Safety hooks + bypass lockout",
        "description": "PreToolUse hooks (block dangerous bash: rm -rf, sudo, curl | sh, force push, hard reset; gate apt/brew/dnf/yum/pacman/apk install for packages not in any configured repo) + scan Write/Edit for secrets. Also sets permissions.disableBypassPermissionsMode='disable' so --dangerously-skip-permissions cannot be used in this project.",
        "paths": [
            "safety/hooks/block-dangerous-bash.sh",
            "safety/hooks/scan-secrets.sh",
            "safety/hooks/check-package-availability.sh",
            "safety/hooks/_lib/availability_check.sh",
            "safety/hooks/_lib/detect_tool_versions.sh",
        ],
        "settingsPatch": "safety/settings-patch.json",
        "flags": {
            "lockdown": {
                "default": False,
                "description": "Block all CC updates (autoupdate + manual). Sets DISABLE_UPDATES=1.",
                "extraSettingsPatch": "safety/settings-patch.lockdown.json",
            },
            "discipline": {
                "default": True,
                "description": "Pin the session shape Claude Code had before auto mode became the starting mode (built in since CC 2.1.283/2.1.284): permissions.defaultMode=default (Manual — file edits stay auto-approved by the allow list, every other shell command prompts, and Claude edits with the Edit/Write tools instead of the sed/heredoc editing auto mode instructs, so the Write|Edit hooks fire), CLAUDE_CODE_FORK_SUBAGENT=0 (fork mode off, so Claude can wait for code-reviewer inside the turn) and CLAUDE_CODE_ENABLE_TODO_TOOLS=1 (task-tracking tools back on the 5-generation models). Terminal sessions honor these from the project file; VS Code reads claudeCode.initialPermissionMode instead. false keeps Claude Code's own defaults.",
                "extraSettingsPatch": {True: "safety/settings-patch.discipline.json"},
            },
            "discipline_mode": {
                "default": "default",
                "options": ["default", "acceptEdits", "inspect"],
                "requires": "discipline",
                "description": "default = Manual. acceptEdits = also auto-approve in-scope mkdir/touch/rm/mv/cp/sed — note a `sed -i` edit then runs silently and bypasses the Write|Edit hooks. inspect = Manual with the whole-tool Write and Edit allow rules removed, so every edit prompts with its diff (the CLAUDE.md 'core logic, every edit inspected' posture); fresh scaffolds only, since a retrofit never removes a user's existing allow entries.",
            },
            "discipline_strict": {
                "default": False,
                "requires": "discipline",
                "description": "Also write disableAutoMode='disable': removes auto mode from the Shift+Tab cycle and the 'Yes, and switch to auto mode' prompt option for everyone who clones the repo (the key has no enabling value, so a local settings file cannot undo it). Off by default because it binds teammates.",
                "extraSettingsPatch": {True: "safety/settings-patch.discipline-strict.json"},
            },
            "slop_scan": {
                "default": False,
                "description": "Enable slop-scan PostToolUse hook (warn-mode by default). Personas opt in: 4 non-custom personas pre-set this to true; custom (and bare --modules) leaves it false.",
                "extraPaths": {True: ["safety/hooks/slop-scan.sh"]},
                "extraSettingsPatch": {True: "safety/settings-patch.slop-scan.json"},
            },
            "slop_scan_action": {
                "default": "warn",
                "options": ["warn", "block"],
                "description": "warn = [ SLOP ] systemMessage to you, write stands. block = findings fed back to Claude as decision JSON so it fixes them. Both ping via OSC 9 desktop notification (SLOP_SCAN_PING=0 in settings env disables).",
                "extraSettingsEnv": {"SLOP_SCAN_ACTION": "$VALUE"},
            },
            "slop_scan_density": {
                "default": False,
                "description": "Opt-in: flag functions with >40% comment density (FP-prone).",
                "extraSettingsEnv": {"SLOP_SCAN_DENSITY": "1"},
            },
            "slop_scan_imports": {
                "default": False,
                "description": "Opt-in: flag imports not appearing elsewhere (FP-prone on first-use).",
                "extraSettingsEnv": {"SLOP_SCAN_IMPORTS": "1"},
            },
        },
    },
    {
        "id": "git-workflow",
        "title": "Git workflow hooks",
        "description": "PostToolUse formats files after Claude writes (prettier/ruff/gofmt/rustfmt). Stop hook runs typecheck + lint + tests each turn.",
        "paths": [
            "git-workflow/hooks/format-on-write.sh",
            "git-workflow/hooks/stop-run-checks.sh",
        ],
        "settingsPatch": "git-workflow/settings-patch.json",
    },
    {
        "id": "token-efficiency",
        "title": "Token efficiency rules + hooks",
        "description": "Path-scoped .claude/rules/ starters + PreCompact snapshot. Pro tier adds bash-output truncation hook + always-loaded discipline rules.",
        "paths": [
            "token-efficiency/dot-claude/rules/_scoping-guide.md",
            "token-efficiency/dot-claude/rules/frontend.md",
            "token-efficiency/dot-claude/rules/backend.md",
            "token-efficiency/dot-claude/rules/tests.md",
            "token-efficiency/hooks/pre-compact-snapshot.sh",
        ],
        "settingsPatch": None,
        "extraSettingsHook": {
            "PreCompact": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "shell": "bash",
                            "command": "\"$CLAUDE_PROJECT_DIR\"/.claude/hooks/pre-compact-snapshot.sh",
                            "timeout": 15,
                        }
                    ]
                }
            ]
        },
        "flags": {
            "tier": {
                "default": "basic",
                "options": ["basic", "pro"],
                "description": "basic = path-scoped rules + PreCompact only. pro = adds bash-output truncation + expanded discipline rules in the CLAUDE.md `## Token efficiency rules` section.",
                "extraPaths": {"pro": ["token-efficiency/pro/truncate-bash-output.sh"]},
                "extraSettingsPatch": {"pro": "token-efficiency/settings-patch.tier-pro.json"},
            },
        },
    },
    {
        "id": "commands",
        "title": "Slash commands + subagents",
        "description": "Bundled commands (plan/review-branch/commit/ship/sync-docs/check-context/session-retro/verify-setup/retrofit) + 4 subagents (code-reviewer/test-runner/doc-writer/security-auditor).",
        "paths": [
            "commands/plan/SKILL.md",
            "commands/review-branch/SKILL.md",
            "commands/commit/SKILL.md",
            "commands/ship/SKILL.md",
            "commands/sync-docs/SKILL.md",
            "commands/check-context/SKILL.md",
            "commands/session-retro/SKILL.md",
            "commands/verify-setup/SKILL.md",
            "commands/retrofit/SKILL.md",
            "commands/agents/code-reviewer.md",
            "commands/agents/test-runner.md",
            "commands/agents/doc-writer.md",
            "commands/agents/security-auditor.md",
            "commands/freeze/SKILL.md",
            "commands/unfreeze/SKILL.md",
            "commands/guard/SKILL.md",
            "commands/careful/SKILL.md",
            "commands/microbit-enforcer/microbit-enforcer.sh",
        ],
        "flags": {
            "subset": {
                "default": "full",
                "options": ["curated", "full", "rigorous"],
                "description": "curated = 3 essential commands (plan/commit/verify-setup) + reviewer agent. full = 9 commands + 4 agents + 4 microbits + enforcer hook. rigorous = full + /investigate + /plan-eng-review.",
                "filterPaths": {
                    "curated": [
                        "commands/plan/SKILL.md",
                        "commands/commit/SKILL.md",
                        "commands/verify-setup/SKILL.md",
                        "commands/agents/code-reviewer.md",
                    ],
                },
                "extraPaths": {
                    "rigorous": [
                        "commands/investigate/SKILL.md",
                        "commands/plan-eng-review/SKILL.md",
                    ],
                },
                # Enforcer hook registers its PreToolUse + SessionStart settings
                # only when microbits are installed (full or rigorous).
                "extraSettingsPatch": {
                    "full": "commands/microbit-enforcer/settings-patch.json",
                    "rigorous": "commands/microbit-enforcer/settings-patch.json",
                },
            },
        },
    },
    {
        "id": "recommend-plugins",
        "title": "Recommended-plugins doc (stack-specific suggestions)",
        "description": "Generates docs/recommended-plugins.md listing official Claude Code plugins recommended for your stack: always-recommended set (claude-code-setup, claude-md-management, feature-dev, commit-commands, superpowers, etc.) + stack-specific picks computed from your form answers (language → LSP plugin, database → DB plugin, framework → framework-specific plugin, MCP toggles → official replacements). Refreshes on every cc-configure run. See docs/10-plugin-ecosystem.md for the relationship between configurator and the ecosystem.",
        "paths": [
            "recommend-plugins/recommended-plugins.md",
        ],
    },
    {
        "id": "experiments-memory",
        "title": "Experiments log (lazy-loaded memory/experiments/)",
        "description": "Scaffolds memory/experiments/CLAUDE.md — a nested memory file that injects ONLY when Claude reads files under memory/experiments/. Defines a file format (hypothesis/setup/result/conclusion/follow-ups) and usage discipline for logging past experiments. Ships one worked example so the format is concrete. Costs zero context until you touch the folder. Inspired by the Anthropic Growth Marketing team's pattern.",
        "paths": [
            "experiments-memory/memory/experiments/CLAUDE.md",
            "experiments-memory/memory/experiments/2026-04-24-example-profile-budget.md",
        ],
    },
    {
        "id": "multi-agent",
        "title": "Multi-agent: guardrails + /merge-worktrees + /infinite (fanout)",
        "description": "Path-scoped guardrails rule (loads when touching .claude/agents/**), /merge-worktrees for safe integration of parallel branches, and /infinite + parallel-generator subagent for fanout-style spec expansion (generate N variants in parallel).",
        "paths": [
            "multi-agent/dot-claude/rules/multi-agent-guardrails.md",
            "multi-agent/dot-claude/agents/parallel-generator.md",
            "multi-agent/dot-claude/workflows/spec-fanout.js",
            "commands/merge-worktrees/SKILL.md",
            "commands/infinite/SKILL.md",
        ],
        "settingsPatch": "multi-agent/settings-patch.json",
    },
    {
        "id": "github-actions",
        "title": "GitHub Action (@claude mentions → Claude Code)",
        "description": ".github/workflows/claude.yml — triggers anthropics/claude-code-action@v1 on @claude mentions in issues, PR comments, and PR reviews. Requires ANTHROPIC_API_KEY (or CLAUDE_CODE_OAUTH_TOKEN) secret. Install via `claude` CLI → `/install-github-app` for the smoothest setup.",
        "paths": [
            "github-actions/dot-github/workflows/claude.yml",
        ],
    },
    {
        "id": "mcp",
        "title": "MCP servers (.mcp.json + per-task profiles + claude-ctx)",
        "description": "Writes .mcp.json with only the MCP servers you enabled. Ships three per-task profiles (.mcp.research.json, .mcp.frontend.json, .mcp.minimal.json) and a claude-ctx wrapper script that runs `claude --mcp-config <profile> --strict-mcp-config` for scoped sessions. Plus a cookbook doc and a SessionStart drift-monitor hook (alerts when .mcp.json changes since last cc-configure run).",
        "paths": [
            "mcp/mcp.json",
            "mcp/servers-cookbook.md",
            "mcp/claude-ctx.sh",
            "mcp/profiles/mcp.research.json",
            "mcp/profiles/mcp.frontend.json",
            "mcp/profiles/mcp.minimal.json",
            "mcp/hooks/sessionstart-drift-check.sh",
        ],
        "extraSettingsHook": {
            "SessionStart": [
                {
                    "matcher": "startup",
                    "hooks": [
                        {
                            "type": "command",
                            "shell": "bash",
                            "command": "\"$CLAUDE_PROJECT_DIR\"/.claude/hooks/sessionstart-drift-check.sh",
                            "timeout": 5,
                        }
                    ],
                },
                {
                    "matcher": "resume",
                    "hooks": [
                        {
                            "type": "command",
                            "shell": "bash",
                            "command": "\"$CLAUDE_PROJECT_DIR\"/.claude/hooks/sessionstart-drift-check.sh",
                            "timeout": 5,
                        }
                    ],
                },
            ]
        },
    },
    {
        "id": "discipline-skills",
        "title": "Curated discipline skills (brainstorming, planning, verification, worktrees)",
        "description": "Seven discipline skills forked from the MIT-licensed obra/superpowers v7.1.0 plugin: brainstorming, writing-plans, executing-plans, verification-before-completion, using-git-worktrees, subagent-driven-development, finishing-a-development-branch. Ships as project-level .claude/skills/ so it costs about 1,060 fewer tokens per session than installing the full upstream plugin (no using-superpowers injection, no descriptions for the 7 unused upstream skills). Includes a slim SessionStart bootstrap that auto-suppresses when the upstream `superpowers` plugin is also installed. See docs/10-plugin-ecosystem.md and templates/discipline-skills/SYNC.md for the curation rationale and upstream-sync workflow.",
        "paths": [
            "discipline-skills/LICENSE",
            "discipline-skills/brainstorming/SKILL.md",
            "discipline-skills/brainstorming/builder-check-prompt.md",
            "discipline-skills/writing-plans/SKILL.md",
            "discipline-skills/executing-plans/SKILL.md",
            "discipline-skills/executing-plans/scripts/task-start",
            "discipline-skills/executing-plans/scripts/task-done",
            "discipline-skills/verification-before-completion/SKILL.md",
            "discipline-skills/using-git-worktrees/SKILL.md",
            "discipline-skills/subagent-driven-development/SKILL.md",
            "discipline-skills/subagent-driven-development/implementer-prompt.md",
            "discipline-skills/subagent-driven-development/task-reviewer-prompt.md",
            "discipline-skills/subagent-driven-development/re-review-prompt.md",
            "discipline-skills/subagent-driven-development/references/batching.md",
            "discipline-skills/subagent-driven-development/references/branch-guard.md",
            "discipline-skills/subagent-driven-development/references/cannot-verify.md",
            "discipline-skills/subagent-driven-development/references/final-review.md",
            "discipline-skills/subagent-driven-development/references/fix-loop.md",
            "discipline-skills/subagent-driven-development/references/handling-reports.md",
            "discipline-skills/subagent-driven-development/references/preflight.md",
            "discipline-skills/subagent-driven-development/references/resuming.md",
            "discipline-skills/subagent-driven-development/scripts/review-package",
            "discipline-skills/subagent-driven-development/scripts/task-brief",
            "discipline-skills/subagent-driven-development/scripts/sdd-workspace",
            "discipline-skills/subagent-driven-development/scripts/sdd-repo",
            "discipline-skills/finishing-a-development-branch/SKILL.md",
            "discipline-skills/hooks/sessionstart-discipline.sh",
        ],
        "extraSettingsHook": {
            "SessionStart": [
                {
                    "matcher": "startup|clear|compact",
                    "hooks": [
                        {
                            "type": "command",
                            "shell": "bash",
                            "command": "\"$CLAUDE_PROJECT_DIR\"/.claude/hooks/sessionstart-discipline.sh",
                            "timeout": 5,
                        }
                    ],
                }
            ]
        },
    },
    {
        "id": "ui",
        "title": "Custom status line + plan output style",
        "description": "Status line script (project dir | branch | model | context % | OS+tool-version chip), an alternative 'last-prompt' status line, and a 'plan' output style.",
        "paths": [
            "ui/statusline.sh",
            "ui/statusline-last-prompt.sh",
            "ui/output-styles/plan.md",
        ],
        "extraSettings": {
            "statusLine": {
                "type": "command",
                "command": "\"$CLAUDE_PROJECT_DIR\"/.claude/hooks/statusline.sh",
            },
            # Optional opt-ins (statusLine.hideVimModeIndicator,
            # subagentStatusLine — both CC 2.1.143+, schemastore-validated
            # 2026-05-23) are documented in
            # templates/core/dot-claude/settings.local.json.example with
            # copy-paste-ready stubs. Removed from inline extraSettings on
            # 2026-05-24 because the `// foo` stub keys propagated to user
            # settings.json and triggered schema-validator complaints —
            # see CHANGELOG for the dogfood-driven correction.
        },
        "flags": {
            "no_version_chip": {
                "default": False,
                "description": "Omit the OS+tool-version chip from the status line (e.g., for narrow terminals or privacy).",
                "extraSettingsEnv": {"CC_STATUSLINE_NO_VERSION_CHIP": "1"},
            },
        },
    },
    {
        "id": "agents-md",
        "title": "Cross-harness instructions (AGENTS.md + CLAUDE.md bridge)",
        "description": "Shares one set of project instructions across agent tools. AGENTS.md holds the harness-neutral facts (commands, style, testing, review rules) that Codex, Gemini CLI, Cursor, Copilot's agent and other AGENTS.md readers load directly, and CLAUDE.md becomes a bridge that starts with `@AGENTS.md` and keeps only the Claude Code specifics. Claude Code reads AGENTS.md only when no CLAUDE.md exists, so the import line is what shares it. Off by default: a Claude-only scaffold keeps its single CLAUDE.md. See docs/12-multi-harness.md.",
        "paths": [
            "agents-md/AGENTS.md",
            "agents-md/CLAUDE.md",
        ],
        # agents-md/CLAUDE.md replaces core/CLAUDE.md at the same target. Any
        # other two modules writing one target is a registry bug (--check).
        "overridesTargets": ["CLAUDE.md"],
    },
    {
        "id": "gemini-cli",
        "title": "Gemini CLI adapter (GEMINI.md imports AGENTS.md)",
        "description": "Lets Gemini CLI read the shared instructions. A GEMINI.md imports AGENTS.md, because Gemini CLI reads GEMINI.md by default and AGENTS.md only when `context.fileName` lists it; the import needs no Gemini settings and does not depend on folder trust. Depends on agents-md.",
        "paths": [
            "gemini-cli/GEMINI.md",
        ],
        "dependsOn": ["agents-md"],
    },
    {
        "id": "codex-cli",
        "title": "Codex CLI (cross-vendor review, provider setup, optional PR review workflow)",
        "description": "Pairs Claude Code with OpenAI's Codex CLI as an independent reviewer from another model family. Writes docs/codex-setup.md: the user-level provider config for OpenAI or Azure/Microsoft Foundry, review and bulk profile files, a smoke test, version pinning and the known Foundry caveats. A repository cannot set a Codex provider (project config ignores those keys by design), so this module ships no .codex/config.toml. Codex reads the shared AGENTS.md, so it depends on agents-md. See docs/12-multi-harness.md.",
        "paths": [
            "codex-cli/docs/codex-setup.md",
        ],
        "dependsOn": ["agents-md"],
        "flags": {
            "cross_review": {
                "default": True,
                "description": "Add the /cross-review skill: a script runs `codex exec` read-only over the branch diff and Claude re-checks every finding against the code before showing it. It sends repository content to the Codex provider, so Codex invocations are `ask` rules in .claude/settings.json.",
                "extraPaths": {True: [
                    "codex-cli/dot-claude/skills/cross-review/SKILL.md",
                    "codex-cli/dot-claude/skills/cross-review/scripts/cross-review.sh",
                ]},
                "extraSettingsPatch": {True: "codex-cli/settings-patch.cross-review.json"},
            },
            "holdout_ci": {
                "default": False,
                "description": "Add .github/workflows/holdout-review.yml (openai/codex-action, SHA-pinned): Codex reviews each same-repo pull request read-only and one comment is kept up to date. Advisory, never a merge gate. Needs a CODEX_API_KEY repository secret and costs a model run per push; docs/holdout-review.md has the setup and the residual risks.",
                "extraPaths": {True: [
                    "codex-cli/dot-github/workflows/holdout-review.yml",
                    "codex-cli/docs/holdout-review.md",
                ]},
            },
        },
    },
    {
        "id": "stack-microsoft-data",
        "title": "Microsoft data & BI stack (Fabric, Power BI, Power Platform)",
        "description": "Source layout, contract and headless validation for repos of Fabric items, Power BI projects (TMDL, PBIR) and Power Platform solutions, built by coding agents. Writes SPEC.md (the contract), fabric/ and power-platform/ layout notes, four path-scoped rules that state what an agent may edit, and scripts/validate.sh: tiered offline checks (TMDL structure through the TOM parser, PBIR schema, .platform identity files, `pac solution pack`) that report SKIP or FAIL and never a false pass. The offline checks do NOT validate DAX or M, and the docs say so with evidence. Live-tenant commands (pac, fab, az) are `ask` permission rules; destructive ones are denied. Pins `pac` in a .NET tool manifest. Prefilled by the Microsoft data & BI stack preset. Depends on agents-md. See docs/13-stack-types.md.",
        "paths": [
            "stack-microsoft-data/SPEC.md",
            "stack-microsoft-data/fabric/README.md",
            "stack-microsoft-data/power-platform/README.md",
            "stack-microsoft-data/docs/microsoft-data-stack.md",
            "stack-microsoft-data/dot-claude/rules/powerbi-tmdl.md",
            "stack-microsoft-data/dot-claude/rules/powerbi-report.md",
            "stack-microsoft-data/dot-claude/rules/fabric-items.md",
            "stack-microsoft-data/dot-claude/rules/power-platform.md",
            "stack-microsoft-data/scripts/validate.sh",
            "stack-microsoft-data/scripts/tmdl-check.cs",
            "stack-microsoft-data/scripts/check_fabric_items.py",
            "stack-microsoft-data/scripts/report_diagnostics.py",
            "stack-microsoft-data/dot-config/dotnet-tools.json",
            "stack-microsoft-data/ruff.toml",
            "stack-microsoft-data/dot-prettierignore",
        ],
        "settingsPatch": "stack-microsoft-data/settings-patch.json",
        "gitignoreSource": "stack-microsoft-data/gitignore.append",
        "gitattributesSource": "stack-microsoft-data/gitattributes.append",
        "dependsOn": ["agents-md"],
        "flags": {
            "ci_validate": {
                "default": True,
                "description": "Add .github/workflows/validate.yml: runs `./scripts/validate.sh --strict` on every pull request, so a tier whose tool is missing FAILS in CI instead of being skipped. Actions are SHA-pinned; contents: read only, no secrets.",
                "extraPaths": {True: [
                    "stack-microsoft-data/dot-github/workflows/validate.yml",
                ]},
            },
        },
    },
]


# ---- persona definitions ----
# Each persona pre-picks modules + module_flags + form-value defaults.
# Consumed by pick_persona_modules() and apply_persona_defaults() in configure.py.
PERSONAS = {
    "solo-newer": {
        "title": "Solo, newer to coding",
        "description": "Sensible kit for a single developer learning the ropes. Documentation fields default to bracketed [TODO:] placeholders.",
        "modules": ["core", "safety", "git-workflow", "token-efficiency", "commands", "mcp", "discipline-skills"],
        "module_flags": {
            "safety": {"lockdown": False, "slop_scan": True, "slop_scan_action": "warn",
                       "discipline": True, "discipline_mode": "default", "discipline_strict": False},
            "token-efficiency": {"tier": "basic"},
            "commands": {"subset": "curated"},
        },
        "form_overrides": {
            "branch_strategy": "Solo on main (squash-merge)",
            "mcp_context7": True,
            "mcp_filesystem": False,
            "mcp_git": False,
            "mcp_github": False,
            "mcp_playwright": False,
            "license": "MIT",
        },
        "use_placeholders_for": ["goals", "non_goals", "common_instructions",
                                  "known_gotchas"],
        # NOTE: `pointers` was in the original spec list but the current core
        # CLAUDE.md template does not interpolate that field, so a placeholder
        # there would be invisible to the user. Add it back if the template
        # grows a `## Where to look` / `## Pointers` section that consumes it.
    },
    "solo-experienced": {
        "title": "Solo, experienced",
        "description": "Today's de-facto default. Full kit minus team-only modules.",
        "modules": ["core", "safety", "git-workflow", "token-efficiency", "commands", "mcp", "ui", "discipline-skills"],
        "module_flags": {
            "safety": {"lockdown": False, "slop_scan": True, "slop_scan_action": "warn",
                       "discipline": True, "discipline_mode": "default", "discipline_strict": False},
            "token-efficiency": {"tier": "pro"},
            "commands": {"subset": "rigorous"},
        },
        "form_overrides": {
            "mcp_context7": True,
            "mcp_git": True,
        },
        "use_placeholders_for": [],
    },
    "small-team": {
        "title": "Small team (2-5 devs)",
        "description": "Solo-experienced + multi-agent + github-actions. Trunk-based default.",
        "modules": ["core", "safety", "git-workflow", "token-efficiency", "commands", "mcp", "ui",
                    "multi-agent", "github-actions", "discipline-skills"],
        "module_flags": {
            "safety": {"lockdown": False, "slop_scan": True, "slop_scan_action": "warn",
                       "discipline": True, "discipline_mode": "default", "discipline_strict": False},
            "token-efficiency": {"tier": "pro"},
            "commands": {"subset": "rigorous"},
        },
        "form_overrides": {
            "branch_strategy": "Trunk-based (short feature branches merged fast)",
            "mcp_context7": True,
            "mcp_git": True,
        },
        "use_placeholders_for": [],
    },
    "library-author": {
        "title": "Open-source library / CLI",
        "description": "No app-specific modules. Defaults to MIT license.",
        "modules": ["core", "safety", "git-workflow", "commands", "github-actions"],
        "module_flags": {
            "safety": {"lockdown": False, "slop_scan": True, "slop_scan_action": "warn",
                       "discipline": True, "discipline_mode": "default", "discipline_strict": False},
            "commands": {"subset": "full"},
        },
        "form_overrides": {
            "license": "MIT",
            "deployment": "None (library / CLI)",
            "database": "None / in-memory only",
        },
        "use_placeholders_for": ["goals", "non_goals"],
    },
    "custom": {
        "title": "Custom — show me everything",
        "description": "No pre-picks. Lands in --detailed.",
        "modules": [],
        "module_flags": {},
        "form_overrides": {},
        "use_placeholders_for": [],
    },
}


# ---- harnesses ----
# Agent harnesses a scaffolded repo can serve besides Claude Code, which is
# always on. Each entry names the module that marks it selected; that module's
# `dependsOn` pulls in the shared AGENTS.md base. Consumed by the quick-mode
# harness question and --harness in configure.py. Harness modules are the only
# modules --harness adds or removes.
HARNESSES = {
    "agents-md": {
        "title": "Other AGENTS.md readers (Cursor, Copilot's agent, Zed, Windsurf, Amp, Aider, ...)",
        "module": "agents-md",
    },
    "gemini": {
        "title": "Gemini CLI",
        "module": "gemini-cli",
    },
    "codex": {
        "title": "Codex CLI (cross-vendor reviewer: provider setup, /cross-review, optional PR workflow)",
        "module": "codex-cli",
    },
}

# core/CLAUDE.md sections the agents-md templates re-shape instead of copying,
# so the --check drift guard skips them. Every OTHER core section must appear,
# word for word, in agents-md/AGENTS.md or agents-md/CLAUDE.md.
AGENTS_MD_SPLIT_HEADINGS = frozenset({
    "External tools Claude may use",   # CLIs -> AGENTS.md, MCP servers -> CLAUDE.md
})


# ---- Claude Code compatibility range ----
# Declared templates-vs-CC version envelope. Frozen on 2026-10-26 at 2.1.310,
# moved once since to 2.1.354 (2026-12-21) for the 5.6 models — see the last
# two paragraphs of the comment block below for the policy. The upper
# bound moves only when a template change needs a newer feature or a user
# reports breakage, never because a release shipped.
#
# min_version:   the oldest build on which nothing the shipped templates rely
#                on fails silently. Below 2.1.304: project skills vanish from
#                Claude's view after every compaction (fixed 2.1.304); Windows
#                hooks with no `shell` fail open when Git Bash is missing
#                (fixed 2.1.299); the hooks' `onFailure` field is ignored, so a
#                guard that crashes lets the call through (added 2.1.295); the
#                Workflow tool refuses a CRLF script (fixed 2.1.296). The
#                PowerShell hook variants (--hook-shell powershell) need
#                2.1.309 on top of that and say so in their own warning.
# tested_up_to:  the version the templates are DESIGNED FOR and were last run
#                against. Newer releases are expected to work; the preflight
#                prints one informational line above it.
CLAUDE_CODE_COMPAT = {
    "min_version": "2.1.304",   # skills re-sent after compaction (2.1.304)
    "tested_up_to": "2.1.354",  # designed-for version since 2026-12-21
                                # (released 2026-12-21). The two paragraphs at
                                # the END of this block are the freeze record
                                # and the one bump since; the
                                # history before it is kept as-is, oldest first:
                                # 2.1.150 bump - SchemaStore PR #5706 merged 2026-05-23 (sync to
                                # v2.1.143), unblocking nine settings.json keys for
                                # opt-in templating: skillOverrides (token-
                                # efficiency-pro tier-pro patch), worktree.baseRef
                                # + worktree.bgIsolation (multi-agent patch),
                                # autoMode.hard_deny + sandbox.failIfUnavailable
                                # (safety patch), subagentStatusLine +
                                # statusLine.hideVimModeIndicator (ui extraSettings),
                                # and the hook `args: string[]` + `continueOnBlock`
                                # forms (doc-only in safety/git-workflow patches).
                                # Five new env vars also schema-validated and
                                # mention-only in module docs: ANTHROPIC_WORKSPACE_ID,
                                # CLAUDE_CODE_OPUS_4_6_FAST_MODE_OVERRIDE (DEPRECATED
                                # in CC 2.1.154; removed 2026-06-01),
                                # CLAUDE_CODE_PLUGIN_PREFER_HTTPS,
                                # CLAUDE_CODE_POWERSHELL_RESPECT_EXECUTION_POLICY,
                                # CLAUDE_CODE_STOP_HOOK_BLOCK_CAP (safety patch).
                                # 2.1.147-150 resurvey (2026-05-23): only one new
                                # configurator-adjacent key (allowAllClaudeAiMcps,
                                # 2.1.149) - Enterprise managed setting, outside
                                # configurator territory. /simplify -> /code-review
                                # rename (2.1.146) does not collide with /review;
                                # 2.1.154 made /simplify cleanup-only again (still no
                                # collision).
                                # Hook-payload fields once parked here are NOT
                                # SchemaStore-gated (payloads are doc-governed, not
                                # settings.json) and are doc-cleared/ready to ship:
                                # hook output `terminalSequence` (CC 2.1.141); Stop /
                                # SubagentStop input `background_tasks` +
                                # `session_crons` (CC 2.1.145).
                                # 2.1.151-154 survey (2026-05-28): no new in-territory
                                # settings.json keys; SchemaStore sync PR #5723 still
                                # open, so tested_up_to stays pinned (bump bundles
                                # with the next release per the no-lone-bumps rule).
                                # 2.1.155-170 survey (2026-06-09; the 2.1.155-158
                                # pass of 2026-05-30 had only reached private notes
                                # and lands in-repo here): still no bump - #5723
                                # (->2.1.150) remains open/draft although its
                                # ajv-keywords dep #5728 merged 2026-06-01; watching
                                # for un-draft or supersession (#5742 = keybindings-
                                # only, #5756 = targeted single key, neither
                                # supersedes). New in-territory keys held for a sync
                                # that includes them: agent (2.1.157), fallbackModel
                                # (2.1.166), disableBundledSkills + env
                                # CLAUDE_CODE_DISABLE_BUNDLED_SKILLS (2.1.169).
                                # sandbox.enabledPlatforms reached the schema via
                                # targeted #5756 but is "Only honored from managed
                                # (policy) settings" per its own description ->
                                # DROPPED, managed-tier (bwrapPath/socatPath
                                # precedent); requiredMinimum/MaximumVersion
                                # (2.1.163) likewise managed-tier. Env mention-only:
                                # CLAUDE_CODE_SAFE_MODE (2.1.169),
                                # CLAUDE_CODE_ENABLE_AUTO_MODE (2.1.158),
                                # OTEL_LOG_TOOL_DETAILS (2.1.157),
                                # API_FORCE_IDLE_TIMEOUT (2.1.169).
                                # CLAUDE_CODE_OPUS_4_6_FAST_MODE_OVERRIDE removal
                                # confirmed (2.1.160; env is a no-op now). Hook
                                # payload (doc-governed, no SchemaStore gate):
                                # Stop/SubagentStop output hookSpecificOutput.
                                # additionalContext is officially supported as of
                                # 2.1.163 - stop-run-checks.sh already emits that
                                # shape, so 2.1.163 legitimizes shipped behavior.
                                # Deny rules on ~/ paths now also match $HOME in
                                # Bash (2.1.163) - upstream analog of PR #72's
                                # block-dangerous-bash fix; no new self-audit gaps
                                # found in the 2.1.159-170 bugfix lines. Fable 5
                                # ships in CC 2.1.170 (claude-fable-5).
                                # Model-default refresh (2026-06-09, maintainer
                                # decision): scaffolded settings model and the
                                # test-runner agent now use the `fable` alias;
                                # own-CI review.yml pinned claude-fable-5 from
                                # 2026-06-09 to 2026-06-12, then repinned to
                                # claude-sonnet-4-6 (maintainer decision: Fable's
                                # above-Opus pricing + ~30% tokenizer surcharge +
                                # always-on thinking is too expensive per review
                                # run; one Fable review plausibly drained the CI
                                # key's remaining credits). The alias
                                # needs CC >= 2.1.170 (the picker can't select it
                                # below that), which sits ABOVE tested_up_to - a
                                # deliberate exception to the envelope rule; the
                                # settings.local.json.example `// model: sonnet`
                                # stub is the documented per-machine downgrade for
                                # older CC / no-Fable plans.
                                # 2.1.172-175 survey (2026-06-12): no bump; #5723
                                # still open/draft, untouched since 2026-05-24
                                # despite its blocker #5728 merging 2026-06-01.
                                # Supersession clean (the MultiEdit-rule pair
                                # #5789-closed-unmerged/#5793-open is targeted, not
                                # a sync). CORRECTION: `agent` (held above as
                                # schema-blocked) was never blocked - live since at
                                # least the v2.1.126 sync (#5648, 2026-05-03; the
                                # key predates that sync's own diff). Evidence:
                                # properties.agent at line 2596 of claude-code-
                                # settings.json @ SchemaStore commit 469df85
                                # (2026-06-12 exact-key pull of both the repo file
                                # and the published schemastore.org build). The
                                # 2.1.157 CHANGELOG line extended an existing key,
                                # it did not introduce one. Docs-verify passes
                                # (project-level, no managed carve-out) ->
                                # promotion-ready as a multi-agent opt-in stub;
                                # NEVER active by default (it rebinds the main
                                # thread). fallbackModel + disableBundledSkills
                                # re-verified absent, still held.
                                # enforceAvailableModels (2.1.175) DROPPED
                                # managed-tier; wheelScrollAccelerationEnabled
                                # (2.1.174) out of territory (user-level TUI pref).
                                # HELD: 2.1.172 CHANGELOG says subagents can now
                                # nest (<= 5 levels) but the live sub-agents doc
                                # still says they cannot (fetched 2026-06-12); the
                                # flat-fanout wording in docs/04 +
                                # infinite/SKILL.md stays as shipped until the
                                # docs resolve the scope - design guidance stands
                                # either way. No-exposure greps clean: no wildcard
                                # WebFetch(domain:...) rules, no mid-pattern file
                                # wildcards, no MultiEdit rules, no [1m]-suffixed
                                # model IDs in shipped templates (2.1.172/173
                                # fixes). Issue #14920 unchanged.
                                # 2.1.176-181 survey (2026-06-17): no bump; #5723
                                # still open/draft. Surveyed versions present in
                                # CHANGELOG: 2.1.176, 2.1.178, 2.1.179, 2.1.181
                                # (2.1.177 and 2.1.180 NOT PRESENT - skipped or
                                # internal-only per the verbatim-pull discipline).
                                # New in-territory settings.json keys: none. Out-
                                # of-territory by existing precedent:
                                # footerLinksRegexes + language (2.1.176, user-
                                # level UI prefs); sandbox.allowAppleEvents
                                # (2.1.181, macOS-only opt-in). HELD constraint
                                # RESOLVED: the 2.1.172 sub-agent nesting wording
                                # held above on a CHANGELOG/docs contradiction is
                                # now reconciled - the live sub-agents doc at
                                # code.claude.com/docs/en/sub-agents documents
                                # nested subagents (min-version 2.1.172), and
                                # 2.1.181 explicitly unifies the foreground+
                                # background depth cap at 5 levels ("Fixed
                                # foreground subagents spawning unbounded nested
                                # chains; they now respect the same 5-level depth
                                # limit as background subagents"). Shipped
                                # template wording updated in the same PR (docs/
                                # 04-subagents-mcp-orchestration.md lines 59 +
                                # 140, templates/commands/infinite/SKILL.md
                                # line 65); leaf-design guidance still stands and
                                # remains the recommended pattern within the
                                # testing envelope (tested_up_to < 2.1.172 means
                                # users on the tested band don't have nesting).
                                # Permission-rule syntax: 2.1.178 adds the
                                # Tool(param:value) form with `*` wildcard (e.g.
                                # Agent(model:opus)) - future opt-in stub
                                # candidate; no shipped template uses the new
                                # form yet, and SchemaStore acceptance status
                                # not yet verified. Nested .claude/skills
                                # collision handling (2.1.178): nested-dir skills
                                # now load as <dir>:<name> on name clash -
                                # reinforces the plugin-skill carve-out pattern
                                # documented in the skillOverrides note above;
                                # no shipped-template impact. MCP server-level
                                # specs in subagent disallowedTools (mcp__server,
                                # mcp__server__*, mcp__*) silently-ignored bug
                                # fixed in 2.1.178; grep against shipped
                                # templates clean (no MCP server-level patterns
                                # in disallowedTools). Auto-mode classifier
                                # gain (2.1.178) and miscellaneous subagent UX
                                # fixes (2.1.179/181) require no configurator
                                # action. SchemaStore #5723 unchanged from prior
                                # survey - still open/draft, untouched since
                                # 2026-05-24 despite dep #5728 merged
                                # 2026-06-01. Issue #14920 unchanged.
                                # 2.1.183-2.1.241 survey (2026-08-24; installed CC
                                # 2.1.241): tested_up_to 2.1.150 -> 2.1.220. The
                                # no-lone-bumps gate cleared: #5723 (->2.1.150) was
                                # closed unmerged, but #5867 (->2.1.195, merged
                                # 2026-07-03) and #6131 (->2.1.220, merged
                                # 2026-07-27; #6127 then dropped a stray
                                # leftArrowOpensAgents key, 2026-08-03) landed, so the
                                # held keys fallbackModel + disableBundledSkills are
                                # schema-validated - as are agent, claudeMdExcludes,
                                # skillListingBudgetFraction/MaxDescChars,
                                # sandbox.credentials (deny form; mask is user/
                                # managed-only) and worktree.symlinkDirectories -
                                # all promoted to doc-only opt-in stubs in
                                # settings.local.json.example (2026-07-27 stamp).
                                # Versions absent from the upstream CHANGELOG
                                # (skipped/internal): 2.1.182, 184, 188, 189, 192,
                                # 194, 213, 230.
                                # TEMPLATE-AFFECTING (acted on):
                                # (1) 2.1.207 - the classifier no longer reads
                                # autoMode from repo-resident settings; the live
                                # auto-mode-config doc says neither
                                # .claude/settings.json nor settings.local.json is
                                # read -> the safety patch's active
                                # autoMode.hard_deny default (v2.6.0 promotion) was
                                # dead config. Removed; documented as a
                                # ~/.claude/settings.json opt-in (docs/05); a
                                # retrofit strips the exact shipped block and
                                # [ SETTINGS WARNINGS ] flags any other project-
                                # scope autoMode.
                                # (2) 2.1.210 - startup warning for Write(path)/
                                # NotebookEdit(path)/Glob(path) rules (never
                                # consulted; Edit()/Read() cover them) -> dropped
                                # Write(.env) + Write(.env.*) from the core deny
                                # list (Edit(.env*) stays); retrofit strips those
                                # two shipped strings; preflight flags others.
                                # (3) 2.1.223 - /review is now the bundled alias
                                # of /code-review (the collision the 2.1.146 note
                                # above watched for). Project skills win by name:
                                # the skills doc says a same-named skill overrides
                                # a bundled skill, and a headless check on 2.1.241
                                # (project skill `review` -> `claude -p /review`)
                                # ran the project skill; same result for `plan`
                                # vs the built-in /plan shortcut. No rename;
                                # documented as shadowing (README, docs/03,
                                # review/SKILL.md description).
                                # (4) 2.1.217/2.1.219 - nesting default 1 then 3
                                # (was 5 since 2.1.172), env
                                # CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH; 20-
                                # concurrent cap (CLAUDE_CODE_MAX_CONCURRENT_
                                # SUBAGENTS, 2.1.217); a 200/session spawn cap
                                # came (2.1.212) and went (2.1.224) -> docs/04,
                                # infinite/SKILL.md and multi-agent-guardrails.md
                                # reworded.
                                # (5) 2.1.198/2.1.232 - subagents background by
                                # default, `fork` subagent type on by default,
                                # Explore inherits the session model (capped at
                                # Opus, was Haiku); Task tool `mode` param
                                # deprecated (2.1.212) -> docs/04 + docs/06.
                                # (6) 2.1.214 - SessionStart source `fork`
                                # (forks used to report `resume`) -> microbit
                                # marker-clear stays `startup|clear` (markers
                                # persist across forks - correct); the mcp
                                # drift-check stays `startup|resume` (a fork is
                                # a live copy, closer to compact than to a cold
                                # resume). Comments/docs list the new source.
                                # (7) hook-matcher semantics: hyphenated names
                                # exact-match (2.1.195), comma separators work
                                # (2.1.191), single-segment `if:` dir patterns
                                # cwd-anchored (2.1.214) - shipped matchers are
                                # pipe-joined tool names, unaffected; docs/03.
                                # (8) 2.1.233 - TodoWrite/Task* tools withdrawn
                                # on Fable 5 / Opus 4.8+ / Sonnet 5
                                # (CLAUDE_CODE_ENABLE_TODO_TOOLS=1 restores);
                                # shipped templates never named them; docs/06.
                                # (9) hookCommand `shell` (schema enum
                                # bash|powershell, CC 2.1.81+): adopted on every
                                # shipped command hook after upstream superpowers
                                # v6.2.0 fixed its Windows SessionStart hook the
                                # same way; retrofit backfills it on configurator-
                                # owned entries; README Windows row rewritten.
                                # (10) 2.1.239 - BOM-prefixed skill/agent .md
                                # files were silently ignored before -> --check
                                # now rejects a BOM in any shipped frontmatter
                                # file.
                                # Model landscape: Sonnet 5 (2.1.197, CC's default
                                # model) and Opus 5 (2.1.219, default Opus, 1M);
                                # scaffold default stays `fable`.
                                # OUT OF TERRITORY / HELD: sandbox.network.
                                # strictAllowlist (2.1.219), sandbox.filesystem.
                                # disabled (2.1.216), dialogExpiry (2.1.224) -
                                # user/managed-only per settings-reference;
                                # crossSessionInbound (2.1.224; any file, stricter
                                # project value honored) - not in SchemaStore yet
                                # (sync stops at 2.1.220), HELD; keybindingFlavor,
                                # spellcheck, emojiCompletionEnabled,
                                # axScreenReader, vimInsertModeRemaps,
                                # respondToBashCommands, awaySummaryEnabled - UI
                                # prefs; marketplace aliases / archive + command
                                # plugin sources / self-hosted runners / gateway
                                # keys - enterprise or plugin territory. Env
                                # mention-only: ANTHROPIC_DEFAULT_MODEL (2.1.236),
                                # CLAUDE_CODE_MAX_WEB_SEARCHES_PER_SESSION +
                                # CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS (2.1.212),
                                # CLAUDE_CODE_TOOL_MEMORY_LIMIT +
                                # CLAUDE_CODE_WEBFETCH_CACHE_TTL_MS (2.1.233),
                                # CLAUDE_CODE_GOAL_CHECKIN_MINUTES +
                                # CLAUDE_CODE_PROJECT_DIR_NAME (2.1.234). New hook
                                # event in window: DirectoryAdded (2.1.219).
                                # `/agents` wizard removed (2.1.198; no template
                                # referenced it). Issue #14920 (disable individual
                                # plugin skills) still open.
                                # FREEZE (2026-10-26): tested_up_to 2.1.220 ->
                                # 2.1.310 (released 2026-10-23, the installed
                                # CLI); min_version 2.1.116 -> 2.1.304. Every
                                # release 2.1.221-2.1.310 was read (78 builds,
                                # ~4,000 changelog lines; full record in the
                                # "Claude Code Freeze Review" doc of 2026-10-26).
                                # The per-release survey ENDS here. Inflection
                                # points the templates now assume: auto mode as
                                # the built-in starting mode (2.1.283/2.1.284),
                                # answered by the safety module's discipline
                                # profile; Fable 5.1 / Opus 5.5 / Sonnet 5.5 /
                                # Haiku 5.5 (2.1.257/280/284/293), 5.5 models
                                # start at effort medium; hook `onFailure`
                                # (2.1.295), adopted on the PreToolUse guards;
                                # Windows hooks fail closed without Git Bash
                                # (2.1.299); skills re-sent after compaction
                                # (2.1.304); PowerShell hooks block on exit 2
                                # (2.1.309). SchemaStore rule REDEFINED: the
                                # published schema (last merged sync 2.1.220,
                                # PR #6131; sync PR #6511 open since 2026-10-16)
                                # is a validation gate for keys the configurator
                                # writes ACTIVELY, no longer the gate that moves
                                # tested_up_to. One deliberate exception: hook
                                # `onFailure` (2.1.295) is written to the guards
                                # although the schema's hook-command object
                                # (additionalProperties: false) does not list
                                # it, so an editor validating settings.json
                                # against $schema flags it until SchemaStore
                                # syncs; the hooks reference is the authority.
                                # Every other newer key ships as a comment stub
                                # citing the docs page. What replaces the
                                # survey: --check asserts the wired hook events
                                # are in KNOWN_HOOK_EVENTS and no shipped skill
                                # takes a RESERVED_SKILL_NAMES name; /verify-setup
                                # audits a scaffolded project; a quarterly look
                                # at the env-vars and settings-reference pages
                                # for scope changes to the keys the discipline
                                # profile relies on. Bump tested_up_to only for
                                # a template change that needs a newer feature
                                # or a reported breakage, and bump
                                # KNOWN_HOOK_EVENTS / RESERVED_SKILL_NAMES with it.
                                # BUMP (2026-12-21): tested_up_to 2.1.310 ->
                                # 2.1.354, the build that adds Opus 5.6 and
                                # Sonnet 5.6 (`opus` / `sonnet` resolve to them
                                # on most plans; effort starts at medium and a
                                # level saved for 5.5 does not carry), which the
                                # docs and agent notes now describe. Not a
                                # survey: the 2.1.311-2.1.354 changelog was
                                # searched for hook events, built-in command
                                # names and settings-scope changes the templates
                                # touch. Added: hook events Interrupt (2.1.335)
                                # and PreSkillShellCommand (2.1.332); commands
                                # /access (2.1.335) and /eval-builder (2.1.347).
                                # A 2.1.354 session given a settings file that
                                # wires every KNOWN_HOOK_EVENTS entry started
                                # with no "Unknown hook event" warning.
                                # min_version stays 2.1.304.
}


# ---- breakage watch (what replaced the per-release survey at the freeze) ----
# Hook events the shipped settings patches may wire. The settings schema's
# `hooks` vocabulary at the 2.1.220 SchemaStore sync, plus the events the hooks
# reference documents since (PreModelSwitch / PostModelSwitch, 2.1.251,
# SchemaStore PR #6502; PreSkillShellCommand, 2.1.332; Interrupt, 2.1.335).
# `--check` fails when a patch wires anything else, so a renamed or withdrawn
# event is caught at template time, not in a user's project where a hook on
# an unknown event is silently never fired.
KNOWN_HOOK_EVENTS = frozenset({
    "ConfigChange", "CwdChanged", "DirectoryAdded", "Elicitation",
    "ElicitationResult", "FileChanged", "InstructionsLoaded", "MessageDisplay",
    "Interrupt", "Notification", "PermissionDenied", "PermissionRequest", "PostCompact",
    "PostModelSwitch", "PostToolBatch", "PostToolUse", "PostToolUseFailure",
    "PreCompact", "PreModelSwitch", "PreSkillShellCommand", "PreToolUse", "SessionEnd", "SessionStart",
    "Setup", "Stop", "StopFailure", "SubagentStart", "SubagentStop",
    "TaskCompleted", "TaskCreated", "TeammateIdle", "UserPromptExpansion",
    "UserPromptSubmit", "WorktreeCreate", "WorktreeRemove",
})

# Names of Claude Code's built-in slash commands and bundled skills as of
# 2.1.310 (code.claude.com/docs/en/commands, read 2026-10-26), plus `access`
# (2.1.335) and `eval-builder` (2.1.347) from the changelog up to 2.1.354. A project skill
# with one of these names shadows the built-in — the lesson of `/review`
# (PR #94): every scaffolded project hid the multi-agent `/code-review` behind
# a single-pass skill for a month. `--check` fails when a shipped SKILL.md
# declares one of these names. `plan` is the documented exception: it shadows
# the plan-mode shortcut, not a bundled skill, and plan mode stays reachable
# with Shift+Tab (README, "commands" row).
RESERVED_SKILL_NAMES = frozenset({
    "access", "add-dir", "advisor", "agents", "artifact-capabilities",
    "artifact-diagramming", "artifacts", "auto-mode-setup", "autocompact",
    "autofix-pr", "background", "batch", "branch", "btw", "bug", "cd", "chrome",
    "claude-api", "claude-in-chrome", "clear", "code-review", "color",
    "compact", "config", "context", "copy", "cost", "dataviz", "debug",
    "deep-research", "design", "design-login", "design-sync", "desktop", "diff",
    "doctor", "effort", "eval-builder", "exit", "export", "fast", "feedback",
    "fewer-permission-prompts", "focus", "fork", "goal", "heapdump", "help",
    "hooks", "ide", "import", "init", "insights", "install-github-app",
    "install-slack-app", "keybindings", "list-agents", "login", "logout",
    "loop", "mcp", "memory", "mobile", "model", "output-style", "passes",
    "permissions", "plan", "plugin", "plugin-authoring", "powerup",
    "pr-comments", "privacy-settings", "radio", "rate-limit-options", "recap",
    "release-notes", "reload-plugins", "reload-skills", "remote-control",
    "remote-env", "rename", "resume", "review", "rewind", "run",
    "run-skill-generator", "sandbox", "schedule", "scroll-speed",
    "security-review", "setup-bedrock", "setup-vertex", "simplify",
    "skill-doctor", "skills", "slides", "stats", "status", "statusline",
    "stickers", "stop", "subtask", "tasks", "team-onboarding", "teleport",
    "terminal-setup", "theme", "tui", "ultraplan", "ultrareview",
    "update-config", "upgrade", "usage", "usage-credits", "verify", "vim",
    "voice", "web-setup", "workflow-authoring", "workflows",
})
RESERVED_SKILL_NAME_EXCEPTIONS = frozenset({"plan"})


# ---- stack presets ----
# When the user picks a stack_preset in the Tech stack section, these
# values pre-fill the rest of the stack fields AND the Commands cheatsheet.
# "Custom / keep current" is a no-op so users can opt out.
# The default for stack_preset is Node+TS — its values are the authoritative
# source for stack/commands defaults below. Keep the two in sync when editing.
STACK_PRESETS = {
    "Node + TypeScript (pnpm)": {
        "language": "TypeScript 5 on Node 20",
        "framework": "Next.js 15",
        "package_manager": "pnpm",
        "test_runner": "vitest",
        "formatter": "prettier",
        "typechecker": "tsc --noEmit",
        "build_tool": "next build",
        "cmd_install": "pnpm install",
        "cmd_dev": "pnpm dev",
        "cmd_test": "pnpm test",
        "cmd_lint": "pnpm lint",
        "cmd_typecheck": "pnpm typecheck",
        "cmd_build": "pnpm build",
    },
    "Node + JavaScript (npm)": {
        "language": "JavaScript on Node 20",
        "framework": "Express",
        "package_manager": "npm",
        "test_runner": "vitest",
        "formatter": "prettier",
        "typechecker": "",
        "build_tool": "",
        "cmd_install": "npm install",
        "cmd_dev": "npm run dev",
        "cmd_test": "npm test",
        "cmd_lint": "npm run lint",
        "cmd_typecheck": "",
        "cmd_build": "npm run build",
    },
    "Python (uv)": {
        "language": "Python 3.12",
        "framework": "FastAPI",
        "package_manager": "uv",
        "test_runner": "pytest",
        "formatter": "ruff format",
        "typechecker": "mypy",
        "build_tool": "uv build",
        "cmd_install": "uv sync",
        "cmd_dev": "uv run python -m app",
        "cmd_test": "uv run pytest",
        "cmd_lint": "uv run ruff check",
        "cmd_typecheck": "uv run mypy .",
        "cmd_build": "uv build",
    },
    "Python (poetry)": {
        "language": "Python 3.12",
        "framework": "FastAPI",
        "package_manager": "poetry",
        "test_runner": "pytest",
        "formatter": "black",
        "typechecker": "mypy",
        "build_tool": "poetry build",
        "cmd_install": "poetry install",
        "cmd_dev": "poetry run python -m app",
        "cmd_test": "poetry run pytest",
        "cmd_lint": "poetry run ruff check",
        "cmd_typecheck": "poetry run mypy .",
        "cmd_build": "poetry build",
    },
    "Python (pip + venv)": {
        "language": "Python 3.12",
        "framework": "FastAPI",
        "package_manager": "pip",
        "test_runner": "pytest",
        "formatter": "black",
        "typechecker": "mypy",
        "build_tool": "python -m build",
        "cmd_install": "pip install -e '.[dev]'",
        "cmd_dev": "python -m app",
        "cmd_test": "pytest",
        "cmd_lint": "ruff check",
        "cmd_typecheck": "mypy .",
        "cmd_build": "python -m build",
    },
    "Go": {
        "language": "Go 1.22",
        "framework": "stdlib net/http",
        "package_manager": "go mod",
        "test_runner": "go test",
        "formatter": "gofmt",
        "typechecker": "go vet",
        "build_tool": "go build",
        "cmd_install": "go mod download",
        "cmd_dev": "go run ./...",
        "cmd_test": "go test ./...",
        "cmd_lint": "golangci-lint run",
        "cmd_typecheck": "go vet ./...",
        "cmd_build": "go build ./...",
    },
    "Rust": {
        "language": "Rust 1.82",
        "framework": "axum",
        "package_manager": "cargo",
        "test_runner": "cargo test",
        "formatter": "rustfmt",
        "typechecker": "cargo check",
        "build_tool": "cargo build",
        "cmd_install": "cargo fetch",
        "cmd_dev": "cargo run",
        "cmd_test": "cargo test",
        "cmd_lint": "cargo clippy -- -D warnings",
        "cmd_typecheck": "cargo check",
        "cmd_build": "cargo build --release",
    },
    # A stack TYPE, not a language: the whole repo is Fabric / Power BI / Power
    # Platform source, validated headlessly by scripts/validate.sh (installed by
    # the stack-microsoft-data module, which STACK_PRESET_EXTRAS turns on). The
    # design and style answers are overridden too: the web-app defaults ("Session
    # cookies via NextAuth", "React state + URL") would actively mislead an agent
    # here. Only free-text and allow_custom fields are set, because prompt_select
    # resets a value that is not among a plain select's options. "language" says
    # PySpark rather than Python on purpose: compute_recommended_plugins keys off
    # the word and would suggest Python-app plugins that do not apply.
    "Microsoft data & BI (Fabric / Power BI / Power Platform)": {
        "language": "DAX, Power Query M, Power Fx, T-SQL, PySpark",
        "framework": "Microsoft Fabric, Power BI (PBIP: TMDL + PBIR), Power Platform (solutions, canvas apps, Power Automate)",
        "package_manager": "uv",
        "test_runner": "pytest for Python/PySpark logic; ./scripts/validate.sh for source-format checks",
        "formatter": "ruff format (Python only: Fabric notebooks, TMDL, PBIR and solution files are never reformatted)",
        "typechecker": "./scripts/validate.sh models report (TMDL structure + PBIR schema, offline)",
        "build_tool": "pac solution pack (through ./scripts/validate.sh solution)",
        "cmd_install": "dotnet tool restore",
        "cmd_dev": "",
        "cmd_test": "./scripts/validate.sh --changed python",
        "cmd_lint": "./scripts/validate.sh --changed repo solution",
        "cmd_typecheck": "./scripts/validate.sh --changed models report",
        "cmd_build": "./scripts/validate.sh solution",
        "database": "Microsoft Fabric OneLake (lakehouse, warehouse) and Dataverse",
        "deployment": "Microsoft Fabric workspaces and Power Platform environments (Dev, Test, Prod) on Azure",
        "clis": "git, gh, az, pac, fab, dotnet, node, uv",
        "architecture": "Contract-first: SPEC.md defines the tables, columns, measures, environment variables, connection references and flows that Fabric, the semantic model, reports and Power Platform share.",
        "state_mgmt": "Dataverse holds transactional state, Fabric OneLake holds analytical state; flows never bulk-copy data into Fabric.",
        "auth": "Microsoft Entra ID: service principals or managed identities through OIDC federated credentials; no secrets in the repository.",
        "observability": "Fabric monitoring hub, Azure Monitor / Log Analytics, Power Platform analytics.",
        "naming": "Business-friendly names for semantic-model objects, snake_case in Python; names are defined in SPEC.md.",
        "common_instructions": ("Contract first: update SPEC.md before renaming or removing any table, column, measure, environment variable or connection reference, then update every consumer.\n"
                                "Run ./scripts/validate.sh after edits under fabric/ or power-platform/. It checks structure only, never DAX or M.\n"
                                "Live-tenant commands (pac auth/import/export/check, fab, az) need a human: ask first.\n"
                                "Never commit tenant IDs, workspace GUIDs, environment URLs, connection IDs or credentials: use environment variables, connection references and deployment settings."),
        "known_gotchas": ("A .platform logicalId is the item's identity: never change it, and give a copied item folder a new logicalId and displayName.\n"
                          "Hand-editing extracted Power Platform solution files is unsupported except in specific cases; round-trip through a dev environment instead.\n"
                          "pac solution pack exits 0 even when a component's files are missing; validate.sh fails on that message, so do not trust a bare pac exit code."),
        "mcp_ms_learn": True,
    },
    "Custom / keep current": None,  # no-op sentinel
}

# Modules a stack preset turns on, beyond the form values it prefills. A stack
# module belongs to exactly one preset: applying any other preset removes it
# (apply_stack_extras in configure.py), while shared infrastructure such as
# agents-md stays, pulled in by the module's dependsOn. `review_rules` names a
# fragment under templates/ that fills the {{stack_review_rules}} slot of
# AGENTS.md's Code Review Rules.
STACK_PRESET_EXTRAS = {
    "Microsoft data & BI (Fabric / Power BI / Power Platform)": {
        "modules": ["stack-microsoft-data"],
        "review_rules": "stack-microsoft-data/review-rules.md",
    },
}

# Short names for --stack (the full preset name also works, case-insensitively).
STACK_SLUGS = {
    "node-ts": "Node + TypeScript (pnpm)",
    "node-js": "Node + JavaScript (npm)",
    "python-uv": "Python (uv)",
    "python-poetry": "Python (poetry)",
    "python-pip": "Python (pip + venv)",
    "go": "Go",
    "rust": "Rust",
    "microsoft-data": "Microsoft data & BI (Fabric / Power BI / Power Platform)",
    "custom": "Custom / keep current",
}
_DEFAULT_STACK = "Node + TypeScript (pnpm)"
_STACK_DEFAULTS = STACK_PRESETS[_DEFAULT_STACK]


# ---- intake form schema ----
# Each section is rendered as a collapsible panel in HTML and as a
# section of prompts in the CLI. Every field has a sensible default
# so the impatient user can one-click/Enter through.
FORM_SCHEMA = [
    {
        "id": "identity",
        "title": "Project identity",
        "open": True,
        "fields": [
            {"key": "project_name", "label": "Project name", "type": "text", "default": "my-project"},
            {"key": "one_line_description", "label": "One-line description", "type": "text",
             "default": "A single-developer project.", "wide": True},
            {"key": "repo_url", "label": "Repo URL", "type": "text",
             "default": "", "wide": True,
             "placeholder": "git@github.com:owner/repo.git"},
            {"key": "default_branch", "label": "Default branch", "type": "select",
             "options": ["main", "master", "trunk", "develop"], "default": "main"},
            {"key": "license", "label": "License", "type": "select",
             "options": ["MIT", "Apache-2.0", "AGPL-3.0", "GPL-3.0", "BSD-3-Clause", "MPL-2.0",
                         "Proprietary", "Unlicensed", "Other"],
             "default": "MIT"},
        ],
    },
    {
        "id": "goals",
        "title": "Goals & non-goals",
        "fields": [
            {"key": "goals", "label": "Goals (one per line)", "type": "textarea",
             "default": "Ship the core feature reliably.\nKeep the codebase small and readable.\nGreen CI on every push.",
             "help": "Rendered as a markdown bullet list in CLAUDE.md."},
            {"key": "non_goals", "label": "Non-goals (one per line)", "type": "textarea",
             "default": "No multi-tenancy.\nNo heavy framework abstraction.\nNo custom UI framework.",
             "help": "Scope-creep killers."},
        ],
    },
    {
        "id": "stack",
        "title": "Tech stack",
        "fields": [
            {"key": "stack_preset", "label": "Stack preset", "type": "select",
             "options": list(STACK_PRESETS.keys()),
             "default": _DEFAULT_STACK,
             "help": "Picking a preset prefills downstream defaults (package manager, test runner, formatter, typechecker, build tool, and the Commands cheatsheet). Pick 'Custom / keep current' to leave everything as-is. You can still override any field after."},
            {"key": "language", "label": "Language / runtime", "type": "text", "default": _STACK_DEFAULTS["language"]},
            {"key": "framework", "label": "Framework", "type": "text", "default": _STACK_DEFAULTS["framework"]},
            {"key": "package_manager", "label": "Package manager", "type": "select",
             "options": ["npm", "pnpm", "yarn", "bun", "pip", "uv", "poetry", "pipenv",
                         "cargo", "go mod", "gradle", "maven", "mix", "other"],
             "default": _STACK_DEFAULTS["package_manager"]},
            {"key": "test_runner", "label": "Test runner", "type": "text", "default": _STACK_DEFAULTS["test_runner"]},
            {"key": "formatter", "label": "Formatter", "type": "text", "default": _STACK_DEFAULTS["formatter"]},
            {"key": "typechecker", "label": "Typechecker", "type": "text", "default": _STACK_DEFAULTS["typechecker"]},
            {"key": "build_tool", "label": "Build tool", "type": "text", "default": _STACK_DEFAULTS["build_tool"]},
            {"key": "database", "label": "Database / data store", "type": "select",
             "options": [
                 "Postgres (via Prisma)", "Postgres (via SQLAlchemy)", "Postgres (raw)",
                 "MySQL", "SQLite", "MongoDB", "DynamoDB", "Redis", "S3 / object storage",
                 "None / in-memory only",
             ],
             "default": "Postgres (via Prisma)",
             "allow_custom": True},
            {"key": "deployment", "label": "Deployment target", "type": "select",
             "options": [
                 "Vercel", "Netlify", "Fly.io", "Render", "Railway",
                 "AWS Lambda", "GCP Cloud Run", "AWS ECS / Fargate", "Kubernetes",
                 "Docker Compose (self-hosted)", "Bare VM / systemd",
                 "None (library / CLI)",
             ],
             "default": "Vercel",
             "allow_custom": True},
        ],
    },
    {
        "id": "commands",
        "title": "Commands cheatsheet",
        "fields": [
            {"key": "cmd_install", "label": "Install", "type": "text", "default": _STACK_DEFAULTS["cmd_install"]},
            {"key": "cmd_dev", "label": "Dev", "type": "text", "default": _STACK_DEFAULTS["cmd_dev"]},
            {"key": "cmd_test", "label": "Test", "type": "text", "default": _STACK_DEFAULTS["cmd_test"]},
            {"key": "cmd_lint", "label": "Lint", "type": "text", "default": _STACK_DEFAULTS["cmd_lint"]},
            {"key": "cmd_typecheck", "label": "Typecheck", "type": "text", "default": _STACK_DEFAULTS["cmd_typecheck"]},
            {"key": "cmd_build", "label": "Build", "type": "text", "default": _STACK_DEFAULTS["cmd_build"]},
        ],
    },
    {
        "id": "style",
        "title": "Style & conventions",
        "fields": [
            {"key": "indent", "label": "Indent", "type": "select",
             "options": ["2 spaces", "4 spaces", "tabs"], "default": "2 spaces"},
            {"key": "max_line", "label": "Max line length", "type": "select",
             "options": ["80", "100", "120", "no limit"], "default": "100"},
            {"key": "quote_style", "label": "Quote style", "type": "select",
             "options": ["single", "double", "backtick-preferred", "follow formatter"], "default": "single"},
            {"key": "naming", "label": "Naming", "type": "select",
             "options": [
                 "camelCase for vars/funcs, PascalCase for types/classes, SCREAMING_SNAKE for constants",
                 "snake_case (PEP 8, Python)",
                 "camelCase JS/TS, PascalCase React components, kebab-case URLs",
                 "camelCase funcs, PascalCase types (Go idiom); exported = capitalized",
                 "snake_case funcs + PascalCase types (Rust idiom)",
                 "Follow language defaults — no project-specific override",
             ],
             "default": "camelCase for vars/funcs, PascalCase for types/classes, SCREAMING_SNAKE for constants",
             "allow_custom": True},
            {"key": "test_philosophy", "label": "Test philosophy", "type": "select",
             "options": ["Tests alongside the code they cover", "TDD \u2014 write tests first",
                         "Smoke tests only", "Integration over unit", "Whatever the module needs"],
             "default": "Tests alongside the code they cover"},
            {"key": "commit_style", "label": "Commit style", "type": "select",
             "options": ["Conventional Commits", "Free-form but imperative",
                         "Ticketed (JIRA-123: ...)", "Other"],
             "default": "Conventional Commits"},
            {"key": "branch_strategy", "label": "Branch strategy", "type": "select",
             "options": ["Trunk-based (short feature branches merged fast)", "GitFlow",
                         "Branch-per-feature (long-lived)", "Solo on main (squash-merge)"],
             "default": "Trunk-based (short feature branches merged fast)"},
        ],
    },
    {
        "id": "design",
        "title": "Design features",
        "fields": [
            {"key": "architecture", "label": "Architecture pattern", "type": "select",
             "options": [
                 "Layered: routes \u2192 services \u2192 repositories.",
                 "Hexagonal / ports & adapters.",
                 "Event-driven / CQRS.",
                 "Modular monolith with package boundaries.",
                 "Monorepo with workspaces (packages/*).",
                 "Single-file script / tiny CLI (no formal architecture).",
                 "Microservices behind an API gateway.",
             ],
             "default": "Layered: routes \u2192 services \u2192 repositories.",
             "allow_custom": True},
            {"key": "state_mgmt", "label": "State management (if FE)", "type": "text",
             "default": "React state + URL; Zustand only when shared."},
            {"key": "api_style", "label": "API style", "type": "select",
             "options": ["REST", "GraphQL", "tRPC", "gRPC", "RPC (custom)",
                         "None / CLI only", "Mixed"], "default": "REST"},
            {"key": "auth", "label": "Auth approach", "type": "select",
             "options": [
                 "Session cookies via NextAuth.",
                 "OAuth2 bearer tokens (fastapi.security / passport / auth0).",
                 "JWT (self-issued, short-lived, refresh token flow).",
                 "API key in Authorization header.",
                 "mTLS between services.",
                 "None (public / read-only).",
             ],
             "default": "Session cookies via NextAuth.",
             "allow_custom": True},
            {"key": "observability", "label": "Observability", "type": "select",
             "options": [
                 "Structured JSON logs; OpenTelemetry traces; Sentry for errors.",
                 "Console logs only (early-stage / scripts).",
                 "Datadog APM + logs + metrics.",
                 "Prometheus metrics + Grafana + Loki logs.",
                 "New Relic / Honeycomb.",
                 "Cloud-native (CloudWatch / GCP Logging / Azure Monitor).",
             ],
             "default": "Structured JSON logs; OpenTelemetry traces; Sentry for errors.",
             "allow_custom": True},
        ],
    },
    {
        "id": "instructions",
        "title": "Common instructions & gotchas",
        "fields": [
            {"key": "common_instructions", "label": "Common instructions (one per line)",
             "type": "textarea",
             "default": "Prefer editing existing files over creating new ones.\nWhen adding a dependency, call it out in the commit message and explain why.\nIf a function grows beyond 40 lines, split it.\nNever introduce a new pattern without discussing it first.",
             "help": "Rendered as a bullet list. These load every turn \u2014 keep each one punchy."},
            {"key": "known_gotchas", "label": "Known gotchas (one per line)", "type": "textarea",
             "default": "Our test DB uses a non-standard port \u2014 see .env.test.example.\nThe legacy/ directory still uses CommonJS; new work should be ESM only.\nRun migrations before tests on a fresh clone.",
             "help": "The 'Claude will trip on this unless told' list. Prune quarterly."},
            {"key": "pointers",
             "label": "Additional @-imports (one per line, format: @path \u2014 purpose)",
             "type": "textarea",
             "default": "@docs/architecture.md \u2014 system diagram and boundaries\n@docs/workflow.md \u2014 contribution workflow",
             "help": "Appended to the 'Where to look' section. @path expands at load time."},
        ],
    },
    {
        "id": "external",
        "title": "External tools (CLIs & MCPs)",
        "fields": [
            {"key": "clis", "label": "CLIs Claude may use (comma-separated)", "type": "text",
             "default": "git, gh, docker, kubectl, pnpm, psql"},
            {"key": "mcp_filesystem", "label": "MCP: filesystem (sandboxed FS)",
             "type": "checkbox", "default": False,
             "help": "Uncomments filesystem entry in .mcp.json if MCP module is enabled."},
            {"key": "mcp_git", "label": "MCP: git (structured git ops)", "type": "checkbox", "default": False},
            {"key": "mcp_github", "label": "MCP: github (issues, PRs, reviews via API)",
             "type": "checkbox", "default": False},
            {"key": "mcp_playwright", "label": "MCP: playwright (browser automation)",
             "type": "checkbox", "default": False},
            {"key": "mcp_context7",
             "label": "MCP: context7 (live library docs \u2014 stops API hallucinations)",
             "type": "checkbox", "default": True},
            {"key": "mcp_ms_learn",
             "label": "MCP: Microsoft Learn (official Microsoft docs; remote, no auth)",
             "type": "checkbox", "default": False,
             "help": "On by default for the Microsoft data & BI stack preset."},
            {"key": "mcp_azure",
             "label": "MCP: Azure (read-only; uses your az login; Node 22+)",
             "type": "checkbox", "default": False},
            {"key": "mcp_fabric",
             "label": "MCP: Microsoft Fabric (read-only; Entra sign-in; Node 22+)",
             "type": "checkbox", "default": False},
            {"key": "mcp_powerbi_modeling",
             "label": "MCP: Power BI Modeling (can edit models; Linux/Windows only; needs YOUR EULA acceptance)",
             "type": "checkbox", "default": False,
             "help": "The scaffold never passes --accept-eula for you: read and accept the EULA yourself."},
        ],
    },
    {
        "id": "efficiency",
        "title": "Token efficiency profile",
        "fields": [
            {"key": "efficiency_preset", "label": "Preset", "type": "select",
             "options": ["Balanced (recommended)", "Aggressive (haiku-first, strict caps)",
                         "Relaxed (correctness over cost)"],
             "default": "Balanced (recommended)",
             "help": "Presets flip the toggles below. You can override individual ones after."},
            {"key": "eff_scoped_reads", "label": "Scoped-reads rule",
             "type": "checkbox", "default": True},
            {"key": "eff_grep_over_cat", "label": "Grep-over-cat rule",
             "type": "checkbox", "default": True},
            {"key": "eff_bash_narrowing", "label": "Inline-bash-narrowing rule",
             "type": "checkbox", "default": True},
            {"key": "eff_reset_rhythm",
             "label": "Reset rhythm: /compact vs /clear vs fresh session",
             "type": "checkbox", "default": True},
            {"key": "eff_plan_mode", "label": "Plan-mode-as-token-saver rule",
             "type": "checkbox", "default": True},
            {"key": "eff_haiku_first",
             "label": "Haiku-first for read-only subagents", "type": "checkbox", "default": True},
            {"key": "eff_effort_minimal",
             "label": "Set effort: low on simple skills",
             "type": "checkbox", "default": True},
            {"key": "eff_desc_budget",
             "label": "Add description-budget note (< 500 words total)",
             "type": "checkbox", "default": True},
            {"key": "eff_bash_max_lines", "label": "CLAUDE_BASH_MAX_LINES",
             "type": "select", "options": ["40", "80", "150", "300", "disabled"], "default": "80",
             "help": "Only active if token-efficiency-pro module is selected."},
            {"key": "default_model", "label": "Default model", "type": "select",
             "options": ["opus", "fable", "sonnet", "haiku"], "default": "opus",
             "help": "opus = Claude Opus ($4 / $20 per Mtok), the default. fable = "
                     "Claude Fable, the most capable: Fable 5.2 at $8 / $40 (twice "
                     "Opus) on Claude Code 2.1.321+, Fable 5.1 at $10 / $50 (2.5x) "
                     "before it; needs Claude Code 2.1.170+. sonnet = tighter cost "
                     "postures."},
        ],
    },
    {
        "id": "codex",
        "title": "Codex CLI (read only when the codex-cli module is on)",
        "fields": [
            {"key": "codex_provider", "label": "Codex provider", "type": "select",
             "options": ["openai", "azure"], "default": "openai",
             "help": "openai = the OpenAI API. azure = Azure OpenAI / Microsoft Foundry (v1 "
                     "endpoint). Shapes the user-level config template in docs/codex-setup.md; "
                     "a repository cannot set a Codex provider itself."},
            {"key": "codex_review_model", "label": "Reviewer model (Azure: your deployment name)",
             "type": "text", "default": "gpt-6.2-astra",
             "help": "On Azure this must be the name of YOUR deployment of the model, which is "
                     "not necessarily the model's own name. Smoke-test it (docs/codex-setup.md)."},
            {"key": "codex_bulk_model", "label": "Bulk-edit model (Azure: your deployment name)",
             "type": "text", "default": "gpt-6.2-sol"},
            {"key": "codex_review_effort", "label": "Reviewer reasoning effort", "type": "select",
             "options": ["low", "medium", "high"], "default": "high"},
        ],
    },
]


# ---- path rewriting ----
# Template paths use dot-claude/ (so the source tree browses and syncs cleanly
# on filesystems and tools that special-case dotfiles); they become .claude/ in
# the target. A few special cases for mcp/ and ui/.
def target_path_for(template_rel: str):
    parts = template_rel.split("/")
    module, *rest = parts
    rest_path = "/".join(rest)
    rest_path = rest_path.replace("dot-claude/", ".claude/")
    rest_path = rest_path.replace("dot-github/", ".github/")
    rest_path = rest_path.replace("dot-config/", ".config/")
    if rest_path == "dot-prettierignore":
        return ".prettierignore"
    if module == "mcp" and rest_path == "mcp.json":
        return ".mcp.json"
    if module == "mcp" and rest_path == "servers-cookbook.md":
        return "docs/mcp-servers.md"
    if module == "mcp" and rest_path == "claude-ctx.sh":
        return "claude-ctx"
    if module == "recommend-plugins" and rest_path == "recommended-plugins.md":
        return "docs/recommended-plugins.md"
    if module == "mcp" and rest_path.startswith("profiles/"):
        # templates/mcp/profiles/mcp.<name>.json -> .mcp.<name>.json at repo root
        fname = rest_path.rsplit("/", 1)[1]
        if fname.startswith("mcp.") and fname.endswith(".json"):
            return f".{fname}"
        return rest_path
    if module == "core":
        if rest_path == ".gitignore.append":
            return None
        return rest_path
    if rest_path.startswith("hooks/"):
        return f".claude/{rest_path}"
    if rest_path.startswith(".claude/"):
        return rest_path
    if rest_path == "settings-patch.json" or rest_path.startswith("settings-patch."):
        return None
    # Tier sub-dirs: pro/<name>.sh -> .claude/hooks/<name>.sh;
    # pro/<name>.md -> .claude/rules/<name>.md
    if rest_path.startswith("pro/"):
        fname = rest_path[len("pro/"):]
        if fname.endswith(".sh"):
            return f".claude/hooks/{fname}"
        if fname.endswith(".md"):
            return f".claude/rules/{fname}"
    if module == "commands":
        # agents bundled under commands/agents/ route to .claude/agents/<name>.md
        if rest_path.startswith("agents/"):
            agent_name = rest_path[len("agents/"):]
            return f".claude/agents/{agent_name}"
        # microbit-enforcer.sh / .ps1 route to .claude/hooks/, not .claude/skills/.
        # The directory's settings-patch.json is consumed via extraSettingsPatch
        # and never copied as a file (so no special-case skip needed).
        if (rest_path.startswith("microbit-enforcer/")
                and rest_path.endswith((".sh", ".ps1"))):
            fname = rest_path[len("microbit-enforcer/"):]
            return f".claude/hooks/{fname}"
        return f".claude/skills/{rest_path}"
    if module == "discipline-skills":
        # MIT attribution ships as a discoverable file next to the skills.
        # `_`-prefix keeps it visually separate from real skill directories.
        if rest_path == "LICENSE":
            return ".claude/skills/_LICENSE-discipline-skills.md"
        # hooks/ already handled by the generic rule above.
        # Everything else: <skill-name>/<file> → .claude/skills/<skill-name>/<file>
        return f".claude/skills/{rest_path}"
    if module == "ui":
        if rest_path == "statusline.sh":
            return ".claude/hooks/statusline.sh"
        if rest_path == "statusline-last-prompt.sh":
            return ".claude/hooks/statusline-last-prompt.sh"
        if rest_path == "output-styles/plan.md":
            return ".claude/output-styles/plan.md"
    return rest_path
