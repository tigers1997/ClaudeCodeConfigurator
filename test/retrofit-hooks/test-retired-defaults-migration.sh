#!/usr/bin/env bash
# A retrofit takes retired configurator defaults out of a project's settings and
# leaves the user's own entries alone. v2.8.0 retired two that current Claude
# Code ignores:
#   - a project-scope `autoMode` block (CC >= 2.1.207 reads autoMode only from
#     ~/.claude/settings.json / managed settings)
#   - `Write(.env)` / `Write(.env.*)` deny rules (Edit(path) already covers the
#     Write tool; CC >= 2.1.210 warns at startup about Write(path) rules)
# and dropping Windows retired the hook entries `--hook-shell powershell` wrote:
# on Linux they cannot start, and the guards among them fail closed.
set -euo pipefail

tmp=$(mktemp -d)
trap "rm -rf $tmp" EXIT

python3 configure.py --persona solo-experienced --yes --dir "$tmp" >/dev/null

# Simulate a pre-v2.8.0 install: shipped autoMode block and Write(.env*) deny
# rules.
python3 - "$tmp/.claude/settings.json" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p))
d["autoMode"] = {"hard_deny": ["Running executable files", "Writing to system directories"]}
deny = d["permissions"]["deny"]
deny[:0] = ["Write(.env)", "Write(.env.*)"]
json.dump(d, open(p, "w"), indent=2)
PY

out=$(python3 configure.py --persona solo-experienced --yes --dir "$tmp")

python3 - "$tmp/.claude/settings.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
assert "autoMode" not in d, f"shipped autoMode block survived retrofit: {d.get('autoMode')}"
deny = d["permissions"]["deny"]
assert "Write(.env)" not in deny and "Write(.env.*)" not in deny, f"Write(.env*) rules survived: {deny}"
assert "Edit(.env)" in deny and "Edit(.env.*)" in deny, f"Edit(.env*) rules missing: {deny}"
print("  migrated: autoMode removed, Write(.env*) removed")
PY

printf '%s\n' "$out" | grep -q "retired configurator default" \
    || { echo "FAIL: [ MERGED ] summary does not mention the retired defaults"; printf '%s\n' "$out" | grep -i merged; exit 1; }

# --- A user-edited autoMode block must survive (and be flagged, not deleted).
tmp2=$(mktemp -d)
trap "rm -rf $tmp $tmp2" EXIT
python3 configure.py --persona solo-experienced --yes --dir "$tmp2" >/dev/null
python3 - "$tmp2/.claude/settings.json" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p))
d["autoMode"] = {"hard_deny": ["Running executable files", "Never run terraform apply"]}
json.dump(d, open(p, "w"), indent=2)
PY
python3 configure.py --persona solo-experienced --yes --dir "$tmp2" >/dev/null
python3 - "$tmp2/.claude/settings.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
assert d.get("autoMode") == {"hard_deny": ["Running executable files", "Never run terraform apply"]}, \
    f"user-edited autoMode was altered: {d.get('autoMode')}"
print("  preserved: user-edited autoMode block untouched")
PY

# --- A project scaffolded with --hook-shell powershell, now on Linux (WSL).
tmp3=$(mktemp -d)
tmp4=$(mktemp -d)
trap "rm -rf $tmp $tmp2 $tmp3 $tmp4" EXIT
python3 configure.py --persona solo-experienced --yes --dir "$tmp3" >/dev/null
cp "$tmp3/.claude/settings.json" "$tmp3/fresh.json"
python3 - "$tmp3" <<'PY'
import json, sys
from pathlib import Path
d = Path(sys.argv[1])
p = d / ".claude" / "settings.json"
s = json.loads(p.read_text())
ps1 = {"block-dangerous-bash", "scan-secrets", "format-on-write",
       "stop-run-checks", "pre-compact-snapshot", "microbit-enforcer"}
root = '"$env:CLAUDE_PROJECT_DIR\\.claude\\'
swapped = 0
for groups in s["hooks"].values():
    for h in (h for g in groups for h in g["hooks"]):
        stem = h["command"].rsplit("/", 1)[-1][:-3]
        if stem in ps1:
            script = d / ".claude" / "hooks" / (stem + ".sh")  # that release did not install it
            script.rename(script.with_suffix(".ps1"))
            h["command"] = ("powershell -NoProfile -ExecutionPolicy Bypass -File "
                            + root + "hooks\\" + stem + '.ps1"; exit $LASTEXITCODE')
        elif h["command"].startswith("rm -f "):
            h["command"] = ("Remove-Item -Force -ErrorAction SilentlyContinue "
                            + ",".join(root + m + '"' for m in (".frozen", ".guarded", ".careful")))
        else:
            continue
        h["shell"] = "powershell"
        swapped += 1
assert swapped == 7, swapped
H = s["hooks"]
# The user's own: a hook, a wrapper around a shipped script, and a longer timeout.
H["PreToolUse"][0]["hooks"].append({"type": "command", "command": "pwsh ./mine.ps1"})
H["PostToolUse"][0]["hooks"].append({"type": "command", "shell": "powershell",
    "command": "& " + root + 'hooks\\format-on-write.ps1"; ./mine'})
H["Stop"][0]["hooks"][0]["timeout"] = 300
# Switching back to bash used to leave both entries.
H["PreCompact"][0]["hooks"].append({"type": "command", "timeout": 15,
    "command": '"$CLAUDE_PROJECT_DIR"/.claude/hooks/pre-compact-snapshot.sh'})
p.write_text(json.dumps(s))
c = d / ".claude-config.json"
cfg = json.loads(c.read_text())
cfg["formValues"]["hook_shell"] = "powershell"
c.write_text(json.dumps(cfg))
PY
# A clone has no saved answers. This run brings the PreToolUse hook of the
# commands module, but not the two guards of the safety module.
cp -r "$tmp3/." "$tmp4"; rm "$tmp4/.claude-config.json"
out=$(python3 configure.py --modules core,commands --yes --dir "$tmp4")
grep -q "5 PowerShell hook script(s) stay.*scan-secrets.*--modules +git-workflow,+safety,+token-efficiency.*or delete" <<<"$out" \
  || { echo "FAIL: no word about the PowerShell hooks that stay"; echo "$out"; exit 1; }
grep -q 'microbit-enforcer\.sh' "$tmp4/.claude/settings.json" || { echo "FAIL: the commands module's hook was not switched"; exit 1; }
for guard in block-dangerous-bash scan-secrets; do
  grep -q "$guard" "$tmp4/.claude/settings.json" || { echo "FAIL: a run without the safety module removed $guard"; exit 1; }
done
out=$(python3 configure.py --persona solo-experienced --yes --dir "$tmp4")
grep -q "switched 5 PowerShell hook.*scan-secrets\.ps1" <<<"$out" || { echo "FAIL: a clone is not told which files are left over"; echo "$out"; exit 1; }
if grep -q "PowerShell hook script(s) stay" <<<"$out"; then echo "FAIL: names hooks that were switched"; echo "$out"; exit 1; fi

out=$(python3 configure.py --yes --dir "$tmp3")
grep -q "hook_shell: powershell was removed" <<<"$out" || { echo "FAIL: no notice about the saved hook_shell answer"; echo "$out"; exit 1; }
grep -q "switched 7 PowerShell hook" <<<"$out" || { echo "FAIL: wrong count of switched entries"; echo "$out"; exit 1; }
python3 - "$tmp3" <<'PY'
import json, sys
from pathlib import Path
d = Path(sys.argv[1])
def entries(path):
    return sorted((event, g.get("matcher") or "", h["command"], h.get("onFailure") or "", h.get("timeout") or 0,
                   h.get("shell") or "")
                  for event, groups in json.loads(path.read_text())["hooks"].items()
                  for g in groups for h in g["hooks"])
got, want = entries(d / ".claude" / "settings.json"), entries(d / "fresh.json")
mine = [e for e in got if "mine" in e[2]]
assert len(mine) == 2, ("the user's own PowerShell hooks changed", mine)
stop = [e for e in got if e[0] == "Stop"]
assert [e[4] for e in stop] == [300], ("the user's longer timeout is gone", stop)
got = sorted([e for e in got if e not in mine + stop] + [e for e in want if e[0] == "Stop"])
assert got == want, ("hooks differ from a fresh scaffold", got, want)
for script in (d / ".claude" / "hooks").glob("*.ps1"):
    assert script.with_suffix(".sh").stat().st_mode & 0o100, ("no bash hook in place of", script.name)
assert "hook_shell" not in json.loads((d / ".claude-config.json").read_text())["formValues"]
print("  migrated: PowerShell entries switched to bash; the user's own hooks and timeout kept")
PY

echo "PASS: retired defaults migrate out on retrofit; the user's own settings are preserved"
