#!/usr/bin/env bash
# scan-secrets must block every kind of secret its pattern list names, wherever
# the secret sits in the file. Two faults let secrets through:
#   - `printf | grep -q` under pipefail: grep stops at the match, printf dies of
#     SIGPIPE, and the pipeline reported a miss once enough text followed.
#   - the private-key pattern starts with dashes, so grep took it for an option,
#     failed, and that failure passed for "no match".
set -euo pipefail

HOOK="$PWD/templates/safety/hooks/scan-secrets.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
printf '#!/usr/bin/env bash\necho 0\nexit 2\n' > "$tmp/grep"   # counts nothing, then fails
chmod +x "$tmp/grep"

# The values are put together at run time, so this file holds nothing a scanner
# would flag. None of them is a real credential.
python3 - "$HOOK" "$tmp" <<'PY'
import json, os, subprocess, sys

hook, broken_grep = sys.argv[1:3]
a = "Ab3" * 40
secrets = {
    "AWS access key": "AKIA" + "Q7" * 8,
    "OpenAI key": "sk-" + a[:48],
    "GitHub token": "ghp" + "_" + a[:36],
    "Slack token": "xoxb" + "-1234567890-" + a[:24],
    "RSA private key": "-----BEGIN " + "RSA PRIVATE KEY-----",
    "OpenSSH private key": "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
    "PKCS#8 private key": "-----BEGIN " + "PRIVATE KEY-----",
    "GitLab token": "glpat" + "-" + a[:20],
    "JWT": "eyJ" + a[:30] + ".eyJ" + a[:30] + "." + a[:20],
}
# About 390 KB, far more than a pipe holds: a reader that stops at the first
# match always breaks the writer, on an idle machine too.
filler = "".join("value_%d = %d\n" % (i, i) for i in range(20000))


def run(content, path=os.environ["PATH"]):
    payload = json.dumps({"tool_input": {"file_path": "app/config.py", "content": content}})
    return subprocess.run(["bash", hook], input=payload.encode(), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=dict(os.environ, PATH=path)).returncode


bad = []
for name, value in secrets.items():
    line = 'KEY = "%s"\n' % value
    if run(line) != 2:
        bad.append("%s let through" % name)
    if run(line + filler) != 2:
        bad.append("%s let through when more text follows it" % name)
if run("hello = 1\n") != 0 or run(filler) != 0:
    bad.append("ordinary content was blocked")
if run("hello = 1\n", broken_grep + os.pathsep + os.environ["PATH"]) != 2:
    bad.append("a failing grep passed for 'no match'")
for b in bad:
    print("FAIL:", b)
sys.exit(1 if bad else 0)
PY
echo "PASS: scan-secrets blocks each listed kind of secret, also ahead of a long file, and blocks when grep fails"
