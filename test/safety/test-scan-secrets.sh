#!/usr/bin/env bash
# scan-secrets must block every kind of secret its pattern list names, wherever
# the secret sits in the file. Two faults let secrets through:
#   - `printf | grep -q` under pipefail: grep stops at the match, printf dies of
#     SIGPIPE, and the pipeline reported a miss once enough text followed.
#   - the private-key pattern starts with dashes, so grep took it for an option,
#     failed, and that failure passed for "no match".
# A third let whole formats through: `sk-` plus 20 letters or digits stops at the
# first dash, so it matched no Anthropic key and no OpenAI key made since the
# sk-proj- prefix came in, and ghp_ was the only GitHub prefix listed.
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
dashed = "Ab3-x_9Z" * 12  # new keys may hold dashes and underscores
jwt = "eyJ" + a[:30] + ".eyJ" + a[:30] + "." + a[:20]
short_jwt = "eyJ" + a[:17] + ".eyJ" + a[:30] + "." + a[:20]  # a header with nothing but "alg"
secrets = {
    "AWS access key": "AKIA" + "Q7" * 8,
    "OpenAI key, old format": "sk-" + a[:48],
    "OpenAI project key": "sk-" + "proj-" + dashed,
    "OpenAI project key, 48 characters": "sk-" + "proj-" + a[:48],
    "OpenAI service account key": "sk-" + "svcacct-" + dashed,
    "OpenAI service key": "sk-" + "service-" + dashed,
    "OpenAI admin key": "sk-" + "admin-" + dashed,
    "Anthropic API key": "sk-" + "ant-api03-" + dashed,
    "Anthropic API key, other version": "sk-" + "ant-api01-" + dashed,
    "Anthropic Admin API key": "sk-" + "ant-admin01-" + dashed,
    "Anthropic OAuth token": "sk-" + "ant-oat01-" + dashed,
    "GitHub classic token": "ghp" + "_" + a[:36],
    "GitHub OAuth token": "gho" + "_" + a[:36],
    "GitHub App user token": "ghu" + "_" + a[:36],
    "GitHub App installation token": "ghs" + "_" + a[:36],
    "GitHub App installation token, stateless": "ghs" + "_123456_" + short_jwt,
    "GitHub App refresh token": "ghr" + "_" + a[:76],
    "GitHub fine-grained token": "github" + "_pat_" + a[:22] + "_" + a[:59],
    "Slack token": "xoxb" + "-1234567890-" + a[:24],
    "RSA private key": "-----BEGIN " + "RSA PRIVATE KEY-----",
    "OpenSSH private key": "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
    "PKCS#8 private key": "-----BEGIN " + "PRIVATE KEY-----",
    "GitLab token": "glpat" + "-" + a[:20],
    "JWT": jwt,
}
# Names and shortened examples that come close to the prefixes. Each blocked one
# is an edit the user cannot make.
harmless = [
    "desk-admin-dashboard-navigation-panel-with-a-rather-long-name",
    "task-ant-colony-optimization-with-a-rather-long-file-name.md",
    "disk-service-monitor-deployment-for-the-staging-environment",
    "ghs_installation_access_token_for_the_app = None",
    "github_pat_rotation_script_for_the_platform_team.sh",
    "token: github" + "_pat_" + a[:22] + "_...",
    "ANTHROPIC_API_KEY=" + "sk-" + "ant-api03-...",
    "OPENAI_API_KEY=" + "sk-" + "proj-<your key>",
]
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
    if value.startswith("sk-"):  # these need a boundary, and an escape ends in a letter
        bad += ["%s let through after %s" % (name, esc) for esc in ("\\n", "\\t", "%3D")
                if run("a = 'text" + esc + value + "'\n") != 2]
if run("hello = 1\n") != 0 or run(filler) != 0:
    bad.append("ordinary content was blocked")
bad += ["blocked, but harmless: " + h for h in harmless if run(h + "\n") != 0]
if run("hello = 1\n", broken_grep + os.pathsep + os.environ["PATH"]) != 2:
    bad.append("a failing grep passed for 'no match'")
for b in bad:
    print("FAIL:", b)
sys.exit(1 if bad else 0)
PY
echo "PASS: scan-secrets blocks each listed kind of secret, also ahead of a long file, lets near misses through, and blocks when grep fails"
