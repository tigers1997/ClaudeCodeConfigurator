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

All of it is re-sent on every turn, and while the cache is warm the unchanged start of each request is read from the prompt cache at the cheaper cached-token rate; see [The prompt cache](#the-prompt-cache).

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
- `/compact` summarizes the conversation. Run it at a natural break, such as between tasks or before a handoff, so auto-compaction doesn't fire mid-task. To abandon a path, `/rewind` to an earlier turn instead: that returns to a prefix the cache may still hold, while a compaction builds a new one.
- Auto-compaction fires at the **auto-compact window**, not at the model's full context window. On models with a native 1M window (Fable, Opus 4.7 and later, Sonnet 5 and later, Haiku 5.5) the default window, `auto`, is 400K since CC 2.1.334, so a session compacts at about 367K tokens; before 2.1.334 it ran to about 967K. Compacting sooner keeps later requests smaller. Some sessions still get a larger window, such as a resumed conversation that is already past 400K ([model-config docs](https://code.claude.com/docs/en/model-config#context-window-and-auto-compaction)).
- `/autocompact` with no value shows the window. `/autocompact 1M` restores the full window for the current model, and the size is saved per model (CC 2.1.288+); a window saved for a 5.5 model does not carry over to 5.6. `claude --autocompact 500k` sets it for one launch, `autoCompactWindow` in a settings file sets it for every model (a size `/autocompact` saved for a model in the same file wins for that model), and the `CLAUDE_CODE_AUTO_COMPACT_WINDOW` variable overrides all of these. In the variable a bare number counts tokens, so `200` is raised to the 100K minimum: write `200k` (suffixes since 2.1.304). A subagent's `autoCompactWindow` frontmatter (2.1.296) can lower its own window, never raise it. `autoCompactWindow` is not in SchemaStore's settings schema yet, so an editor that validates against it may flag the key.
- When each request carries more than about 180K tokens of system prompt, tools and instruction files, Claude Code raises the window for that conversation and says so ("Raised this conversation's auto-compact window"). Trim the tools and instruction files instead (lever 1): a smaller window can refill right after each compaction.
- Use the `PreCompact` hook to save a durable snapshot before state is lost.

### 6. Scoped reads
Teach Claude (in CLAUDE.md rules) to prefer `grep` / structured search over `cat entire-file.md`. Read only what's needed.

## Context bloat: the hidden problem

Common causes:

- **Over-general MCP config.** A broad server costs little while its tools stay deferred, but it still adds a process, an auth prompt, and more ways for the model to pick the wrong tool — and it burns tokens every session if you set `alwaysLoad: true`.
- **Fat CLAUDE.md.** Every subdirectory loads its nested CLAUDE.md too when Claude reads files there. If every subdir has a 300-line CLAUDE.md, you're spending hugely.
- **Eager skills with `disable-model-invocation: false`.** Claude scans skill descriptions at every turn to decide whether to invoke. Many skills with long descriptions = real token cost. The shipped commands that only you run — `/retrofit`, `/verify-setup`, `/freeze`, `/unfreeze`, `/guard`, `/careful`, `/sync-docs`, `/check-context`, `/session-retro` — set `disable-model-invocation: true`: you still type them, Claude no longer sees their descriptions or runs them itself (so it cannot lift a `/freeze` through `/unfreeze`; a Bash `rm` of the marker is still up to your permission mode), a scheduled task or `/loop` cannot run them, and the `small-team` scaffold's skill listing drops from 610 to 355 description words. `test/efficiency-placeholder/test-context-budget.sh` holds CLAUDE.md's length, the skill and agent descriptions (under 500 words together without `--harness` options, the scaffold's own rule) and the discipline SessionStart bootstrap to a budget.
- **Auto-memory gone wild.** `/memory` shows what's been saved. If MEMORY.md has years of stale notes, prune it or disable auto-memory.

## The prompt cache

Claude Code re-sends the whole context on every turn: the system prompt and tool definitions, then CLAUDE.md, auto memory and unscoped rules, then the conversation. The API caches by exact prefix match, so while the cache is warm the part that did not change is read at the cached-token rate and only the new part is processed in full. A change anywhere in the prefix reprocesses everything after it; there is no per-file caching ([prompt-caching docs](https://code.claude.com/docs/en/prompt-caching)).

**How long it stays warm.** Each cache hit resets the timer. On a Claude subscription within its included usage, the main conversation gets a one-hour cache, and subagents, compaction and most other side requests get five minutes. With an API key, a cloud provider, or usage credits past the plan's limit, every request gets five minutes. Since CC 2.1.242, `promptCacheTtl` (main conversation) and `subagentPromptCacheTtl` (everything else) take `5m` or `1h`. With an API key, `"promptCacheTtl": "1h"` keeps the cache through longer breaks, at a higher cache-write rate. Neither key is in SchemaStore's schema yet.

**What costs a cache miss.** After each of these, the next turn writes part or all of the prefix to the cache at the cache-write rate, rather than reading it at the much cheaper cached-token rate, once:
- Switching models with `/model`: each model has its own cache, so the whole context is re-read. Pick the model at the start of a session.
- Changing the effort level on most models, or on any model with `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS` set or a HIPAA configuration. Fable 5.1+, Opus 5.5+, Sonnet 5.5+ and Haiku 5.5 keep the cache with an API key or a subscription, and on Bedrock, Google Cloud or a Claude apps gateway from CC 2.1.347.
- Turning fast mode on or off.
- Adding or removing tool definitions that load up front: with tool search off or unavailable, or for a server set to `alwaysLoad: true`. Deferred tools, the default, keep the tool list from the conversation's first request for the whole conversation, so a server connecting mid-session doesn't touch the cache.
- `/compact` or auto-compaction: the conversation is replaced by a summary, so that part of the prefix is rebuilt; the system prompt and tools before it can still be read from the cache.
- Upgrading Claude Code: the first conversation after an upgrade builds its cache from the top.

**What keeps it:** editing files, editing CLAUDE.md mid-session, changing the permission mode or output style, invoking skills, `/rewind`, and spawning a subagent. Two exceptions are model switches: a skill or command whose `model:` differs from the session's (no shipped skill sets one), and entering or leaving plan mode under `opusplan`. Loading a plugin's skills, commands, agents and hooks never invalidates it. Claude Code reads the root and user CLAUDE.md at session start, so a mid-session edit takes effect after `/clear`, `/compact` or a restart.

**Idle compaction.** A conversation of 200K+ tokens on the one-hour cache, left idle for about an hour, is compacted before the cache expires, so the next message doesn't reprocess it all: in the terminal since CC 2.1.299, and in the VS Code chat panel and the Desktop app's Code tab since 2.1.314. To keep the full history, set `"idleCompaction": false` (2.1.290+; fully honoured from 2.1.349, which fixed a summary still replacing the conversation on return) in any settings file (`settings.local.json.example` ships the stub; the key is not in SchemaStore's schema yet), or use the Idle compaction row in `/config` (2.1.302+).

**Checking it.** `/cost` (or `/usage`) shows a `Prompt cache (main)` line after the first response (CC 2.1.251+): the session's hit ratio, misses, whether the cache is warm, and from 2.1.260 the likely cause of the last miss. Status line scripts get the same numbers in a `prompt_cache` object. Many reads and few writes means the cache is working. Writes also grow with new content, such as a large file read each turn, so check the misses and the last miss's cause before hunting for something that changes the prefix. The `DISABLE_PROMPT_CACHING*` variables are for debugging; leave them unset.

## How to measure

Every session:
- `/context` → see what's loaded (CLAUDE.md, rules, tools, memory). Its percentages are shares of the auto-compact window, not of the full context window.
- `/cost` → see spend-to-date and the prompt-cache line.
- `/autocompact` → see the auto-compact window the session uses.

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
- [ ] Model and effort are picked at the start of a session, not switched mid-task.
- [ ] `/cost` and `/context` checked at least weekly.
- [ ] Auto-memory MEMORY.md pruned this quarter.
