#!/usr/bin/env bash
# agy_review.sh: read-only review through the Antigravity agy CLI (plan mode), run
# inside bubblewrap. The repo is read-only for agy; HOME is hidden except ~/.gemini.
# Usage: scripts/agy_review.sh "<review request>"
# Env:
#   AGY_MODEL         model; default "auto" = routed by agy_route.py from `agy usage --json`
#                     (gemini-4-neon-high / claude-sonnet-5-5-high / gemini-4-neon-low by quota).
#                     Any explicit value skips the usage call.
#   AGY_TIMEOUT       seconds per turn (default 300)
#   AGY_BIN           agy executable (default agy)
#   AGY_EXTRA_RO      extra absolute paths exposed read-only (e.g. ~/anaconda3)
#   AGY_ALLOW         extra exact shell commands agy may run (newline-separated)
#                     Built-in allow-list (read-only search, so headless turns do not abort):
#                     grep cat head tail ls wc nl. The repo stays read-only.
#   XDG_STATE_HOME    logs go to <state>/agy_logs/<repo>/ (default ~/.local/state)
# Exit: 2 usage, 4 secret-looking prompt, 5 no bwrap, 7 log dir is a symlink,
#       8 no model tier has quota, 9 usage JSON unreadable, else agy's exit code (124 on timeout).
set -euo pipefail
# shellcheck source=./_agy_lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/_agy_lib.sh"

agy_check_args "$@"
PROMPT="$*"
agy_check_secrets "$PROMPT"
agy_init "${BASH_SOURCE[0]}"
agy_require_bwrap

MODEL="${AGY_MODEL:-auto}"
T="${AGY_TIMEOUT:-300}"
agy_check_timeout "$T"
agy_prepare_log review

agy_tamper_before
agy_start_bus_proxy
agy_sandbox_base
agy_resolve_model review
SBX+=(--chdir "$REPO")

# Read-only search commands are allowed so headless turns do not abort on grep/cat.
ALLOW=("grep" "cat" "head" "tail" "ls" "wc" "nl")  # no find/sed/rg: -exec, sed e, rg --pre run commands
while IFS= read -r entry; do
  if [[ -n "${entry//[[:space:]]/}" ]]; then ALLOW+=("$entry"); fi
done <<<"${AGY_ALLOW:-}"
SETTINGS="$(python3 -c 'import json, sys; print(json.dumps({"permissions": {"allow": ["command(" + a + ")" for a in sys.argv[1:]]}}))' "${ALLOW[@]}")"

ARGS=(--print-timeout "${T}s" --sandbox --mode plan --settings "$SETTINGS")
if [[ -n "$MODEL" ]]; then ARGS+=(--model "$MODEL"); fi
ARGS+=("--print=$PROMPT")

CMD=(timeout "$((T + 30))" "${SBX[@]}" -- "$AGY_BIN" "${ARGS[@]}")

rc=0
agy_run_logged "${CMD[@]}" || rc=$?
agy_tamper_after || true
exit "$rc"
