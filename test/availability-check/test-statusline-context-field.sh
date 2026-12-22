#!/usr/bin/env bash
# The status lines read the context share from the documented stdin field,
# context_window.used_percentage (code.claude.com/docs/en/statusline). Both
# shipped variants used to read a `usage.context.used_pct` that Claude Code
# does not send, so they always printed "ctx ?%".
set -euo pipefail

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
stdin() { printf '{"model":{"display_name":"Opus"},"cwd":"%s",%s}' "$tmp" "$1"; }
expect() { # script, stdin fields, wanted text, failure note
  out=$(stdin "$2" | CLAUDE_PROJECT_DIR="$tmp" CC_STATUSLINE_NO_VERSION_CHIP=1 bash "$1" 2>&1 | sed 's/\x1b\[[0-9;]*m//g')
  printf '%s' "$out" | grep -qF "$3" || { echo "FAIL: $(basename "$1"): $4; got: $out"; exit 1; }
}

for s in templates/ui/statusline.sh templates/ui/statusline-last-prompt.sh; do
  expect "$s" '"context_window":{"used_percentage":12.4}' "ctx 12%" "should show ctx 12%"
  expect "$s" '"context_window":{"used_percentage":null}' "ctx ?%" "a null used_percentage (early in a session) should show ctx ?%"
  expect "$s" '"context_window":{"used_percentage":"12"}' "ctx ?%" "a non-numeric value should show ctx ?%, not break the line"
  expect "$s" '"context_window":{"used_percentage":true}' "ctx ?%" "a boolean should show ctx ?%, not ctx 1%"
  expect "$s" '"context_window":"unknown"' "ctx ?%" "a context_window that is not an object should show ctx ?%, not blank the line"
  expect "$s" '"usage":{"context":{"used_pct":55}}' "ctx ?%" "must not read the undocumented usage.context.used_pct"
done

echo "PASS: both status lines show context_window.used_percentage"
