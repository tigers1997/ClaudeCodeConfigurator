#!/usr/bin/env bash
# A re-run touches only the files that differ from this version. Before this, a
# second run of the same version handled every file as a conflict: the default
# staged a copy of each one (even with --dry-run), `rename` installed a -cc twin
# of each, and `overwrite` and `--force` backed each one up.
#   1. unchanged project: no mode writes anything but the two state files;
#   2. edited project: each mode handles exactly the files that differ;
#   3. copies an earlier run staged: gone once this version is in place for the
#      file, refreshed while it differs, left alone when this run does not settle it.
set -euo pipefail

python3 - <<'EOF'
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

STATE = {".claude-config.json", ".claude/.cc-manifest.json"}  # every real run refreshes these
STAGED = ".claude-retrofit/incoming/"
REPORT = ".claude-retrofit/REPORT.md"
SETTINGS = ".claude/settings.json"
AGENT = ".claude/agents/code-reviewer.md"            # edited by the user
CRLF_HOOK = ".claude/hooks/scan-secrets.sh"          # checked out with CRLF: bash cannot run it
CRLF_DOC = ".claude/agents/test-runner.md"           # checked out with CRLF: still the same text
MODE_HOOK = ".claude/hooks/block-dangerous-bash.sh"  # lost its execute bit
BOTH_HOOK = ".claude/hooks/format-on-write.sh"       # both
OTHER = ".claude/skills/not-in-this-run/SKILL.md"
SKILL = ".claude/skills/retrofit/SKILL.md"

tmp = Path(tempfile.mkdtemp())

def run(d, *flags):
    p = subprocess.run([sys.executable, "configure.py", "--persona", "solo-experienced", "--yes",
                        "--dir", str(d), *flags],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
    assert p.returncode == 0, p.stdout
    return p.stdout

def snap(d):
    return {p.relative_to(d).as_posix(): (p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns)
            for p in d.rglob("*") if p.is_file()}

def second_run(d, *flags):
    """Run again; return (output, every path added, removed or rewritten)."""
    before = snap(d)
    out = run(d, *flags)
    after = snap(d)
    return out, {k for k in set(before) | set(after) if before.get(k) != after.get(k)}

def project(name):
    d = tmp / name
    shutil.copytree(str(base), str(d))  # keeps modes and times
    return d

def crlf(path):
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))

def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))

try:
    base = tmp / "base"
    run(base)

    # 1. Nothing changed since the last run.
    for n, flags in enumerate(([], ["--on-collision=rename"], ["--on-collision=overwrite"],
                               ["--claude-md=skip"], ["--claude-md=overwrite"], ["--force"], ["--dry-run"])):
        out, touched = second_run(project("same%d" % n), *flags)
        dry = "--dry-run" in flags
        assert touched <= (set() if dry else STATE), (flags, sorted(touched))
        assert "[ UNCHANGED ]" in out and "[ COLLISIONS ]" not in out, (flags, out)
        assert ("no file to write" if dry else "nothing to review") in out, (flags, out)
        assert ".gitignore: append" not in out and ".gitattributes: append" not in out, (flags, out)
    print("  unchanged project: 7 modes, nothing staged, renamed, backed up or rewritten")

    # 2. The user edited an agent and reformatted settings.json; a checkout
    #    changed line endings and dropped an execute bit.
    def edited(name):
        d = project(name)
        with open(str(d / AGENT), "ab") as fh:
            fh.write(b"my own note\n")
        crlf(d / CRLF_HOOK)
        crlf(d / CRLF_DOC)
        s = d / SETTINGS
        write(s, json.dumps(json.loads(s.read_text(encoding="utf-8")), indent=4))
        crlf(d / BOTH_HOOK)
        for hook in (MODE_HOOK, BOTH_HOOK):
            (d / hook).chmod(0o644)
        return d
    differ = {AGENT, CRLF_HOOK, MODE_HOOK, BOTH_HOOK}

    d = edited("skip")
    out, touched = second_run(d)
    assert touched - STATE == {STAGED + f for f in differ} | {REPORT}, sorted(touched)
    report = (d / REPORT).read_text(encoding="utf-8")
    for text in (out, report):
        assert "line endings only: yours has CRLF" in text, text
        assert "execute bit only: yours is not executable" in text, text
        assert "line endings and execute bit only: yours has CRLF and is not executable" in text, text
    assert "/retrofit itself" not in out, out
    # The copies are this version already. Their date is what tells /retrofit
    # whether yours changed since, so staging them again must not renew it.
    out, touched = second_run(d)
    assert touched - STATE == {REPORT}, ("staged again", sorted(touched))
    # Switching to rename settles the staged copies: ours is installed next to yours.
    run(d, "--on-collision=rename")
    assert not (d / STAGED).exists(), "rename kept the copies the first run staged"

    d = edited("rename")
    twins = {f.replace(".md", "-cc.md").replace(".sh", "-cc.sh") for f in differ}
    out, touched = second_run(d, "--on-collision=rename")
    assert touched - STATE == twins | {REPORT}, sorted(touched)
    out, touched = second_run(d, "--on-collision=rename")
    assert touched <= STATE, ("second rename run", sorted(touched))

    for flag, replaced in (("--on-collision=overwrite", differ), ("--force", differ | {SETTINGS})):
        d = edited(flag.strip("-").replace("=", "-"))
        out, touched = second_run(d, flag)
        backups = {f for f in touched if ".bak-" in f}
        assert {f.split(".bak-")[0] for f in backups} == replaced and len(backups) == len(replaced), (flag, sorted(backups))
        assert touched - STATE - backups - {REPORT} == replaced, (flag, sorted(touched))
        assert "nothing to review" not in out, (flag, out)

    d = edited("dry")
    write(d / "CLAUDE.md", "# mine\n")
    out, touched = second_run(d, "--dry-run", "--claude-md=skip")
    assert not touched, ("dry run wrote", sorted(touched))
    assert AGENT in out and STAGED + "CLAUDE.md" in out, out
    # .gitignore and .gitattributes get the missing rules appended: say which.
    ignore = d / ".gitignore"
    mine = b"caf\xe9.txt\n"  # not UTF-8: the user's bytes, and no reason to stop
    ignore.write_bytes(mine + ignore.read_bytes().replace(b".claude/logs/\n", b""))
    (d / ".gitattributes").unlink()
    out, touched = second_run(d, "--dry-run")
    assert not touched, ("dry run wrote", sorted(touched))
    assert ".gitignore: append 1 rule (.claude/logs/)" in out, out
    assert ".gitattributes: append 4 rules (*.sh text eol=lf" in out, out
    run(d)
    after = ignore.read_bytes()
    assert after.startswith(mine) and b"\n.claude/logs/\n" in after and (d / ".gitattributes").exists(), after
    print("  edited project: every mode handles exactly the files that differ; a dry run writes nothing")

    # 3. Copies an earlier run left behind.
    d = project("stale")
    ours = (d / AGENT).read_bytes()
    write(d / STAGED / CRLF_HOOK, "old version\n")
    write(d / REPORT, "old report\n")
    out, touched = second_run(d, "--dry-run")
    assert not touched and "1 staged file(s)" in out and "would be removed" in out, (sorted(touched), out)
    out = run(d)
    assert not (d / ".claude-retrofit").exists(), "an old copy of a file that matches was kept"
    assert "removed 1 staged file(s)" in out, out
    for f in (CRLF_HOOK, AGENT, OTHER):
        write(d / STAGED / f, "old version\n")
    write(d / AGENT, "my own agent\n")
    write(d / SKILL, "an older /retrofit\n")
    out = run(d)
    assert "/retrofit itself" in out, out
    assert not (d / STAGED / CRLF_HOOK).exists(), "an old copy of a file that matches was kept"
    assert (d / STAGED / AGENT).read_bytes() == ours, "the copy of a file that differs was not refreshed"
    assert (d / STAGED / OTHER).exists(), "a copy this run does not cover was deleted"

    # Appending to CLAUDE.md leaves it the user's own, so the copy stays.
    d = project("append")
    write(d / "CLAUDE.md", "# mine\n")
    run(d, "--claude-md=skip")
    out, touched = second_run(d, "--claude-md=skip")
    assert touched - STATE == {REPORT}, ("CLAUDE.md staged again", sorted(touched))
    run(d)
    out = run(d)
    assert (d / STAGED / "CLAUDE.md").exists(), "the copy of a merged CLAUDE.md was deleted"
    assert "1 file(s) an earlier run staged are still in" in out, out

    d = project("linked")
    write(tmp / "outside" / CRLF_HOOK, "not ours\n")
    (d / STAGED).parent.mkdir()
    (d / STAGED).symlink_to(tmp / "outside", target_is_directory=True)
    run(d)
    assert (tmp / "outside" / CRLF_HOOK).exists(), "deleted a file outside the staging tree"
    print("  earlier copies: removed once this version is in place, otherwise refreshed or kept")
finally:
    shutil.rmtree(str(tmp), ignore_errors=True)
EOF

echo "PASS: a re-run leaves files that already match this version alone"
