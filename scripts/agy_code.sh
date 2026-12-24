#!/usr/bin/env bash
# agy_code.sh: scoped coder through the Antigravity agy CLI (accept-edits), run inside
# bubblewrap. The whole repo is read-only; only AGY_SCOPE paths are writable.
# Usage: AGY_SCOPE="pipeline/src/camera2d pipeline/tests" scripts/agy_code.sh "<coding task>"
# Env:
#   AGY_SCOPE         REQUIRED. Space-separated repo-relative paths agy may write
#                     (files or dirs; "." = whole repo). Must exist; no absolute paths,
#                     no "..", nothing resolving outside the repo or into .git.
#   AGY_ALLOW         newline-separated exact shell commands agy may run (none by default;
#                     Claude runs the tests itself afterwards).
#   AGY_MODEL         model; default "auto" = routed by agy_route.py from `agy usage --json`
#                     (gemini-4-carbon-medium / claude-sonnet-5-5-medium / gemini-4-carbon-low).
#                     Any explicit value skips the usage call.
#   AGY_TIMEOUT       seconds per turn (default 600)
#   AGY_BIN           agy executable (default agy)
#   AGY_EXTRA_RO      extra absolute paths exposed read-only (e.g. ~/anaconda3)
#   ALLOW_DIRTY=1     skip the clean-working-tree check
#   XDG_STATE_HOME    logs go to <state>/agy_logs/<repo>/ (default ~/.local/state)
# Always read-only even inside scope: .git, scripts/, AGENTS.md, CLAUDE.md, .gitignore,
# .claude/, .gemini/, .mcp.json, pyproject.toml, pytest.ini, pipeline/scripts/, pipeline/pyproject.toml.
# Exit: 1 dirty tree, 2 usage/scope error, 3 out-of-scope change, 4 secret-looking prompt,
#       5 no bwrap, 6 not a git repo, 7 log dir is a symlink, 8 no model tier has quota,
#       9 usage JSON unreadable, else agy's exit code.
set -euo pipefail
# shellcheck source=./_agy_lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/_agy_lib.sh"

agy_check_args "$@"
PROMPT="$*"
agy_check_secrets "$PROMPT"
agy_init "${BASH_SOURCE[0]}"
agy_require_bwrap

if ! git -C "$REPO" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  agy_die 6 "$REPO is not a git repository; agy_code.sh needs git to report changes"
fi

# --- scope validation (exit 2) ---
if [[ -z "${AGY_SCOPE:-}" ]]; then
  agy_die 2 "AGY_SCOPE is required (space-separated repo-relative paths, e.g. \"src tests\")"
fi
read -r -a RAW_SCOPES <<<"$AGY_SCOPE"
SCOPES=()
SCOPE_REAL=()
for s in "${RAW_SCOPES[@]}"; do
  [[ "$s" == /* ]] && agy_die 2 "AGY_SCOPE path must be relative to the repo: $s"
  [[ "/$s/" == *"/../"* ]] && agy_die 2 "AGY_SCOPE path must not contain '..': $s"
  s="${s#./}"
  s="${s%/}"
  if [[ -z "$s" ]]; then s="."; fi
  [[ -e "$REPO/$s" ]] || agy_die 2 "AGY_SCOPE path does not exist: $s"
  real="$(realpath -e -- "$REPO/$s")"
  if [[ "$real" != "$REPO" && "$real" != "$REPO/"* ]]; then
    agy_die 2 "AGY_SCOPE path resolves outside the repo: $s"
  fi
  if [[ "$real" == "$REPO/.git" || "$real" == "$REPO/.git/"* ]]; then
    agy_die 2 "AGY_SCOPE path must not be inside .git: $s"
  fi
  SCOPES+=("$s")
  SCOPE_REAL+=("$real")
done

if [[ "${ALLOW_DIRTY:-0}" != "1" ]]; then
  if [[ -n "$(git -C "$REPO" status --porcelain)" ]]; then
    agy_die 1 "working tree is not clean; commit or stash first (or set ALLOW_DIRTY=1)"
  fi
fi

MODEL="${AGY_MODEL:-auto}"
T="${AGY_TIMEOUT:-600}"
agy_check_timeout "$T"
agy_prepare_log code

# Exact-match allow-list for shell commands in print mode (anything else is auto-denied).
ALLOW=()
while IFS= read -r entry; do
  if [[ -n "${entry//[[:space:]]/}" ]]; then ALLOW+=("$entry"); fi
done <<<"${AGY_ALLOW:-}"
SETTINGS="$(python3 -c 'import json, sys; print(json.dumps({"permissions": {"allow": ["command(" + a + ")" for a in sys.argv[1:]]}}))' ${ALLOW[@]+"${ALLOW[@]}"})"

HEAD_BEFORE="$(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo none)"
STATUS_BEFORE="$(mktemp)"
git -C "$REPO" status --porcelain=v1 -z -uall --ignored >"$STATUS_BEFORE"

agy_tamper_before
agy_start_bus_proxy
agy_sandbox_base
agy_resolve_model code

# Writable scope on top of the read-only repo bind.
for real in "${SCOPE_REAL[@]}"; do
  SBX+=(--bind "$real" "$real")
done
# Always read-only again, even inside a broad scope such as ".".
[[ -e "$REPO/.git" ]] && SBX+=(--ro-bind "$REPO/.git" "$REPO/.git")
for f in scripts AGENTS.md CLAUDE.md .gitignore .claude .gemini .mcp.json pyproject.toml pytest.ini \
         pipeline/scripts pipeline/pyproject.toml; do
  if [[ -e "$REPO/$f" ]]; then SBX+=(--ro-bind "$REPO/$f" "$REPO/$f"); fi
done
SBX+=(--chdir "$REPO")

ARGS=(--print-timeout "${T}s" --sandbox --mode accept-edits --settings "$SETTINGS")
if [[ -n "$MODEL" ]]; then ARGS+=(--model "$MODEL"); fi
ARGS+=("--print=$PROMPT")

CMD=(timeout "$((T + 30))" "${SBX[@]}" -- "$AGY_BIN" "${ARGS[@]}")

rc=0
agy_run_logged "${CMD[@]}" || rc=$?
agy_tamper_after || true

echo "=== AGY CHANGES (review before keeping) ==="
git -C "$REPO" status --short
git -C "$REPO" diff --stat

HEAD_AFTER="$(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo none)"
if [[ "$HEAD_BEFORE" != "$HEAD_AFTER" ]]; then
  echo "WARNING: HEAD changed during agy run: $HEAD_BEFORE -> $HEAD_AFTER"
fi

scope_rc=0
python3 -c "$AGY_SCOPE_PY" "$REPO" "$STATUS_BEFORE" "${SCOPES[@]}" || scope_rc=$?

if (( rc != 0 )); then
  echo "agy exited with code $rc" >&2
  exit "$rc"
fi
if (( scope_rc != 0 )); then
  echo "scope violation: listed paths are outside AGY_SCOPE; review and fix manually" >&2
  exit 3
fi
exit 0
