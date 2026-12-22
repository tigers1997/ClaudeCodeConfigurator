#!/usr/bin/env python3
"""
cc-configure — CLI for the Claude Code project configurator.
Runs on headless Debian (or anywhere with Python 3.8+). Pure stdlib.

Usage:
  configure.py                              # 6-question quick mode (default)
  configure.py --detailed                   # full 50-field intake (v1 behavior)
  configure.py --persona solo-newer --yes   # non-interactive, persona-driven
  configure.py --persona solo-newer --yes --harness gemini   # also serve Gemini CLI
  configure.py --dir /path/to/project       # target a different directory
  configure.py --config .claude-config.json # non-interactive from a saved file
  configure.py --yes \
               --modules core,safety,git-workflow,token-efficiency,commands \
               --yes                        # non-interactive with explicit modules
  configure.py --save-config path.json      # save answers without scaffolding
  configure.py --dry-run                    # show what would be written
"""
import argparse
import base64
import json
import os
import shutil
import stat
import sys
import time
from pathlib import Path

# Load the shared schema from next to this script.
REPO_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))
try:
    from config_schema import (
        CLAUDE_CODE_COMPAT, MODULES, FORM_SCHEMA, STACK_PRESETS, _DEFAULT_STACK,
        target_path_for, PERSONAS, KNOWN_HOOK_EVENTS, RESERVED_SKILL_NAMES,
        RESERVED_SKILL_NAME_EXCEPTIONS, HARNESSES, AGENTS_MD_SPLIT_HEADINGS,
        STACK_PRESET_EXTRAS, STACK_SLUGS,
    )
except ImportError:
    print("ERROR: config_schema.py must be in the same directory as configure.py.", file=sys.stderr)
    sys.exit(2)

# Windows defaults stdout/stderr to a legacy code page (cp1252 on en-US), which
# cannot encode the arrows, em-dashes and check marks this CLI prints: the encode
# raises UnicodeEncodeError and takes the whole run down. Python already uses
# UTF-8 for a *real* Windows console, so this bites hardest when output is piped
# or redirected — CI logs, `cc-configure > setup.log`, an editor terminal pane,
# and `python3 configure.py --check`, the command CONTRIBUTING hands new
# contributors. Retag both streams where the runtime allows it; errors="replace"
# keeps a console that still cannot render a glyph from killing the process.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass


TEMPLATE_DIR = REPO_ROOT / "templates"
BASE_SETTINGS_PATH = TEMPLATE_DIR / "core" / "dot-claude" / "settings.json"

CC_VERSION = "2.7.0"

# -----------------------------------------------------------------------------
# Colored output (only if stdout is a TTY and NO_COLOR isn't set)
# -----------------------------------------------------------------------------
USE_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def _c(s, code):
    if not USE_COLOR:
        return s
    return f"\033[{code}m{s}\033[0m"


def bold(s): return _c(s, "1")
def dim(s): return _c(s, "2")
def blue(s): return _c(s, "34")
def green(s): return _c(s, "32")
def yellow(s): return _c(s, "33")
def red(s): return _c(s, "31")


# -----------------------------------------------------------------------------
# Defaults from schema
# -----------------------------------------------------------------------------
def default_form_values():
    out = {}
    for section in FORM_SCHEMA:
        for f in section["fields"]:
            out[f["key"]] = f["default"]
    return out


def default_selected():
    # Required modules always, plus a sensible baseline.
    selected = {m["id"] for m in MODULES if m.get("required")}
    selected.update({"safety", "git-workflow", "commands",
                     "token-efficiency",
                     "recommend-plugins"})
    return resolve_dependencies(selected)


def pick_persona_modules(persona: str) -> tuple:
    """Resolve a persona name to (module set, module_flags dict).
    Unknown persona falls back to ('custom', defaults). Required modules
    are always included."""
    p = PERSONAS.get(persona, PERSONAS["custom"])
    required = {m["id"] for m in MODULES if m.get("required")}
    return set(p["modules"]) | required, dict(p["module_flags"])


def infer_persona(selected: set, module_flags: dict) -> str:
    """Score each non-custom persona by how well it matches a translated
    user config; return the closest match or 'custom' if no persona scores
    above 0.5. Used as the default for the v1-upgrade NOTICE prompt so
    users with v1 configs get a sensible inferred suggestion instead of
    a blind 'custom' default.

    Scoring: Jaccard similarity on module sets (weight 0.7) + flag-match
    ratio (weight 0.3). Threshold 0.5 keeps idiosyncratic configs from
    being mislabeled as one of the canonical personas."""
    required = {m["id"] for m in MODULES if m.get("required")}
    sel = set(selected) | required
    best_name, best_score = "custom", 0.0
    for name, p in PERSONAS.items():
        if name == "custom":
            continue
        p_modules = set(p["modules"]) | required
        intersect = len(sel & p_modules)
        union = len(sel | p_modules)
        mod_score = intersect / union if union else 0.0
        flag_total = 0
        flag_matches = 0
        for mid, persona_flags in p.get("module_flags", {}).items():
            user_flags = module_flags.get(mid, {})
            for key, val in persona_flags.items():
                flag_total += 1
                if user_flags.get(key) == val:
                    flag_matches += 1
        flag_score = flag_matches / flag_total if flag_total else 0.0
        score = mod_score * 0.7 + flag_score * 0.3
        if score > best_score:
            best_name, best_score = name, score
    return best_name if best_score >= 0.5 else "custom"


def apply_persona_defaults(persona: str, form_values: dict) -> dict:
    """Apply a persona's form_overrides to form_values, OVERRIDING any existing
    values. Caller is responsible for ordering: apply persona defaults BEFORE
    collecting user-explicit input so that explicit user choices take precedence.

    Design note: spec said setdefault() ("only setting keys not already explicitly
    set"), but default_form_values() pre-fills ALL keys with schema defaults —
    so setdefault() would never override anything in practice.  Direct assignment
    is the correct implementation: persona overrides WIN over schema defaults,
    but user-explicit values set AFTER this call will override persona picks."""
    p = PERSONAS.get(persona, PERSONAS["custom"])
    for k, v in p["form_overrides"].items():
        form_values[k] = v
    return form_values


PLACEHOLDER_TEMPLATES = {
    "goals": ('[TODO: replace with your project goals, one per line.\n'
              ' e.g., "Ship the core feature reliably."\n'
              ' e.g., "Keep CI green on every push."]'),
    "non_goals": ('[TODO: replace with your non-goals, one per line.\n'
                  ' e.g., "No multi-tenancy."\n'
                  ' e.g., "No custom UI framework."]'),
    "common_instructions": ('[TODO: replace with project-specific instructions.\n'
                            ' e.g., "Prefer editing existing files over creating new ones."]'),
    "known_gotchas": ('[TODO: replace with gotchas Claude should know about.\n'
                      ' e.g., "Run migrations before tests on a fresh clone."]'),
    "pointers": ('[TODO: replace with @-imports.\n'
                 ' e.g., "@docs/architecture.md — system diagram and boundaries"]'),
    "repo_url": ('[TODO: replace with your repo URL.\n'
                 ' e.g., "git@github.com:owner/repo.git"\n'
                 ' or "https://github.com/owner/repo.git"]'),
}

# Legacy default that pre-dated the [TODO:] treatment. Recognized as
# "user didn't set this" so saved v2.3.x configs upgrade silently.
_LEGACY_REPO_URL_DEFAULT = "git@github.com:user/repo.git"


def normalize_conditional_placeholders(form_values: dict) -> None:
    """Inject [TODO:] placeholders for fields whose treatment depends on the
    value the user supplied, not on the persona. Currently: `repo_url` — an
    empty string or the legacy literal default both mean "unset", so we stamp
    the [TODO:] template; an explicit value passes through. Idempotent: a
    pre-stamped [TODO:] value is left alone."""
    rv = form_values.get("repo_url", "")
    if isinstance(rv, str) and rv.strip() in ("", _LEGACY_REPO_URL_DEFAULT):
        form_values["repo_url"] = PLACEHOLDER_TEMPLATES["repo_url"]


def inject_placeholders(form_values: dict, persona: str):
    """Replace selected documentation fields with [TODO:] placeholders for the
    persona's `use_placeholders_for` list. Greppable + idempotent: re-running
    against an already-placeholdered field is a no-op (same string)."""
    p = PERSONAS.get(persona, PERSONAS["custom"])
    for key in p.get("use_placeholders_for", []):
        if key in PLACEHOLDER_TEMPLATES:
            form_values[key] = PLACEHOLDER_TEMPLATES[key]


def resolve_dependencies(selected: set) -> set:
    """Expand `selected` to include every module's transitive `dependsOn`.
    Keeps users from ending up with a module selected but one of its declared
    dependencies deselected."""
    by_id = {m["id"]: m for m in MODULES}
    out = set(selected)
    changed = True
    while changed:
        changed = False
        for mid in list(out):
            for dep in by_id.get(mid, {}).get("dependsOn", []):
                if dep not in out:
                    out.add(dep)
                    changed = True
    return out


# -----------------------------------------------------------------------------
# Harnesses (agent tools besides Claude Code that the scaffold also serves)
# -----------------------------------------------------------------------------
# The modules that mark a harness as selected. --harness and the quick-mode
# harness question add and remove ONLY these; every other module stays as the
# persona / --modules chose it. resolve_dependencies() re-adds agents-md for a
# harness module that depends on it.
HARNESS_MODULES = {h["module"] for h in HARNESSES.values()}


def harnesses_from_selected(selected) -> list:
    """Harness ids whose marker module is selected, in HARNESSES order."""
    return [hid for hid, h in HARNESSES.items() if h["module"] in selected]


def parse_harness_arg(spec: str) -> list:
    """--harness value -> harness ids. `claude-code` (always on) and `none` are
    accepted no-ops, so `--harness claude-code` means "Claude Code only".
    Raises ValueError on an unknown id; the caller prints [ ERROR ] and exits 2."""
    ids = []
    for tok in (t.strip().lower() for t in spec.split(",")):
        if not tok or tok in ("claude-code", "claude", "none"):
            continue
        if tok not in HARNESSES:
            raise ValueError(
                "--harness: unknown harness {!r} (known: claude-code, {})".format(
                    tok, ", ".join(HARNESSES)))
        if tok not in ids:
            ids.append(tok)
    return ids


def apply_harnesses(selected, harness_ids: list) -> set:
    """Replace the harness modules in `selected` with the ones `harness_ids`
    imply, then re-resolve dependencies."""
    out = set(selected) - HARNESS_MODULES
    out.update(HARNESSES[h]["module"] for h in harness_ids)
    return resolve_dependencies(out)


# -----------------------------------------------------------------------------
# Config persistence
# -----------------------------------------------------------------------------
def load_config(path: Path) -> dict:
    raw = json.loads(path.read_text(encoding="utf-8"))
    # Translate any legacy module IDs (lockdown / token-efficiency-pro /
    # commands-core / agents) the same way the --modules CLI path does, so
    # saved v1 configs upgrade in place and deprecations surface uniformly.
    selected, module_flags, deprecations = translate_legacy_modules(
        set(raw.get("selected", default_selected())),
        raw.get("module_flags", {}),
    )
    out = {
        "formValues": {**default_form_values(), **raw.get("formValues", {})},
        "selected": selected,
        "module_flags": module_flags,
        "persona": raw.get("persona", "custom"),
        "schema_version": raw.get("schema_version", 1),
    }
    if deprecations:
        out["_deprecations"] = deprecations
    return out


def write_text_lf(path: Path, content: str):
    """Write text with LF line endings on every platform.

    Path.write_text() opens in text mode with newline=None, which translates
    "\n" to os.linesep — so scaffolding from Windows wrote CRLF into every
    generated file. That is harmless *on* Windows (Git Bash strips the CR), but
    the shebang then carries one, and the moment that .claude/ is committed and
    cloned on Linux or macOS every hook dies with
    "bad interpreter: /usr/bin/env bash^M". Templates are read with universal
    newlines, so `content` is already LF-normalized by the time it lands here.

    (Path.write_text only gained a `newline` parameter in 3.10; this project's
    floor is 3.8, hence the explicit open().)
    """
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


def _append_managed_block(path: Path, lines: list, marker: str) -> bool:
    """Append a configurator-managed block to a plain-text list file
    (.gitignore, .gitattributes), or line-level-union it in when a block from a
    prior scaffold is already present. Returns True if anything was written.

    Comments are not re-appended and the user's own lines are never touched, so
    an in-place upgrade delivers rules added by a later configurator version
    instead of silently no-op'ing or duplicating the whole block.
    """
    if not lines:
        return False
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if marker not in existing:
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            if existing and not existing.endswith("\n"):
                fh.write("\n")
            fh.write("\n" + "\n".join(lines) + "\n")
        return True
    present = {ln.strip() for ln in existing.splitlines()}
    missing = [ln for ln in lines
               if ln.strip() and not ln.lstrip().startswith("#")
               and ln.strip() not in present]
    if missing:
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            if not existing.endswith("\n"):
                fh.write("\n")
            fh.write("\n".join(missing) + "\n")
        return True
    return False


def save_config(config: dict, path: Path):
    write_text_lf(path, json.dumps({
        "schema_version": 2,
        "persona": config.get("persona", "custom"),
        "module_flags": config.get("module_flags", {}),
        "formValues": config["formValues"],
        "selected": sorted(config["selected"]),
    }, indent=2) + "\n")


# -----------------------------------------------------------------------------
# Placeholder substitution + merge logic (mirrors configurator.html's JS)
# -----------------------------------------------------------------------------
def lines_to_bullets(text: str) -> str:
    if not text or not text.strip():
        return "(none specified)"
    return "\n".join(f"- {l.strip()}" for l in text.splitlines() if l.strip())


def lines_to_pointers(text: str) -> str:
    if not text or not text.strip():
        return ""
    return "\n" + "\n".join(f"- {l.strip()}" for l in text.splitlines() if l.strip())


def build_efficiency_rules(v: dict, tier: str = "basic") -> str:
    rules = []
    if v.get("eff_scoped_reads"):
        rules.append("- **Scoped reads.** Read only the slice you need. Use `Read` with `offset` + `limit` for large files.")
    if v.get("eff_grep_over_cat"):
        rules.append("- **Grep over cat.** Prefer `grep` / `rg` for anything over 50 lines.")
    if v.get("eff_bash_narrowing"):
        rules.append("- **Narrow bash.** `git diff --stat` before `git diff`; `git log -5` before `git log`; `head`/`tail` when peeking.")
    if v.get("eff_reset_rhythm"):
        rules.append("- **Reset rhythm.** Task boundary: `/compact \"focus hint\"`. Task shift: `/clear`. Past 40% context: start fresh with a pasted summary.")
    if v.get("eff_plan_mode"):
        rules.append("- **Plan mode is cheap.** Read-only, no tool-output accumulation. First 2-3 turns of any non-trivial task.")
    if v.get("eff_haiku_first"):
        rules.append("- **Haiku-first for reads.** Send read-only lookups and mechanical work (docs, test runs) to subagents on haiku or sonnet rather than the session model.")
    if v.get("eff_desc_budget"):
        rules.append("- **Description budget.** Keep skill + subagent descriptions under ~500 words total \u2014 they load every turn.")
    cap = v.get("eff_bash_max_lines")
    if cap and cap != "disabled":
        rules.append(f"- **Bash output cap.** Long output truncated past {cap} lines; full log goes to `.claude/logs/`. `tail` it if you need the rest.")

    pro_body = ""
    if tier == "pro":
        pro_body = (TEMPLATE_DIR / "token-efficiency/pro/efficiency-rules-claude-md.md").read_text(encoding="utf-8").rstrip()

    if not rules and not pro_body:
        return ""

    parts = ["## Token efficiency rules"]
    if rules:
        parts.append("\n".join(rules))
    if pro_body:
        parts.append(pro_body)
    return "\n\n".join(parts)


def compute_recommended_plugins(form_values):
    """Stack-specific plugin recommendations from form answers. Returns a
    markdown table body (or a no-match note). Always-recommended plugins
    live in the static template; only stack-specific picks come from here."""
    rows = []

    lang = (form_values.get("language") or "").lower()
    if "python" in lang:
        rows.append(("pyright-lsp", "Python type checking + code intelligence"))
        rows.append(("pydantic-ai", "Up-to-date Pydantic patterns and decision trees"))
        rows.append(("microsoft-docs", "Official Microsoft + Azure docs lookup"))
    if "typescript" in lang or "javascript" in lang or "node" in lang:
        rows.append(("typescript-lsp", "TypeScript / JavaScript code intelligence"))
    # Match Go but avoid false positives like "Mongo" or "Mango".
    if any(tok == "go" for tok in lang.replace(",", " ").split()):
        rows.append(("gopls-lsp", "Go language server + refactoring"))
    if "rust" in lang:
        rows.append(("rust-analyzer-lsp", "Rust code intelligence"))
    if "ruby" in lang:
        rows.append(("ruby-lsp", "Ruby language server + analysis"))
    if "elixir" in lang:
        rows.append(("elixir-ls-lsp", "Elixir language server (ElixirLS)"))
    if "swift" in lang:
        rows.append(("swift-lsp", "Swift language server (SourceKit-LSP)"))
    if any(tok in lang for tok in ("c#", "csharp", "dotnet", ".net")):
        rows.append(("csharp-lsp", "C# language server"))
    if any(tok in lang for tok in ("java ", "kotlin")):
        rows.append(("jdtls-lsp" if "kotlin" not in lang else "kotlin-lsp",
                     "JVM language server"))
    if "php" in lang:
        rows.append(("php-lsp", "PHP language server (Intelephense)"))

    db = (form_values.get("database") or "").lower()
    framework_l = (form_values.get("framework") or "").lower()
    if "postgres" in db:
        if "prisma" in db or "prisma" in framework_l:
            rows.append(("prisma", "Prisma migrations + SQL via MCP"))
        if "neon" in db:
            rows.append(("neon", "Neon Postgres project + branch management"))
        rows.append(("cloud-sql-postgresql", "Cloud SQL Postgres CRUD + schema (or planetscale / supabase if you host elsewhere)"))
    if "mongo" in db:
        rows.append(("mongodb", "MongoDB MCP + skills"))
    if "supabase" in db or "supabase" in framework_l:
        rows.append(("supabase", "Supabase DB + auth + storage + realtime"))
    if any(tok in db for tok in ("cockroach", "crdb")):
        rows.append(("cockroachdb", "CockroachDB cluster management"))
    if "pinecone" in db:
        rows.append(("pinecone", "Pinecone vector DB"))

    if "next" in framework_l:
        rows.append(("frontend-design", "Distinctive frontend interfaces (Tailwind, shadcn)"))
        rows.append(("vercel", "Vercel deployment + build management"))
    if "expo" in framework_l or "react native" in framework_l:
        rows.append(("expo", "Expo build / deploy / upgrade for React Native"))
    if "rails" in framework_l:
        rows.append(("rails-query", "Read-only DB queries against a Rails app"))
    if "laravel" in framework_l:
        rows.append(("laravel-boost", "Laravel development toolkit MCP"))
    if "shopify" in framework_l:
        rows.append(("shopify-ai-toolkit", "18 development skills for the Shopify platform"))

    if (form_values.get("stack_preset") or "").startswith("Microsoft data"):
        rows.append(("microsoft-docs", "Official Microsoft + Azure docs lookup"))
    if form_values.get("mcp_github"):
        rows.append(("github", "Official GitHub MCP (replaces the configurator's wired version)"))
    if form_values.get("mcp_playwright") and not any(r[0] == "playwright" for r in rows):
        rows.append(("playwright", "Browser automation + E2E testing MCP"))
    if form_values.get("mcp_context7"):
        rows.append(("context7", "Live library docs lookup (Upstash Context7)"))

    deployment = (form_values.get("deployment") or "").lower()
    if "aws" in deployment or "lambda" in deployment or "fargate" in deployment:
        rows.append(("aws-serverless", "AWS Serverless: design, build, deploy, debug"))
    if "azure" in deployment:
        rows.append(("azure", "Azure expert mode (Azure MCP server)"))
    if "fly.io" in deployment or "flyctl" in deployment:
        rows.append(("railway", "Adjacent platform (no Fly plugin yet); Railway covers similar ground"))

    obs = (form_values.get("observability") or "").lower()
    if "sentry" in obs:
        rows.append(("sentry", "Sentry error monitoring integration"))
    if "datadog" in obs:
        rows.append(("datadog", "Datadog APM + logs + metrics"))
    if "logfire" in obs:
        rows.append(("logfire", "Logfire observability for Python (FastAPI/Django/Flask)"))
    if "newrelic" in obs.replace(" ", "") or "honeycomb" in obs:
        rows.append(("posthog", "Adjacent observability (PostHog) — not a direct match for what you wrote, but worth a look"))

    # De-dup while preserving order.
    seen = set()
    deduped = []
    for name, why in rows:
        if name in seen:
            continue
        seen.add(name)
        deduped.append((name, why))

    if not deduped:
        return ("_No stack-specific recommendations matched. The always-recommended "
                "set above is a strong universal baseline; install `claude-code-setup` "
                "and ask Claude \"recommend automations for this project\" for "
                "codebase-aware additions._")

    lines = ["| Plugin | Why | Install |", "|---|---|---|"]
    for name, why in deduped:
        lines.append(f"| `{name}` | {why} | `claude /plugin install {name}` |")
    return "\n".join(lines)


# -----------------------------------------------------------------------------
# Codex CLI (codex-cli module)
# -----------------------------------------------------------------------------
CODEX_PROVIDER_LABELS = {
    "openai": "the OpenAI API",
    "azure": "Azure OpenAI / Microsoft Foundry",
}
CODEX_EFFORTS = ("low", "medium", "high")
# What a Codex model or Azure deployment name looks like. Anything else is
# almost certainly a typo or a paste accident, and the value is written inside
# a TOML string in docs/codex-setup.md.
CODEX_NAME_RE = r"^[A-Za-z0-9][A-Za-z0-9._:/@-]*$"


def codex_user_config(form_values: dict) -> str:
    """The `~/.codex/config.toml` text for docs/codex-setup.md, by provider.

    It is user-level on purpose: Codex ignores model_provider(s), profile(s) and
    base-URL keys in a project's .codex/config.toml, so a repository cannot (and
    must not) carry them. The Azure shape is the one Microsoft's Codex guide
    shows: `model` is the DEPLOYMENT name, the v1 base_url needs no api-version,
    and wire_api = "responses" is the only value Codex accepts."""
    provider = (form_values.get("codex_provider") or "openai").strip().lower()
    bulk = form_values.get("codex_bulk_model") or "gpt-6.2-sol"
    if provider == "azure":
        return (
            "# ~/.codex/config.toml\n"
            f'model = "{bulk}"   # your Azure DEPLOYMENT name, not the model family\n'
            'model_provider = "azure"\n'
            'model_reasoning_effort = "medium"\n'
            "\n"
            "[model_providers.azure]\n"
            'name = "Azure OpenAI"\n'
            'base_url = "https://YOUR_RESOURCE_NAME.openai.azure.com/openai/v1"\n'
            'env_key = "AZURE_OPENAI_API_KEY"\n'
            'wire_api = "responses"'
        )
    return (
        "# ~/.codex/config.toml (optional once you are signed in: the built-in `openai`\n"
        "# provider needs no provider block)\n"
        f'model = "{bulk}"\n'
        'model_reasoning_effort = "medium"'
    )


def check_codex_fields(form_values: dict) -> list:
    """Warnings for codex_* answers that would render a broken or misleading
    docs/codex-setup.md. Warning-only: nothing here reaches a script or a
    workflow, only TOML snippets in a Markdown doc."""
    import re
    fv = form_values or {}
    out = []
    provider = (fv.get("codex_provider") or "openai").strip().lower()
    if provider not in CODEX_PROVIDER_LABELS:
        out.append(f"codex_provider {provider!r} is not one of {', '.join(CODEX_PROVIDER_LABELS)}; "
                   "docs/codex-setup.md falls back to openai")
    for key in ("codex_review_model", "codex_bulk_model"):
        val = fv.get(key) or ""
        if not re.match(CODEX_NAME_RE, val):
            out.append(f"{key} {val!r} does not look like a model or deployment name (letters, "
                       "digits and . _ : / @ - only); it is written into TOML in docs/codex-setup.md")
    effort = fv.get("codex_review_effort") or ""
    if effort not in CODEX_EFFORTS:
        out.append(f"codex_review_effort {effort!r} is not one of {', '.join(CODEX_EFFORTS)}")
    return out


def compute_placeholders(form_values: dict, selected: set, module_flags: dict = None) -> dict:
    v = dict(form_values)
    v["goals"] = lines_to_bullets(v.get("goals", ""))
    v["non_goals"] = lines_to_bullets(v.get("non_goals", ""))
    v["common_instructions"] = lines_to_bullets(v.get("common_instructions", ""))
    v["known_gotchas"] = lines_to_bullets(v.get("known_gotchas", ""))
    v["pointers"] = lines_to_pointers(v.get("pointers", ""))
    mcps = []
    if v.get("mcp_filesystem"): mcps.append("filesystem")
    if v.get("mcp_git"):        mcps.append("git")
    if v.get("mcp_github"):     mcps.append("github")
    if v.get("mcp_playwright"): mcps.append("playwright")
    if v.get("mcp_context7"):   mcps.append("context7")
    v["mcps"] = ", ".join(mcps) if ("mcp" in selected and mcps) else "(none)"
    te_tier = (module_flags or {}).get("token-efficiency", {}).get("tier", "basic")
    v["efficiency_rules"] = build_efficiency_rules(form_values, tier=te_tier)
    # Lightweight skills (check-context, sync-docs, session-retro) carry an
    # {{effort_frontmatter}} slot. When the user opts into "effort: low
    # on simple skills", stamp it; otherwise leave the slot empty so the
    # next line follows directly.
    v["effort_frontmatter"] = (
        "effort: low\n" if form_values.get("eff_effort_minimal") else ""
    )
    # Stack-specific plugin recommendations for the recommend-plugins module.
    # The template ships a static always-recommended block; this fills the
    # "stack-specific" table from the user's form answers.
    v["recommended_plugins"] = compute_recommended_plugins(form_values)
    v["generation_date"] = time.strftime("%Y-%m-%d")
    # codex-cli module: provider-specific user-level config for docs/codex-setup.md.
    provider = (form_values.get("codex_provider") or "openai").strip().lower()
    v["codex_provider_label"] = CODEX_PROVIDER_LABELS.get(provider, CODEX_PROVIDER_LABELS["openai"])
    v["codex_provider_config"] = codex_user_config(form_values)
    # A stack type's own Code Review Rules, appended to AGENTS.md's list. Empty
    # (so the template renders exactly as it did) unless the stack's module is on.
    extras = STACK_PRESET_EXTRAS.get(form_values.get("stack_preset")) or {}
    rules = ""
    if extras.get("review_rules") and set(extras["modules"]) <= set(selected):
        rules = "\n" + (TEMPLATE_DIR / extras["review_rules"]).read_text(encoding="utf-8").strip("\n") + "\n"
    v["stack_review_rules"] = rules
    return v


def escape_bash_dq(s: str) -> str:
    r"""Escape a value being interpolated into a double-quoted bash string.

    Generated hooks embed cmd_* answers as `"label|<command>"` array elements.
    A raw `"` in the command closes the element early and the whole CHECKS
    array fails to parse — the hook is then dead on arrival and fails
    silently, which looks identical to "installed and passing". `$` and
    backtick would expand (or execute) at parse time; `\` would eat the next
    character. Backslash goes first so the escapes we add aren't re-escaped.
    """
    for ch in ("\\", '"', "$", "`"):
        s = s.replace(ch, "\\" + ch)
    return s


def escape_pwsh_sq(s: str) -> str:
    """Escape a value being interpolated into a single-quoted PowerShell
    string. Doubling is the only escape a single-quoted string recognizes —
    everything else, backtick included, is already literal."""
    return s.replace("'", "''")


# Quoting context of the template being rendered, keyed by file extension.
# Templates with no entry (Markdown, JSON, …) substitute values verbatim.
#
# The escaper is chosen per FILE and applied to EVERY placeholder in it, so it
# assumes one quoting context for the whole template: a double-quoted bash
# literal for `.sh` ("lint|{{cmd_lint}}" in stop-run-checks.sh) and a
# single-quoted PowerShell literal for `.ps1` (command = '{{cmd_lint}}' in
# stop-run-checks.ps1). Today those three cmd_* placeholders, in those two
# files, are the only placeholders any shipped shell template carries. A
# placeholder in any other context — unquoted, inside a single-quoted bash
# string, a here-doc, a double-quoted PowerShell string — would be mis-escaped
# silently: a template that needs one needs its own escaper here and a
# round-trip case in test/stop-run-checks/test-command-quoting.sh.
SHELL_ESCAPERS = {".sh": escape_bash_dq, ".ps1": escape_pwsh_sq}


def substitute_placeholders(text: str, values: dict, escape=None) -> str:
    import re
    def repl(m):
        k = m.group(1)
        if k in values and values[k] is not None:
            v = str(values[k])
            return escape(v) if escape else v
        return m.group(0)
    return re.sub(r"\{\{(\w+)\}\}", repl, text)


def _is_doc_label(k: str) -> bool:
    # ANY key starting with `//` is maintainer-facing documentation and must
    # NOT propagate to the user's generated settings.json. Claude Code's
    # settings schema rejects unknown top-level keys (including `// foo`
    # commented-stub keys), so propagating them produces validator complaints
    # in the user's editor. Source patch files may use either bare `//` /
    # numbered (`//2`, `//9`) doc labels for explanatory text, or `// foo`
    # commented-stub keys that show maintainers an opt-in's exact shape.
    # Both forms are stripped at merge time. User-facing opt-in discovery
    # lives in `templates/core/dot-claude/settings.local.json.example`.
    # See CHANGELOG entry for the dogfood-driven correction (was: PR #56's
    # original filter kept `// foo` stubs intentionally).
    return isinstance(k, str) and k.startswith("//")


def _strip_doc_labels(obj):
    """Recursively strip all dict keys starting with `//` from obj.
    Applied as the final pass over compute_merged_settings's output so
    nested doc labels (e.g. `statusLine.// hideVimModeIndicator`) are
    also caught — not just the top-level ones the shallow per-merge
    filter handles."""
    if isinstance(obj, dict):
        return {k: _strip_doc_labels(v) for k, v in obj.items() if not _is_doc_label(k)}
    if isinstance(obj, list):
        return [_strip_doc_labels(x) for x in obj]
    return obj


def deep_merge(a, b):
    if isinstance(a, list) and isinstance(b, list):
        return a + b
    if isinstance(a, dict) and isinstance(b, dict):
        out = dict(a)
        for k, v in b.items():
            out[k] = deep_merge(a[k], v) if k in a else v
        return out
    return b


def compute_merged_settings(form_values: dict, selected: set, module_flags: dict = None) -> dict:
    if module_flags is None:
        module_flags = {}
    base = json.loads(BASE_SETTINGS_PATH.read_text(encoding="utf-8"))
    settings = json.loads(json.dumps(base))
    settings.setdefault("hooks", {})
    settings.setdefault("env", {})

    for m in MODULES:
        if m["id"] not in selected:
            continue
        if m.get("settingsPatch"):
            patch_path = TEMPLATE_DIR / m["settingsPatch"]
            patch = json.loads(patch_path.read_text(encoding="utf-8"))
            patch = {k: v for k, v in patch.items() if not _is_doc_label(k)}
            settings = deep_merge(settings, patch)
        if m.get("extraSettingsHook"):
            settings["hooks"] = deep_merge(settings.get("hooks", {}), m["extraSettingsHook"])
        if m.get("extraSettings"):
            extra = {k: v for k, v in m["extraSettings"].items() if not _is_doc_label(k)}
            settings = deep_merge(settings, extra)
        # Apply per-module flag-gated extra patches.
        for flag_name, flag_def in m.get("flags", {}).items():
            selected_value = module_flags.get(m["id"], {}).get(flag_name, flag_def["default"])
            # A flag that `requires` a sibling flag is inert while that sibling
            # is off (discipline_mode / discipline_strict ride on discipline).
            req = flag_def.get("requires")
            if req:
                req_def = m.get("flags", {}).get(req, {})
                if not module_flags.get(m["id"], {}).get(req, req_def.get("default")):
                    continue
            if selected_value:
                extra = flag_def.get("extraSettingsPatch")
                if isinstance(extra, dict):
                    extra = extra.get(selected_value)
                if extra:
                    extra_patch = json.loads((TEMPLATE_DIR / extra).read_text(encoding="utf-8"))
                    extra_patch = {k: v for k, v in extra_patch.items() if not _is_doc_label(k)}
                    settings = deep_merge(settings, extra_patch)
            # extraSettingsEnv: merge env vars driven by the flag's value.
            # Boolean false ⇒ skip. Otherwise emit each {key: value} pair into
            # settings.env, with the sentinel "$VALUE" replaced by the flag
            # value (used for slop_scan_action where the value IS the env val).
            env_kv = flag_def.get("extraSettingsEnv")
            if env_kv:
                if isinstance(selected_value, bool) and not selected_value:
                    pass
                else:
                    for env_key, env_val in env_kv.items():
                        actual = str(selected_value) if env_val == "$VALUE" else env_val
                        settings.setdefault("env", {})[env_key] = actual

    if form_values.get("default_model"):
        settings["model"] = form_values["default_model"]

    te_tier = module_flags.get("token-efficiency", {}).get("tier", "basic")
    if "token-efficiency" in selected and te_tier == "pro" and form_values.get("eff_bash_max_lines"):
        cap = form_values["eff_bash_max_lines"]
        if cap == "disabled":
            post = settings.get("hooks", {}).get("PostToolUse", [])
            settings["hooks"]["PostToolUse"] = [
                h for h in post
                if "truncate-bash-output" not in " ".join(
                    x.get("command", "") for x in h.get("hooks", []))
            ]
            settings.get("env", {}).pop("CLAUDE_BASH_MAX_LINES", None)
        else:
            settings.setdefault("env", {})["CLAUDE_BASH_MAX_LINES"] = str(cap)

    # Discipline profile (safety.discipline): the base patch pins
    # permissions.defaultMode "default" plus the two env vars; discipline_mode
    # refines the mode. `inspect` is Manual with the whole-tool Write/Edit
    # allow rules removed, so every edit prompts with its diff — a list
    # subtraction no JSON patch can express, hence this pass.
    if "safety" in selected:
        sdefs = next(m for m in MODULES if m["id"] == "safety")["flags"]
        sflags = module_flags.get("safety", {})
        if sflags.get("discipline", sdefs["discipline"]["default"]):
            mode = sflags.get("discipline_mode", sdefs["discipline_mode"]["default"])
            perms = settings.setdefault("permissions", {})
            if mode == "acceptEdits":
                perms["defaultMode"] = "acceptEdits"
            elif mode == "inspect":
                perms["defaultMode"] = "default"
                perms["allow"] = [r for r in perms.get("allow", []) if r not in ("Write", "Edit")]

    # Final pass: strip any `//`-prefixed keys at any nesting depth. Catches
    # nested doc labels / stubs that escape the shallow per-merge filters.
    settings = _strip_doc_labels(settings)
    # Point hook entries at the .ps1 variants when the project opted into
    # PowerShell hooks. Per-entry, so hooks with no .ps1 sibling keep bash.
    settings = apply_hook_shell_to_settings(
        settings, (form_values or {}).get("hook_shell", "bash"))

    return settings


HEAVY_INTERPRETERS = {
    "uv", "python", "python3", "node", "poetry", "npm", "npx", "pnpm",
    "bun", "deno", "ruby", "java", "go",
}
HIGH_FREQ_HOOK_EVENTS = ("PreToolUse", "PostToolUse", "PostToolUseFailure")


GOOD_SCHEMA_URL = "https://json.schemastore.org/claude-code-settings.json"


def _parse_version(s: str):
    """Return (major, minor, patch) tuple for version strings like '2.1.119'
    or '2.1.119 (Claude Code)'. Returns None if unparseable."""
    import re
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", s.strip())
    if not m:
        return None
    return tuple(int(x) for x in m.groups())


POWERSHELL_HOOKS_MIN_VERSION = "2.1.309"


def check_claude_code_version(hook_shell: str = "bash") -> list:
    """Compare the installed Claude Code version against CLAUDE_CODE_COMPAT.
    Warns if below min_version (the things the templates rely on fail
    silently there) or if claude isn't on PATH. One informational line above
    tested_up_to, the version the templates are designed for. Silent when in
    range. `hook_shell` adds the PowerShell variants' own floor."""
    import subprocess
    designed = CLAUDE_CODE_COMPAT["tested_up_to"]
    try:
        result = subprocess.run(
            ["claude", "--version"], capture_output=True, text=True, timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return [
            f"`claude` CLI not found on PATH — cannot verify compatibility. "
            f"Templates are designed for Claude Code {designed} "
            f"(minimum {CLAUDE_CODE_COMPAT['min_version']})."
        ]
    if result.returncode != 0:
        return [f"`claude --version` exited {result.returncode} — cannot verify compatibility."]
    found = _parse_version(result.stdout)
    if found is None:
        return [f"Could not parse `claude --version` output: {result.stdout.strip()!r}"]
    min_v = _parse_version(CLAUDE_CODE_COMPAT["min_version"])
    max_v = _parse_version(designed)
    found_str = ".".join(str(n) for n in found)
    out = []
    if found < min_v:
        out.append(
            f"installed Claude Code is {found_str}, below the supported minimum "
            f"{CLAUDE_CODE_COMPAT['min_version']}. Below it, things the templates "
            f"rely on fail silently: project skills vanish from Claude's view after "
            f"every compaction (before 2.1.304); Windows hooks with no `shell` let "
            f"the call through when Git Bash is missing (before 2.1.299); the "
            f"guard hooks' onFailure field is ignored, so a guard that crashes lets "
            f"the call through (before 2.1.295); the Workflow tool refuses a CRLF "
            f"script (before 2.1.296). Upgrade with `claude update` (or your "
            f"install method)."
        )
    elif found > max_v:
        out.append(
            f"installed Claude Code is {found_str}, newer than the version the "
            f"templates are designed for ({designed}). Newer "
            f"releases are expected to work; the project no longer tracks Claude "
            f"Code release by release. If something misbehaves, file an issue "
            f"naming your version."
        )
    if hook_shell == "powershell" and found < _parse_version(POWERSHELL_HOOKS_MIN_VERSION):
        out.append(
            f"--hook-shell powershell needs Claude Code {POWERSHELL_HOOKS_MIN_VERSION} "
            f"or later (installed: {found_str}). Before it, a hook run in PowerShell "
            f"did not block on exit code 2, and a `shell: \"powershell\"` guard let "
            f"the call through when Git for Windows was missing — the safety hooks "
            f"would look installed and enforce nothing."
        )
    return out


def find_unknown_hook_events() -> list:
    """Hook events wired by a shipped settings patch or a module's
    extraSettingsHook that are not in KNOWN_HOOK_EVENTS. Returns
    (source, event) tuples; empty when every event is known."""
    found = []
    for f in sorted(TEMPLATE_DIR.rglob("settings-patch*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue  # reported by the JSON walk in run_check
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            continue
        for event in hooks:
            if not _is_doc_label(event) and event not in KNOWN_HOOK_EVENTS:
                found.append((f"templates/{f.relative_to(TEMPLATE_DIR).as_posix()}", event))
    for m in MODULES:
        for event in (m.get("extraSettingsHook") or {}):
            if event not in KNOWN_HOOK_EVENTS:
                found.append((f"MODULES[{m['id']}].extraSettingsHook", event))
    return found


def find_reserved_skill_names() -> list:
    """Shipped SKILL.md files whose frontmatter `name:` is a Claude Code
    built-in command or bundled skill name (RESERVED_SKILL_NAMES), minus the
    documented exceptions. Returns (source, name) tuples."""
    import re
    found = []
    for f in sorted(TEMPLATE_DIR.rglob("SKILL.md")):
        fm = _frontmatter_block(f.read_text(encoding="utf-8"))
        m = re.search(r"^name:\s*(\S+)", fm, flags=re.MULTILINE)
        if not m:
            continue
        name = m.group(1).strip().strip("'\"")
        if name in RESERVED_SKILL_NAMES and name not in RESERVED_SKILL_NAME_EXCEPTIONS:
            found.append((f"templates/{f.relative_to(TEMPLATE_DIR).as_posix()}", name))
    return found


def find_mixed_wildcard_rules() -> list:
    """Bash and PowerShell permission rules in shipped settings templates
    (including `*.json.example`) that put a `*` before a trailing `:*`, such
    as `Bash(az * delete:*)`. Claude Code reads `:*` as the legacy prefix
    form, matches the rest literally, and warns the rule will likely never
    match; a deny rule written that way let `az group delete` run. File rules
    are left alone: in a path glob such as `Read(./cache/*/sha256:*)` the
    colon is literal. Returns (source, rule) tuples."""
    import re
    mixed = re.compile(r"^(Bash|PowerShell)\(.*\*.*:\*\)$")
    found = []
    files = sorted(set(TEMPLATE_DIR.rglob("*.json")) | set(TEMPLATE_DIR.rglob("*.json.example")))
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue  # reported by the JSON walk in run_check
        perms = data.get("permissions") if isinstance(data, dict) else None
        if not isinstance(perms, dict):
            continue
        for rules in perms.values():
            if not isinstance(rules, list):
                continue
            for rule in rules:
                if isinstance(rule, str) and mixed.match(rule):
                    found.append((f"templates/{f.relative_to(TEMPLATE_DIR).as_posix()}", rule))
    return found


FREE_TEXT_FRONTMATTER_KEYS = ("description", "argument-hint", "when_to_use")


def find_unsafe_frontmatter_values() -> list:
    """Free-text frontmatter values (FREE_TEXT_FRONTMATTER_KEYS) in shipped
    Markdown templates that YAML cannot read as written. An unquoted value,
    continuation lines included, that contains `: ` or ends in `:` is a second
    mapping indicator, so the parse fails; ` #` turns the rest into a comment;
    a value starting with `#` is read as empty; `@`, a backtick, `- ` and
    similar first characters are reserved. Skill, agent and rule frontmatter
    is YAML, so such a description breaks or vanishes without an error at
    scaffold time. `{{placeholders}}` are checked as a plain word; quoted,
    block and flow values, and typed keys such as `model:` or
    `disable-model-invocation: true # note`, are left alone. Returns
    (source, key) tuples."""
    import re
    found = []
    for f in sorted(TEMPLATE_DIR.rglob("*.md")):
        lines = _frontmatter_block(f.read_text(encoding="utf-8")).splitlines()
        for i, line in enumerate(lines):
            m = re.match(r"([A-Za-z][\w-]*):[ \t]+(\S.*)$", line)
            if not m or m.group(1) not in FREE_TEXT_FRONTMATTER_KEYS:
                continue
            value = m.group(2).rstrip()
            if value[0] in "'\"[{|>":
                continue
            for cont in lines[i + 1:]:
                if cont.strip() and cont[:1] not in (" ", "\t"):
                    break
                value += " " + cont.strip()
            value = re.sub(r"\{\{\w+\}\}", "X", value).rstrip()
            if (": " in value or value.endswith(":") or " #" in value
                    or value[0] in "#@`*&!%" or value.startswith(("- ", "? "))):
                found.append((f"templates/{f.relative_to(TEMPLATE_DIR).as_posix()}", m.group(1)))
    return found


def _frontmatter_block(text: str) -> str:
    """Return the YAML frontmatter block between the first two '---' lines, or ''."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "\n".join(lines[1:i])
    return ""


INDEX_PATH = TEMPLATE_DIR / "INDEX.md"

INDEX_FOOTER = """## How settings merge works

Several modules contribute `hooks` entries, and they all land in one
`.claude/settings.json`. The CLI merges them (see `deep_merge_settings` and
`_merge_hook_groups` in `configure.py`): groups are keyed by `matcher`, inner
hooks are unioned by `command`, and a user's own entries are never rewritten.
If you're hand-copying instead, the shape is:

```json
{
  "hooks": {
    "PreToolUse":  [ ...all matchers from all modules... ],
    "PostToolUse": [ ... ],
    "Stop":        [ ... ]
  }
}
```

Within one event, hooks from different modules concatenate; Claude Code runs
every matching entry.

## Path rewrites

- `*/dot-claude/*` -> `.claude/*` and `*/dot-github/*` -> `.github/*`. The
  template tree avoids real dotfolders so it browses and syncs cleanly on
  tools that special-case them.
- `mcp/mcp.json` -> `.mcp.json`; `mcp/profiles/mcp.<name>.json` ->
  `.mcp.<name>.json` at the repo root; `mcp/servers-cookbook.md` ->
  `docs/mcp-servers.md`; `mcp/claude-ctx.sh` -> `claude-ctx` (executable).
- Hook scripts are written executable, and with LF endings on every platform.

## PowerShell hook variants

Six hooks ship a `.ps1` sibling next to the `.sh`:
`block-dangerous-bash`, `scan-secrets`, `format-on-write`, `stop-run-checks`,
`pre-compact-snapshot` and `microbit-enforcer`. They are not listed above
because they are not separate module paths: `--hook-shell powershell` swaps a
`.sh` for its `.ps1` sibling by name at scaffold time and sets
`"shell": "powershell"` on those hook entries only. Hooks with no sibling stay
bash. Shipped `.ps1` files must be ASCII and BOM-free -- PowerShell 5.1 reads
them as ANSI, so a stray em-dash can terminate a string and break parsing.
`--check` enforces both that and the `.sh` pairing.
"""


def render_template_index() -> str:
    """Render templates/INDEX.md from MODULES — the same source the CLI
    scaffolds from, so the index cannot drift from what actually ships.

    The hand-maintained version went stale (it still referenced a
    `configurator.html` that no longer exists and was missing half the
    modules); `--check` now fails when this output and the file disagree.
    Regenerate with `python3 configure.py --write-index`.
    """
    lines = [
        "# Template library index",
        "",
        "**Generated — do not edit by hand.** Produced from `MODULES` in",
        "`config_schema.py` by `python3 configure.py --write-index`, and verified",
        "by `python3 configure.py --check`.",
        "",
        "Every module contributes drop-in files for a target project. `cc-configure`",
        "composes the selected modules; you can also copy any file directly.",
        "",
    ]
    for m in MODULES:
        flags = m.get("flags") or {}
        lines.append(f"## `{m['id']}`" + ("  *(required)*" if m.get("required") else ""))
        lines.append("")
        desc = (m.get("description") or "").strip()
        if desc:
            lines.append(desc.split(". ")[0].rstrip(".") + ".")
            lines.append("")
        paths = m.get("paths") or []
        if paths:
            lines.append("| Template | Installs to |")
            lines.append("|---|---|")
            for p in paths:
                try:
                    target = target_path_for(p)
                except Exception:
                    target = "(computed at scaffold time)"
                lines.append(f"| `{p}` | `{target}` |")
            lines.append("")
        extras = []
        if m.get("settingsPatch"):
            extras.append(f"`{m['settingsPatch']}` merges into `.claude/settings.json`")
        if m.get("extraSettingsHook"):
            extras.append("registers hook entries in `.claude/settings.json`")
        if m.get("gitignoreSource"):
            extras.append(f"`{m['gitignoreSource']}` appends to `.gitignore`")
        if m.get("gitattributesSource"):
            extras.append(f"`{m['gitattributesSource']}` appends to `.gitattributes`")
        if m.get("dependsOn"):
            extras.append("depends on " + ", ".join(f"`{d}`" for d in m["dependsOn"]))
        for name, spec in flags.items():
            opts = spec.get("options")
            extras.append(
                f"flag `{name}`" + (f" ({' | '.join(map(str, opts))}" +
                                    f", default `{spec.get('default')}`)" if opts else "")
            )
        for e in extras:
            lines.append(f"- {e}")
        if extras:
            lines.append("")
    lines.append(INDEX_FOOTER.rstrip("\n"))
    lines.append("")
    return "\n".join(lines)


# Budget for a rendered AGENTS.md. Codex truncates its combined AGENTS.md chain
# at 32 KiB (project_doc_max_bytes) without warning, so the scaffold leaves
# headroom for the user's own additions and nested files.
AGENTS_MD_MAX_BYTES = 20 * 1024


def _md_sections(text: str) -> dict:
    """Split Markdown into {heading text: body} on level-2/3 headings. A body
    runs to the next level-2/3 heading, stripped. The heading LEVEL is ignored
    (`### Repo bootstrap` in core and `## Repo bootstrap` in the bridge are one
    section); text before the first heading and anything inside a code fence is
    not a heading."""
    import re
    out, cur, buf, in_fence = {}, None, [], False
    for ln in text.splitlines():
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
        m = None if in_fence else re.match(r"^#{2,3} (.+?)\s*$", ln)
        if m:
            if cur is not None:
                out[cur] = "\n".join(buf).strip()
            cur, buf = m.group(1), []
        elif cur is not None:
            buf.append(ln)
    if cur is not None:
        out[cur] = "\n".join(buf).strip()
    return out


def find_agents_md_drift() -> list:
    """Problems between templates/core/CLAUDE.md and the two agents-md
    templates (AGENTS.md = harness-neutral, CLAUDE.md = bridge), as
    (source, message) tuples; empty when they agree.

    The module splits core/CLAUDE.md in two by hand-kept copy. Every core
    section must live in exactly one of the two templates, word for word, or be
    named in AGENTS_MD_SPLIT_HEADINGS; headings only the agents-md templates
    have (Agent roles, Code Review Rules, ...) are theirs alone and not
    compared. The bridge must open with the `@AGENTS.md` import — that line is
    the only thing that makes Claude Code read AGENTS.md."""
    core_p = TEMPLATE_DIR / "core" / "CLAUDE.md"
    agents_p = TEMPLATE_DIR / "agents-md" / "AGENTS.md"
    bridge_p = TEMPLATE_DIR / "agents-md" / "CLAUDE.md"
    if not (core_p.exists() and agents_p.exists() and bridge_p.exists()):
        return []  # a missing path is reported by the MODULES registry check
    found = []
    bridge_text = bridge_p.read_text(encoding="utf-8")
    first = bridge_text.splitlines()[0].strip() if bridge_text.strip() else ""
    if first != "@AGENTS.md":
        found.append(("templates/agents-md/CLAUDE.md",
                      f"first line is {first!r}, must be '@AGENTS.md' — the import is how "
                      "Claude Code reads AGENTS.md"))
    core = _md_sections(core_p.read_text(encoding="utf-8"))
    homes = {"AGENTS.md": _md_sections(agents_p.read_text(encoding="utf-8")),
             "CLAUDE.md": _md_sections(bridge_text)}
    for heading, body in core.items():
        if heading in AGENTS_MD_SPLIT_HEADINGS:
            continue
        placed = [n for n, secs in homes.items() if heading in secs]
        if not placed:
            found.append(("templates/agents-md",
                          f"core/CLAUDE.md section {heading!r} is in neither template — copy it "
                          "into AGENTS.md (harness-neutral) or CLAUDE.md (Claude Code only), "
                          "or add it to AGENTS_MD_SPLIT_HEADINGS"))
            continue
        if len(placed) > 1:
            found.append(("templates/agents-md",
                          f"section {heading!r} is in both AGENTS.md and CLAUDE.md — keep it "
                          "in one"))
        for n in placed:
            if homes[n][heading] != body:
                found.append((f"templates/agents-md/{n}",
                              f"section {heading!r} differs from templates/core/CLAUDE.md — "
                              "edit both copies, or add it to AGENTS_MD_SPLIT_HEADINGS if the "
                              "difference is intended"))
    return found


def find_agents_md_oversize() -> list:
    """(persona, bytes) for every persona whose scaffold with agents-md renders
    an AGENTS.md over AGENTS_MD_MAX_BYTES (rendered from the schema defaults)."""
    out = []
    fv = default_form_values()
    for pname in PERSONAS:
        mods, flags = pick_persona_modules(pname)
        selected = resolve_dependencies(set(mods) | {"agents-md"})
        files, _, _ = collect_files(fv, selected, flags)
        for f in files:
            if f["target"] == "AGENTS.md":
                size = len(f["content"].encode("utf-8"))
                if size > AGENTS_MD_MAX_BYTES:
                    out.append((pname, size))
    return out


def _js_meta_block(text: str) -> str:
    """Return the `export const meta = { ... }` object literal, brace-matched.

    Deliberately not `text.split("}", 1)[0]`: a `meta` block legitimately nests
    objects — `phases: [{ title, detail }]` — so splitting on the first `}`
    truncates it and would miss a `name:`/`description:` written after `phases:`.
    String literals are skipped so a brace inside a description can't unbalance
    the scan. Returns "" when there is no terminated literal.
    """
    i = text.find("export const meta")
    if i == -1:
        return ""
    start = text.find("{", i)
    if start == -1:
        return ""
    depth, j, n = 0, start, len(text)
    while j < n:
        c = text[j]
        if c in "'\"`":
            quote = c
            j += 1
            while j < n and text[j] != quote:
                j += 2 if text[j] == "\\" else 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start:j + 1]
        j += 1
    return ""


def _find_bash():
    """Return a bash that can actually execute, or None.

    shutil.which("bash") is not enough on Windows. The GitHub windows-latest
    image ships the WSL launcher (System32/bash.exe) ahead of Git Bash on PATH,
    and with no distro installed it exits non-zero writing *nothing* to stderr.
    `bash -n` then reported every shipped .sh as a syntax error with a blank
    message, while passing on a dev box where Git Bash wins PATH. So each
    candidate is validated by actually running it, with Git Bash's own binary as
    the fallback. Forward slashes throughout: Windows accepts them, and they keep
    this list free of escaping. CC_BASH overrides the search.
    """
    import subprocess

    candidates = []
    override = os.environ.get("CC_BASH")
    if override:
        candidates.append(override)
    found = shutil.which("bash")
    if found:
        candidates.append(found)
    if os.name == "nt":
        candidates += [
            "C:/Program Files/Git/bin/bash.exe",
            "C:/Program Files/Git/usr/bin/bash.exe",
            "C:/Program Files (x86)/Git/bin/bash.exe",
        ]
    for cand in candidates:
        try:
            probe = subprocess.run([cand, "-c", "exit 0"],
                                   capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        if probe.returncode == 0:
            return cand
    return None


def run_check() -> int:
    """Static validation of the shipped templates + MODULES registry.
    Exit 0 if everything is fine, 1 with a per-issue summary otherwise.
    Stdlib-only; safe to run in CI."""
    import re
    import subprocess as sp

    module_ids = {m["id"] for m in MODULES}
    issues = []  # list of (severity, source, message)

    def err(source, msg):
        issues.append(("ERR", source, msg))

    def warn(source, msg):
        """Non-fatal: printed, but does not fail the check. Used when a
        validation could not run at all, which is different from failing."""
        issues.append(("WARN", source, msg))

    # --- 1. MODULES registry integrity ---
    for m in MODULES:
        mid = m["id"]
        # Required keys.
        for req in ("id", "title", "description"):
            if not m.get(req):
                err(f"MODULES[{mid}]", f"missing required key: {req}")
        # Paths exist.
        for rel in m.get("paths", []) or []:
            abs_path = TEMPLATE_DIR / rel
            if not abs_path.exists():
                err(f"MODULES[{mid}]", f"path does not exist: templates/{rel}")
        # settingsPatch file exists.
        patch = m.get("settingsPatch")
        if patch:
            abs_patch = TEMPLATE_DIR / patch
            if not abs_patch.exists():
                err(f"MODULES[{mid}]", f"settingsPatch missing: templates/{patch}")
        # gitignoreSource / gitattributesSource exist.
        for key in ("gitignoreSource", "gitattributesSource"):
            src = m.get(key)
            if src and not (TEMPLATE_DIR / src).exists():
                err(f"MODULES[{mid}]", f"{key} missing: templates/{src}")
        # dependsOn references valid module IDs.
        for dep in m.get("dependsOn", []) or []:
            if dep not in module_ids:
                err(f"MODULES[{mid}]", f"dependsOn references unknown module: {dep}")
        # flags schema: required keys + dangling-path detection.
        for flag_name, flag_def in (m.get("flags", {}) or {}).items():
            if "default" not in flag_def:
                err(f"MODULES[{mid}].flags[{flag_name}]", "missing required 'default'")
            if "description" not in flag_def:
                err(f"MODULES[{mid}].flags[{flag_name}]", "missing required 'description'")
            # extraSettingsPatch can be a string or a dict keyed by selected value.
            extra_patch = flag_def.get("extraSettingsPatch")
            patch_candidates = []
            if isinstance(extra_patch, str):
                patch_candidates.append(extra_patch)
            elif isinstance(extra_patch, dict):
                patch_candidates.extend(v for v in extra_patch.values() if v)
            for p in patch_candidates:
                if not (TEMPLATE_DIR / p).exists():
                    err(f"MODULES[{mid}].flags[{flag_name}]",
                        f"extraSettingsPatch missing: templates/{p}")
            # extraPaths is keyed by selected value → list of relative paths.
            for value, path_list in (flag_def.get("extraPaths") or {}).items():
                for p in path_list:
                    if not (TEMPLATE_DIR / p).exists():
                        err(f"MODULES[{mid}].flags[{flag_name}]",
                            f"extraPaths[{value}] missing: templates/{p}")
            # filterPaths values must exist in m["paths"] (allowlist must be a subset).
            for value, path_list in (flag_def.get("filterPaths") or {}).items():
                for p in path_list:
                    if p not in (m.get("paths") or []):
                        err(f"MODULES[{mid}].flags[{flag_name}]",
                            f"filterPaths[{value}] references path not in m[paths]: {p}")
            # requires must name a sibling flag of the same module.
            req = flag_def.get("requires")
            if req and req not in (m.get("flags") or {}):
                err(f"MODULES[{mid}].flags[{flag_name}]",
                    f"requires references unknown sibling flag: {req}")

    # --- 1b. No two modules write the same target, unless the later one says
    # so. agents-md/CLAUDE.md deliberately replaces core/CLAUDE.md; anything
    # else is a registry bug that collect_files() would only catch at scaffold
    # time, on whichever module combination happened to trigger it.
    first_writer = {}
    for m in MODULES:
        rels = list(m.get("paths") or [])
        for fdef in (m.get("flags") or {}).values():
            for lst in (fdef.get("extraPaths") or {}).values():
                rels.extend(lst)
        mine = {t for t in (target_path_for(r) for r in rels) if t}
        overrides = set(m.get("overridesTargets") or ())
        for tgt in sorted(mine):
            if tgt in first_writer and first_writer[tgt] != m["id"] and tgt not in overrides:
                err(f"MODULES[{m['id']}]",
                    f"writes {tgt}, which module {first_writer[tgt]} already writes — "
                    "list it in overridesTargets if replacing it is intended")
            first_writer.setdefault(tgt, m["id"])
        for tgt in sorted(overrides):
            if tgt not in mine:
                err(f"MODULES[{m['id']}]", f"overridesTargets lists {tgt}, which this module does not write")
            elif first_writer[tgt] == m["id"]:
                err(f"MODULES[{m['id']}]", f"overridesTargets lists {tgt}, but no earlier module writes it")

    # --- 1c. Stack presets: every extras entry names a real preset, real modules
    # and (if given) an existing review-rules fragment; every slug resolves.
    for pname, extra in STACK_PRESET_EXTRAS.items():
        if pname not in STACK_PRESETS:
            err(f"STACK_PRESET_EXTRAS[{pname}]", "is not a key of STACK_PRESETS")
        for mid in extra.get("modules", []):
            if mid not in module_ids:
                err(f"STACK_PRESET_EXTRAS[{pname}]", f"references unknown module: {mid}")
        frag = extra.get("review_rules")
        if frag and not (TEMPLATE_DIR / frag).is_file():
            err(f"STACK_PRESET_EXTRAS[{pname}]", f"review_rules fragment missing: templates/{frag}")
    for slug, pname in STACK_SLUGS.items():
        if pname not in STACK_PRESETS:
            err(f"STACK_SLUGS[{slug}]", f"names a preset that does not exist: {pname}")

    # --- 2. PERSONAS registry integrity ---
    mod_ids = {m["id"] for m in MODULES}
    for pname, pdef in PERSONAS.items():
        for ref in pdef.get("modules", []):
            if ref not in mod_ids:
                err(f"PERSONAS[{pname}]", f"references unknown module: {ref}")
        for flag_module in pdef.get("module_flags", {}).keys():
            if flag_module not in mod_ids:
                err(f"PERSONAS[{pname}]", f"module_flags references unknown module: {flag_module}")

    # --- 3. Static file checks: walk templates/ once ---
    bash_bin = _find_bash()
    if bash_bin is None:
        warn("templates/**/*.sh",
             "no working bash found — shell syntax validation skipped. "
             "Set CC_BASH to a bash binary to enable it.")
    for f in sorted(TEMPLATE_DIR.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(TEMPLATE_DIR)
        # as_posix(): keep --check output identical on every platform,
        # instead of "templates/safety\hooks\x.sh" on Windows.
        src = f"templates/{rel.as_posix()}"

        if f.suffix == ".json":
            try:
                # Allow `//`-prefixed comment keys (we use them); json stdlib handles
                # them as regular string keys which is fine.
                json.loads(f.read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                err(src, f"invalid JSON: {e}")

        elif f.suffix == ".sh":
            if bash_bin is None:
                continue  # already reported once, above
            try:
                result = sp.run([bash_bin, "-n", str(f)], capture_output=True, text=True, timeout=5)
                if result.returncode != 0:
                    detail = result.stderr.strip()
                    # bash prefixes each diagnostic with the path we handed it.
                    # `src` already names the file, and on Windows that echo is a
                    # noisy absolute path — strip it so output matches everywhere.
                    for form in (str(f), f.as_posix()):
                        detail = detail.replace(form + ": ", "")
                    err(src, f"bash syntax error: {detail}")
            except (FileNotFoundError, sp.TimeoutExpired) as e:
                err(src, f"could not run bash -n: {e}")

        elif f.name == "SKILL.md" or (
            # subagents under commands/agents/
            len(rel.parts) >= 3
            and rel.parts[0] == "commands"
            and rel.parts[1] == "agents"
            and f.suffix == ".md"
        ) or (
            # subagents under multi-agent/dot-claude/agents/
            len(rel.parts) >= 3
            and rel.parts[1] == "dot-claude"
            and rel.parts[2] == "agents"
            and f.suffix == ".md"
        ):
            text = f.read_text(encoding="utf-8")
            if text.startswith("\ufeff"):
                err(src, "file starts with a UTF-8 BOM — Claude Code before 2.1.239 "
                         "silently ignores BOM-prefixed skills/agents; save without BOM")
            fm = _frontmatter_block(text)
            if not fm:
                err(src, "missing YAML frontmatter (--- block at top of file)")
                continue
            if not re.search(r"^name:\s*\S+", fm, flags=re.MULTILINE):
                err(src, "frontmatter missing required `name:` field")
            if not re.search(r"^description:\s*\S+", fm, flags=re.MULTILINE):
                err(src, "frontmatter missing required `description:` field")

    # --- 3b. Source-patch shape: skillOverrides must be an object, never a
    # string. Catches the dogfood-driven regression class where a patch
    # ships `"skillOverrides": "name-only"` — schema-invalid since CC
    # 2.1.129+ requires the per-skill object form.
    for f in sorted(TEMPLATE_DIR.rglob("settings-patch*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue  # already reported above
        rel = f.relative_to(TEMPLATE_DIR)
        if "skillOverrides" in data and not isinstance(data["skillOverrides"], dict):
            err(f"templates/{rel}",
                f"skillOverrides must be an object map "
                f"(got {type(data['skillOverrides']).__name__})")

    # --- 4. Cross-cutting pattern integration (rigor skills) ---
    # Each rigor skill must embed its named pattern blocks via `include
    # _patterns/<name>.md` references. Catches drift where a future edit
    # accidentally drops the discipline rule from a skill.
    pattern_requirements = {
        "commands/investigate/SKILL.md": [
            "_patterns/no-fix-without-investigation.md",
            "_patterns/confidence-gate.md",
            "_patterns/independent-verification.md",
        ],
        "commands/plan-eng-review/SKILL.md": [
            "_patterns/confidence-gate.md",
            "_patterns/independent-verification.md",
        ],
        "commands/review-branch/SKILL.md": [
            "_patterns/confidence-gate.md",
            "_patterns/independent-verification.md",
            "_patterns/ai-slop-detection.md",
        ],
        "commands/agents/security-auditor.md": [
            "_patterns/confidence-gate.md",
            "_patterns/independent-verification.md",
        ],
    }
    for skill_rel, required in pattern_requirements.items():
        abs_path = TEMPLATE_DIR / skill_rel
        if not abs_path.exists():
            continue  # skill not yet present (early PR — soft-fail)
        text = abs_path.read_text(encoding="utf-8")
        for pat in required:
            if f"include {pat}" not in text:
                err(f"templates/{skill_rel}", f"missing required pattern include: {pat}")

    # --- 4a. PowerShell hooks stay ASCII, and pair with a .sh sibling ---
    # Windows PowerShell 5.1 — still the default on Windows — reads .ps1 as the
    # system ANSI code page unless the file has a BOM. A UTF-8 em-dash then
    # decodes to a cp1252 smart quote, which PowerShell accepts as a string
    # delimiter: the string terminates mid-line and the file fails to parse.
    # Cheaper to stay ASCII than to ship BOMs, so this is enforced rather than
    # remembered. (Caught the hard way while porting microbit-enforcer.)
    for f in sorted(TEMPLATE_DIR.rglob("*.ps1")):
        rel = f.relative_to(TEMPLATE_DIR)
        blob = f.read_bytes()
        if blob.startswith(b"\xef\xbb\xbf"):
            err(f"templates/{rel}", "PowerShell script starts with a UTF-8 BOM — "
                                    "keep shipped .ps1 ASCII and BOM-free")
        non_ascii = sorted({b for b in blob if b > 127})
        if non_ascii:
            err(f"templates/{rel}",
                "PowerShell script contains non-ASCII bytes "
                f"({', '.join(hex(b) for b in non_ascii[:6])}) — PowerShell 5.1 reads "
                ".ps1 as ANSI, so these can silently break parsing")
        sibling = f.with_suffix(".sh")
        if not sibling.exists():
            err(f"templates/{rel}",
                "PowerShell hook has no .sh sibling — --hook-shell swaps .sh for "
                ".ps1 by name, so an orphan .ps1 is never installed")

    # --- 4b. Dynamic-workflow scripts declare a usable meta block ---
    # The runtime rejects a script whose `meta` isn't a pure literal with name +
    # description, and a broken workflow fails at invocation time rather than at
    # scaffold time — so catch it here instead of in the user's project.
    for f in sorted(TEMPLATE_DIR.rglob("workflows/*.js")):
        rel = f.relative_to(TEMPLATE_DIR)
        text = f.read_text(encoding="utf-8")
        if "export const meta" not in text:
            err(f"templates/{rel}", "workflow script has no `export const meta` block")
            continue
        meta_block = _js_meta_block(text)
        if not meta_block:
            err(f"templates/{rel}",
                "workflow `meta` is not a terminated object literal")
            continue
        for field in ("name:", "description:"):
            if field not in meta_block:
                err(f"templates/{rel}", f"workflow `meta` is missing `{field}`")
        # Static `import` on ANY line, not only the first: the runtime rejects
        # a mid-file `import x from "y"` just as hard as one at the top.
        if re.search(r"(?m)^\s*import\s", text) or re.search(r"(?<![\w$])import\s*\(", text):
            err(f"templates/{rel}",
                "workflow scripts cannot use import()/import — the runtime rejects them")

    # --- 4c. Breakage watch (replaces the per-release survey, freeze at
    # 2.1.310): every hook event a shipped patch wires must be one Claude Code
    # knows, and no shipped skill may take a built-in command or bundled skill
    # name. Both are cheap, static, and exactly the two ways a later release
    # silently defeats a scaffolded project.
    for source, event in find_unknown_hook_events():
        err(source, f"wires hook event {event!r}, which is not in KNOWN_HOOK_EVENTS "
                    "(config_schema.py) — a hook on an unknown event never fires")
    for source, name in find_reserved_skill_names():
        err(source, f"skill name {name!r} is a Claude Code built-in command or "
                    "bundled skill (RESERVED_SKILL_NAMES) — a project skill of that "
                    "name shadows it, as /review did; rename the skill")
    for source, key in find_unsafe_frontmatter_values():
        err(source, f"frontmatter `{key}:` has an unquoted value YAML cannot read as "
                    "written (`: `, a trailing `:`, ` #`, or a reserved first character "
                    "such as `#`) — quote the value or reword it")
    for source, rule in find_mixed_wildcard_rules():
        err(source, f"permission rule {rule!r} mixes `*` with a trailing `:*`, which "
                    "Claude Code matches as a literal prefix — write it as the pair "
                    f"{rule[:-3] + ')'!r} and {rule[:-3] + ' *)'!r} (a bare `*` "
                    "after the last word would also match longer words, e.g. "
                    "`sh*` matches `sha256sum`)")

    # --- 4d. agents-md: the two templates track core/CLAUDE.md and stay in
    # budget. They are a hand-kept split of that file, so without this a section
    # edited in one place silently diverges from the other.
    for source, msg in find_agents_md_drift():
        err(source, msg)
    for pname, size in find_agents_md_oversize():
        err("templates/agents-md/AGENTS.md",
            f"renders {size} bytes for persona {pname!r} + agents-md, over the "
            f"{AGENTS_MD_MAX_BYTES}-byte budget (Codex truncates its AGENTS.md "
            "chain at 32768 bytes without warning)")

    # --- 5. Generated index is current ---
    if INDEX_PATH.exists():
        if INDEX_PATH.read_text(encoding="utf-8").replace("\r\n", "\n") != render_template_index():
            err("templates/INDEX.md",
                "out of date — regenerate with `python3 configure.py --write-index`")
    else:
        err("templates/INDEX.md", "missing — generate with `python3 configure.py --write-index`")

    # --- Report ---
    errors = [i for i in issues if i[0] == "ERR"]
    for _sev, _src, _msg in issues:
        if _sev == "WARN":
            print(f"  {yellow(_sev)} {_src}: {_msg}")
    if not errors:
        print(green("✓ all checks passed"))
        print(dim(f"  modules: {len(MODULES)}"))
        print(dim(f"  scanned: {sum(1 for _ in TEMPLATE_DIR.rglob('*') if _.is_file())} files under templates/"))
        print(dim(f"  Claude Code compat: {CLAUDE_CODE_COMPAT['min_version']}"
                  f"–{CLAUDE_CODE_COMPAT['tested_up_to']}"))
        return 0

    print(red(f"✗ {len(errors)} issue(s) found"))
    for sev, src, msg in errors:
        print(f"  {red(sev)} {src}: {msg}")
    return 1


def check_schema_url(settings: dict) -> list:
    """Guard against the regression class that motivated the first $schema fix:
    Claude Code silently drops the entire settings file if $schema is present
    but not the expected value. Returns a warning only on drift."""
    warnings = []
    schema = settings.get("$schema")
    if schema is None:
        warnings.append(
            "settings.json has no $schema key — the file is valid but editors "
            f"won't offer autocomplete. Expected: {GOOD_SCHEMA_URL}"
        )
    elif schema != GOOD_SCHEMA_URL:
        warnings.append(
            f"settings.json $schema = {schema!r} but Claude Code's validator "
            f"accepts only {GOOD_SCHEMA_URL!r}. Files with this mismatch are "
            f"rejected silently and all settings are ignored."
        )
    return warnings


def _find_doc_label_paths(obj, prefix=""):
    """Recursively yield JSON-pointer-ish paths to any `//`-prefixed key
    found in obj. Used by check_settings_validates as a regression guard
    against _strip_doc_labels leaking a stub into the rendered settings."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            here = f"{prefix}.{k}" if prefix else k
            if _is_doc_label(k):
                yield here
            yield from _find_doc_label_paths(v, here)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _find_doc_label_paths(v, f"{prefix}[{i}]")


def _find_duplicate_hook_commands(settings: dict) -> list:
    """Return (event, matcher, command, count) for hook commands wired more
    than once under the same (event, matcher) — each wiring fires per matching
    call, so the command fires count times (the F1 dogfood symptom: a command
    left in two groups that share a matcher). The SAME command under DIFFERENT
    matchers is legitimate — it targets different tools — and is not flagged.
    deep_merge_settings now collapses same-matcher dups on retrofit; this is
    the render-time / template regression net (and catches stale pre-fix
    settings.json files). Occurrences are counted per wiring, so a command
    repeated inside one group's hooks[] is caught too."""
    dups = []
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return dups
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            continue
        counts = {}  # (matcher, command) -> total wirings
        for g in groups:
            if not isinstance(g, dict):
                continue
            matcher = g.get("matcher")
            for h in g.get("hooks", []):
                if isinstance(h, dict) and h.get("command"):
                    key = (matcher, h["command"])
                    counts[key] = counts.get(key, 0) + 1
        for (matcher, cmd), n in sorted(counts.items(),
                                        key=lambda kv: (str(kv[0][0]), str(kv[0][1]))):
            if n > 1:
                dups.append((event, matcher, cmd, n))
    return dups


def check_settings_validates(settings: dict) -> list:
    """Catch the settings-validator complaint classes surfaced by
    dogfooding cc-configure on a downstream project (2026-05-24, 2026-05-30):

      1. Top-level `//`-prefixed keys (doc labels / commented stubs) — the
         Claude Code settings schema rejects unknown top-level keys, so
         editors flag them and the user sees red squiggles. _strip_doc_labels
         is supposed to remove these before render; this check is the
         regression guard.
      2. `skillOverrides` shape — schema requires an object map keyed by
         skill name with enum values (`"on"|"name-only"|"user-invocable-only"|"off"`).
         Earlier versions shipped a top-level string `"name-only"` which the
         current schema rejects. Also: per code.claude.com/docs/en/settings
         the setting does not apply to plugin skills at all.
      3. Duplicate hook commands — the same hook `command` wired into more
         than one group under one event, so it fires multiple times per call
         (the F1 dogfood symptom). See _find_duplicate_hook_commands.
      4. `autoMode` in project settings — Claude Code >= 2.1.207 reads the
         key only from ~/.claude/settings.json or managed settings, so a
         project-scope block is silently ignored (v2.8.0).
      5. `Write(path)` / `NotebookEdit(path)` / `Glob(path)` / `MultiEdit(path)`
         permission rules — never consulted; CC >= 2.1.210 warns at startup.
         Only Edit(path) and Read(path) rules govern file access (v2.8.0).
      6. `permissions.defaultMode` set to `auto` or `bypassPermissions` —
         both are ignored from project and local settings (bypassPermissions
         since CC 2.1.257, auto since the mode shipped), so the session
         silently starts in Claude Code's built-in default instead.
    """
    warnings = []
    valid_overrides = {"on", "name-only", "user-invocable-only", "off"}

    leaks = list(_find_doc_label_paths(settings))
    if leaks:
        warnings.append(
            "rendered settings.json contains `//`-prefixed keys that the "
            f"Claude Code schema rejects: {', '.join(leaks[:5])}"
            + (f" (+{len(leaks) - 5} more)" if len(leaks) > 5 else "")
            + ". This is a configurator bug — _strip_doc_labels should have "
            "removed these before render."
        )

    if "skillOverrides" in settings:
        so = settings["skillOverrides"]
        if not isinstance(so, dict):
            warnings.append(
                f"settings.json `skillOverrides` is a {type(so).__name__} "
                f"({so!r}) but the Claude Code schema requires an object map "
                "keyed by skill name. Editors will reject the file; CC may drop "
                "the setting silently."
            )
        else:
            bad = [(k, v) for k, v in so.items() if v not in valid_overrides]
            if bad:
                warnings.append(
                    "settings.json `skillOverrides` contains entries whose "
                    f"value isn't one of {sorted(valid_overrides)}: "
                    f"{bad[:3]}" + (f" (+{len(bad) - 3} more)" if len(bad) > 3 else "")
                )

    for event, matcher, cmd, n in _find_duplicate_hook_commands(settings):
        short = cmd.rsplit("/", 1)[-1]
        warnings.append(
            f"settings.json hooks.{event} wires {short} {n}x under matcher "
            f"{matcher!r} — it fires {n}x per matching call. Likely a stale "
            "group from a prior scaffold; run cc-configure --retrofit (the "
            "merge now collapses these) or remove the duplicate group."
        )

    if "autoMode" in settings:
        warnings.append(
            "settings.json carries an `autoMode` block, but Claude Code >= 2.1.207 "
            "reads autoMode only from ~/.claude/settings.json or managed settings "
            "— project and local settings are ignored (code.claude.com/docs/en/"
            "auto-mode-config). Move the block to ~/.claude/settings.json (see "
            "docs/05-safety-permissions.md) and delete it here."
        )

    stale = _find_unconsulted_path_rules(settings)
    if stale:
        warnings.append(
            "settings.json permission rules use path forms Claude Code never "
            f"consults and warns about at startup (>= 2.1.210): {stale[:4]}"
            + (f" (+{len(stale) - 4} more)" if len(stale) > 4 else "")
            + ". Only Edit(path) and Read(path) govern file access — rewrite them "
            "(Edit covers Write/NotebookEdit; Read covers Glob/Grep)."
        )

    perms = settings.get("permissions")
    mode = perms.get("defaultMode") if isinstance(perms, dict) else None
    if mode in ("auto", "bypassPermissions"):
        warnings.append(
            f"settings.json sets permissions.defaultMode to {mode!r}, which Claude "
            "Code ignores from project and local settings (bypassPermissions since "
            "2.1.257, auto since the mode shipped) — sessions silently start in the "
            "built-in default instead. Set it in ~/.claude/settings.json, or use "
            "default / acceptEdits / plan here (the safety module's discipline "
            "profile writes default)."
        )
    return warnings


def _find_unconsulted_path_rules(settings: dict) -> list:
    """Return permission rules of the form Write(...) / NotebookEdit(...) /
    Glob(...) / MultiEdit(...) found in permissions.allow/ask/deny. Claude Code
    checks file permissions against Edit(path) and Read(path) rules only; the
    other spellings are accepted but never consulted (startup warning since
    2.1.210). Bare tool names (`Write`) are fine — only the parenthesised
    path form is flagged."""
    import re
    perms = settings.get("permissions")
    if not isinstance(perms, dict):
        return []
    found = []
    for key in ("allow", "ask", "deny"):
        for rule in perms.get(key, []) or []:
            if isinstance(rule, str) and re.match(r"^(Write|NotebookEdit|Glob|MultiEdit)\(", rule):
                found.append(f"{key}: {rule}")
    return found


KNOWN_STACK_MANIFESTS = (
    "package.json",
    "pyproject.toml",
    "Cargo.toml",
    "go.mod",
    "Gemfile",
    "pom.xml",
    "build.gradle",
)


# Maps a check-command's first binary to the stack manifest that signals
# "this stack is scaffolded at this directory." Mirrors manifest_for() in
# templates/git-workflow/hooks/stop-run-checks.sh — keep the two in sync.
# Values are a subset of KNOWN_STACK_MANIFESTS.
BINARY_TO_MANIFEST = {
    "pnpm": "package.json", "npm": "package.json",
    "yarn": "package.json", "bun": "package.json",
    "uv": "pyproject.toml", "poetry": "pyproject.toml",
    "pip": "pyproject.toml", "pip3": "pyproject.toml",
    "cargo": "Cargo.toml", "rustc": "Cargo.toml",
    "go": "go.mod",
    "bundle": "Gemfile", "gem": "Gemfile",
    "mvn": "pom.xml",
    "gradle": "build.gradle", "./gradlew": "build.gradle",
}


def detect_stack_manifests(target_dir: Path) -> list:
    """Return sorted list of known stack-manifest filenames present at target_dir.

    The universe of names mirrors the inverse of manifest_for() in
    templates/git-workflow/hooks/stop-run-checks.sh — keep the two in sync.
    """
    return sorted(
        name for name in KNOWN_STACK_MANIFESTS
        if (target_dir / name).exists()
    )


def extract_first_binaries(typecheck: str = None, lint: str = None, test: str = None) -> dict:
    """Map cc-configure check-command form values to {kind: first_binary}.

    Empty, None, or whitespace-only values are omitted (user opted out of that
    check). Uses shlex.split so quoted arguments don't trip the first-token rule.
    """
    import shlex
    out = {}
    for kind, cmd in (("typecheck", typecheck), ("lint", lint), ("test", test)):
        if not cmd or not cmd.strip():
            continue
        try:
            parts = shlex.split(cmd)
        except ValueError:
            parts = cmd.split()  # unbalanced quote etc. — degrade, don't crash
        if parts:
            out[kind] = parts[0]
    return out


def check_stack_reality(target_dir, form_values: dict, which=None) -> list:
    """Warn when a configured check command's stack manifest is missing from the
    project root — the exact condition that makes the Stop hook
    (stop-run-checks.sh, skip rule 3) silently skip that check at runtime.

    For each missing manifest, note whether it exists one directory level down
    (monorepo / split frontend-backend layout) so the user knows the toolchain
    is present but the root-anchored hook won't find it. When a warned toolchain
    binary is also absent from the host PATH and the project looks containerized
    (a compose file or root Dockerfile is present), append a note that the
    host-side format/check hooks will no-op because the toolchain lives in the
    container. `which` resolves a binary on the host PATH (defaults to
    shutil.which; injectable for tests).

    Warning-only; never blocks scaffolding. Returns a list of strings for the
    caller to render under a [ STACK WARNINGS ] block. Silent when every
    configured command's manifest is present at the root, or when no configured
    command maps to a known manifest (e.g. bare tsc / pytest / ruff)."""
    fv = form_values or {}
    if which is None:
        which = shutil.which

    # Reuse extract_first_binaries (shlex-guarded) for the three commands the
    # Stop hook runs; install/build/dev aren't run by stop-run-checks.sh, so
    # naming them here would misattribute the runtime skip to that hook.
    bins = set(extract_first_binaries(
        typecheck=fv.get("cmd_typecheck"),
        lint=fv.get("cmd_lint"),
        test=fv.get("cmd_test"),
    ).values())

    wanted = {}  # manifest -> set of configured binaries that imply it
    for b in bins:
        manifest = BINARY_TO_MANIFEST.get(b)
        if manifest:
            wanted.setdefault(manifest, set()).add(b)
    if not wanted:
        return []

    try:
        subdirs = [p for p in target_dir.iterdir()
                   if p.is_dir() and not p.name.startswith(".")]
    except OSError:
        subdirs = []

    warnings = []
    warned_bins = set()
    for manifest in sorted(wanted):
        if (target_dir / manifest).exists():
            continue  # configured stack matches the repo root — fine
        warned_bins |= wanted[manifest]
        bins_str = "/".join(sorted(wanted[manifest]))
        found_in = sorted(p.name for p in subdirs if (p / manifest).exists())
        if found_in:
            where = ", ".join(d + "/" for d in found_in[:3])
            warnings.append(
                "configured `{b}` checks but no {m} at the project root "
                "(found in {w}). stop-run-checks.sh runs from the root and "
                "will silently skip these — point your cmd_* values at the "
                "subdir (e.g. `cd {d} && ...`) or scaffold it separately.".format(
                    b=bins_str, m=manifest, w=where, d=found_in[0]))
        else:
            warnings.append(
                "configured `{b}` checks but no {m} anywhere in the tree — "
                "these checks can't run here. Fix the stack in "
                ".claude-config.json or re-run cc-configure.".format(
                    b=bins_str, m=manifest))

    # Container note only when a warned toolchain binary isn't reachable on the
    # host — then a compose/Dockerfile means it likely lives in the container and
    # the host-side hooks no-op. If the binary IS on the host (e.g. a monorepo
    # whose compose file is only for backing services), the hooks run fine. A
    # path-like binary (`./gradlew`, `./mvnw`) is never on PATH, so check the file
    # relative to the project root instead of shutil.which (which always returns
    # None for it, which would fire the note spuriously).
    def _off_host(b):
        if "/" in b:
            return not (target_dir / b).exists()
        return which(b) is None
    if warnings and any(_off_host(b) for b in warned_bins):
        container = next(
            (n for n in ("docker-compose.yml", "docker-compose.yaml",
                         "compose.yml", "compose.yaml", "Dockerfile")
             if (target_dir / n).exists()), None)
        if container:
            warnings.append(
                "detected {c} — if your toolchain runs in containers, host-side "
                "hooks no-op. Run checks in the container: add the service as a "
                "3rd field on the matching CHECKS entry in "
                ".claude/hooks/stop-run-checks.sh (e.g. `test|pytest|backend`), "
                "which runs `docker compose exec`/`run`. format-on-write stays "
                "host-side — install the formatter (ruff/prettier).".format(
                    c=container))
    return warnings


def _configurator_sha():
    """Short git SHA of the configurator's OWN checkout (REPO_ROOT), or None
    when unavailable (not a git repo, git missing, timeout, any error).

    Lets the manifest distinguish two scaffolds produced by different
    between-release builds of the same CC_VERSION — the drift signal F6 needs,
    since CC_VERSION is static between tags. Read back by `--whats-new`."""
    import subprocess
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=3,
        )
        if out.returncode == 0:
            return out.stdout.strip() or None
    except Exception:
        pass
    return None


def write_cc_manifest(target_dir: Path, version: str, form_values: dict = None) -> tuple:
    """Snapshot the .mcp.json / stack / check-command baseline into .claude/.cc-manifest.json.

    Runs unconditionally at end of scaffold/retrofit. Returns (ok, warning):
    - (True, None) on success.
    - (False, msg) when .mcp.json exists but cannot be parsed; caller renders
      the message under a [ MANIFEST WARNINGS ] block. No manifest is written
      in the failure case — never lock in a corrupted-input baseline.

    form_values is the cc-configure form dict; only cmd_typecheck/cmd_lint/cmd_test
    are read. Passing None is equivalent to an empty check_commands.
    """
    from datetime import datetime, timezone

    mcp_json = target_dir / ".mcp.json"
    mcp_servers = []
    if mcp_json.exists():
        try:
            data = json.loads(mcp_json.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            return (False, f".mcp.json is not valid JSON ({e.msg} at line {e.lineno}); "
                           "skipping manifest write — re-run cc-configure after fixing.")
        servers = data.get("mcpServers", {})
        if not isinstance(servers, dict):
            return (False, ".mcp.json `mcpServers` must be an object; "
                           "skipping manifest write — re-run cc-configure after fixing.")
        mcp_servers = sorted(k for k in servers.keys() if not k.startswith("//"))

    fv = form_values or {}
    payload = {
        "manifest_version": 2,
        "written_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "written_by": f"cc-configure {version}",
        "written_by_sha": _configurator_sha(),
        "mcp_servers": mcp_servers,
        "stack_manifests": detect_stack_manifests(target_dir),
        "check_commands": extract_first_binaries(
            typecheck=fv.get("cmd_typecheck"),
            lint=fv.get("cmd_lint"),
            test=fv.get("cmd_test"),
        ),
    }

    claude_dir = target_dir / ".claude"
    claude_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = claude_dir / ".cc-manifest.json"
    tmp = manifest_path.with_suffix(".json.tmp")
    write_text_lf(tmp, json.dumps(payload, indent=2) + "\n")
    tmp.replace(manifest_path)
    return (True, None)


def check_github_remote(target_dir) -> list:
    """Return warnings if the github-actions module was selected but the target
    dir isn't a GitHub-tracked git repo. Non-blocking — the workflow file will
    still be written; it just won't do anything until the remote is set up."""
    import subprocess
    warnings = []
    try:
        result = subprocess.run(
            ["git", "-C", str(target_dir), "remote", "-v"],
            capture_output=True, text=True, timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        warnings.append("`git` not found or unresponsive — cannot verify GitHub remote")
        return warnings
    if result.returncode != 0:
        warnings.append(
            "target dir is not a git repo — the Action will not run until "
            "you `git init` and push to a GitHub remote"
        )
    elif "github" not in result.stdout.lower():
        existing = result.stdout.strip() or "(no remotes configured)"
        warnings.append(
            f"no GitHub remote detected. `git remote -v` shows: {existing}"
        )
    return warnings


def check_stack_microsoft_config(target_dir) -> list:
    """Warn when the stack-microsoft-data module's shared config files would not
    do their job in an existing repository.

    Three of its files are ones a repo often owns already: ruff.toml,
    .prettierignore and .config/dotnet-tools.json. By default (--on-collision
    skip) yours is kept and ours is staged, so the lines the stack depends on
    can silently be missing: without the ruff exclusion the format-on-write hook
    rewrites Fabric notebooks, without the prettier ignores it reformats sources
    Fabric and pac own, and without the pac pin `validate.sh solution` skips.
    A ruff.toml also outranks [tool.ruff] in pyproject.toml (checked against
    ruff 0.17.6), so writing ours would silently drop the user's ruff settings.
    Silent on a fresh target and when the existing files already carry the
    stack's lines, so a re-run of a project this tool scaffolded stays quiet."""
    import re
    target = Path(target_dir)

    def read(rel):
        try:
            return (target / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def ruff_ok(text):
        return bool(re.search(r"^\s*force-exclude\s*=\s*true\b", text, re.M)) \
            and "fabric/**/notebook-content.py" in text

    out = []
    ruff, dotruff = read("ruff.toml"), read(".ruff.toml")
    if ruff is not None and not ruff_ok(ruff):
        out.append("ruff.toml already exists without the stack's lines. Add `force-exclude = true` "
                   "and `extend-exclude = [\"fabric/**/notebook-content.py\"]`, or the format-on-write "
                   "hook rewrites Fabric notebooks. Which copy lands depends on --on-collision "
                   "(default: yours is kept and the stack's is staged in .claude-retrofit/incoming/).")
    if dotruff is not None and not ruff_ok(dotruff):
        out.append(".ruff.toml outranks ruff.toml, so ruff never reads the stack's ruff.toml. Add "
                   "`force-exclude = true` and `extend-exclude = [\"fabric/**/notebook-content.py\"]` to it.")
    pyproject = read("pyproject.toml")
    if ruff is None and dotruff is None and pyproject is not None \
            and re.search(r"^\[tool\.ruff", pyproject, re.M):
        out.append("pyproject.toml has a [tool.ruff] table, and the ruff.toml this module writes outranks "
                   "it, so ruff would stop reading your settings. Make `extend = \"pyproject.toml\"` the "
                   "first line of ruff.toml to keep them.")
    prettier = read(".prettierignore")
    if prettier is not None:
        lines = {ln.strip() for ln in prettier.splitlines()}
        if not {"fabric/", "power-platform/"} <= lines:
            out.append(".prettierignore already exists without `fabric/` and `power-platform/`. Add "
                       "them, or the format-on-write hook reformats sources that Fabric and pac own.")
    tools = read(".config/dotnet-tools.json")
    if tools is not None:
        try:
            have = "microsoft.powerapps.cli.tool" in {k.lower() for k in json.loads(tools).get("tools", {})}
        except (ValueError, AttributeError):
            have = False
        if not have:
            out.append(".config/dotnet-tools.json already exists without the pinned `pac` tool. Add the "
                       "`microsoft.powerapps.cli.tool` entry from the stack's version, or "
                       "`./scripts/validate.sh solution` is skipped unless `pac` is on PATH.")
    return out


def check_agents_md_bridge(target_dir, claude_md_strategy: str, force: bool = False) -> list:
    """Warn when the agents-md module writes an AGENTS.md but an existing
    CLAUDE.md that this run leaves in place does not import it.

    Claude Code reads AGENTS.md only when no CLAUDE.md exists, so without an
    `@AGENTS.md` line the new file is invisible to it. The import is not
    prepended automatically: an existing CLAUDE.md usually states the same
    project facts, and importing AGENTS.md on top would load them twice. Silent
    on a fresh target, with --force / --claude-md overwrite (the bridge replaces
    the file), and when the import is already there."""
    existing = Path(target_dir) / "CLAUDE.md"
    if force or claude_md_strategy == "overwrite" or not existing.is_file():
        return []
    try:
        text = existing.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    if any(ln.strip() == "@AGENTS.md" for ln in text.splitlines()):
        return []
    return [
        "your existing CLAUDE.md does not import AGENTS.md, so Claude Code will not "
        "read it (Claude Code falls back to AGENTS.md only when no CLAUDE.md exists). "
        "Once you have merged any duplicated project facts into AGENTS.md, add "
        "`@AGENTS.md` as the first line of CLAUDE.md."
    ]


def check_mcp_env_vars(form_values: dict, selected: set) -> list:
    """Return warnings for declared MCP/agent surfaces whose required env vars
    aren't set in the running shell. Catches the common dogfood failure mode
    where a user enables an MCP server (or selects an agent that scopes one)
    and discovers the server silently never connects because they forgot to
    export the auth token.

    Mappings are static because each MCP we ship has a single, known auth env
    var. If we add MCPs whose auth requirements are dynamic, replace this with
    a regex scan over the rendered .mcp.json + selected agent frontmatter."""
    import os
    warnings = []
    # MCP servers declared in compute_mcp_json() that need shell-env auth.
    if form_values.get("mcp_github") and not os.environ.get("GITHUB_TOKEN"):
        warnings.append(
            "MCP server 'github' is enabled but GITHUB_TOKEN is not set in "
            "your shell — the server will fail to connect at session start. "
            "Generate a PAT (https://github.com/settings/tokens) and "
            "`export GITHUB_TOKEN=...`, or remove the github MCP."
        )
    # Agent-scoped MCPs (only activate when the agent is invoked).
    if "commands" in selected and not os.environ.get("SONATYPE_TOKEN"):
        warnings.append(
            "agent 'security-auditor' scopes the Sonatype MCP for vuln "
            "lookups; it needs SONATYPE_TOKEN. The agent will still run but "
            "the MCP won't connect. Generate a token "
            "(https://guide.sonatype.com/settings/tokens) and "
            "`export SONATYPE_TOKEN=...` if you want CVE/license data."
        )
    return warnings


def check_deprecations(deprecations: list) -> list:
    """Echo legacy-flag/module-name translations as user-facing warnings.
    Mirrors the check_X() pattern: returns a list of strings to render in
    a [ DEPRECATED ] block. Empty when nothing legacy was used."""
    return list(deprecations or [])


def check_placeholders(form_values: dict) -> list:
    """Returns list of (field, line_excerpt) for any [TODO:] placeholder
    present in the rendered values. Caller renders these as a [ PLACEHOLDERS ]
    block."""
    out = []
    for k, v in form_values.items():
        if isinstance(v, str) and v.startswith("[TODO:"):
            first_line = v.splitlines()[0][:80]
            out.append((k, first_line))
    return out


def render_applied_block(persona: str, selected: set, module_flags: dict,
                         overrides: list = None) -> list:
    """Returns a list of strings to render under [ APPLIED ].

    Lists the persona name + the final module set with active flag values
    inline (e.g. `commands (subset=full)`). Modules ordered per the canonical
    MODULES list for stable output. When `overrides` is non-empty, appends a
    `Persona overrides:` block listing flag values the persona changed from
    user-set values — surfaces silent overrides on v1 upgrades and
    `--persona` re-runs against an existing config."""
    out = ["Persona  {}".format(persona or "custom")]
    canonical = [m["id"] for m in MODULES if m["id"] in selected]
    flag_strs = []
    for mid in canonical:
        fkv = (module_flags or {}).get(mid, {})
        if fkv:
            kv = ", ".join("{}={}".format(k, v) for k, v in sorted(fkv.items()))
            flag_strs.append("{} ({})".format(mid, kv))
        else:
            flag_strs.append(mid)
    out.append("Modules  " + ", ".join(flag_strs))
    if overrides:
        out.append("Persona overrides:")
        for mid, key, before, after in overrides:
            out.append("  {}.{}: {} → {}".format(mid, key, before, after))
    return out


def detect_persona_overrides(pre_flags: dict, persona: str) -> list:
    """Returns (module, key, before, after) tuples where the persona's flag
    pick conflicts with a flag the user had explicitly set in their saved
    config. Skips additions (persona introduces a new flag the user never
    had) since those aren't overrides — they're augmentations."""
    p = PERSONAS.get(persona, {})
    overrides = []
    for mid, persona_flags in p.get("module_flags", {}).items():
        pre = pre_flags.get(mid, {})
        for key, after in persona_flags.items():
            if key in pre and pre[key] != after:
                overrides.append((mid, key, pre[key], after))
    return overrides


def check_design_docs(target_dir) -> list:
    """Return paths to design/spec/plan docs found at target_dir, relative to
    target_dir. Used to detect "designed but unscaffolded" projects (typically
    the output of a prior superpowers brainstorming session) so the configurator
    can nudge folding the design into CLAUDE.md instead of shipping its generic
    template untouched.

    Heuristic: anything under docs/ whose basename matches design.md, spec.md,
    or plan.md, plus everything under docs/superpowers/. Returns a sorted list
    of relative path strings."""
    docs_dir = target_dir / "docs"
    if not docs_dir.is_dir():
        return []
    found = []
    for name in ("design.md", "spec.md", "plan.md"):
        p = docs_dir / name
        if p.is_file():
            found.append(f"docs/{name}")
    sp_dir = docs_dir / "superpowers"
    if sp_dir.is_dir():
        for p in sorted(sp_dir.rglob("*.md")):
            found.append(str(p.relative_to(target_dir)))
    return found


def _merge_unique_list(existing_list, new_list):
    """Concatenate existing + new, preserving order, dropping duplicates by
    equality. Existing items keep their relative order; new items append in
    order, skipping any already present in existing."""
    out = list(existing_list)
    for item in new_list:
        if item not in out:
            out.append(item)
    return out


def _hook_commands(group: dict) -> set:
    """The set of `command` strings in a hook group's hooks[] list."""
    return {
        h.get("command")
        for h in group.get("hooks", [])
        if isinstance(h, dict) and h.get("command")
    }


def _merge_hook_groups(existing_groups, new_groups):
    """Merge the configurator's hook groups into a user's existing groups for
    one event, keyed by `matcher` and unioning inner hooks by `command`.
    Returns (merged_groups, groups_added, commands_added).

    Why per-command and not whole-group equality (the F1 dogfood fix,
    2026-05-30): the configurator may move a hook between releases from a
    standalone matcher group to a bundled one (e.g. a lone `block-dangerous-bash`
    Bash group -> `[block-dangerous-bash, check-package-availability]`).
    Whole-group `==` dedup treats those as distinct and keeps both, so the
    shared command ends up in two groups and fires twice on every matching
    call. Unioning the new commands into the first existing same-matcher group
    collapses them to one.

    Preserves user customizations: existing groups are never deleted or
    rewritten, and a new command is appended only when its `command` is absent
    from every existing group sharing that matcher. A user's deliberate
    same-matcher group (different command) or tweaked copy (same command,
    different timeout) therefore survives untouched. Exact whole-group
    duplicates left by the pre-fix N+1 retrofit bug are still collapsed
    (self-heal)."""
    def _clone(x):
        return json.loads(json.dumps(x))

    out = []
    for g in existing_groups:
        gc = _clone(g)
        if gc not in out:  # collapse exact whole-group dups (self-heal)
            out.append(gc)

    # Matcher migration (F1 dogfood, 2026-06-26): a configurator command may
    # change matcher between releases — e.g. the SessionStart marker-clear that
    # shipped matcherless is now `startup|clear`. The matcher-keyed dedup below
    # would then append a 2nd group and leave the stale one firing, re-negating
    # the fix on `cc-configure --retrofit`. For each configurator command,
    # collect the matcher(s) the NEW template places it under, then strip that
    # command from any existing group whose matcher is NOT one of them (a stale
    # placement). This preserves the deliberate same-command-under-multiple-
    # matchers pattern (the mcp drift-check ships under both `startup` and
    # `resume`) and never touches a user's own command (absent from new_groups).
    new_matchers = {}
    new_shell = {}
    new_fields = {}  # command -> {"onFailure": ..., "timeout": ...} as shipped now
    for ng in new_groups:
        for c in _hook_commands(ng):
            new_matchers.setdefault(c, set()).add(ng.get("matcher"))
        for h in ng.get("hooks", []) or []:
            if isinstance(h, dict) and h.get("command") and h.get("shell"):
                new_shell[h["command"]] = h["shell"]
            if isinstance(h, dict) and h.get("command"):
                new_fields[h["command"]] = {
                    k: h[k] for k in ("onFailure", "timeout") if k in h}
    for g in out:
        gm = g.get("matcher")
        hooks = g.get("hooks")
        if isinstance(hooks, list):
            g["hooks"] = [
                h for h in hooks
                if not (isinstance(h, dict)
                        and h.get("command") in new_matchers
                        and gm not in new_matchers[h["command"]])
            ]
    out = [g for g in out if g.get("hooks")]

    # Field backfill (v2.8.0): the configurator started declaring `shell` on
    # its command hooks (Windows: resolve Git Bash instead of PowerShell). The
    # command-keyed union above keeps the user's existing entry, so copy the
    # key onto configurator-owned entries that predate it. Never touches a
    # user's own commands (absent from new_groups) or an explicit shell choice.
    for g in out:
        for h in g.get("hooks", []) or []:
            if (isinstance(h, dict) and h.get("command") in new_shell
                    and "shell" not in h):
                h["shell"] = new_shell[h["command"]]

    # Fail-closed backfill (freeze at 2.1.310): the PreToolUse guards now ship
    # `onFailure: "block"` (CC 2.1.295+) and the microbit enforcer's timeout
    # moved 5 -> 10 s so a cold Git Bash start cannot trip the block. Copy
    # `onFailure` onto configurator-owned entries that predate it, and raise a
    # timeout only when it still holds the value a prior release shipped — a
    # timeout the user tuned is a customization and stays (see docstring).
    for g in out:
        for h in g.get("hooks", []) or []:
            if not (isinstance(h, dict) and h.get("command") in new_fields):
                continue
            fields = new_fields[h["command"]]
            if "onFailure" in fields and "onFailure" not in h:
                h["onFailure"] = fields["onFailure"]
            stem = str(h["command"]).rsplit("/", 1)[-1]
            for ext in (".sh", ".ps1"):
                if stem.endswith(ext):
                    stem = stem[:-len(ext)]
            prior = PRIOR_SHIPPED_HOOK_TIMEOUTS.get(stem, ())
            if ("timeout" in fields and h.get("timeout") in prior
                    and fields["timeout"] > h["timeout"]):
                h["timeout"] = fields["timeout"]

    groups_added = 0
    commands_added = 0
    for ng in new_groups:
        matcher = ng.get("matcher")
        targets = [g for g in out if g.get("matcher") == matcher]
        if not targets:
            ngc = _clone(ng)
            if ngc not in out:
                out.append(ngc)
                groups_added += 1
            continue
        present = set()
        for g in targets:
            present |= _hook_commands(g)
        first = targets[0]
        # Coerce a malformed (non-list) hooks value to a list before appending,
        # for parity with _hook_commands / _find_duplicate_hook_commands which
        # tolerate it. setdefault alone doesn't help when the key is present but
        # holds a non-list (already schema-invalid, but never crash on it).
        dest_hooks = first.get("hooks")
        if not isinstance(dest_hooks, list):
            dest_hooks = first["hooks"] = []
        for h in ng.get("hooks", []):
            if isinstance(h, dict) and h.get("command") and h.get("command") not in present:
                dest_hooks.append(_clone(h))
                present.add(h.get("command"))
                commands_added += 1
    return out, groups_added, commands_added


# Configurator defaults retired in v2.8.0 (CC 2.1.183-2.1.241 survey). A
# retrofit removes ONLY these exact shipped values from a project's existing
# settings.json; anything the user edited is left alone (and
# check_settings_validates flags it instead).
#   - autoMode: Claude Code >= 2.1.207 reads the key only from
#     ~/.claude/settings.json or managed settings, never from repo-resident
#     files (code.claude.com/docs/en/auto-mode-config) - the block shipped by
#     v2.6.0-v2.7.x safety patches was dead config.
#   - Write(.env) / Write(.env.*): Edit(path) rules already cover the Write
#     tool, and CC >= 2.1.210 warns at startup about Write(path) rules,
#     which it never consults.
RETIRED_PROJECT_AUTOMODE = {
    "hard_deny": ["Running executable files", "Writing to system directories"],
}
RETIRED_DENY_RULES = ("Write(.env)", "Write(.env.*)")
# Hook timeouts a prior release shipped, by script stem. A retrofit raises a
# timeout only when the project still holds one of these exact values, so the
# microbit enforcer's 5 s (every release before the freeze) becomes today's
# 10 s while a user's own 7 s stays put.
PRIOR_SHIPPED_HOOK_TIMEOUTS = {"microbit-enforcer": (5,)}


def deep_merge_settings(existing: dict, new: dict):
    """Merge a user's existing .claude/settings.json with the configurator's
    new version. Returns (merged_dict, summary_str).

    Strategy:
      - $schema: ours always wins (canonical schemastore URL).
      - permissions.allow / .ask / .deny / .additionalDirectories: union,
        existing entries first, new entries appended without duplicates.
      - permissions.disableBypassPermissionsMode: ours wins (security default
        the user opted into by selecting safety).
      - permissions.defaultMode: existing wins; added only when the project
        has none (the discipline profile's starting mode is a default, and a
        mode the user picked is a decision a re-run must not flip).
      - hooks: per-event groups merged via _merge_hook_groups — keyed by
        `matcher`, unioning inner hooks by `command`. Critical for retrofits:
        a naive append re-adds the configurator's own hook set every run, and
        whole-group `==` dedup misses the case where a hook moved between a
        standalone and a bundled group across releases (F1) — so the shared
        command would fire twice. Unioning by command collapses both the
        repeat-retrofit and the standalone->bundled cases to one entry.
        User-authored groups survive: existing entries are never rewritten and
        a command is only appended when absent from every same-matcher group,
        so a different command or a tweaked timeout under the same matcher is
        preserved. Exact whole-group duplicates from the pre-fix N+1 bug are
        still collapsed (self-heal).
      - env: dict merge with existing keys winning on collision (preserves
        user's deliberate overrides).
      - statusLine, model: preserve existing if set; otherwise use new.
      - Unknown top-level keys: pass through verbatim from existing.
      - Retired configurator defaults (RETIRED_PROJECT_AUTOMODE, the
        RETIRED_DENY_RULES strings): removed when they match exactly what a
        prior release shipped; user-edited variants survive.
    """
    out = dict(existing)
    counts = {"perms_added": 0, "hook_groups_added": 0, "hook_cmds_added": 0, "env_added": 0,
              "retired": 0}

    if out.get("autoMode") == RETIRED_PROJECT_AUTOMODE:
        del out["autoMode"]
        counts["retired"] += 1

    if "$schema" in new:
        out["$schema"] = new["$schema"]

    if "permissions" in new:
        out_perms = dict(out.get("permissions", {}))
        new_perms = new["permissions"]
        for key in ("allow", "ask", "deny", "additionalDirectories"):
            if key in new_perms:
                existing_list = out_perms.get(key, [])
                if key == "deny":
                    kept = [r for r in existing_list if r not in RETIRED_DENY_RULES]
                    counts["retired"] += len(existing_list) - len(kept)
                    existing_list = kept
                merged = _merge_unique_list(existing_list, new_perms[key])
                counts["perms_added"] += len(merged) - len(existing_list)
                out_perms[key] = merged
        if "disableBypassPermissionsMode" in new_perms:
            out_perms["disableBypassPermissionsMode"] = new_perms["disableBypassPermissionsMode"]
        # Starting mode (the discipline profile): existing wins. A mode the
        # user chose is a deliberate per-project decision, and a re-run must
        # never flip it; the key is only added when the project has none.
        if "defaultMode" in new_perms:
            if "defaultMode" in out_perms:
                counts["mode"] = f"kept your starting mode ({out_perms['defaultMode']})"
            else:
                out_perms["defaultMode"] = new_perms["defaultMode"]
                counts["mode"] = f"added starting mode ({new_perms['defaultMode']})"
        out["permissions"] = out_perms

    if "hooks" in new:
        out_hooks = dict(out.get("hooks", {}))
        for event, new_groups in new["hooks"].items():
            existing_groups = out_hooks.get(event, [])
            merged, g_added, c_added = _merge_hook_groups(existing_groups, new_groups)
            counts["hook_groups_added"] += g_added
            counts["hook_cmds_added"] += c_added
            out_hooks[event] = merged
        out["hooks"] = out_hooks

    if "env" in new:
        out_env = dict(new["env"])
        for k, v in out.get("env", {}).items():
            out_env[k] = v  # existing overlays
        existing_env_keys = set(out.get("env", {}).keys())
        counts["env_added"] = sum(1 for k in new["env"] if k not in existing_env_keys)
        out["env"] = out_env

    for k in ("statusLine", "model"):
        if k in new and k not in existing:
            out[k] = new[k]

    handled = {"$schema", "permissions", "hooks", "env", "statusLine", "model"}
    for k, v in new.items():
        if k not in out and k not in handled:
            out[k] = v

    msg = (f"preserved existing config; added {counts['perms_added']} permission rule(s), "
           f"{counts['hook_groups_added']} hook group(s), {counts['hook_cmds_added']} hook command(s), "
           f"{counts['env_added']} env var(s)")
    if counts["retired"]:
        msg += (f"; removed {counts['retired']} retired configurator default(s) "
                "(project-scope autoMode / Write(.env*) deny rules)")
    if counts.get("mode"):
        msg += "; " + counts["mode"]
    return out, msg


def deep_merge_mcp(existing: dict, new: dict):
    """Merge a user's existing .mcp.json with the configurator's. Returns
    (merged_dict, summary_str). User's server definitions win on key collision
    — they explicitly customized them; don't clobber."""
    out = dict(existing)
    new_servers = new.get("mcpServers", {})
    out_servers = dict(out.get("mcpServers", {}))
    preserved = len(out_servers)
    added = 0
    for name, config in new_servers.items():
        if name not in out_servers:
            out_servers[name] = config
            added += 1
    out["mcpServers"] = out_servers
    msg = f"preserved {preserved} existing server(s), added {added} new"
    return out, msg


def difference_from(dest: Path, f: dict):
    """What sets the file at `dest` apart from the one `f` would write, or None
    when nothing does and a re-run can leave it alone. Anything but a readable
    regular file counts as different.

    A text file checked out with CRLF line endings is still the same file. A
    script is not: bash fails on the CR, and a hook that lost its execute bit
    never runs, so both are reported although the text matches. That reads the
    mode bit because os.access() denies every file on a noexec mount."""
    try:
        if not dest.is_file() or dest.read_text(encoding="utf-8") != f["content"]:
            return "content"
        if f.get("executable"):
            if dest.read_bytes() != f["content"].encode("utf-8"):
                return "line endings only: yours has CRLF"
            if os.name != "nt" and not dest.stat().st_mode & stat.S_IXUSR:
                return "execute bit only: yours is not executable"
    except (OSError, UnicodeDecodeError):
        return "content"
    return None


def drop_current_files(files, target_dir):
    """Take out of `files` everything that already holds this version, so it is
    not written, backed up or staged again, whatever the collision strategy.
    Returns (files_out, current_targets)."""
    out, current = [], []
    for f in files:
        if f.get("unchanged") or difference_from(target_dir / f["target"], f) is None:
            current.append(f["target"])
        else:
            out.append(f)
    return out, current


def apply_structured_merges(files, target_dir):
    """Walk `files` and deep-merge any structured assets (.claude/settings.json
    and .mcp.json) that already exist at the target. Mutates the matching
    file dict's `content` and adds a `was_merged` flag, or an `unchanged` flag
    when the merge adds nothing (the user's own formatting then survives).
    Returns a list of (target_relative_path, summary_str) tuples for the
    [ MERGED ] report.

    Files with unparseable existing JSON are left alone — they'll fall through
    to the Tier 1 retrofit-collision check and abort unless --force is set."""
    messages = []
    for f in files:
        target = f["target"]
        if target not in (".claude/settings.json", ".mcp.json"):
            continue
        dest = target_dir / target
        if not dest.exists():
            continue
        try:
            existing_data = json.loads(dest.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue  # leave Tier 1 to handle the abort
        new_data = json.loads(f["content"])
        if target == ".claude/settings.json":
            merged_data, msg = deep_merge_settings(existing_data, new_data)
            # The preflight only sees the template merge; a retrofit is the
            # one place a user's own settings.json enters the pipeline, so
            # re-validate the merged result (v2.8.0: project-scope autoMode,
            # never-consulted Write()/Glob() rules, stale duplicate groups).
            merge_warnings = check_settings_validates(merged_data)
            if merge_warnings:
                f["merge_warnings"] = merge_warnings
        else:
            merged_data, msg = deep_merge_mcp(existing_data, new_data)
        if merged_data == existing_data:
            f["unchanged"] = True
            messages.append((target, msg + "; nothing to change, file left as it is"))
            continue
        f["content"] = json.dumps(merged_data, indent=2) + "\n"
        f["was_merged"] = True
        messages.append((target, msg))
    return messages


VALUEADD_HEADINGS = [
    "## Working with Claude (collaboration patterns)",
    "## Claude Code behavior rules",
    "## Token efficiency rules",
]


def _extract_section(text, heading):
    """Find a markdown section starting at `heading` (matched as a whole-line
    prefix) and return the heading line + body up to the next ## or ### heading
    at the same level or higher, or EOF. Returns None if heading not found."""
    import re
    # Match the heading line, then capture everything until another top-level
    # markdown heading (## not preceded by # — i.e., level 2 or higher) or EOF.
    pattern = re.escape(heading) + r"\n(.*?)(?=\n##(?!#)|\Z)"
    m = re.search(pattern, text, re.DOTALL)
    if not m:
        return None
    return heading + "\n" + m.group(1).rstrip()


def _append_missing_valueadd_sections(existing_text, generated_text):
    """Find configurator value-add sections in `generated_text` that are
    missing from `existing_text`, and return the existing text with those
    sections appended at the bottom. Returns:
      - {"merged": "...", "count": N, "appended": [heading, ...]} on append
      - None if all sections already present in existing
    Detection is by exact heading match — same-text-different-section is
    treated as "user has it, don't double up.\""""
    appended_headings = []
    appended_sections = []
    for heading in VALUEADD_HEADINGS:
        if heading in existing_text:
            continue
        section = _extract_section(generated_text, heading)
        if section is None:
            continue  # not in generated either (e.g., efficiency_rules empty)
        appended_headings.append(heading)
        appended_sections.append(section)
    if not appended_sections:
        return None
    sep = "\n\n" if existing_text.endswith("\n") else "\n\n\n"
    merged = existing_text.rstrip() + sep + "\n\n".join(appended_sections) + "\n"
    return {"merged": merged, "count": len(appended_sections),
            "appended": appended_headings}


def apply_claudemd_strategy(files, target_dir, strategy, dry_run=False):
    """Handle CLAUDE.md collision according to --claude-md strategy. A dry run
    reports the same outcome and writes nothing.
    Returns (merge_msg, collision_entry, files_out):
      - merge_msg: ("CLAUDE.md", <human msg>) for [ MERGED ] block, or None
      - collision_entry: dict for collision_report, or None
      - files_out: input files with CLAUDE.md mutated/dropped as needed

    Strategies:
      - append (default): merge-append valueadd sections; if all present,
        leave existing untouched and drop CLAUDE.md from the write list
        (idempotent on re-runs).
      - skip: stage our CLAUDE.md to .claude-retrofit/incoming/CLAUDE.md;
        existing untouched. Same shape as --on-collision=skip.
      - overwrite: pass through to normal apply_files write; existing gets
        backed up to .bak-<ts>.
    """
    import stat as _stat
    out = []
    merge_msg = None
    collision_entry = None
    for f in files:
        if f["target"] != "CLAUDE.md":
            out.append(f)
            continue
        dest = target_dir / "CLAUDE.md"
        if not dest.exists():
            # No collision — pass through to normal write.
            out.append(f)
            continue
        if strategy == "append":
            existing_text = dest.read_text(encoding="utf-8")
            result = _append_missing_valueadd_sections(existing_text, f["content"])
            if result is None:
                # All sections present — drop CLAUDE.md from write list.
                merge_msg = ("CLAUDE.md", "all value-add sections already present; left untouched")
                # Don't add f to out.
            else:
                f["content"] = result["merged"]
                f["was_merged"] = True
                merge_msg = ("CLAUDE.md",
                             f"appended {result['count']} value-add section(s) "
                             f"({', '.join(h.lstrip('# ').rstrip() for h in result['appended'])})")
                out.append(f)
        elif strategy == "skip":
            staged = target_dir / ".claude-retrofit" / "incoming" / "CLAUDE.md"
            if not dry_run:
                staged.parent.mkdir(parents=True, exist_ok=True)
                write_text_lf(staged, f["content"])
            collision_entry = {
                "target": "CLAUDE.md",
                "action": "skip",
                "incoming": str(staged.relative_to(target_dir)),
            }
            # Drop f from out.
        else:  # overwrite
            collision_entry = {
                "target": "CLAUDE.md",
                "action": "overwrite",
                "backup": "CLAUDE.md.bak-<ts>",
            }
            out.append(f)
    return merge_msg, collision_entry, out


def collision_renamed_target(target_path):
    """Append a `-cc` suffix to the unique-name component of a target path
    so the configurator's version installs alongside the user's instead of
    overwriting it. Examples:
      .claude/skills/review/SKILL.md     -> .claude/skills/review-cc/SKILL.md
      .claude/agents/code-reviewer.md    -> .claude/agents/code-reviewer-cc.md
      .claude/rules/_scoping-guide.md    -> .claude/rules/_scoping-guide-cc.md
      .claude/hooks/scan-secrets.sh      -> .claude/hooks/scan-secrets-cc.sh
    """
    parts = target_path.split("/")
    if len(parts) >= 4 and parts[-3] == "skills" and parts[-1] == "SKILL.md":
        # Skill dirs: rename the directory, keep SKILL.md as-is.
        parts[-2] = parts[-2] + "-cc"
        return "/".join(parts)
    last = parts[-1]
    if "." in last:
        stem, ext = last.rsplit(".", 1)
        parts[-1] = f"{stem}-cc.{ext}"
    else:
        parts[-1] = last + "-cc"
    return "/".join(parts)


def apply_file_collision_strategy(files, target_dir, strategy, dry_run=False):
    """Walk non-structured collisions and apply the chosen strategy. Returns
    (new_files_list, report_entries, current_twins). Files already merged via
    apply_structured_merges (was_merged flag) and files that don't collide
    pass through untouched; files that already match never get here
    (drop_current_files). A dry run reports the same outcome and writes
    nothing.

    Strategies:
      - skip: pop from files list; stage f['content'] to
        .claude-retrofit/incoming/<original-path>; record in report.
      - rename: change f['target'] to a -cc-suffixed sibling; record. When a
        sibling from an earlier run still matches, the target goes to
        current_twins instead.
      - overwrite: leave in files list; record (apply_files writes with .bak).
    """
    import stat as _stat
    report = []
    out = []
    current_twins = []
    incoming_dir = target_dir / ".claude-retrofit" / "incoming"
    for f in files:
        target = f["target"]
        dest = target_dir / target
        if not dest.exists() or f.get("was_merged"):
            out.append(f)
            continue
        if target == "CLAUDE.md":
            # CLAUDE.md is handled by apply_claudemd_strategy, not this one.
            out.append(f)
            continue
        # Non-structured collision — apply strategy.
        if strategy == "skip":
            staged = incoming_dir / target
            if not dry_run:
                staged.parent.mkdir(parents=True, exist_ok=True)
                write_text_lf(staged, f["content"])
                if f.get("executable"):
                    staged.chmod(staged.stat().st_mode | _stat.S_IXUSR | _stat.S_IXGRP | _stat.S_IXOTH)
            report.append({
                "target": target,
                "action": "skip",
                "incoming": str(staged.relative_to(target_dir)),
                "difference": difference_from(dest, f),
            })
            # Drop from files list (don't write to original location).
        elif strategy == "rename":
            renamed = collision_renamed_target(target)
            f["target"] = renamed
            if difference_from(target_dir / renamed, f) is None:
                current_twins.append(target)
                continue
            report.append({
                "target": target,
                "action": "rename",
                "renamed_to": renamed,
            })
            out.append(f)
        else:  # overwrite
            report.append({
                "target": target,
                "action": "overwrite",
                "backup": f"{target}.bak-<ts>",
            })
            out.append(f)
    return out, report, current_twins


def clear_settled_stagings(target_dir, settled, dry_run=False):
    """Delete the copies an earlier run staged for the `settled` targets (this
    version is in place for them now), then `.claude-retrofit/` itself once no
    copy is left. Returns how many copies went, or would go for a dry run. Such
    a copy is worse than clutter: once the file has moved on, /retrofit would
    offer the older version as ours. A symlink that leads out of the staging
    tree is not followed."""
    root = target_dir / ".claude-retrofit"
    incoming = root / "incoming"
    removed = 0
    for target in settled:
        staged = incoming / target
        try:
            if not staged.is_file() or root.resolve() not in staged.resolve().parents:
                continue
            if dry_run:
                removed += 1
                continue
            staged.unlink()
            removed += 1
            folder = staged.parent
            while folder != root and not any(folder.iterdir()):
                folder.rmdir()
                folder = folder.parent
            if not incoming.exists():
                report = root / "REPORT.md"
                if report.exists():
                    report.unlink()
                if not any(root.iterdir()):
                    root.rmdir()
        except OSError:
            continue  # e.g. open in an editor on Windows; the next run retries
    return removed


def write_retrofit_report(target_dir, structured_merges, collision_report, notes=None,
                          unchanged=0):
    """Write .claude-retrofit/REPORT.md describing what the configurator did
    on a retrofit run. `structured_merges` holds only merges that changed a
    file, `unchanged` counts the files that already matched, and `notes` are
    free-form follow-ups the run could not perform itself (e.g. the CLAUDE.md
    that does not import AGENTS.md). Returns the relative path written, or
    None if the report would be empty."""
    notes = list(notes or [])
    if not structured_merges and not collision_report and not notes:
        return None
    report_dir = target_dir / ".claude-retrofit"
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / "REPORT.md"
    skipped = [r for r in collision_report if r["action"] == "skip"]
    renamed = [r for r in collision_report if r["action"] == "rename"]
    overwritten = [r for r in collision_report if r["action"] == "overwrite"]
    lines = ["# Retrofit report",
             "",
             f"Generated by `cc-configure` at {time.strftime('%Y-%m-%dT%H:%M:%S')}.",
             "",
             "Detected existing project files at the target. Structured assets ",
             "(`.claude/settings.json`, `.mcp.json`) were deep-merged in place — "
             "your customizations win on collisions; the configurator's additions "
             "layer on top. File-based assets used the strategy printed below.",
             ""]
    if unchanged:
        lines.append(f"{unchanged} other file(s) already matched this version and were left alone.")
        lines.append("")
    if structured_merges:
        lines.append("## Deep-merged (structured)")
        lines.append("")
        for target_rel, msg in structured_merges:
            lines.append(f"- `{target_rel}` — {msg}")
        lines.append("")
    if skipped:
        lines.append("## Skipped — differs from this version (review)")
        lines.append("")
        lines.append("Either you customized the file, or the template changed since yours "
                     "was written. Diff each pair to decide. Where only the line endings or "
                     "the execute bit differ, the text is the same but yours does not run "
                     "as a script, so take ours.")
        lines.append("")
        lines.append("| Original (yours) | Incoming (this version) | What differs |")
        lines.append("|---|---|---|")
        for r in skipped:
            lines.append(f"| `{r['target']}` | `{r['incoming']}` | {r.get('difference') or 'content'} |")
        lines.append("")
    if renamed:
        lines.append("## Renamed (both versions installed side-by-side)")
        lines.append("")
        lines.append("| Yours (untouched) | Ours (installed alongside) |")
        lines.append("|---|---|")
        for r in renamed:
            lines.append(f"| `{r['target']}` | `{r['renamed_to']}` |")
        lines.append("")
    if overwritten:
        lines.append("## Overwritten (yours backed up; ours installed)")
        lines.append("")
        lines.append("| Path (replaced) | Backup |")
        lines.append("|---|---|")
        for r in overwritten:
            lines.append(f"| `{r['target']}` | `{r['backup']}` |")
        lines.append("")
    if notes:
        lines.append("## Needs your attention")
        lines.append("")
        for note in notes:
            lines.append(f"- {note}")
        lines.append("")
    lines.append("## Next steps")
    lines.append("")
    if skipped:
        lines.append("1. Diff each `Skipped` pair. `diff` for one-shot, your editor for richer review.")
        lines.append("2. Decide per-file: keep yours, replace with ours, or merge sections.")
        lines.append("3. After resolving, delete `.claude-retrofit/` to clear the staging area.")
    if renamed:
        lines.append(f"{'4' if skipped else '1'}. The renamed entries are usable immediately. If you decide you want ours as the canonical, rename the existing file out of the way and rename the `-cc` version into place.")
    lines.append("")
    lines.append("Run `claude` in this project and invoke `/retrofit` to walk this report interactively — the skill ships under `.claude/skills/retrofit/` (or staged at `.claude-retrofit/incoming/.claude/skills/retrofit/SKILL.md` if it collided).")
    write_text_lf(path, "\n".join(lines))
    return ".claude-retrofit/REPORT.md"




def check_hook_weight(settings: dict) -> list:
    """Flag hooks on high-frequency events whose command starts with a heavy
    interpreter. These add hundreds of ms per tool call and degrade the session.
    Cheap wrappers (shell scripts, native binaries) are preferred."""
    warnings = []
    for event in HIGH_FREQ_HOOK_EVENTS:
        for group in settings.get("hooks", {}).get(event, []) or []:
            for hook in group.get("hooks", []) or []:
                cmd = (hook.get("command") or "").strip()
                if not cmd:
                    continue
                first = cmd.split(None, 1)[0].strip('"\'')
                base = first.rsplit("/", 1)[-1]
                if base in HEAVY_INTERPRETERS:
                    matcher = group.get("matcher", "") or "(any)"
                    warnings.append(f"{event} [{matcher}]: '{base}' as entrypoint — {cmd}")
    return warnings


def compute_mcp_json(form_values: dict) -> str:
    # Versions pinned via Sonatype MCP (getRecommendedComponentVersions).
    # Bump these as upstream moves; --check will catch structural drift but
    # cannot verify whether a version is current. Run the lookup periodically
    # and update the dict below.
    servers = {}
    if form_values.get("mcp_filesystem"):
        servers["filesystem"] = {
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-filesystem@2026.1.14", "."]
        }
    if form_values.get("mcp_git"):
        servers["git"] = {
            "command": "uvx",
            "args": ["--from", "mcp-server-git==2026.1.14", "mcp-server-git",
                     "--repository", "."]
        }
    if form_values.get("mcp_github"):
        # The original @modelcontextprotocol/server-github npm package is
        # end-of-life per Sonatype; upstream removed it from the
        # modelcontextprotocol/servers repo. GitHub now ships an official
        # remote HTTP MCP at api.githubcopilot.com/mcp/. Requires a GitHub
        # PAT in GITHUB_TOKEN (or use OAuth via `claude mcp add` instead).
        servers["github"] = {
            "type": "http",
            "url": "https://api.githubcopilot.com/mcp/",
            "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"}
        }
    if form_values.get("mcp_playwright"):
        servers["playwright"] = {
            "command": "npx",
            "args": ["-y", "@playwright/mcp@0.0.70"]
        }
    if form_values.get("mcp_context7"):
        servers["context7"] = {
            "command": "npx",
            "args": ["-y", "@upstash/context7-mcp@2.1.8"]
        }
    # Microsoft stack (versions read from the npm registry 2026-11-23; `--help` of
    # each confirms the flags). Remote Learn needs no auth. The two Azure-family
    # servers start read-only. The Power BI Modeling server can EDIT models and
    # needs the user's own EULA acceptance, so --accept-eula is never passed here.
    if form_values.get("mcp_ms_learn"):
        servers["microsoft-learn"] = {
            "type": "http",
            "url": "https://learn.microsoft.com/api/mcp"
        }
    if form_values.get("mcp_azure"):
        servers["azure"] = {
            "command": "npx",
            "args": ["-y", "@azure/mcp@3.0.0", "server", "start", "--read-only"]
        }
    if form_values.get("mcp_fabric"):
        servers["fabric"] = {
            "command": "npx",
            "args": ["-y", "@microsoft/fabric-mcp@1.8.0", "server", "start", "--read-only"]
        }
    if form_values.get("mcp_powerbi_modeling"):
        servers["powerbi-modeling"] = {
            "command": "npx",
            "args": ["-y", "@microsoft/powerbi-modeling-mcp@1.0.1", "--start"]
        }
    return json.dumps({"mcpServers": servers}, indent=2) + "\n"


# --- PowerShell hook variants -------------------------------------------------
# A handful of hooks ship a .ps1 sibling next to the .sh, for Windows machines
# with no Git Bash (where `shell: "bash"` has nothing to resolve to). Selected
# with --hook-shell powershell; hooks without a sibling stay bash and are listed
# in the README as such, because they are Linux/macOS-shaped anyway
# (apt/brew probing, jq-driven drift diffing).
#
# The SessionStart marker-clear isn't a script — it's an inline `rm -f ... ||
# true`, which is not valid PowerShell — so it gets an explicit translation.
POWERSHELL_INLINE_COMMANDS = {
    'rm -f "$CLAUDE_PROJECT_DIR"/.claude/.frozen "$CLAUDE_PROJECT_DIR"/.claude/.guarded '
    '"$CLAUDE_PROJECT_DIR"/.claude/.careful || true':
        'Remove-Item -Force -ErrorAction SilentlyContinue '
        '"$env:CLAUDE_PROJECT_DIR\\.claude\\.frozen",'
        '"$env:CLAUDE_PROJECT_DIR\\.claude\\.guarded",'
        '"$env:CLAUDE_PROJECT_DIR\\.claude\\.careful"',
}


def powershell_hook_stems() -> set:
    """Basenames of hooks that ship a .ps1 sibling."""
    return {p.stem for p in TEMPLATE_DIR.rglob("*.ps1")}


def swap_hook_shell(rel: str, hook_shell: str) -> str:
    """Return the template path to actually install for `rel`.

    Under --hook-shell powershell, a .sh with a .ps1 sibling installs the .ps1;
    everything else is unchanged.
    """
    if hook_shell != "powershell" or not rel.endswith(".sh"):
        return rel
    candidate = rel[:-3] + ".ps1"
    return candidate if (TEMPLATE_DIR / candidate).exists() else rel


def apply_hook_shell_to_settings(settings: dict, hook_shell: str) -> dict:
    """Point hook entries at the .ps1 variants and flip `shell` to powershell.

    Only touches commands whose hook has a .ps1 sibling (plus the inline
    marker-clear), so a mixed project keeps `shell: "bash"` on the hooks that
    are still bash — Claude Code honors the key per entry.
    """
    if hook_shell != "powershell":
        return settings
    stems = powershell_hook_stems()
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return settings
    for groups in hooks.values():
        if not isinstance(groups, list):
            continue
        for group in groups:
            for h in (group.get("hooks") or []):
                if not isinstance(h, dict):
                    continue
                cmd = h.get("command")
                if not isinstance(cmd, str):
                    continue
                if cmd in POWERSHELL_INLINE_COMMANDS:
                    h["command"] = POWERSHELL_INLINE_COMMANDS[cmd]
                    h["shell"] = "powershell"
                    continue
                if not cmd.endswith(".sh"):
                    continue
                stem = cmd.rsplit("/", 1)[-1][:-3]
                if stem in stems:
                    h["command"] = powershell_hook_command(stem)
                    h["shell"] = "powershell"
    return settings


def powershell_hook_command(stem: str) -> str:
    """Build the command string for a .ps1 hook.

    Windows ships with the execution policy set to Restricted for scripts, so
    naming the .ps1 directly fails with "running scripts is disabled on this
    system" — a silent, machine-dependent break of exactly the kind this hook
    set exists to avoid. Spawning a child PowerShell with -ExecutionPolicy
    Bypass makes the hook work on a default Windows box without changing the
    machine's policy: the bypass applies only to this process running a script
    the user installed deliberately.

    Costs one extra process per invocation. A user who would rather not pay
    that on PreToolUse can run

        Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

    once and simplify the command to the bare path.
    """
    # `; exit $LASTEXITCODE` is load-bearing: a wrapping `powershell -Command`
    # collapses any non-zero child exit to 1, which would turn a PreToolUse
    # BLOCK (exit 2) into a mere non-blocking error. Measured on Windows:
    # without it the block signal is lost; with it, exit 2 survives both a
    # direct -File invocation and a -Command wrapper.
    return ('powershell -NoProfile -ExecutionPolicy Bypass -File '
            f'"$env:CLAUDE_PROJECT_DIR\\.claude\\hooks\\{stem}.ps1"'
            '; exit $LASTEXITCODE')


def collect_files(form_values: dict, selected: set, module_flags: dict = None) -> tuple:
    if module_flags is None:
        module_flags = {}
    hook_shell = (form_values or {}).get("hook_shell", "bash")
    files = []
    gitignore_lines = []
    gitattributes_lines = []
    placeholders = compute_placeholders(form_values, selected, module_flags)
    owner = {}  # target -> id of the module that wrote it

    def _emit(m, entry):
        """Add a file; a later module replaces an earlier one's target only when
        it lists that target in `overridesTargets` (agents-md replaces
        CLAUDE.md). Any other collision is a registry bug, which --check also
        catches statically."""
        tgt = entry["target"]
        prev = owner.get(tgt)
        if prev is None:
            files.append(entry)
        elif tgt in (m.get("overridesTargets") or ()):
            idx = next(i for i, f in enumerate(files) if f["target"] == tgt)
            files[idx] = entry
        else:
            raise SystemExit(red(
                f"modules {prev} and {m['id']} both write {tgt}; the later one "
                "must list it in overridesTargets"))
        owner[tgt] = m["id"]

    for m in MODULES:
        if m["id"] not in selected:
            continue
        # Compute filterPaths allowlist for this module (if any flag selects one).
        flag_values = (module_flags or {}).get(m["id"], {})
        filter_for_module = None
        for flag_name, flag_def in m.get("flags", {}).items():
            selected_value = flag_values.get(flag_name, flag_def["default"])
            fp = flag_def.get("filterPaths", {}).get(selected_value)
            if fp is not None:
                filter_for_module = set(fp)
        for rel in m["paths"]:
            rel = swap_hook_shell(rel, hook_shell)
            if filter_for_module is not None and rel not in filter_for_module:
                continue
            tgt = target_path_for(rel)
            if not tgt:
                continue
            if tgt == ".claude/settings.json":
                continue  # merged below
            if tgt == ".mcp.json":
                continue  # generated below
            src = TEMPLATE_DIR / rel
            content = src.read_text(encoding="utf-8")
            if "{{" in content:
                content = substitute_placeholders(
                    content, placeholders,
                    SHELL_ESCAPERS.get(os.path.splitext(rel)[1]))
            _emit(m, {
                "target": tgt,
                "content": content,
                "executable": rel.endswith(".sh") or bool(src.stat().st_mode & stat.S_IXUSR),
            })
        # Apply per-flag extraPaths.
        for flag_name, flag_def in m.get("flags", {}).items():
            selected_value = module_flags.get(m["id"], {}).get(flag_name, flag_def["default"])
            for rel in flag_def.get("extraPaths", {}).get(selected_value, []):
                rel = swap_hook_shell(rel, hook_shell)
                tgt = target_path_for(rel)
                if not tgt:
                    continue
                if tgt == ".claude/settings.json":
                    continue
                if tgt == ".mcp.json":
                    continue
                src = TEMPLATE_DIR / rel
                content = src.read_text(encoding="utf-8")
                if "{{" in content:
                    content = substitute_placeholders(
                        content, placeholders,
                        SHELL_ESCAPERS.get(os.path.splitext(rel)[1]))
                _emit(m, {
                    "target": tgt,
                    "content": content,
                    "executable": rel.endswith(".sh") or bool(src.stat().st_mode & stat.S_IXUSR),
                })
        if m.get("gitignoreSource"):
            gi = (TEMPLATE_DIR / m["gitignoreSource"]).read_text(encoding="utf-8").splitlines()
            gitignore_lines.extend(gi)
        if m.get("gitattributesSource"):
            ga = (TEMPLATE_DIR / m["gitattributesSource"]).read_text(encoding="utf-8").splitlines()
            gitattributes_lines.extend(ga)

    files.append({
        "target": ".claude/settings.json",
        "content": json.dumps(compute_merged_settings(form_values, selected, module_flags), indent=2) + "\n",
        "executable": False,
    })
    if "mcp" in selected:
        files.append({
            "target": ".mcp.json",
            "content": compute_mcp_json(form_values),
            "executable": False,
        })
    return files, gitignore_lines, gitattributes_lines


# -----------------------------------------------------------------------------
# File application (actual writes to target directory)
# -----------------------------------------------------------------------------
def apply_files(files, gitignore_lines, gitattributes_lines, target_dir: Path,
                dry_run=False, backup=True):
    target_dir = target_dir.resolve()
    if not target_dir.exists():
        target_dir.mkdir(parents=True)
    if target_dir == Path.home() or target_dir == Path("/"):
        raise SystemExit(red("Refusing to scaffold in $HOME or /."))

    timestamp = time.strftime("%Y%m%d%H%M%S")
    written, backed_up = [], []

    for f in files:
        dest = target_dir / f["target"]
        if dry_run:
            written.append(f["target"] + (" (would overwrite)" if dest.exists() else ""))
            continue
        if dest.exists() and backup:
            bak = dest.with_suffix(dest.suffix + f".bak-{timestamp}")
            shutil.copy2(dest, bak)
            backed_up.append(str(bak.relative_to(target_dir)))
        dest.parent.mkdir(parents=True, exist_ok=True)
        write_text_lf(dest, f["content"])
        if f["executable"]:
            mode = dest.stat().st_mode
            dest.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        written.append(f["target"])

    gi_added = False
    # Both list files go through the same managed-block append: write the block
    # when absent, otherwise union in only the rules a prior scaffold missed.
    ga_added = False
    if not dry_run:
        gi_added = _append_managed_block(
            target_dir / ".gitignore", gitignore_lines, "# --- Claude Code ---")
        ga_added = _append_managed_block(
            target_dir / ".gitattributes", gitattributes_lines, "# --- Claude Code ---")

    return {"written": written, "backed_up": backed_up,
            "gitignore_added": gi_added, "gitattributes_added": ga_added}


# -----------------------------------------------------------------------------
# Interactive prompts
# -----------------------------------------------------------------------------
def _input(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        return ""


def prompt_text(field, current):
    label = field["label"]
    default = current if current is not None else field["default"]
    val = _input(f"  {label} [{dim(str(default))}]: ").strip()
    return val if val else default


def prompt_select(field, current):
    """Select prompt with three input modes:
      - Numeric (1-N): pick by index.
      - Text prefix: case-insensitive prefix match of the option text (`REST`,
        `graph…`, `post…` → first matching option).
      - Custom free text: only when the field sets `allow_custom: True`. Any
        input that isn't a number or prefix match is accepted verbatim as the
        value. Without the flag, unmatched input falls back to the default
        (guards against typos).
    """
    label = field["label"]
    options = field["options"]
    default = current if current in options else field["default"]
    allow_custom = field.get("allow_custom", False)
    print(f"  {label}")
    for i, opt in enumerate(options, 1):
        marker = "*" if opt == default else " "
        print(f"    {marker} {i}) {opt}")
    if allow_custom:
        print(dim("       *) or type your own value"))
        suffix = (f"  Pick 1-{len(options)}, type an option name, type a custom value, "
                  f"or Enter for default [{dim(default)}]: ")
    else:
        suffix = (f"  Pick 1-{len(options)} or type an option name "
                  f"(prefix match); Enter for default [{dim(default)}]: ")
    raw = _input(suffix).strip()
    if not raw:
        return default
    if raw.isdigit() and 1 <= int(raw) <= len(options):
        return options[int(raw) - 1]
    # Case-insensitive prefix match
    for opt in options:
        if opt.lower().startswith(raw.lower()):
            return opt
    # No match — branch on allow_custom
    if allow_custom:
        print(dim(f"    (using custom value: {raw})"))
        return raw
    print(yellow(f"    (didn't match, keeping {default})"))
    return default


def prompt_checkbox(field, current):
    label = field["label"]
    default = current if isinstance(current, bool) else field["default"]
    default_char = "Y/n" if default else "y/N"
    raw = _input(f"  {label} [{dim(default_char)}]: ").strip().lower()
    if not raw:
        return default
    if raw in ("y", "yes", "true", "1"):
        return True
    if raw in ("n", "no", "false", "0"):
        return False
    return default


def prompt_textarea(field, current):
    label = field["label"]
    default = current if current else field["default"]
    print(f"  {label}")
    print(dim(f"    (current: {default.splitlines()[0][:60]}...)") if default else "")
    print(dim("    Enter lines. Empty line to finish. 'keep' to keep current. 'clear' for blank."))
    first = _input(f"    > ").strip()
    if first == "" and default:
        return default  # keep
    if first.lower() == "keep":
        return default
    if first.lower() == "clear":
        return ""
    lines = [first] if first else []
    while True:
        line = _input(f"    > ")
        if line == "":
            break
        lines.append(line)
    return "\n".join(lines)


def apply_stack_preset(form_values: dict):
    """If stack_preset is set to a real preset, copy its values into form_values.
    Called inline right after stack_preset is prompted so downstream stack/commands
    fields see the preset values as their defaults."""
    preset = form_values.get("stack_preset")
    overrides = STACK_PRESETS.get(preset)
    if not overrides:
        return  # "Custom / keep current" or unknown -> no-op
    form_values.update(overrides)


# Modules that belong to exactly one stack preset. Applying a preset removes the
# others' (a stale stack module would keep validating a stack the project left).
STACK_MODULES = {m for e in STACK_PRESET_EXTRAS.values() for m in e["modules"]}


def apply_stack_extras(selected, preset) -> set:
    """Turn on the modules `preset` carries and turn off every OTHER stack's.
    Shared infrastructure the stack module depends on (agents-md) arrives by
    dependsOn and is deliberately left in place when the preset changes: it may
    have been chosen as a harness in its own right."""
    out = set(selected) - STACK_MODULES
    out.update((STACK_PRESET_EXTRAS.get(preset) or {}).get("modules", ()))
    return resolve_dependencies(out)


def resolve_stack_arg(value: str) -> str:
    """--stack value -> preset name. Accepts a slug (microsoft-data, python-uv,
    ...) or the full preset name, case-insensitively. Raises ValueError with the
    valid slugs otherwise; the caller prints [ ERROR ] and exits 2."""
    v = (value or "").strip().lower()
    for slug, name in STACK_SLUGS.items():
        if v == slug or v == name.lower():
            return name
    raise ValueError("--stack: unknown stack {!r} (known: {})".format(value, ", ".join(STACK_SLUGS)))


def prompt_section(section, form_values):
    print()
    print(bold(blue(f"[ {section['title'].upper()} ]")))
    for f in section["fields"]:
        if f.get("help"):
            print(dim(f"  \u2192 {f['help']}"))
        key = f["key"]
        prev = form_values.get(key)
        cur = prev
        t = f["type"]
        if t == "text":
            form_values[key] = prompt_text(f, cur)
        elif t == "select":
            form_values[key] = prompt_select(f, cur)
        elif t == "checkbox":
            form_values[key] = prompt_checkbox(f, cur)
        elif t == "textarea":
            form_values[key] = prompt_textarea(f, cur)
        # Chained choices: when a trigger field's value changes, recompute
        # defaults for downstream fields BEFORE they are prompted.
        if form_values[key] != prev:
            if key == "stack_preset":
                apply_stack_preset(form_values)
            elif key == "efficiency_preset":
                apply_preset(form_values)


def apply_preset(form_values: dict):
    """If efficiency_preset changed from a preset, flip the dependent toggles."""
    p = form_values.get("efficiency_preset", "")
    if "Aggressive" in p:
        form_values.update({
            "eff_scoped_reads": True, "eff_grep_over_cat": True,
            "eff_bash_narrowing": True, "eff_reset_rhythm": True,
            "eff_plan_mode": True, "eff_haiku_first": True,
            "eff_effort_minimal": True, "eff_desc_budget": True,
            "eff_bash_max_lines": "40",
        })
    elif "Relaxed" in p:
        form_values.update({
            "eff_scoped_reads": False, "eff_grep_over_cat": False,
            "eff_bash_narrowing": False, "eff_reset_rhythm": False,
            "eff_plan_mode": True, "eff_haiku_first": False,
            "eff_effort_minimal": False, "eff_desc_budget": False,
            "eff_bash_max_lines": "disabled",
        })
    else:  # Balanced
        form_values.update({
            "eff_scoped_reads": True, "eff_grep_over_cat": True,
            "eff_bash_narrowing": True, "eff_reset_rhythm": True,
            "eff_plan_mode": True, "eff_haiku_first": True,
            "eff_effort_minimal": True, "eff_desc_budget": True,
            "eff_bash_max_lines": "80",
        })


def prompt_modules(selected: set):
    print()
    print(bold(blue("[ MODULES ]")))
    print(dim("  Toggle each module. Required modules can't be disabled."))
    for m in MODULES:
        if m.get("required"):
            print(f"  {green('[X]')} {bold(m['title'])} {dim('(required)')}")
            continue
        is_on = m["id"] in selected
        marker = green("[X]") if is_on else "[ ]"
        desc_short = m["description"].split(".")[0][:70]
        print(f"  {marker} {bold(m['title'])}")
        print(f"      {dim(desc_short)}")
        default_char = "Y/n" if is_on else "y/N"
        raw = _input(f"      include? [{dim(default_char)}]: ").strip().lower()
        if not raw:
            pass  # keep current
        elif raw in ("y", "yes"):
            selected.add(m["id"])
        elif raw in ("n", "no"):
            selected.discard(m["id"])
    return selected


def quick_interactive(target_dir: Path, initial: dict, skip_persona_q: bool = False,
                      harness_arg: list = None, codex_ci_arg: bool = False,
                      stack_arg: str = None) -> dict:
    """6-question happy-path intake. Persona drives module/flag/form defaults.

    `skip_persona_q` is set by the v1-NOTICE branch in main(), which has
    already prompted for persona and applied its modules/flags/form defaults.
    Re-prompting from quick_interactive in that case shows the menu twice
    AND would replace (not union) the user's pre-existing module set.

    `harness_arg` is the parsed --harness value (None when the flag is absent).
    The persona question replaces `selected` wholesale, so a --harness already
    applied in main() would be lost; the answer is re-applied at the harness
    question instead of asking it. Picking Codex adds one follow-up (the PR
    review workflow), pre-answered by `codex_ci_arg` (--codex-ci). `stack_arg`
    is the preset name resolved from --stack: it answers the stack question,
    for the same reason (the persona question replaces `selected`)."""
    print(bold("=" * 60))
    print(bold("  Claude Code project configurator \u2014 quick mode"))
    print(bold("=" * 60))
    print(f"  Target: {green(str(target_dir.resolve()))}")
    print(dim("  6 questions; documentation fields use [TODO:] placeholders."))
    print(dim("  Use --detailed for the full intake. Ctrl+C to abort."))
    print()

    # Read before the persona question: it replaces `selected` wholesale, which
    # would otherwise drop a saved harness choice before Q4 shows it as the default.
    saved_harnesses = harnesses_from_selected(initial.get("selected", set()))

    if not skip_persona_q:
        # Q1: persona
        persona = _ask_persona(initial.get("persona", "solo-newer"))
        pmods, pflags = pick_persona_modules(persona)
        initial["persona"] = persona
        initial["selected"] = pmods
        initial.setdefault("module_flags", {})
        for mid, fkv in pflags.items():
            initial["module_flags"].setdefault(mid, {}).update(fkv)
        apply_persona_defaults(persona, initial["formValues"])
        inject_placeholders(initial["formValues"], persona)

    # Q2: project name
    fv = initial["formValues"]
    fv["project_name"] = _input(f"  Project name [{fv.get('project_name', target_dir.name)}]: ").strip() or fv.get("project_name", target_dir.name)

    # Q3: stack preset (a stack TYPE can also turn modules on)
    if stack_arg:
        fv["stack_preset"] = stack_arg
    else:
        stack_keys = list(STACK_PRESETS.keys())
        print("  Stack preset:")
        for i, sk in enumerate(stack_keys, 1):
            print(f"    {i}) {sk}")
        raw = _input(f"  pick [1-{len(stack_keys)}, default={stack_keys.index(fv.get('stack_preset', _DEFAULT_STACK)) + 1}]: ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(stack_keys):
            fv["stack_preset"] = stack_keys[int(raw) - 1]
    apply_stack_preset(fv)
    initial["selected"] = apply_stack_extras(initial["selected"], fv.get("stack_preset"))

    # Q4: other agent harnesses. Enter keeps what a saved config already picks.
    if harness_arg is None:
        harness_arg = _ask_harnesses(saved_harnesses)
    initial["selected"] = apply_harnesses(initial["selected"], harness_arg)
    if "codex-cli" in initial["selected"]:
        cflags = initial.setdefault("module_flags", {}).setdefault("codex-cli", {})
        if codex_ci_arg:
            cflags["holdout_ci"] = True
        else:
            current = bool(cflags.get("holdout_ci", False))
            raw = _input("  Also add the PR review workflow (Codex comments on each pull request; "
                         "needs a repo secret and costs a model run per push)? "
                         f"[{'Y/n' if current else 'y/N'}]: ").strip().lower()
            if raw in ("y", "yes"):
                cflags["holdout_ci"] = True
            elif raw in ("n", "no"):
                cflags["holdout_ci"] = False

    # Q5: repo url (optional). Empty default is intentional — a [TODO:]
    # placeholder gets stamped later by normalize_conditional_placeholders.
    fv["repo_url"] = _input(
        f"  Repo URL (optional, e.g. git@github.com:owner/repo.git) "
        f"[{fv.get('repo_url', '')}]: "
    ).strip() or fv.get("repo_url", "")

    # Q6: license
    fv["license"] = _input(f"  License [{fv.get('license', 'MIT')}]: ").strip() or fv.get("license", "MIT")

    return initial


def _ask_harnesses(current: list) -> list:
    """Quick-mode question: which agent harnesses to serve besides Claude Code.
    Enter keeps `current`; `0` or `none` clears; unparseable input keeps
    `current` too, so a typo never silently drops a saved choice."""
    ids = list(HARNESSES)
    print("  Other AI harnesses besides Claude Code (numbers, comma-separated):")
    for i, hid in enumerate(ids, 1):
        marker = green("\u2192") if hid in current else " "
        print(f"   {marker} {i}) {HARNESSES[hid]['title']}")
    hint = f"Enter = keep {', '.join(current)}; 0 = none" if current else "Enter = none"
    raw = _input(f"  pick [{hint}]: ").strip().lower()
    if not raw:
        return list(current)
    if raw in ("0", "none"):
        return []
    picked = []
    for tok in raw.replace(",", " ").split():
        if tok.isdigit() and 1 <= int(tok) <= len(ids) and ids[int(tok) - 1] not in picked:
            picked.append(ids[int(tok) - 1])
    return picked or list(current)


def _ask_persona(default: str) -> str:
    print("  Persona \u2014 pick a sensible kit, then we ask 5 follow-ups:")
    keys = list(PERSONAS.keys())
    for i, k in enumerate(keys, 1):
        p = PERSONAS[k]
        marker = green("→") if k == default else " "
        print(f"   {marker} {i}) {bold(k):20} {dim(p['title'])}")
    raw = _input(f"  pick [1-{len(keys)}, default={keys.index(default) + 1}]: ").strip()
    if raw.isdigit() and 1 <= int(raw) <= len(keys):
        return keys[int(raw) - 1]
    return default


def interactive(target_dir: Path, initial: dict) -> dict:
    print(bold("=" * 60))
    print(bold("  Claude Code project configurator \u2014 CLI"))
    print(bold("=" * 60))
    print(f"  Target: {green(str(target_dir.resolve()))}")
    if (target_dir / ".claude-config.json").exists():
        print(f"  {dim('(loaded existing .claude-config.json)')}")
    print()
    print(dim("  Press Enter to accept the default shown in [brackets]."))
    print(dim("  Ctrl+C at any time to abort."))

    form_values = initial["formValues"]
    selected = initial["selected"]

    # Chained-choice triggers (stack_preset, efficiency_preset) fire inline
    # inside prompt_section when the field's value changes.
    for section in FORM_SCHEMA:
        prompt_section(section, form_values)

    # The stack answer may have changed: bring its module along (or drop the old
    # stack's) so the checklist below starts from the right defaults.
    selected = apply_stack_extras(selected, form_values.get("stack_preset"))
    selected = prompt_modules(selected)
    return {"formValues": form_values, "selected": selected}


# -----------------------------------------------------------------------------
# Legacy module translator
# -----------------------------------------------------------------------------
LEGACY_MODULE_MAP = {
    "lockdown": ("safety", {"lockdown": True}),
    "token-efficiency-pro": ("token-efficiency", {"tier": "pro"}),
    "commands-core": ("commands", {"subset": "full"}),
    "agents": ("commands", {}),  # agents alone is a no-op flag; adds commands module
}


def parse_modules_arg(spec: str, current: set, current_flags: dict) -> tuple:
    """Parse a --modules value into (selected, flags, deprecations, warnings).

    Mode is chosen by token sigil (the F2 dogfood fix, 2026-05-30):
      - all BARE tokens (`a,b,c`)  -> REPLACE: selected becomes the given set
        (legacy-translated) plus required modules. Unchanged historical
        behavior — preserves script callers.
      - all SIGNED tokens (`+x,-y`) -> DELTA: start from `current`, union the
        `+` adds (legacy-translated), discard the `-` removes, re-add required.
        This is the form the persona-drift NOTICE suggests, so a user can pick
        up a newly-added module without hand-editing `.claude-config.json` or
        re-listing their whole module set.
      - MIXED (`a,+b`) -> ValueError (caller prints [ ERROR ] and exits 2).

    Validation in both modes: unknown ids are warned and skipped; required
    modules are always kept (a `-core` is warned and ignored). Removes operate
    on real module ids only — legacy ids map to a module+flag, so `-lockdown`
    can't express "drop the flag" and is treated as unknown."""
    known = {m["id"] for m in MODULES}
    required = {m["id"] for m in MODULES if m.get("required")}
    tokens = [t.strip() for t in spec.split(",") if t.strip()]
    signed = [t for t in tokens if t[0] in "+-"]
    bare = [t for t in tokens if t[0] not in "+-"]
    if signed and bare:
        raise ValueError(
            "--modules cannot mix delta (+x/-y) and replace (x) forms: "
            f"{spec!r}. Use all-signed (e.g. +discipline-skills,-ui) to adjust "
            "the saved set, or all-bare (e.g. safety,mcp) to replace it."
        )

    warnings = []
    if not signed:
        # REPLACE mode (legacy behavior).
        wanted = set(bare)
        wanted, flags, deprecations = translate_legacy_modules(wanted, current_flags)
        for u in sorted(wanted - known):
            warnings.append(f"--modules: unknown module {u!r} ignored")
        wanted &= known
        return wanted | required, flags, deprecations, warnings

    # DELTA mode.
    adds = {t[1:] for t in signed if t[0] == "+" and t[1:]}
    removes = {t[1:] for t in signed if t[0] == "-" and t[1:]}
    adds, flags, deprecations = translate_legacy_modules(adds, current_flags)
    for u in sorted(adds - known):
        warnings.append(f"--modules: unknown module {u!r} (+) ignored")
    adds &= known

    out = set(current) | adds
    for r in sorted(removes):
        if r not in known:
            warnings.append(f"--modules: unknown module {r!r} (-) ignored")
        elif r in required:
            warnings.append(f"--modules: cannot remove required module {r!r}")
        else:
            out.discard(r)
    return out | required, flags, deprecations, warnings


def persona_gained_modules(persona: str, selected) -> list:
    """Modules the persona now includes that aren't in `selected` (the F2
    drift signal). Sorted; empty for custom/unknown personas. Caller decides
    when to surface it — compute against the dependency-resolved selected set
    so a gained module already pulled in as a dependency isn't falsely flagged."""
    p = PERSONAS.get(persona)
    if not p:
        return []
    return sorted(set(p.get("modules", [])) - set(selected))


def translate_legacy_modules(wanted: set, current_flags: dict) -> tuple:
    """Returns (new_module_set, updated_flags, deprecation_messages).

    Translates legacy module IDs into their modern equivalents, updating
    module_flags as needed. Used by --modules arg handling. The deprecation
    messages are stored on initial["_deprecations"] and rendered in the
    [ DEPRECATED ] block (added by Task 6).
    """
    out_modules = set()
    out_flags = dict(current_flags)
    deprecations = []
    for mid in wanted:
        if mid in LEGACY_MODULE_MAP:
            new_id, flag_kv = LEGACY_MODULE_MAP[mid]
            out_modules.add(new_id)
            out_flags.setdefault(new_id, {}).update(flag_kv)
            # Suppress trailing parens when no flags are set (e.g. legacy
            # `agents` maps to `commands` with empty flag_kv — the bare
            # rename has no flag suffix to show).
            if flag_kv:
                kv_suffix = " ({})".format(
                    ", ".join("{}={}".format(k, v) for k, v in flag_kv.items())
                )
            else:
                kv_suffix = ""
            deprecations.append(
                "--modules {}  →  --modules {}{}".format(mid, new_id, kv_suffix)
            )
        else:
            out_modules.add(mid)
    return out_modules, out_flags, deprecations


# -----------------------------------------------------------------------------
# CLI entry
# -----------------------------------------------------------------------------
def parse_args():
    p = argparse.ArgumentParser(
        description="Scaffold Claude Code project setup from an intake form + module picker.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("--dir", default=".", help="Target project directory (default: .)")
    p.add_argument("--config", help="Load config from a JSON file instead of prompting")
    p.add_argument("--save-config", help="Write the resulting config to this path (does nothing else unless combined with other flags)")
    p.add_argument("--save-config-only", help="Write the config and exit without scaffolding")
    p.add_argument("--preset", choices=["balanced", "aggressive", "relaxed"],
                   help="Non-interactive: apply an efficiency preset")
    p.add_argument("--persona", choices=list(PERSONAS.keys()),
                   help="Pre-pick modules + flags + form defaults for a persona. "
                        "Combine with --yes for fully non-interactive scaffolding. "
                        "Use 'custom' for the v1 explicit-field flow.")
    p.add_argument("--detailed", action="store_true",
                   help="Use the full 50-field intake (v1 behavior). Default flow asks 6 questions.")
    p.add_argument("--modules", help="Non-interactive: comma-separated module IDs to enable")
    p.add_argument("--harness", metavar="LIST",
                   help="Agent harnesses to serve besides Claude Code, comma-separated "
                        "({}); `claude-code` or `none` means Claude Code only. Replaces "
                        "the saved harness set. Adds AGENTS.md as the shared source of "
                        "truth and turns CLAUDE.md into a bridge that imports it "
                        "(docs/12-multi-harness.md).".format(" | ".join(HARNESSES)))
    p.add_argument("--stack", metavar="NAME",
                   help="Stack preset, by slug or full name: {}. Prefills the stack, commands "
                        "and design answers, and turns on the modules a stack TYPE carries "
                        "(microsoft-data adds stack-microsoft-data). Applied after --modules, "
                        "so the stack's module is always present.".format(" | ".join(STACK_SLUGS)))
    p.add_argument("--codex-ci", action="store_true",
                   help="Also write .github/workflows/holdout-review.yml (Codex reviews each "
                        "same-repo pull request, advisory only). Needs the codex harness "
                        "(--harness codex) and a CODEX_API_KEY repo secret; see "
                        "docs/holdout-review.md.")
    p.add_argument("--yes", action="store_true",
                   help="Non-interactive: accept all defaults (combine with --preset / --modules to override)")
    p.add_argument("--dry-run", action="store_true", help="Show what would be written and exit")
    p.add_argument("--no-backup", action="store_true", help="Don't back up existing files")
    p.add_argument("--force", action="store_true",
                   help="Equivalent to --on-collision=overwrite AND skip the deep-"
                        "merge of structured assets. Forces a clean install: every "
                        "existing target file that differs is replaced (originals "
                        "back up to *.bak-<ts> unless --no-backup is also set).")
    p.add_argument("--on-collision", choices=["skip", "overwrite", "rename"],
                   default="skip",
                   help="How to handle file-based assets (skills, agents, rules, "
                        "hooks) that differ from ours; files that already match are "
                        "left alone in every mode. skip stages our version "
                        "to .claude-retrofit/incoming/ for manual review (default); "
                        "overwrite replaces yours with .bak-<ts>; rename installs "
                        "ours at a -cc-suffixed sibling so both coexist. Structured "
                        "assets (.claude/settings.json, .mcp.json) are always deep-"
                        "merged regardless of this flag (unless --force). "
                        "CLAUDE.md uses --claude-md instead.")
    p.add_argument("--claude-md", choices=["append", "skip", "overwrite"],
                   default="append",
                   help="How to handle a collision on CLAUDE.md specifically. "
                        "append (default): merge our value-add sections "
                        "('## Working with Claude', '## Claude Code behavior rules', "
                        "'## Token efficiency rules') into your existing CLAUDE.md, "
                        "preserving everything else; idempotent on re-runs. skip: "
                        "stage ours to .claude-retrofit/incoming/CLAUDE.md, leave "
                        "yours untouched. overwrite: replace yours with .bak-<ts>.")
    p.add_argument("--check", action="store_true",
                   help="Static validation of templates + MODULES registry (CI-friendly). "
                        "Exits 0 on clean, 1 with a per-issue summary otherwise. "
                        "Skips all other processing — no scaffolding, no prompts.")
    p.add_argument("--hook-shell", choices=["bash", "powershell"], default=None,
                   help="Language for the scaffolded hook scripts. Default bash. "
                        "powershell installs the .ps1 variants (and sets "
                        "shell: \"powershell\" on those entries) for Windows "
                        "machines without Git Bash; hooks with no .ps1 sibling "
                        "stay bash.")
    p.add_argument("--write-index", action="store_true",
                   help="Regenerate templates/INDEX.md from MODULES (maintainer tool). "
                        "--check fails when the committed index and this output disagree.")
    p.add_argument("--whats-new", action="store_true",
                   help="Read-only: compare this project's .cc-manifest.json "
                        "version/SHA against the current configurator build and "
                        "print the CHANGELOG delta a re-run would bring, then "
                        "exit. No scaffolding, no writes.")
    return p.parse_args()


def _commits_ahead(old_sha, new_sha):
    """Count commits in old_sha..new_sha within the configurator repo, or None
    if either SHA is missing/unresolvable (shallow clone, unknown rev, equal)."""
    if not old_sha or not new_sha or old_sha == new_sha:
        return None
    import subprocess
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-list", "--count", f"{old_sha}..{new_sha}"],
            capture_output=True, text=True, timeout=3,
        )
        if out.returncode == 0:
            n = out.stdout.strip()
            return int(n) if n.isdigit() and int(n) > 0 else None
    except Exception:
        pass
    return None


def _changelog_unreleased_headlines(repo_root):
    """The bold headline of each bullet in the CHANGELOG's `## Unreleased`
    section (the `- **headline**` lead-ins). Empty list if no CHANGELOG or no
    Unreleased section. Used by `--whats-new` as the human-readable delta."""
    import re
    cl = repo_root / "CHANGELOG.md"
    if not cl.exists():
        return []
    text = cl.read_text(encoding="utf-8")
    m = re.search(r"^## Unreleased\s*\n(.*?)(?=^## )", text, re.DOTALL | re.MULTILINE)
    if not m:
        return []
    heads = []
    for line in m.group(1).splitlines():
        bm = re.match(r"\s*-\s+\*\*(.+?)\*\*", line)
        if bm:
            heads.append(bm.group(1).strip().rstrip("."))
    return heads


def cmd_whats_new(target_dir):
    """Read-only (dogfood F7): compare the project's .cc-manifest.json
    (written_by version + SHA) against this configurator build (CC_VERSION + its
    git SHA), list the CHANGELOG's Unreleased headlines, and exit. Never writes.
    Returns a process exit code."""
    manifest = target_dir / ".claude" / ".cc-manifest.json"
    if not manifest.exists():
        print(yellow("No .claude/.cc-manifest.json in this project."))
        print("  It hasn't been configured by cc-configure (or predates the "
              "manifest). Run `cc-configure` to set it up.")
        return 0
    try:
        m = json.loads(manifest.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        print(yellow(f"Couldn't read .claude/.cc-manifest.json: {e}"))
        return 1

    proj_by = m.get("written_by", "cc-configure (unknown)")
    proj_sha = m.get("written_by_sha")
    cur_by = f"cc-configure {CC_VERSION}"
    cur_sha = _configurator_sha()

    print(bold(blue("[ WHAT'S NEW ]")))
    print(f"  Configured by : {proj_by}" + (f" ({proj_sha})" if proj_sha else ""))
    print(f"  Current build : {cur_by}" + (f" ({cur_sha})" if cur_sha else ""))

    if proj_sha and cur_sha and proj_sha == cur_sha:
        print(green("  Up to date — configured by the current build; nothing to apply."))
        return 0

    ahead = _commits_ahead(proj_sha, cur_sha)
    if ahead:
        print(f"  The configurator advanced {ahead} commit(s) since this project "
              "was configured.")
    elif proj_by == cur_by and not proj_sha:
        print(dim("  This project's manifest predates SHA stamping, so the exact "
                  "delta can't be computed — re-run to refresh it."))

    heads = _changelog_unreleased_headlines(REPO_ROOT)
    if heads:
        print()
        print("  Unreleased changes a re-run would pick up:")
        for h in heads:
            print(f"    {blue('-')} {h}")
    else:
        print(dim("  No Unreleased CHANGELOG entries found."))

    print()
    print("  Apply with:  " + bold("cc-configure --yes") + "  (reuses "
          ".claude-config.json; non-destructive deep-merge — see "
          "docs/09-retrofit-guide.md).")
    return 0


def main():
    args = parse_args()
    # --check short-circuits everything else: no scaffolding, no target dir creation.
    if args.write_index:
        write_text_lf(INDEX_PATH, render_template_index())
        print(green(f"wrote {INDEX_PATH.relative_to(REPO_ROOT)}"))
        return
    if args.check:
        sys.exit(run_check())
    # --whats-new is read-only: report the configurator-vs-manifest delta and
    # exit without creating or touching the target dir.
    if args.whats_new:
        sys.exit(cmd_whats_new(Path(args.dir).resolve()))
    target_dir = Path(args.dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    saved_config_path = target_dir / ".claude-config.json"

    # --- determine starting values ---
    # Precedence: --config flag > saved .claude-config.json > defaults.
    # CLI overrides (--preset, --modules) are applied on top below.
    if args.config:
        initial = load_config(Path(args.config))
    elif saved_config_path.exists():
        initial = load_config(saved_config_path)
    else:
        initial = {"formValues": default_form_values(), "selected": default_selected()}

    # Snapshot the user's pre-persona module_flags so we can show what got
    # overridden by the persona's flag picks in the [ APPLIED ] block.
    initial["_pre_persona_flags"] = {
        mid: dict(fkv) for mid, fkv in initial.get("module_flags", {}).items()
    }

    # v1-config upgrade: a one-time interactive prompt offers a persona pick
    # when an existing .claude-config.json predates schema_version=2. Bypassed
    # by every non-interactive path so script callers' behavior is unchanged.
    is_v1_config = (
        saved_config_path.exists()
        and initial.get("schema_version", 1) < 2
        and not args.yes
        and not args.persona
        and not args.detailed
        and not args.config
        and not args.modules
        and not args.save_config_only
    )
    if is_v1_config:
        print()
        print(bold(yellow("[ NOTICE ]")), "Persona-based defaults are new in v2.0.")
        print("           Pick one to simplify future re-runs, or 'custom' to keep")
        print("           your current granular config.")
        suggested = infer_persona(initial.get("selected", set()),
                                  initial.get("module_flags", {}))
        chosen = _ask_persona(suggested)
        initial["persona"] = chosen
        initial["schema_version"] = 2
        if chosen != "custom":
            pmods, pflags = pick_persona_modules(chosen)
            initial["selected"] = set(initial.get("selected", set())) | pmods
            initial.setdefault("module_flags", {})
            for mid, fkv in pflags.items():
                initial["module_flags"].setdefault(mid, {}).update(fkv)
            apply_persona_defaults(chosen, initial["formValues"])
            inject_placeholders(initial["formValues"], chosen)

    # --- apply CLI flags ---
    # --persona runs first so explicit --modules / --preset / form fields can override.
    if args.persona:
        pmods, pflags = pick_persona_modules(args.persona)
        initial["selected"] = pmods
        initial.setdefault("module_flags", {})
        for mid, fkv in pflags.items():
            initial["module_flags"].setdefault(mid, {}).update(fkv)
        initial["persona"] = args.persona
        apply_persona_defaults(args.persona, initial["formValues"])
        inject_placeholders(initial["formValues"], args.persona)
    if args.preset:
        pmap = {"balanced": "Balanced (recommended)",
                "aggressive": "Aggressive (haiku-first, strict caps)",
                "relaxed": "Relaxed (correctness over cost)"}
        initial["formValues"]["efficiency_preset"] = pmap[args.preset]
        apply_preset(initial["formValues"])
        # --preset is being phased out; surface the migration in [ DEPRECATED ].
        new_tier = "pro" if args.preset == "aggressive" else "basic"
        initial.setdefault("_deprecations", []).append(
            "--preset {}  →  --token-efficiency-tier={} "
            "(--preset will be removed in v3.0)".format(args.preset, new_tier)
        )
    if args.modules:
        try:
            initial["selected"], initial["module_flags"], deprecations, mod_warnings = \
                parse_modules_arg(args.modules,
                                  set(initial.get("selected", set())),
                                  initial.get("module_flags", {}))
        except ValueError as e:
            print(bold(red("[ ERROR ]")), str(e), file=sys.stderr)
            sys.exit(2)
        # Stored here; rendered as [ DEPRECATED ] / [ MODULE WARNINGS ] blocks.
        initial.setdefault("_deprecations", []).extend(deprecations)
        initial.setdefault("_module_arg_warnings", []).extend(mod_warnings)
    # --stack runs after --persona / --modules so the stack's own module is always
    # present, and before --harness so a harness cannot drop what the stack needs.
    stack_arg = None
    if args.stack:
        try:
            stack_arg = resolve_stack_arg(args.stack)
        except ValueError as e:
            print(bold(red("[ ERROR ]")), str(e), file=sys.stderr)
            sys.exit(2)
        initial["formValues"]["stack_preset"] = stack_arg
        apply_stack_preset(initial["formValues"])
        initial["selected"] = apply_stack_extras(initial.get("selected", set()), stack_arg)
    # --harness runs after --persona / --modules so it can add or drop the
    # harness modules (and only those) on top of whatever they picked.
    harness_arg = None
    if args.harness is not None:
        try:
            harness_arg = parse_harness_arg(args.harness)
        except ValueError as e:
            print(bold(red("[ ERROR ]")), str(e), file=sys.stderr)
            sys.exit(2)
        initial["selected"] = apply_harnesses(initial.get("selected", set()), harness_arg)

    # --hook-shell is a scaffold-shaping answer, so it lives in formValues and
    # persists to .claude-config.json like the rest of the intake.
    if args.hook_shell:
        initial.setdefault("formValues", {})["hook_shell"] = args.hook_shell

    # --- interactive if needed ---
    # --yes / --config / --modules / --persona / --preset / --save-config-only:
    # skip interactive entirely (preserves v1 non-interactive paths).
    # --detailed: opt back into the full v1 50-field interactive() flow.
    # default (no flags): quick 6-question mode via quick_interactive().
    if args.yes or args.config or args.preset or args.modules or args.persona or args.save_config_only:
        config = initial
    elif args.detailed:
        config = interactive(target_dir, initial)
    else:
        # When the v1-NOTICE branch already prompted for a persona, skip Q1
        # in quick_interactive so the menu doesn't appear twice.
        config = quick_interactive(target_dir, initial, skip_persona_q=is_v1_config,
                                   harness_arg=harness_arg, codex_ci_arg=args.codex_ci,
                                   stack_arg=stack_arg)

    # Resolve any declared module dependencies before saving or scaffolding,
    # so we never generate an inconsistent set.
    config["selected"] = resolve_dependencies(config["selected"])
    if args.codex_ci:
        if "codex-cli" not in config["selected"]:
            print(bold(red("[ ERROR ]")),
                  "--codex-ci needs the codex harness: add --harness codex", file=sys.stderr)
            sys.exit(2)
        config.setdefault("module_flags", {}).setdefault("codex-cli", {})["holdout_ci"] = True
    holdout_ci = bool(config.get("module_flags", {}).get("codex-cli", {}).get("holdout_ci", False))

    # --- save-config flow ---
    if args.save_config_only:
        save_config(config, Path(args.save_config_only))
        print(green(f"Wrote config to {args.save_config_only}"))
        return
    if args.save_config:
        save_config(config, Path(args.save_config))
        print(dim(f"(also saved config to {args.save_config})"))

    # --- scaffold ---
    # Value-conditional placeholder stamping (currently `repo_url`). Runs
    # after every form-input path so [ PLACEHOLDERS ] catches "unset" fields
    # regardless of whether the user came in via --yes / --persona / --quick.
    normalize_conditional_placeholders(config["formValues"])

    files, gitignore_lines, gitattributes_lines = collect_files(
        config["formValues"], config["selected"], config.get("module_flags", {}))

    # Pre-flight: surface version mismatches, schema drift, heavy hooks,
    # and module prerequisites before writing any files.
    version_warnings = check_claude_code_version(
        config["formValues"].get("hook_shell", "bash"))
    if version_warnings:
        print()
        print(bold(yellow("[ VERSION WARNINGS ]")))
        for w in version_warnings:
            print(f"  {yellow('!')} {w}")

    merged = compute_merged_settings(config["formValues"], config["selected"], config.get("module_flags", {}))
    schema_warnings = check_schema_url(merged)
    if schema_warnings:
        print()
        print(bold(yellow("[ SCHEMA WARNINGS ]")))
        for w in schema_warnings:
            print(f"  {yellow('!')} {w}")

    hook_warnings = check_hook_weight(merged)
    if hook_warnings:
        print()
        print(bold(yellow("[ HOOK WARNINGS ]")))
        for w in hook_warnings:
            print(f"  {yellow('!')} {w}")
        print(dim("  Heavy interpreters on high-frequency events add hundreds of ms per tool call."))
        print(dim("  Prefer .sh wrappers or native binaries when attaching to PreToolUse/PostToolUse."))

    settings_warnings = check_settings_validates(merged)
    if settings_warnings:
        print()
        print(bold(yellow("[ SETTINGS WARNINGS ]")))
        for w in settings_warnings:
            print(f"  {yellow('!')} {w}")
        print(dim("  These trigger Claude Code's settings-validator complaints in the user's editor,"))
        print(dim("  or name keys/rules current Claude Code silently ignores. If the offending entry"))
        print(dim("  came from a template (not your own settings.json), file a configurator issue."))

    # Surface module-level prerequisites that can't be fixed by the configurator.
    module_warnings = []
    stack_config_warnings = (check_stack_microsoft_config(target_dir)
                             if "stack-microsoft-data" in config["selected"] else [])
    for w in initial.get("_module_arg_warnings", []):
        module_warnings.append(("--modules", w))
    if "github-actions" in config["selected"]:
        for w in check_github_remote(target_dir):
            module_warnings.append(("github-actions", w))
    # The doc the [TODO:] placeholders land in, and a retrofit CLAUDE.md that
    # would leave the new AGENTS.md unread (surfaced again in NEXT STEPS and
    # the retrofit report below).
    if "stack-microsoft-data" in config["selected"]:
        ci_validate = config.get("module_flags", {}).get("stack-microsoft-data", {}).get("ci_validate", True)
        if ci_validate:
            for w in check_github_remote(target_dir):
                module_warnings.append(("stack-microsoft-data", w))
        for w in stack_config_warnings:
            module_warnings.append(("stack-microsoft-data", w))
        fv = config["formValues"]
        if "mcp" not in config["selected"] and any(
                fv.get(k) for k in ("mcp_ms_learn", "mcp_azure", "mcp_fabric", "mcp_powerbi_modeling")):
            module_warnings.append(("stack-microsoft-data",
                                    "Microsoft MCP servers are enabled but the mcp module is not, so no "
                                    ".mcp.json is written. Add it with --modules +mcp."))
    if "codex-cli" in config["selected"]:
        for w in check_codex_fields(config["formValues"]):
            module_warnings.append(("codex-cli", w))
        if holdout_ci:
            for w in check_github_remote(target_dir):
                module_warnings.append(("codex-cli", w))
    project_doc = "AGENTS.md" if "agents-md" in config["selected"] else "CLAUDE.md"
    bridge_warnings = []
    if "agents-md" in config["selected"]:
        bridge_warnings = check_agents_md_bridge(target_dir, args.claude_md, args.force)
        for w in bridge_warnings:
            module_warnings.append(("agents-md", w))
    if module_warnings:
        print()
        print(bold(yellow("[ MODULE WARNINGS ]")))
        for mod, w in module_warnings:
            print(f"  {yellow('!')} {mod}: {w}")

    # Surface MCP/agent env-var prerequisites that aren't set in the user's
    # shell. Non-blocking — the templates still write; the auth tokens just
    # need to be exported before `claude` is launched.
    env_warnings = check_mcp_env_vars(config["formValues"], config["selected"])
    if env_warnings:
        print()
        print(bold(yellow("[ ENV WARNINGS ]")))
        for w in env_warnings:
            print(f"  {yellow('!')} {w}")

    # Surface a configured check stack that doesn't exist at the repo root —
    # the runtime condition that makes stop-run-checks.sh silently self-disable.
    stack_warnings = check_stack_reality(target_dir, config["formValues"])
    if stack_warnings:
        print()
        print(bold(yellow("[ STACK WARNINGS ]")))
        for w in stack_warnings:
            print(f"  {yellow('!')} {w}")
        print(dim("  stop-run-checks.sh skips any check whose stack manifest is absent at the"))
        print(dim("  project root, so a mismatched stack disables the typecheck/lint/test loop."))

    # Surface pre-existing design docs (typical output of a prior superpowers
    # brainstorming session). Informational, not a warning — the install is
    # fine; we just want to nudge the user to fold their design into CLAUDE.md
    # instead of letting the generic template stand.
    deprecations = check_deprecations(initial.get("_deprecations", []))
    if deprecations:
        print()
        print(bold(yellow("[ DEPRECATED ]")))
        for d in deprecations:
            print(f"  {yellow('!')} {d}")

    overrides = detect_persona_overrides(
        initial.get("_pre_persona_flags", {}),
        initial.get("persona", "custom"),
    )
    applied = render_applied_block(
        initial.get("persona", "custom"),
        config["selected"],
        config.get("module_flags", {}),
        overrides=overrides,
    )
    print()
    print(bold(blue("[ APPLIED ]")))
    for line in applied:
        print(f"  {line}")

    # F2 (dogfood 2026-05-30): a saved config pins an explicit `selected`; when
    # its persona later gains a module, a --config/--yes replay omits it
    # silently. Surface a NOTICE naming the gained module(s) + the add command.
    # We tell, we don't force-install (script-caller behavior stays unchanged).
    persona_now = initial.get("persona", "custom")
    drift_eligible = (
        config is initial  # non-interactive replay path (no interactive deselect)
        and (bool(args.config) or saved_config_path.exists())
        and not args.persona  # explicit --persona already replaced the set
        and not args.modules  # user is actively curating modules
        and persona_now != "custom"
    )
    gained = persona_gained_modules(persona_now, config["selected"]) if drift_eligible else []
    if gained:
        plus = ",".join("+" + g for g in gained)
        print()
        print(bold(yellow("[ NOTICE ]")),
              f"persona '{persona_now}' gained {len(gained)} module(s) since this config was saved:")
        print(f"           {', '.join(gained)}")
        print(f"           Add with:  cc-configure --modules {plus}")
        print(dim("           or edit .claude-config.json. (Re-run won't add it automatically.)"))

    placeholders = check_placeholders(config["formValues"])
    if placeholders:
        print()
        print(bold(yellow("[ PLACEHOLDERS ]")))
        for field, excerpt in placeholders:
            print(f"  {yellow('!')} {project_doc} (field={field}) — {dim(excerpt)}")

    next_steps = []
    if placeholders:
        next_steps.append(f"Edit {project_doc} to fill in the [TODO:] placeholders above.")
    if "agents-md" in config["selected"]:
        next_steps.append(
            "AGENTS.md is the shared source of truth for every harness and CLAUDE.md "
            "imports it (`@AGENTS.md`): edit project facts in AGENTS.md, keep CLAUDE.md "
            "for Claude Code specifics, and commit both.")
    if "stack-microsoft-data" in config["selected"]:
        next_steps.append(
            "Microsoft stack: install the validators (.NET 10 SDK, Node 20+, then `dotnet tool restore`; "
            "docs/microsoft-data-stack.md), fill in SPEC.md, and run ./scripts/validate.sh. The offline "
            "checks cover structure only: they do not validate DAX or M.")
    if "codex-cli" in config["selected"]:
        next_steps.append(
            "Codex: set up ~/.codex as docs/codex-setup.md describes (a repository cannot set "
            "the provider), then run its smoke test before trusting a review.")
        if holdout_ci:
            next_steps.append(
                "PR review workflow: add the CODEX_API_KEY secret (and on Azure the "
                "CODEX_RESPONSES_ENDPOINT secret and the CODEX_REVIEW_MODEL variable); see "
                "docs/holdout-review.md.")
    if bridge_warnings:
        next_steps.append(
            "Add `@AGENTS.md` to your existing CLAUDE.md so Claude Code reads AGENTS.md "
            "— see [ MODULE WARNINGS ] above.")
    if stack_config_warnings:
        next_steps.append(
            "Merge the stack's lines into your existing ruff, prettier and dotnet tools "
            "config — see [ MODULE WARNINGS ] above; without them the format hook can rewrite "
            "Fabric sources.")
    if not args.dry_run and not (target_dir / ".git").is_dir():
        next_steps.append(
            "No git repo here yet — `git init -b main && git add . && "
            "git commit -m 'chore: cc-configure scaffold'`. The Claude Code "
            ".gitignore block already excludes machine-local / transient files; "
            "see CLAUDE.md § Repo bootstrap for what to track."
        )
    persona = initial.get("persona", "custom")
    if persona == "solo-newer":
        next_steps.append(
            "Want a fuller kit? Re-run with `--persona solo-experienced` or `--detailed`."
        )
    if initial.get("_deprecations"):
        next_steps.append(
            "Legacy flags used — see [ DEPRECATED ] above for the v3.0 migration."
        )
    if gained:
        next_steps.append(
            "Persona gained module(s) since this config was saved — see "
            "[ NOTICE ] above; add with `cc-configure --modules {}`.".format(
                ",".join("+" + g for g in gained))
        )
    if next_steps:
        print()
        print(bold(blue("[ NEXT STEPS ]")))
        for s in next_steps:
            print(f"  {blue('→')} {s}")

    design_docs = check_design_docs(target_dir)
    if design_docs:
        print()
        print(bold(blue("[ DESIGN DETECTED ]")))
        for path in design_docs[:5]:
            print(f"  {blue('i')} {path}")
        if len(design_docs) > 5:
            print(dim(f"      … and {len(design_docs) - 5} more"))
        print(dim(f"  {project_doc} will be written from your form answers (generic template)."))
        print(dim("  After scaffolding, fold project-wide invariants from the design"))
        print(dim(f"  doc(s) into {project_doc}. See Next steps below."))

    print()
    print(bold(blue("[ SUMMARY ]")))
    print(f"  Target : {green(str(target_dir))}")
    print(f"  Modules: {', '.join(sorted(config['selected']))}")
    print(f"  Files  : {len(files)} ({sum(1 for f in files if f['executable'])} executable)")
    if gitignore_lines:
        rules = [l.strip() for l in gitignore_lines if l.strip() and not l.startswith('#')]
        if len(rules) <= 5:
            sample = ", ".join(rules)
        else:
            sample = ", ".join(rules[:3]) + f", … and {len(rules) - 3} more"
        print(f"  .gitignore: append {len(rules)} rules ({sample})")

    # Retrofit Tier 2: structured-asset deep-merge + file-collision strategy.
    # --force short-circuits both — every existing file that differs is
    # overwritten with .bak-<ts> (the pre-Tier-2 behavior, kept as a
    # kill-switch). Files that already match drop out first in every mode.
    merge_messages, merge_warnings, collision_report = [], [], []
    if not args.force:
        merge_messages = apply_structured_merges(files, target_dir)
        merge_warnings = [(f["target"], w) for f in files
                          for w in f.get("merge_warnings", [])]
    files, current = drop_current_files(files, target_dir)
    if not args.force:
        # CLAUDE.md gets its own strategy — append-valueadd by default.
        cm_merge, cm_collision, files = apply_claudemd_strategy(
            files, target_dir, args.claude_md, dry_run=args.dry_run)
        if cm_merge is not None:
            merge_messages.append(cm_merge)
        # Other file-based collisions (skills, agents, rules, hooks).
        files, collision_report, current_twins = apply_file_collision_strategy(
            files, target_dir, args.on_collision, dry_run=args.dry_run)
        current += current_twins
        if cm_collision is not None:
            collision_report.append(cm_collision)
    # A merge that added nothing is still printed, but leaves nothing to review.
    to_write = {f["target"] for f in files}
    changed_merges = [m for m in merge_messages if m[0] in to_write]
    # This version is in place for these: the file matched, is written in full,
    # or has ours as a sibling. A merged file still differs, so its copy stays.
    settled = (current + [f["target"] for f in files if not f.get("was_merged")]
               + [r["target"] for r in collision_report if r["action"] == "rename"])

    # Surface what we did to existing files before writes (or in the dry-run
    # output). Both blocks are silent on a clean greenfield install.
    if merge_messages:
        # Pull the colored tick out of the f-string — Python 3.11 forbids
        # backslashes in f-string expressions (3.12+ relaxed this).
        tick = green("✓")
        print()
        print(bold(blue("[ MERGED ]")))
        for target_rel, msg in merge_messages:
            print(f"  {tick} {target_rel} — {msg}")
        for target_rel, w in merge_warnings:
            print(f"  {yellow('!')} {target_rel}: {w}")

    if current:
        print()
        print(bold(blue("[ UNCHANGED ]")))
        print(f"  {len(current)} file(s) already up to date; left as they are.")

    if collision_report:
        print()
        action_label = {"skip": "skipped (yours preserved, ours staged)",
                        "rename": "renamed (both installed side-by-side)",
                        "overwrite": "overwritten (yours backed up)"}
        # Group by action for cleaner output.
        by_action = {}
        for r in collision_report:
            by_action.setdefault(r["action"], []).append(r)
        print(bold(blue("[ COLLISIONS ]")))
        for action, entries in by_action.items():
            print(f"  {len(entries)} file(s) {action_label.get(action, action)}:")
            for r in entries[:10]:
                if action == "skip":
                    why = r.get("difference") or "content"
                    note = "" if why == "content" else f" ({why})"
                    print(f"    {dim('-')} {r['target']} -> {r['incoming']}{note}")
                elif action == "rename":
                    print(f"    {dim('-')} {r['target']} -> {r['renamed_to']}")
                else:
                    print(f"    {dim('-')} {r['target']}")
            if len(entries) > 10:
                print(dim(f"    … and {len(entries) - 10} more"))

    if args.dry_run:
        print()
        print(bold(yellow("[ DRY RUN \u2014 no files written ]")))
        for f in files:
            tag = green('+') if not f.get("was_merged") else blue('~')
            print(f"    {tag} {f['target']}")
        if not files:
            print(dim("    no file to write: each one is up to date or listed above"))
        would_clear = clear_settled_stagings(target_dir, settled, dry_run=True)
        if would_clear:
            print(f"    {yellow('-')} {would_clear} staged file(s) an earlier run left in "
                  ".claude-retrofit/ would be removed")
        return

    print()
    # --force reports no merges or collisions, so note here that it replaces files.
    replaces = any((target_dir / f["target"]).exists() for f in files)
    result = apply_files(files, gitignore_lines, gitattributes_lines, target_dir,
                        dry_run=False, backup=not args.no_backup)
    # Write the retrofit report up-front so its path joins the wrote group
    # rather than landing between backed-up and saved-config lines.
    cleared = clear_settled_stagings(target_dir, settled)
    report_path = write_retrofit_report(target_dir, changed_merges, collision_report,
                                        notes=bridge_warnings + stack_config_warnings,
                                        unchanged=len(current))

    # Per-task MCP profile alternates render as a single grouped line so
    # they don't visually crowd the active .mcp.json among regular writes.
    mcp_alts = (".mcp.minimal.json", ".mcp.frontend.json", ".mcp.research.json")
    written_alts = [p for p in result["written"] if str(p) in mcp_alts]
    written_main = [p for p in result["written"] if str(p) not in mcp_alts]

    for p in written_main:
        print(f"    {green('wrote')} {p}")
    if written_alts:
        names = ", ".join(sorted(str(p) for p in written_alts))
        print(f"    {green('wrote')} {len(written_alts)} MCP profile alternates ({names}) — switch via cp")
    if report_path:
        print(f"    {green('wrote')} {report_path}")
    for p in result["backed_up"]:
        print(f"    {yellow('backed up')} {p}")
    if cleared:
        print(f"    {yellow('removed')} {cleared} staged file(s) an earlier run left in "
              ".claude-retrofit/; this version is in place now")
    if result["gitignore_added"]:
        print(f"    {green('+')} .gitignore (Claude Code block appended)")
    if result["gitattributes_added"]:
        print(f"    {green('+')} .gitattributes (LF pinned for hook scripts)")

    save_config(config, saved_config_path)
    print(dim(f"    saved config to {saved_config_path.relative_to(target_dir)}"))

    # Snapshot the current .mcp.json baseline for the SessionStart drift
    # monitor. Unconditional: runs even if the mcp module wasn't selected,
    # so a forward-looking baseline always exists.
    manifest_ok, manifest_warning = write_cc_manifest(
        target_dir, CC_VERSION, config.get("formValues")
    )
    if not manifest_ok:
        print()
        print(bold(yellow("[ MANIFEST WARNINGS ]")))
        print(f"  {yellow('!')} {manifest_warning}")

    print()
    print(green(bold("Done.")))
    print("Next steps:")
    # Context-aware guidance: was this a fresh-project scaffold or a retrofit?
    # Heuristic: if a deep-merge changed a file or any file was staged/renamed/
    # overwritten, it's a retrofit run. If files were found and none of them
    # had to change, there is nothing to review. Otherwise fresh.
    is_retrofit = bool(changed_merges) or bool(collision_report)
    if is_retrofit:
        print("  1. Review the [ MERGED ] / [ COLLISIONS ] output above.")
        print("  2. If anything was staged to .claude-retrofit/incoming/, run")
        print(dim("       claude  # then invoke the /retrofit skill"))
        print("     to walk the staged conflicts interactively. See")
        print(dim("     docs/11-getting-started.md and docs/09-retrofit-guide.md."))
        if any(r["action"] == "skip" and r["target"] == ".claude/skills/retrofit/SKILL.md"
               for r in collision_report):
            print("     /retrofit itself is among them: take its new version first, then")
            print("     start it again so the walk follows the new instructions.")
        print("  3. Once .claude-retrofit/ is empty, you can delete it.")
        print("  4. Run claude /memory and /context to verify what loaded.")
    elif (current or merge_messages) and not replaces:
        print("  This run leaves nothing to review: no file was merged, staged, renamed or overwritten.")
        left = sum(1 for p in (target_dir / ".claude-retrofit" / "incoming").rglob("*") if p.is_file())
        if left:
            print(f"  {left} file(s) an earlier run staged are still in .claude-retrofit/incoming/; /retrofit walks them.")
        if report_path:
            print(f"  {report_path} lists what still needs your attention.")
    elif design_docs:
        primary = design_docs[0]
        print(f"  1. Fold project-wide invariants from {primary} into CLAUDE.md.")
        print(dim("     The configurator's CLAUDE.md is a generic template populated from"))
        print(dim("     your form answers; it doesn't know about your design. Target ~200"))
        print(dim("     lines, project-wide only \u2014 push subsystem-specific guidance to"))
        print(dim("     .claude/rules/<scope>.md with paths: frontmatter."))
        print("  2. Review CLAUDE.md and .claude/settings.json permissions.")
        print("  3. If docs/recommended-plugins.md was generated, install the")
        print("     stack-specific plugins it lists (claude /plugin install <name>).")
        print("  4. Run: claude \u2014 then /memory and /context to check what loaded.")
    else:
        has_discipline = "discipline-skills" in config["selected"]
        if has_discipline:
            print("  1. If this is a brand-new project, brainstorm the design before")
            print("     implementation. The discipline-skills module just installed")
            print("     the brainstorming skill \u2014 invoke it via:")
            print(dim("       claude  # describe what you want to build \u2014 the"))
            print(dim("                 brainstorming skill auto-triggers and hard-gates"))
            print(dim("                 implementation until you approve a design"))
            print("     Capture the resulting design to docs/design.md.")
        else:
            print("  1. If this is a brand-new project, consider design-first brainstorming")
            print("     before implementation. The discipline-skills module wasn't installed;")
            print("     to add it, re-run cc-configure and select it, or install the")
            print("     upstream plugin:")
            print(dim("       claude /plugin install superpowers"))
            print(dim("       claude  # describe what you want to build \u2014 superpowers"))
            print(dim("                 auto-triggers brainstorming and hard-gates"))
            print(dim("                 implementation until you approve a design"))
            print("     Capture the resulting design to docs/design.md.")
        print("  2. Review CLAUDE.md \u2014 populated from your answers.")
        print("  3. Review .claude/settings.json permissions.")
        print("  4. If docs/recommended-plugins.md was generated, install the")
        print("     stack-specific plugins it lists (claude /plugin install <name>).")
        print("  5. Run: claude \u2014 then /memory and /context to check what loaded.")
    print()
    print(dim("See docs/11-getting-started.md for the full new-project / retrofit walkthroughs."))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print()
        print("\033[31mAborted.\033[0m" if sys.stdout.isatty() else "Aborted.")
        sys.exit(130)
