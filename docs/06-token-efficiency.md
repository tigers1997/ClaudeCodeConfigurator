# Token efficiency

Context is a fixed resource. Every turn starts with whatever your configuration forces Claude to load. The difference between a well-configured project and a poorly configured one is often 10-20k tokens of baseline cost — which translates directly into slower, more expensive, more error-prone sessions.

## The cost model, simplified

Every session starts with:

1. **System prompt** — Claude Code's built-in prompt. Fixed cost, can't touch.
2. **CLAUDE.md** (+ concatenated nested ones) — your doing. **Main lever.**
3. **Imported files via `@path`** — expand at launch. Same cost as if inlined.
4. **Auto-memory** — first 200 lines / 25 KB of MEMORY.md. Toggleable.
5. **MCP tool definitions** — every enabled server's tool schemas. Mostly *not* fat any more: tool search defers them by default (~14 tokens/tool instead of ~298 — see [doc 04](04-subagents-mcp-orchestration.md#what-mcp-actually-costs)). It becomes fat again for any server you set `alwaysLoad: true` on.
6. **Available subagents' descriptions** — short, but they add up if you have many.
7. **Skills with `disable-model-invocation: false`** — descriptions only, not bodies.

After that, each turn adds:

- Tool output you let Claude see.
- File content Claude reads.
- Conversation history, compacted as it grows.

## The six big levers

### 1. Keep CLAUDE.md lean
- **Target: under 200 lines.** Community consensus.
- No pasted code — use `file:line` pointers.
- No long lists of things that only apply in one part of the repo — move to `.claude/rules/`.
- Quarterly prune: delete anything you can't justify.

### 2. Use `.claude/rules/` aggressively
Path-scoped rules only load when Claude reads matching files. Zero cost otherwise. Move anything domain-specific here (frontend rules, test rules, DB rules). See `templates/token-efficiency/dot-claude/rules/` for starters.

### 3. Audit MCP servers quarterly
Run `/context` in a session. Count the tokens eaten by MCP tool definitions — with deferral on (the default) this should be small, and a large number means something is set to `alwaysLoad`. If a server exposes 30 tools and you use 3, either:
- Remove it and call those 3 as Bash commands.
- Scope it to a subagent that needs it.
- Replace it with a targeted skill.

### 4. Prefer skills over subagents for light work
Subagents have their own system prompts and fresh context windows. That's great for isolation, bad for speed. If a task is under a minute of main-thread work, a skill with `context: main` is cheaper.

Use `context: fork` only when the work generates a lot of tool output you don't want polluting the main thread.

### 5. Compact proactively
- `/compact` summarizes the conversation. Run it yourself when you notice latency or before a handoff, rather than waiting for auto-compaction at ~95%.
- Use the `PreCompact` hook to save a durable snapshot before state is lost.

### 6. Scoped reads
Teach Claude (in CLAUDE.md rules) to prefer `grep` / structured search over `cat entire-file.md`. Read only what's needed.

## Context bloat: the hidden problem

Common causes:

- **Over-general MCP config.** A broad server costs little while its tools stay deferred, but it still adds a process, an auth prompt, and more ways for the model to pick the wrong tool — and it burns tokens every session if you set `alwaysLoad: true`.
- **Fat CLAUDE.md.** Every subdirectory loads its nested CLAUDE.md too when Claude reads files there. If every subdir has a 300-line CLAUDE.md, you're spending hugely.
- **Eager skills with `disable-model-invocation: false`.** Claude scans skill descriptions at every turn to decide whether to invoke. Many skills with long descriptions = real token cost. The shipped commands that only you run — `/retrofit`, `/verify-setup`, `/freeze`, `/unfreeze`, `/guard`, `/careful`, `/sync-docs`, `/check-context`, `/session-retro` — set `disable-model-invocation: true`: you still type them, Claude no longer sees their descriptions or runs them itself (so it cannot lift a `/freeze` through `/unfreeze`; a Bash `rm` of the marker is still up to your permission mode), a scheduled task or `/loop` cannot run them, and the `small-team` scaffold's skill listing drops from 610 to 355 description words. `test/efficiency-placeholder/test-context-budget.sh` holds CLAUDE.md's length, the skill and agent descriptions (under 500 words together without `--harness` options, the scaffold's own rule) and the discipline SessionStart bootstrap to a budget.
- **Auto-memory gone wild.** `/memory` shows what's been saved. If MEMORY.md has years of stale notes, prune it or disable auto-memory.

## How to measure

Every session:
- `/context` → see what's loaded (CLAUDE.md, rules, tools, memory).
- `/cost` → see spend-to-date.

Do a "context budget review" monthly:
- Open a fresh session in your project.
- Run `/context`.
- Write down the numbers: CLAUDE.md lines, rules files active, MCP tool definitions, auto-memory size.
- Compare to last month. Trend matters more than absolute value.

## Opinionated defaults for a single-developer project

- CLAUDE.md: 120-180 lines.
- `.claude/rules/`: 4-8 files, 50-100 lines each.
- MCP servers: 0-2 enabled. Start with zero; add one when you catch yourself needing it weekly.
- Auto-memory: on, but prune MEMORY.md quarterly.
- Subagents: 3-5 defined, most inheriting the main model.
- Skills: 5-10. If you have more, you're probably using skills for things CLAUDE.md could just tell Claude once.

## The model-choice lever

- Haiku for cheap, fast, read-only work — grep-style research, the `doc-writer` subagent. `haiku` resolves to Haiku 5.5 on CC 2.1.293+ ($0.10 / $0.50 per Mtok, 1M context). Since CC 2.1.198 the built-in `Explore` agent inherits the session model (capped at Opus) instead of running on Haiku; define a project `Explore` agent with `model: haiku` to keep exploration cheap. On a self-hosted runner without workspace trust, CC 2.1.349+ ignores a repository agent named like a built-in one, `Explore` included, so that override does nothing there.
- Opus (`opus` resolves to Opus 5.6 on CC 2.1.354+ and Opus 5.5 on 2.1.280–2.1.353; $4 / $20 per Mtok, 1M context) for day-to-day edits and reviews — the scaffolded default. Sonnet (`sonnet` resolves to Sonnet 5.6 on 2.1.354+ and Sonnet 5.5 on 2.1.284–2.1.353; $2 / $10 per Mtok) is the cost-balanced middle when Opus's pricing doesn't fit. On Enterprise plans the 5.6 models are off until an admin turns them on, and the aliases stay on 5.5 until then. On 2.1.354 an Opus 5.5 or Sonnet 5.5 pick saved to your account moves to 5.6, while a full model ID in settings stays; `/model claude-opus-5-5` goes back.
- Fable (`fable`, CC 2.1.170+; Fable 5.2 on 2.1.321+, $8 / $40 per Mtok with $0.20 cache reads; Fable 5.1 on 2.1.257–2.1.320, $10 / $50) for the hardest problems. It is the most capable model and twice Opus's price (2.5× while `fable` was Fable 5.1), which is why it stopped being the scaffolded default; pick it in the form's Default model, or start one session on it with `claude --model fable` (a `/model` pick persists to later sessions).
- A model newer than your Claude Code build. An alias (`opus`, `sonnet`, `fable`) moves to a new model only on the build that introduced it. A full model ID can still work on an older build, as an unrecognized model: Claude Code 2.1.310 and 2.1.345 ran `claude -p --model claude-sonnet-5-6`, logged `unrecognized_model` and were served by Sonnet 5.6. Such a build assumes the context window (200K before 2.1.323, 1M from it) and sends the shorter system prompt unrecognized models get (names containing `sonnet` or `haiku` too since 2.1.330; `CLAUDE_CODE_SIMPLE_SYSTEM_PROMPT=0` sends the full one). The server can also refuse a build that is too old for a model; Claude Code 2.1.354 reports that as "Claude Code X does not support this model; version Y or newer is required" (wording taken from the 2.1.354 binary; no build was refused in testing).
- Task-tracking tools (`TodoWrite`, `TaskCreate`/`TaskUpdate`/…) are withdrawn on Fable 5, Opus 4.8+/5 and Sonnet 5 as of CC 2.1.233. The shipped skills never named them, but the visible task list is how Claude decomposes work, so the safety module's discipline profile sets `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` in project settings to bring it back; drop the env var if you prefer the leaner transcript.

Most sessions can run primarily on Opus with Haiku subagents for reads. Where cost matters more — drop the project to `sonnet` via `.claude/settings.local.json` (the example file ships the stub).

### Effort level (Pro/Max only)

Effort is saved per model since CC 2.1.251, and the 5.5 generation reset the defaults: Opus 5.5, Sonnet 5.5 and Haiku 5.5 start at `medium`, one level below Opus 5's `high` (Anthropic's own testing puts Opus 5.5 at `medium` at or above Opus 5 at `high` on coding evaluations); Fable 5.1 starts at `high`; and a level saved before per-model effort does not carry to a new model, so a project that ran Opus 5 at `xhigh` quietly moved to `medium` when `opus` became Opus 5.5. The same happens again with Opus 5.6 and Sonnet 5.6 (CC 2.1.354): they start at `medium`, and a level or auto-compact window saved for the 5.5 model does not carry over. Run `/effort high` once per model to save it. The scaffolded `code-reviewer` and `security-auditor` agents pin `effort: high` in their frontmatter, because a review is where the extra verification pays for itself. On the older models the default is already tuned — do **not** manually downgrade to `medium` thinking you're saving tokens. You're not; you're getting a less capable response for the same budget. If you want cheaper, drop to Haiku or use a lighter model. Reserve `effort: low` for skills that are mechanical (e.g. `/sync-docs`, `/check-context`, `/session-retro` — the `eff_effort_minimal` toggle stamps this automatically on those skills' frontmatter). The levels are `low`, `medium`, `high`, `xhigh` and `max`; there is no `minimal`, which earlier configurator releases stamped. In an older scaffold, change it to `low` by hand, or re-run `cc-configure`, which stages the corrected files under `.claude-retrofit/incoming/` for `/retrofit` to apply.

## When you hit the context wall mid-session

1. `/compact` — don't wait for auto-compaction.
2. Check `/context`. Is there a subagent chatting a lot? A file you accidentally pasted in?
3. Start a new session if the task is now ambiguous due to compression. Carry forward the state deliberately via a short pasted summary, not a full transcript.
4. Take the lesson: something was too verbose. Adjust your hooks (less `additionalContext` — on `Stop` that field also continues the turn, which is why the shipped `stop-run-checks` hook reports failures only), prune CLAUDE.md, or split the task.

## Quick-reference checklist

- [ ] CLAUDE.md is under 200 lines.
- [ ] Path-scoped rules handle all per-domain guidance.
- [ ] `/context` shows MCP tool definitions under ~3k tokens (easy with deferral on; if it's far above, check for `alwaysLoad`).
- [ ] No subagent descriptions over ~50 words.
- [ ] `PreCompact` hook snapshots session state.
- [ ] `/cost` and `/context` checked at least weekly.
- [ ] Auto-memory MEMORY.md pruned this quarter.
