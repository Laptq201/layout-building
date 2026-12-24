# shellcheck shell=bash
# Shared helpers for scripts/agy_review.sh and scripts/agy_code.sh.
# Sourced, not executed. The caller runs with `set -euo pipefail`.
#
# Environment read by the wrappers (see each script's header):
#   AGY_BIN            agy executable (default: agy)
#   AGY_MODEL          model id; unset or "auto" = quota-routed via agy_route.py
#   AGY_TIMEOUT        seconds per agy turn (role default if unset)
#   AGY_EXTRA_RO       extra absolute paths to expose read-only (e.g. ~/anaconda3)
#   XDG_STATE_HOME     log base (default ~/.local/state); logs in <base>/agy_logs/<repo>/
#   DBUS_SESSION_BUS_ADDRESS, XDG_RUNTIME_DIR   used for the secrets-only D-Bus proxy

AGY_SECRET_RE='hf_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|BEGIN [A-Z ]*PRIVATE KEY|password[[:space:]]*[:=]|AIza[0-9A-Za-z_-]{30,}|AKIA[0-9A-Z]{16}|github_pat_[A-Za-z0-9_]{20,}|gh[ousr]_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|bearer[[:space:]]+[A-Za-z0-9._-]{20,}|(token|secret|api_?key)[[:space:]]*[:=][[:space:]]*[^[:space:]]{8,}'

AGY_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROXY_PID=""
PROXY_DIR=""
STATUS_BEFORE=""

agy_die() {
  local code=$1
  shift
  echo "agy: $*" >&2
  exit "$code"
}

agy_cleanup() {
  if [[ -n "$PROXY_PID" ]]; then
    kill "$PROXY_PID" 2>/dev/null || true
    wait "$PROXY_PID" 2>/dev/null || true
  fi
  if [[ -n "$PROXY_DIR" ]]; then rm -rf "$PROXY_DIR"; fi
  if [[ -n "$STATUS_BEFORE" ]]; then rm -f "$STATUS_BEFORE"; fi
}

# agy_check_args "$@": usage error (exit 2) when there is no prompt.
agy_check_args() {
  if (( $# == 0 )) || [[ -z "${*//[[:space:]]/}" ]]; then
    agy_die 2 "usage: $0 <prompt...>"
  fi
}

# agy_check_secrets "$PROMPT": refuse (exit 4) if the prompt looks like a secret (case-insensitive).
agy_check_secrets() {
  if grep -Eiq -e "$AGY_SECRET_RE" <<<"$*"; then
    agy_die 4 "prompt matches a secret pattern; not sent to agy"
  fi
}

agy_check_timeout() {
  [[ "$1" =~ ^[0-9]+$ ]] || agy_die 2 "AGY_TIMEOUT must be a whole number of seconds"
}

# agy_init <caller script path>: sets AGY_BIN, REPO (real path of the git toplevel,
# or the directory above the script when not in git) and installs the EXIT cleanup.
agy_init() {
  local script_dir
  script_dir="$(cd "$(dirname "$1")" && pwd)"
  AGY_BIN="${AGY_BIN:-agy}"
  REPO="$(git -C "$script_dir" rev-parse --show-toplevel 2>/dev/null || true)"
  if [[ -z "$REPO" ]]; then
    REPO="$(cd "$script_dir/.." && pwd)"
  fi
  REPO="$(realpath -e -- "$REPO")"
  trap agy_cleanup EXIT
}

# agy_require_bwrap: no unsandboxed fallback (exit 5).
agy_require_bwrap() {
  command -v bwrap >/dev/null 2>&1 \
    || agy_die 5 "bwrap (bubblewrap) not found; refusing to run agy without the OS sandbox"
}

# agy_prepare_log <role>: sets LOG_FILE under <state>/agy_logs/<repo-basename>/.
# Refuses (exit 7) if the log dir or its parents inside the state dir are symlinks.
agy_prepare_log() {
  local base="${XDG_STATE_HOME:-$HOME/.local/state}/agy_logs"
  local dir="$base/$(basename "$REPO")"
  if [[ -L "$base" ]]; then agy_die 7 "refusing to write logs: $base is a symlink"; fi
  if [[ -L "$dir" ]]; then agy_die 7 "refusing to write logs: $dir is a symlink"; fi
  mkdir -p "$dir"
  LOG_FILE="$dir/$(date +%Y%m%d-%H%M%S)-$1.log"
}

# agy_run_logged <command...>: runs the command, tees output to $LOG_FILE and stdout,
# returns the command's exit code.
agy_run_logged() {
  local rc
  echo "agy log: $LOG_FILE" >&2
  set +e
  "$@" 2>&1 | tee "$LOG_FILE"
  rc=${PIPESTATUS[0]}
  set -e
  return "$rc"
}

# agy_start_bus_proxy: exposes only org.freedesktop.secrets (agy's login lives in the keyring).
# Skipped with a hint when xdg-dbus-proxy, DBUS_SESSION_BUS_ADDRESS or XDG_RUNTIME_DIR is missing.
# Sets BUS_ARGS for the sandbox profile.
agy_start_bus_proxy() {
  BUS_ARGS=()
  if ! command -v xdg-dbus-proxy >/dev/null 2>&1 \
     || [[ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]] || [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then
    echo "agy: no secrets D-Bus proxy (needs xdg-dbus-proxy, DBUS_SESSION_BUS_ADDRESS, XDG_RUNTIME_DIR);" \
         "agy may fail to log in" >&2
    return 0
  fi
  PROXY_DIR="$XDG_RUNTIME_DIR/agy-proxy-$$"
  mkdir -p "$PROXY_DIR"
  xdg-dbus-proxy "$DBUS_SESSION_BUS_ADDRESS" "$PROXY_DIR/bus" --filter --talk=org.freedesktop.secrets &
  PROXY_PID=$!
  local _i
  for _i in $(seq 40); do
    if [[ -S "$PROXY_DIR/bus" ]]; then break; fi
    sleep 0.1
  done
  if [[ -S "$PROXY_DIR/bus" ]]; then
    BUS_ARGS=(--bind "$PROXY_DIR/bus" "/run/user/$UID/bus")
  else
    echo "agy: D-Bus proxy did not start; agy may fail to log in" >&2
  fi
}

# agy_sandbox_base: fills array SBX with the bwrap profile shared by both roles.
# Callers append role-specific binds, then --chdir and the `--` separator.
agy_sandbox_base() {
  mkdir -p "$HOME/.gemini"
  SBX=(bwrap
    --ro-bind / /
    --dev /dev
    --proc /proc
    --tmpfs /tmp
    --tmpfs /run
    --ro-bind-try /run/systemd/resolve /run/systemd/resolve
    --dir "/run/user/$UID"
    ${BUS_ARGS[@]+"${BUS_ARGS[@]}"}
    --tmpfs "$HOME"
    --bind "$HOME/.gemini" "$HOME/.gemini")

  local f
  for f in antigravity-cli/settings.json antigravity-cli/mcp_config.json settings.json GEMINI.md \
           antigravity-cli/bin antigravity-cli/builtin antigravity-cli/plugin_cli_shims \
           antigravity-cli/hooks antigravity-cli/plugins antigravity-cli/skills antigravity-cli/rules \
           antigravity-cli/mcp_config.json bin; do
    if [[ -e "$HOME/.gemini/$f" ]]; then SBX+=(--ro-bind "$HOME/.gemini/$f" "$HOME/.gemini/$f"); fi
  done

  if [[ -d "$HOME/.local/bin" ]]; then SBX+=(--ro-bind "$HOME/.local/bin" "$HOME/.local/bin"); fi
  local real_bin
  real_bin="$(readlink -f "$(command -v "$AGY_BIN" 2>/dev/null)" 2>/dev/null || true)"
  if [[ -n "$real_bin" ]]; then
    local bin_dir
    bin_dir="$(dirname "$real_bin")"
    if [[ "$bin_dir" == "$HOME"/* && "$bin_dir" != "$HOME/.local/bin" ]]; then
      SBX+=(--ro-bind "$bin_dir" "$bin_dir")
    fi
  fi

  local p
  if [[ -n "${AGY_EXTRA_RO:-}" ]]; then
    local extra
    read -r -a extra <<<"$AGY_EXTRA_RO"
    for p in "${extra[@]}"; do
      [[ "$p" == /* ]] || agy_die 2 "AGY_EXTRA_RO entries must be absolute: $p"
      if [[ -e "$p" ]]; then SBX+=(--ro-bind "$p" "$p"); fi
    done
  fi

  SBX+=(--ro-bind "$REPO" "$REPO"
    --unshare-pid --unshare-ipc --unshare-uts --unshare-cgroup-try
    --die-with-parent --new-session
    --clearenv
    --setenv HOME "$HOME"
    --setenv USER "${USER:-$(id -un)}"
    --setenv PATH "$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
    --setenv LANG "${LANG:-C.UTF-8}"
    --setenv TERM dumb
    --setenv XDG_RUNTIME_DIR "/run/user/$UID"
    --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=/run/user/$UID/bus")
}

# Snapshot of agy's own config (run with: python3 -c PY "$HOME").
AGY_SNAP_PY='
import hashlib, json, os, sys
g = os.path.join(sys.argv[1], ".gemini")
files = [os.path.join(g, "antigravity-cli", "settings.json"),
         os.path.join(g, "antigravity-cli", "mcp_config.json"),
         os.path.join(g, "settings.json"), os.path.join(g, "GEMINI.md")]
trees = [os.path.join(g, "antigravity-cli", d) for d in ("hooks", "plugins", "skills", "rules")]
def digest(p):
    try:
        if os.path.islink(p):
            return "link:" + os.readlink(p)
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError as e:
        return "error:" + type(e).__name__
snap, missing = {}, []
for p in files:
    if os.path.isfile(p) or os.path.islink(p):
        snap[p] = digest(p)
    else:
        missing.append(p)
for t in trees:
    if os.path.isdir(t):
        for root, _dirs, names in os.walk(t):
            for n in names:
                p = os.path.join(root, n)
                snap[p] = digest(p)
print(json.dumps({"files": snap, "missing": missing}))
'

# Comparison of two snapshots (run with: python3 -c PY "$before" "$after").
AGY_CMP_PY='
import json, sys
b, a = json.loads(sys.argv[1]), json.loads(sys.argv[2])
if b["missing"]:
    print("note: not present before run: " + ", ".join(b["missing"]))
bf, af = b["files"], a["files"]
for p in sorted(set(bf) | set(af)):
    if bf.get(p) != af.get(p):
        print("WARNING: agy changed its own config: " + p)
'

# agy_tamper_before / agy_tamper_after: detect agy edits to ~/.gemini config (warning only).
agy_tamper_before() {
  GEMINI_SNAP_BEFORE="$(python3 -c "$AGY_SNAP_PY" "$HOME")"
}
agy_tamper_after() {
  local after
  after="$(python3 -c "$AGY_SNAP_PY" "$HOME")"
  python3 -c "$AGY_CMP_PY" "$GEMINI_SNAP_BEFORE" "$after"
}

# Post-run scope report (run with: python3 -c PY REPO STATUS_BEFORE_FILE SCOPE...).
# Prints OUT OF SCOPE lines and exits 3 if any changed/untracked/new-ignored path is outside scope.
AGY_SCOPE_PY='
import subprocess, sys
repo, before_path, scopes = sys.argv[1], sys.argv[2], sys.argv[3:]
def parse(data):
    recs = data.split(b"\0")
    out, i = [], 0
    while i < len(recs):
        rec = recs[i]
        i += 1
        if len(rec) < 4:
            continue
        xy = rec[:2].decode("ascii", "replace")
        path = rec[3:].decode("utf-8", "surrogateescape")
        if "R" in xy or "C" in xy:
            i += 1  # rename/copy: the next record is the old path
        out.append((xy, path))
    return out
before_ign = {p for xy, p in parse(open(before_path, "rb").read()) if xy == "!!"}
after = subprocess.run(
    ["git", "-C", repo, "status", "--porcelain=v1", "-z", "-uall", "--ignored"],
    capture_output=True, check=True).stdout
def in_scope(p):
    p = p.rstrip("/")
    for s in scopes:
        if s == "." or p == s or p.startswith(s + "/"):
            return True
    return False
bad = []
for xy, p in parse(after):
    if xy == "!!" and p in before_ign:
        continue
    if not in_scope(p):
        bad.append(p)
for p in bad:
    print("OUT OF SCOPE: " + p + " (not reverted)")
sys.exit(3 if bad else 0)
'

# agy_resolve_model <role>: when MODEL is "auto", runs `agy usage --json` inside the same
# sandbox profile (30 s) and routes with agy_route.py. Sets MODEL. Any explicit MODEL skips this.
# Router failure aborts the script with the router's exit code (8 no quota, 9 bad usage JSON).
agy_resolve_model() {
  if [[ "$MODEL" != "auto" ]]; then return 0; fi
  local usage_json="" usage_rc=0 routed="" rc=0
  local -a usage_cmd=(timeout 30 "${SBX[@]}" --chdir "$REPO" -- "$AGY_BIN" usage --json)
  usage_json="$("${usage_cmd[@]}")" || usage_rc=$?
  if (( usage_rc != 0 )); then
    echo "agy: 'agy usage --json' exited $usage_rc; routing will probably fail" >&2
  fi
  routed="$(printf '%s' "$usage_json" | python3 "$AGY_LIB_DIR/agy_route.py" "$1" --usage-json -)" || rc=$?
  if (( rc != 0 )); then exit "$rc"; fi
  MODEL="$routed"
}
