#!/usr/bin/env bash
# Retrofit REPORT.md should:
#   - list each staged file with what differs (content, or only the execute bit)
#   - leave out a file that already matches this version, and count it instead
#   - point at the shipped /retrofit skill (not the stale "Tier 3 future" line)
# The skill should say, before it asks anything, that it fetches nothing newer
# and which three steps do.
set -euo pipefail

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# Pre-populate the target with a CLAUDE.md (so collision strategy fires) and
# three safety hooks: one that matches, one with the same text but no execute
# bit, and one with custom content the user "modified".
mkdir -p "$tmp/.claude/hooks"
echo "# placeholder" > "$tmp/CLAUDE.md"
cp templates/safety/hooks/check-package-availability.sh templates/safety/hooks/scan-secrets.sh "$tmp/.claude/hooks/"
chmod +x "$tmp/.claude/hooks/check-package-availability.sh"
chmod -x "$tmp/.claude/hooks/scan-secrets.sh"
echo "# user-modified content" > "$tmp/.claude/hooks/block-dangerous-bash.sh"

python3 configure.py --persona solo-experienced --yes --dir "$tmp" >/dev/null

report="$tmp/.claude-retrofit/REPORT.md"
[ -f "$report" ] || { echo "FAIL: REPORT.md not generated"; exit 1; }

grep -q "## Skipped — differs from this version (review)" "$report" \
    || { echo "FAIL: missing 'Skipped — differs' section header"; cat "$report"; exit 1; }
grep -q "block-dangerous-bash.sh.*| content |" "$report" \
    || { echo "FAIL: block-dangerous-bash.sh not reported as differing in content"; cat "$report"; exit 1; }
grep -q "scan-secrets.sh.*| execute bit only: yours is not executable |" "$report" \
    || { echo "FAIL: the hook without its execute bit is not reported as such"; cat "$report"; exit 1; }

# The matching hook is counted, not listed or staged.
! grep -q "check-package-availability.sh" "$report" \
    || { echo "FAIL: a hook that already matches is in the report"; cat "$report"; exit 1; }
[ ! -e "$tmp/.claude-retrofit/incoming/.claude/hooks/check-package-availability.sh" ] \
    || { echo "FAIL: a hook that already matches was staged"; exit 1; }
grep -q "^1 other file(s) already matched this version" "$report" \
    || { echo "FAIL: the matching hook is not counted"; cat "$report"; exit 1; }

# Stale "Tier 3 future" footnote should be gone.
! grep -q "Tier 3" "$report" \
    || { echo "FAIL: stale 'Tier 3' footnote still present"; cat "$report"; exit 1; }

# New footer should reference the shipped /retrofit skill.
grep -q "/retrofit" "$report" \
    || { echo "FAIL: footnote missing /retrofit pointer"; exit 1; }

# The skill names the three update steps, in order, ahead of the walk.
skill=$(tr '\n' ' ' < "$tmp/.claude/skills/retrofit/SKILL.md")
grep -q 'fetches nothing newer.*git -C ~/.cc-configurator pull.*`cc-configure` in this project.*`/retrofit` — walks it.*## Per-section handling' <<< "$skill" \
    || { echo "FAIL: /retrofit does not give the three update steps before the walk"; exit 1; }

echo "PASS: retrofit REPORT.md says what differs, counts what matches, and /retrofit names the update steps"
