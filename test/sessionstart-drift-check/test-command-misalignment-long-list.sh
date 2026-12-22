#!/usr/bin/env bash
# The misalignment notice must not depend on how much of the baseline follows the
# manifest it looks for: grep -q stops at the match, and under pipefail the writer
# it cut off made the hook take package.json for "not in the baseline" and stay
# silent. The list is absurdly long so that this shows on every run.
set -euo pipefail
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

mkdir -p "$tmp/.claude"
python3 - "$tmp/.claude/.cc-manifest.json" <<'PY'
import json, sys
json.dump({"manifest_version": 2, "written_at": "2026-05-21T00:00:00Z", "written_by": "cc-configure 2.6.0",
           "mcp_servers": [], "check_commands": {"lint": "pnpm"},
           "stack_manifests": ["package.json"] + ["zz-generated-%05d.json" % i for i in range(15000)]}, open(sys.argv[1], "w"))
PY
echo '{ "mcpServers": {} }' > "$tmp/.mcp.json"
# No package.json, so the pnpm lint command is misaligned.

CLAUDE_PROJECT_DIR="$tmp" bash templates/mcp/hooks/sessionstart-drift-check.sh > "$tmp/out" 2>&1
grep -q "lint (pnpm needs package.json)" "$tmp/out" \
    || { echo "FAIL: no lint mismatch reported when a long baseline follows package.json"; tail -c 300 "$tmp/out"; exit 1; }
echo "PASS: command misalignment is reported whatever follows the manifest in the baseline"
