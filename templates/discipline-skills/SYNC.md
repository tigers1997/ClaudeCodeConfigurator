# discipline-skills — upstream sync notes (maintainer-internal)

This file is NOT shipped to users. It tracks the diff between this fork and the
upstream `obra/superpowers` plugin so we can keep them aligned over time.

## Source pin

- Upstream: https://github.com/obra/superpowers
- Last synced from: tag **v7.1.0** (released 2026-12-12, commit `522986da`). The
  `claude-plugins-official` marketplace entry still pins v7.0.2 (`22f0b463`) as of
  2026-12-21; we take v7.1.0 for its two safety fixes (executors branch off
  `main`; finishing asks before removing uncommitted files)
- License: MIT (see `LICENSE` in this directory; upstream `LICENSE` unchanged
  v6.3.0 → v7.1.0)
- Copyright: © 2025 Jesse Vincent

**v6.3.0 → v7.1.0 sync notes (2026-12-21).** Six upstream releases (v6.4.0 was
never shipped). Six of the seven forked skills changed; `verification-before-completion`
did not.

- **v6.4.1 (2026-09-19)** — `executing-plans` rebuilt from a 64-line stub into a
  real inline ("Native") mode: the session implements every task itself under the
  same workspace and ledger as SDD, then one whole-branch review. It gains
  `scripts/task-start` and `scripts/task-done`, which call SDD's scripts by
  relative path (`../../subagent-driven-development/scripts`), so the two skills
  must ship side by side. It also now names three skills we don't ship
  (`test-driven-development` as a REQUIRED SUB-SKILL, `systematic-debugging`,
  `requesting-code-review`); see local edit 3. Writing-plans gains a Review Focus
  section and an explicit plan-review gate; brainstorming asks why before what.
- **v6.4.2 (2026-09-25)** — `writing-plans` records decisions, not code; upstream
  removed `writing-plans/plan-document-reviewer-prompt.md` (nothing referenced it).
- **v7.0.0 (2026-10-10)** — `brainstorming` rebuilt from scratch. The
  spike / bounded / architectural checklist of v6.3.0 is gone (so is the old
  local edit that renumbered it); a builder check (`builder-check-prompt.md`, NEW)
  replaces `spec-document-reviewer-prompt.md` (REMOVED). The visual companion is
  offered more often, so the strip in local edit 1 now touches three places.
- **v7.0.1 (2026-10-21)** — SDD's later sections (fix loop, final review,
  report handling, resuming, preflight, batching, cannot-verify, branch guard)
  moved into `references/*.md`, read from disk at the step that needs them,
  because Claude Code re-attaches a skill cut off at 20,000 characters after
  compaction. Our v6.3.0-based SDD was 32,387 bytes with the fix loop, final
  review and finish past the cut; `test-skill-size-under-compaction-cut.sh` now
  guards the line for every forked skill.
- **v7.0.2 / v7.1.0 (2026-11-03 / 12-12)** — `scripts/sdd-repo` (NEW; helpers act
  on the current directory's repo, `-C DIR` for another); executors start a
  branch when on `main`/`master`; finishing lists uncommitted files and asks;
  worktree setup checks local commits are included.

Not forked from these releases: `diagnosing-superpowers` (new in v6.4.1;
diagnoses the upstream plugin's own sessions, so it has nothing to do without
it). Module `paths:` 17 → 27.

**v6.0.2 → v6.3.0 sync notes (2026-08-24).** Four upstream releases since the last
sync, all landing in the seven forked skills:

- **v6.0.3 (2026-06-18)** — SDD scratch files moved out of `.git/` (Claude Code
  denies agent writes there) into a self-ignoring `.superpowers/sdd/` working-tree
  directory resolved by a new shared script, `scripts/sdd-workspace`; `task-brief`
  and `review-package` now call it instead of `git rev-parse --git-path sdd`.
- **v6.1.0 / v6.1.1 (2026-06-30 / 07-02)** — `using-superpowers` bootstrap compressed,
  per-harness tool references pruned, Codex packaging. No content change in the
  seven forked skills; the bootstrap is a skill we replace with our own hook anyway.
- **v6.2.0 (2026-07-24)** — the big one. SDD's workspace is now **plan-scoped**
  (`.superpowers/sdd/<plan-basename>/`; `review-package` gained the plan file as its
  first argument: `review-package PLAN_FILE BASE HEAD`); the review-fix loop resumes
  the implementer instead of dispatching fresh, gets a scoped re-review prompt
  (`re-review-prompt.md`, NEW) and a five-round circuit breaker; SKILL.md is
  reorganized by lifecycle. A library-wide **compression campaign** removed the
  Bottom Line / Key Principles / Advantages / Integration / "Why This Matters"
  sections from `brainstorming`, `verification-before-completion`, `executing-plans`,
  `subagent-driven-development`, `using-git-worktrees` and `writing-plans`, folding
  the load-bearing arguments into Excuse/Reality rationalization tables.
  `finishing-a-development-branch` no longer offers "Discard this work" in its menu
  (discard survives only as an explicit-request path), creates PRs with whichever
  forge tooling is present, and fixes a real bug (worktree path captured before the
  cleanup `cd`). Upstream's SessionStart hook also gained `"shell": "bash"` for
  Windows (CC ≥ 2.1.81 resolves Git Bash directly instead of falling back to
  PowerShell) — the configurator adopted that key on **every** shipped command hook
  in the same release as this sync.
- **v6.3.0 (2026-08-12)** — `brainstorming` now classifies each request as
  **spike / bounded / architectural** and scales the ceremony (only the
  architectural path writes a spec and hands off to `writing-plans`; the approval
  gate never scales). SDD controllers issue recorded **rulings** instead of stalling
  on plan conflicts, the pre-flight conflict scan is written to the ledger as a
  table, small same-shape tasks batch into one dispatch, implementers and reviewers
  are forbidden from spawning their own subagents (duplicate review seats), plans
  carry a `**Spec:**` pointer (`writing-plans` header), and reviewers re-read
  illegible evidence instead of re-running suites. `finishing-a-development-branch`
  stops and asks when `git worktree remove` refuses because of untracked files
  (never `--force` on its own).

Skill inventory unchanged (14/14 upstream; we still fork the same 7). Two files
added to the module's `paths:` (`re-review-prompt.md`, `scripts/sdd-workspace`),
15 → 17 paths.

## What we fork

Seven of the upstream's fifteen skills:

| Skill | File | Notes |
|---|---|---|
| brainstorming | `brainstorming/SKILL.md` | `superpowers:` prefix stripped (2 sites). Visual companion stripped in three places: the trailing `## Visual Companion` section, the "Offer the visual companion" clause and the "Once they've accepted…" paragraph in **Show, don't tell**, and the offer sentences in **Play It Back** (the text sketch stays). `visual-companion.md` and `scripts/` excluded from the module's `paths:` (we don't ship the browser server) |
| writing-plans | `writing-plans/SKILL.md` | `superpowers:` prefix stripped from cross-references (5 sites in v7.1.0) |
| executing-plans | `executing-plans/SKILL.md` | `superpowers:` prefix stripped; the `../using-superpowers/references/` pointer dropped; `test-driven-development` (REQUIRED SUB-SKILL), `systematic-debugging` and `requesting-code-review` replaced, since we ship none of them — see local edit 3. Stays under 20,000 bytes (19,776) only because the replacements are shorter than upstream's text |
| verification-before-completion | `verification-before-completion/SKILL.md` | Verbatim |
| using-git-worktrees | `using-git-worktrees/SKILL.md` | Verbatim |
| subagent-driven-development | `subagent-driven-development/SKILL.md` + `references/*.md` | `superpowers:` prefix stripped (SKILL.md and every reference). The **final whole-branch review** in `references/final-review.md` is pointed at the configurator's `code-reviewer` subagent instead of upstream's `requesting-code-review` template (a skill we don't ship), with a `task-reviewer-prompt.md` fallback when the `commands` module isn't installed. Since v7.0.1 the digraph's final-review node names no template, so it needs no edit |
| finishing-a-development-branch | `finishing-a-development-branch/SKILL.md` | Verbatim |

Supporting prompt templates carried over (verbatim):
- `brainstorming/builder-check-prompt.md` (NEW in v7.0.0; replaces the removed
  `spec-document-reviewer-prompt.md`)
- `subagent-driven-development/implementer-prompt.md`
- `subagent-driven-development/task-reviewer-prompt.md`
- `subagent-driven-development/re-review-prompt.md` (NEW in v6.2.0; the scoped
  re-review used by every fix round)

SDD reference files carried over (NEW in v7.0.1; prefix stripped, `final-review.md`
edited as above): `references/batching.md`, `branch-guard.md`, `cannot-verify.md`,
`final-review.md`, `fix-loop.md`, `handling-reports.md`, `preflight.md`, `resuming.md`.

Supporting scripts carried over (all bash, executable, no `.sh` extension —
matching upstream; verbatim):
- `subagent-driven-development/scripts/sdd-workspace` (NEW in v6.0.3; resolves and
  creates `<repo-root>/.superpowers/sdd/<plan-basename>/`, writing the self-ignoring
  `.gitignore` only when none exists since v7.0.0)
- `subagent-driven-development/scripts/sdd-repo` (NEW in v7.0.2; resolves the repo
  the helpers act on, `-C DIR` for another)
- `subagent-driven-development/scripts/review-package` (`PLAN_FILE BASE HEAD [OUTFILE]`)
- `subagent-driven-development/scripts/task-brief`
- `executing-plans/scripts/task-start`, `executing-plans/scripts/task-done` (NEW in
  v6.4.1; both reach SDD's scripts at `../../subagent-driven-development/scripts`,
  so executing-plans does not work without SDD beside it — the module ships both)

The configurator's exec-bit heuristic honors the source file's user-execute bit,
so the scripts arrive at user installs with `+x`. On a Windows checkout
(`core.filemode=false`) a new script's index mode must be set explicitly —
`git add --chmod=+x <path>` — or it lands in the repo as `100644`.

## What we don't fork

Eight upstream skills are intentionally excluded:

- `using-superpowers` — replaced by our slimmer `hooks/sessionstart-discipline.sh` bootstrap
- `dispatching-parallel-agents` — overlaps `multi-agent/dot-claude/rules/multi-agent-guardrails.md`
- `requesting-code-review` — overlaps the configurator's `/review-branch` skill + `code-reviewer` agent. Both upstream references to it (SDD's `references/final-review.md` and executing-plans' Final Review) are rewritten to use that agent; no broken link remains
- `receiving-code-review` — not surfaced today; reconsider in a later sync
- `systematic-debugging` — overlaps the configurator's `/investigate` skill; executing-plans' one reference points there
- `test-driven-development` — executing-plans made it a REQUIRED SUB-SKILL in v6.4.1; we state its core rule inline there instead (local edit 3). TDD is otherwise carried by `writing-plans`' RED-GREEN task structure and `implementer-prompt.md`'s evidence format
- `writing-skills` — too meta for the configurator's default kit; skill authors install full superpowers
- `diagnosing-superpowers` — NEW in v6.4.1; diagnoses sessions of the upstream plugin itself

Also explicitly excluded at the file level (subdirectories of forked skills we don't carry):

- `brainstorming/visual-companion.md` — the browser-companion long-form guide
- `brainstorming/scripts/` — the visual companion's Node server (`server.cjs`, `helper.js`, `frame-template.html`, `start-server.sh`, `stop-server.sh`); we don't ship a browser companion at all

## Sync workflow

1. Watch `obra/superpowers` releases. Latest known: **v7.1.0 (2026-12-12)**.
2. When a new release ships, diff each of the seven forked skills. Either point at
   the plugin cache (`~/.claude/plugins/cache/<marketplace>/superpowers/<VERSION>/skills`)
   or clone the tag:
   ```bash
   git clone --depth 1 --branch v<NEW_VERSION> https://github.com/obra/superpowers.git /tmp/sp
   SP=/tmp/sp/skills
   for s in brainstorming writing-plans executing-plans verification-before-completion using-git-worktrees subagent-driven-development finishing-a-development-branch; do
       diff -ur templates/discipline-skills/$s $SP/$s
   done
   ```
   On a Windows checkout with `core.autocrlf=true`, textually identical files diff
   as whole-file changes (CRLF vs LF) — compare with `diff --strip-trailing-cr`
   before treating a file as changed. For a large release it is simpler to copy
   the upstream skill directories over ours (minus the file-level exclusions),
   commit that, then re-apply the local edits as a second commit.
3. For each meaningful upstream change, port the substance and re-apply the local edits documented below. Cosmetic edits (whitespace, anchor tweaks) skip.
4. **File-list change check.** If an upstream skill gained/lost files (v6.0.3 added `scripts/sdd-workspace`; v6.2.0 `re-review-prompt.md`; v6.4.1 executing-plans' `scripts/`; v6.4.2 and v7.0.0 removed both document-reviewer prompts; v7.0.0 added `builder-check-prompt.md`; v7.0.1 SDD's `references/`; v7.0.2 `scripts/sdd-repo`), update **both** the `paths:` list in `config_schema.py` (discipline-skills module) and the lists above, plus `test/discipline-skills/test-module-files-exist.sh` and `test-scaffold-installs-skills.sh`, then regenerate the `expected-tree.txt` snapshots under `examples/` and `templates/INDEX.md` (`python3 configure.py --write-index`).
5. **Exec-bit check.** If new scripts ship without a `.sh` extension, confirm they have exec bits in the upstream tree (`ls -l`), that the configurator's `executable` heuristic (`configure.py`, the two `collect_files` call sites) still picks them up, and that the git index mode is `100755` (`git ls-files -s`).
6. **Reference check.** Grep the shipped files for every upstream skill we don't fork (the list above) and fix each hit; a new one usually means upstream added a cross-reference. Check every relative `.md` link and every `scripts/<name>` mention resolves inside the fork.
7. **Size check.** `test-skill-size-under-compaction-cut.sh` fails at 20,000 bytes per SKILL.md. A local edit that adds text can push a skill over even when upstream's copy is under; keep replacements shorter than what they replace.
8. Update the "Source pin" line at the top of this file with the new version + date, and add a brief delta paragraph.
9. Mention the bump in the release CHANGELOG entry.
10. Run `test/discipline-skills/` to confirm no regressions.

## Local edits — the canonical list

When porting a new upstream release, re-apply ALL of these. The fast path is
`sed -i 's/superpowers://g'` over every shipped `.md` file (SKILL.md files,
prompts and `references/`), plus the targeted edits in items 1, 3 and 4 below.
Verify with a grep over every shipped file for `superpowers:`,
`requesting-code-review`, `using-superpowers`, `test-driven-development`,
`systematic-debugging`, `diagnosing-superpowers`, and `visual-companion` /
`Visual Companion` / `visual companion` — all must come back empty.

1. **brainstorming/SKILL.md** — remove the trailing `## Visual Companion` section. In **Show, don't tell**, replace "Offer the visual companion (below) when the look itself is theirs to decide:" with "Sketch it whenever the look itself is theirs to decide:" and delete the "Once they've accepted, use it for mockups…" paragraph after the list. In **Play It Back**, keep "If so, put a text sketch next to the description." and delete the two sentences after it (the offer and the mockup).
2. **writing-plans/SKILL.md** — strip the `superpowers:` prefix from every cross-skill reference.
3. **executing-plans/SKILL.md** — strip the prefix, then:
   - When to Use: "Your harness has no subagent tool (see the per-platform references in `../using-superpowers/references/`)." → "Your harness has no subagent tool."
   - Digraph (3 sites): `Code wrong? systematic-debugging` → `Code wrong? Root-cause it (/investigate)`.
   - Setup: replace the `**REQUIRED SUB-SKILL:** load test-driven-development now…` paragraph with *"**TDD governs every step below:** watch each new test fail for the expected reason, write the least code that passes, then run the project's whole test command, not just your file."*
   - Work the steps: "order under test-driven-development, loaded at setup." → "order, test first, as Setup says."; "Use systematic-debugging." → "Use `/investigate` if this project has it."
   - Final Review: "using requesting-code-review's [code-reviewer.md](../requesting-code-review/code-reviewer.md)" → "using the `code-reviewer` subagent (or, if this project lacks one, a general-purpose one with [task-reviewer-prompt.md](../subagent-driven-development/task-reviewer-prompt.md) on the whole branch)".
4. **subagent-driven-development/references/final-review.md** — replace "using requesting-code-review's [code-reviewer.md](../../requesting-code-review/code-reviewer.md)." with *"using this project's `code-reviewer` subagent (`.claude/agents/code-reviewer.md`, shipped by the configurator's `commands` module; if it isn't installed, dispatch a general-purpose subagent with [task-reviewer-prompt.md](../task-reviewer-prompt.md) scoped to the whole branch)."*
5. **hooks/sessionstart-discipline.sh** (ours, not upstream's) — the bootstrap names the seven skills and the process-before-implementation order, not their descriptions (Claude reads those from each SKILL.md). Update it only when a skill is added, removed or renamed, or moves between the two groups; `test/efficiency-placeholder/test-context-budget.sh` caps it at 800 characters.

Retired edits (kept for archaeology): the v5-era "embed `code-reviewer.md` inline in `code-quality-reviewer-prompt.md`" rewrite (file gone since v6.0.0); the v6.0.x "remove the `requesting-code-review` / `Subagents should use: test-driven-development` lines from `## Integration`" edits (section gone since v6.2.0); the v6.x executing-plans "Tell your human partner that Superpowers works much better…" note rewrite (note gone since v6.4.1); the v6.3.0 brainstorming Architectural-checklist renumbering and SDD digraph node relabel (checklist gone since v7.0.0; node names no template since v7.0.1). If a future upstream re-introduces any of them, revisit.

## Why we forked rather than depending on the upstream plugin

See `docs/10-plugin-ecosystem.md` § "Discipline skills: bundled vs. upstream plugin" for the full rationale. Short version: about 1,060 tokens saved per session, curation control (we pick what ships), rugpull immunity (upstream removed three slash commands in v5.1.0 — bit us once already), and the configurator's existing module pipeline gives us a clean distribution path. The v6.x multi-harness expansion (Codex, Copilot, Cursor, Pi, Hermes, Devin, Antigravity) widens the gap between "what we ship" and "what the full plugin offers" — users wanting cross-harness support should install the upstream plugin; users on Claude Code who want a smaller, curated kit use ours.
