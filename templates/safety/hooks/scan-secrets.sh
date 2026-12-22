#!/usr/bin/env bash
# PreToolUse hook — blocks Write/Edit that would land a secret in a file.
# Wire under hooks.PreToolUse with matcher: "Write|Edit".
set -euo pipefail

INPUT="$(cat)"
PATH_FIELD="$(printf '%s' "$INPUT" | python3 -c 'import json,sys;d=json.load(sys.stdin).get("tool_input",{});print(d.get("file_path") or d.get("path") or "")')"
CONTENT="$(printf '%s' "$INPUT" | python3 -c 'import json,sys;d=json.load(sys.stdin).get("tool_input",{});print(d.get("content") or d.get("new_string") or "")')"

# Block writes to sensitive files outright.
case "$PATH_FIELD" in
  *.env|*.env.*|*/credentials*|*/id_rsa|*/id_ed25519|*.pem|*.key|*.p12|*.pfx)
    echo "[scan-secrets] Refusing to write to sensitive file: $PATH_FIELD" >&2
    exit 2
    ;;
esac

# Regex patterns for common secrets.
PATTERNS=(
  'AKIA[0-9A-Z]{16}'                                    # AWS access key
  'sk-[A-Za-z0-9]{20,}'                                 # OpenAI, old format
  # Anthropic and OpenAI. No letter may come before it, which keeps names like
  # "task-ant-colony-..." out, unless that letter ends an escape (\n, %3D).
  '(^|[^A-Za-z]|\\[nrt]|%[0-9A-Fa-f]{2})sk-(ant|proj|svcacct|service|admin)-[A-Za-z0-9_-]{40,}'
  # GitHub: classic and app tokens, fine-grained, stateless ghs_<app id>_<JWT>.
  'gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9]{20,}_[A-Za-z0-9]{20,}|ghs_[0-9]+_eyJ'
  'xox[abpr]-[A-Za-z0-9-]{10,}'                         # Slack
  '-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----'     # private keys
  'glpat-[A-Za-z0-9_\-]{20,}'                           # GitLab PAT
  'eyJ[A-Za-z0-9_\-]{20,}\.eyJ[A-Za-z0-9_\-]{20,}\.'    # JWT-ish
)

for pat in "${PATTERNS[@]}"; do
  # Only a clean miss passes: grep counts 0 and exits 1. A match blocks, and so
  # does a grep that fails. Not grep -q: it stops at the first match, printf then
  # dies of SIGPIPE, and pipefail turns the match into a failure. -e: a pattern
  # may start with "-".
  rc=0
  hits="$(printf '%s' "$CONTENT" | grep -Ec -e "$pat")" || rc=$?
  if [ "$rc" -ne 1 ] || [ "$hits" != 0 ]; then
    echo "[scan-secrets] Blocked: content matches secret pattern /$pat/" >&2
    echo "[scan-secrets] File: $PATH_FIELD" >&2
    exit 2
  fi
done

exit 0
