#!/usr/bin/env bash
# opencode_run.sh: run opencode (free models) inside bubblewrap, with a model picked by role.
# Usage: OC_ROLE=<code|research|vision> [OC_SCOPE="path ..."] [OC_IMAGE=file] scripts/opencode_run.sh "<prompt>"
#   code      repo read-only except the OC_SCOPE paths (required, must exist); tree must be clean. Short tasks, 1-3 files.
#   research  web search + sources only: the repo is NOT mounted (nothing of the project is visible).
#   vision    look at one image (OC_IMAGE, read-only); no repo either.
# Env:
#   OC_MODEL    full model id (skips the picker), e.g. opencode/deepseek-v4.1-flash-free
#   OC_TIMEOUT  seconds (default 600 code, 300 research/vision)
#   OC_EXTRA_RO extra absolute paths exposed read-only
# The picker takes the first model of the role's preference list that `opencode models` still lists.
# The sandbox hides $HOME except opencode's own dirs, clears the environment (no tokens leak in), keeps the network
# (opencode needs it). The prompt is refused when it looks like a secret (same patterns as agy).
# Exit: 1 dirty tree, 2 usage, 3 changed outside OC_SCOPE, 4 secret in prompt, 5 no bwrap, 6 no model, else opencode's code.
set -euo pipefail
# shellcheck source=./_agy_lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/_agy_lib.sh"

oc_die() { echo "opencode_run: $2" >&2; exit "$1"; }

ROLE="${OC_ROLE:-}"
case "$ROLE" in code|research|vision) ;; *) oc_die 2 "OC_ROLE must be code, research or vision" ;; esac
(( $# > 0 )) && [[ -n "${*//[[:space:]]/}" ]] || oc_die 2 "usage: OC_ROLE=<role> $0 <prompt...>"
PROMPT="$*"
grep -Eiq -e "$AGY_SECRET_RE" <<<"$PROMPT" && oc_die 4 "prompt matches a secret pattern; not sent"
command -v bwrap >/dev/null 2>&1 || oc_die 5 "bwrap not found; refusing to run opencode without the OS sandbox"
OC_BIN="${OC_BIN:-opencode}"
command -v "$OC_BIN" >/dev/null 2>&1 || oc_die 2 "opencode not found"
agy_init "${BASH_SOURCE[0]}"
T="${OC_TIMEOUT:-$([[ $ROLE == code ]] && echo 600 || echo 300)}"
[[ "$T" =~ ^[0-9]+$ ]] || oc_die 2 "OC_TIMEOUT must be a whole number of seconds"

# --- model picker: first preference that is still listed
case "$ROLE" in
  code)     PREF=(deepseek-v4.1-flash-free flint-v1.1-free muse-ember-1.1-free mimo-v2.6-flash-free) ;;
  research) PREF=(hy4-flash-free deepseek-v4.1-flash-free mimo-v2.6-flash-free subq-savant-1.4-free) ;;
  vision)   PREF=(nemotron-3.5-super-vl-free) ;;
esac
MODEL="${OC_MODEL:-}"
if [[ -z "$MODEL" ]]; then
  LIST="$(timeout 30 "$OC_BIN" models 2>/dev/null || true)"
  for m in "${PREF[@]}"; do
    if grep -qx -- "opencode/$m" <<<"$LIST"; then MODEL="opencode/$m"; break; fi
  done
  [[ -n "$MODEL" ]] || oc_die 6 "none of ${PREF[*]} is listed by 'opencode models'; set OC_MODEL"
fi
echo "opencode_run: role=$ROLE model=$MODEL" >&2

# --- sandbox
OCD=("$HOME/.config/opencode" "$HOME/.local/share/opencode" "$HOME/.cache/opencode" "$HOME/.local/state/opencode")
SBX=(bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp --tmpfs "$HOME")
for d in "${OCD[@]}"; do mkdir -p "$d"; SBX+=(--bind "$d" "$d"); done
if [[ -d "$HOME/.local/bin" ]]; then SBX+=(--ro-bind "$HOME/.local/bin" "$HOME/.local/bin"); fi
if [[ -n "${OC_EXTRA_RO:-}" ]]; then
  read -r -a extra <<<"$OC_EXTRA_RO"
  for p in "${extra[@]}"; do [[ "$p" == /* ]] || oc_die 2 "OC_EXTRA_RO entries must be absolute"; [[ -e "$p" ]] && SBX+=(--ro-bind "$p" "$p"); done
fi
ARGS=(run --archived -m "$MODEL")
CHDIR="/tmp"
case "$ROLE" in
  code)
    [[ -n "${OC_SCOPE:-}" ]] || oc_die 2 "OC_SCOPE is required for role code (space-separated repo-relative paths)"
    [[ -z "$(git -C "$REPO" status --porcelain)" ]] || oc_die 1 "working tree is dirty; commit first"
    SBX+=(--ro-bind "$REPO" "$REPO")
    read -r -a scopes <<<"$OC_SCOPE"
    for s in "${scopes[@]}"; do
      [[ "$s" != /* && "/$s/" != *"/../"* ]] || oc_die 2 "bad OC_SCOPE path: $s"
      [[ -e "$REPO/$s" ]] || oc_die 2 "OC_SCOPE path does not exist: $s"
      case "$s" in .git|.git/*|scripts|scripts/*|AGENTS.md|CLAUDE.md|.claude|.claude/*|.mcp.json|pytest.ini|pipeline/scripts|pipeline/scripts/*|pipeline/pyproject.toml) oc_die 2 "OC_SCOPE path is protected: $s" ;; esac
      SBX+=(--bind "$REPO/$s" "$REPO/$s")
    done
    # read-only again when a wider scope such as "." or "pipeline" covers them
    for f in .git scripts AGENTS.md CLAUDE.md .claude .mcp.json pytest.ini pipeline/scripts pipeline/pyproject.toml; do
      if [[ -e "$REPO/$f" ]]; then SBX+=(--ro-bind "$REPO/$f" "$REPO/$f"); fi
    done
    CHDIR="$REPO"
    ;;
  vision)
    IMG="${OC_IMAGE:-}"; [[ -f "$IMG" ]] || oc_die 2 "OC_IMAGE must be an existing file for role vision"
    IMG="$(realpath -e -- "$IMG")"
    SBX+=(--ro-bind "$IMG" "/tmp/image_input${IMG##*/}"); ARGS+=(-f "/tmp/image_input${IMG##*/}")
    ;;
esac
SBX+=(--unshare-pid --unshare-ipc --unshare-uts --die-with-parent --new-session --clearenv
      --setenv HOME "$HOME" --setenv USER "${USER:-$(id -un)}" --setenv LANG "${LANG:-C.UTF-8}" --setenv TERM dumb
      --setenv PATH "$HOME/.local/bin:/home/linuxbrew/.linuxbrew/bin:/usr/local/bin:/usr/bin:/bin"
      --chdir "$CHDIR")

rc=0
timeout "$T" "${SBX[@]}" -- "$OC_BIN" "${ARGS[@]}" "$PROMPT" || rc=$?
if [[ "$ROLE" == code ]]; then
  echo "=== OPENCODE CHANGES (review before keeping) ===" >&2
  git -C "$REPO" status --short >&2 || true
  git -C "$REPO" diff --stat >&2 || true
fi
exit "$rc"
