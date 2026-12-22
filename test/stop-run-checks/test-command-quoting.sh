#!/usr/bin/env bash
# cmd_* answers are interpolated into a quoted string literal in the generated
# Stop hook, a double-quoted bash array element. Anything bash treats as syntax
# inside those quotes has to be escaped on the way in, or the literal ends early.
#
# The real-world break: a lint command with an embedded double quote, e.g.
#     python -c "import ast,io,glob; [ast.parse(io.open(f).read()) for f in glob.glob('*.py')]"
# rendered raw into `"lint|<cmd>"`, and the whole CHECKS array stopped parsing.
# The hook then failed at load with a syntax error and produced no report —
# the worst failure mode for a check loop, because it still looks installed.
# The quieter half of the same bug: a command with no parens splits into
# several array elements instead of erroring, and the check runs truncated.
#
# The file must parse, and each command must round-trip byte-for-byte out of the
# rendered literal.
set -euo pipefail

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# Every metacharacter that means something inside the target quoting context:
# double quote and single quote (the literal terminators), `$` and backtick
# (expansion/substitution in bash), backslash (escape in bash), and parens +
# semicolon (what turns a broken literal into a hard parse error).
LINT_CMD='python -c "import ast,io,glob; [ast.parse(io.open(f).read()) for f in glob.glob('"'"'*.py'"'"')]"'
TEST_CMD='sh -c "echo $HOME `id -u` \ done"'
TYPECHECK_CMD="mypy --config 'a b.ini' ."

python3 configure.py --persona solo-experienced --yes --save-config-only "$tmp/cfg.json" >/dev/null
LINT_CMD="$LINT_CMD" TEST_CMD="$TEST_CMD" TYPECHECK_CMD="$TYPECHECK_CMD" \
python3 - "$tmp/cfg.json" <<'PY'
import json, os, sys
path = sys.argv[1]
cfg = json.load(open(path, encoding="utf-8"))
cfg["formValues"]["cmd_lint"] = os.environ["LINT_CMD"]
cfg["formValues"]["cmd_test"] = os.environ["TEST_CMD"]
cfg["formValues"]["cmd_typecheck"] = os.environ["TYPECHECK_CMD"]
json.dump(cfg, open(path, "w", encoding="utf-8"), indent=1)
PY

# --- bash ------------------------------------------------------------------
bashdir="$tmp/bash"
mkdir -p "$bashdir"
python3 configure.py --config "$tmp/cfg.json" --yes --dir "$bashdir" >/dev/null

hook="$bashdir/.claude/hooks/stop-run-checks.sh"
[ -f "$hook" ] || { echo "FAIL: bash hook not scaffolded at $hook"; exit 1; }

if ! bash -n "$hook" 2>"$tmp/bash-syntax.err"; then
    echo "FAIL: rendered stop-run-checks.sh does not parse:"
    cat "$tmp/bash-syntax.err"
    exit 1
fi

# Source just the CHECKS array and print it back. Byte-exact round-trip is the
# assertion — escaping that mangles the command is no better than escaping that
# breaks the parse.
sed -n '/^CHECKS=(/,/^)/p' "$hook" > "$tmp/checks.sh"
bash -c 'set -u; . "$1"; printf "%s\n" "${CHECKS[@]}"' _ "$tmp/checks.sh" > "$tmp/checks.out"

{
    printf 'typecheck|%s\n' "$TYPECHECK_CMD"
    printf 'lint|%s\n' "$LINT_CMD"
    printf 'test|%s\n' "$TEST_CMD"
} > "$tmp/checks.expected"

if ! diff -u "$tmp/checks.expected" "$tmp/checks.out"; then
    echo "FAIL: CHECKS entries didn't round-trip (expected left, got right)"
    exit 1
fi
echo "  bash OK: CHECKS parses and all 3 commands round-trip byte-exact"

# The escaping must not leak into prose targets — CLAUDE.md renders the same
# answers inside Markdown backticks, where a bash backslash would be visible.
grep -qF -- "- Lint: \`$LINT_CMD\`" "$bashdir/CLAUDE.md" \
    || { echo "FAIL: CLAUDE.md got shell-escaped cmd_lint; escaping leaked out of .sh"; exit 1; }
echo "  bash OK: CLAUDE.md kept the raw command (escaping is per-extension)"

echo "PASS: cmd_* answers survive interpolation into the generated Stop hook"
