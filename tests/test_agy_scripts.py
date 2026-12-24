"""Tests for scripts/agy_review.sh and scripts/agy_code.sh.

Uses a fake `agy` stub (AGY_BIN) at $HOME/.local/bin/agy. The stub prints its argv
and then sources $HOME/.local/bin/actions.sh, where each test writes what the stub
should do. The real agy binary is never run.

Each test builds a throwaway HOME and git repo under ~/.cache (the real home), not
under /tmp. Scripts run with `--clearenv`, so the stub gets no FAKE_* variables.
"""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
LIB_FILES = ["_agy_lib.sh", "agy_review.sh", "agy_code.sh", "agy_route.py"]
REVIEW = "agy_review.sh"
CODE = "agy_code.sh"
# "sk-" followed by exactly 24 alphanumerics: matches the secret regex.
SECRET_PROMPT = "use sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2"

STUB = """#!/usr/bin/env bash
if [[ "${1:-}" == usage ]]; then
  echo "STUB_USAGE_CALLED" >&2
  if [[ -f "$(dirname "$0")/usage.json" ]]; then cat "$(dirname "$0")/usage.json"; fi
  exit 0
fi
for a in "$@"; do printf 'ARGV|%s\\n' "$a"; done
act="$(dirname "$0")/actions.sh"
if [[ -f "$act" ]]; then source "$act"; fi
exit 0
"""


def usage_doc(gem, third):
    return {
        "status": "SUCCESS",
        "command": {"name": "usage", "data": {"groups": [
            {"name": "Gemini Models", "buckets": [
                {"id": f"gemini-{i}", "remaining_fraction": v} for i, v in enumerate(gem)]},
            {"name": "Claude and GPT models", "buckets": [
                {"id": f"3p-{i}", "remaining_fraction": v} for i, v in enumerate(third)]},
        ]}},
    }


def set_usage(world, gem, third):
    (world.home / ".local" / "bin" / "usage.json").write_text(json.dumps(usage_doc(gem, third)))


def _bwrap_usable() -> bool:
    if shutil.which("bwrap") is None:
        return False
    probe = subprocess.run(["bwrap", "--ro-bind", "/", "/", "true"], capture_output=True)
    return probe.returncode == 0


pytestmark = pytest.mark.skipif(not _bwrap_usable(), reason="bwrap missing or unusable")


def _git(repo: Path, *args: str) -> None:
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
    )
    subprocess.run(["git", "-C", str(repo), *args], check=True, env=env, capture_output=True)


@pytest.fixture
def world():
    parent = Path.home() / ".cache"
    parent.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="agy-test-", dir=parent))
    try:
        home = base / "home"
        (home / ".gemini").mkdir(parents=True)
        bin_dir = home / ".local" / "bin"
        bin_dir.mkdir(parents=True)
        stub = bin_dir / "agy"
        stub.write_text(STUB)
        stub.chmod(0o755)
        (bin_dir / "usage.json").write_text(json.dumps(usage_doc(gem=[0.91], third=[1.0])))
        repo = base / "repo"
        for sub in ("scripts", "src", "tests"):
            (repo / sub).mkdir(parents=True)
        for name in LIB_FILES:
            shutil.copy2(REPO_ROOT / "scripts" / name, repo / "scripts" / name)
        (repo / ".gitignore").write_text("data/output/*\n*.log\n")
        (repo / "src" / "base.py").write_text("X = 1\n")
        (repo / "tests" / "keep.txt").write_text("keep\n")
        _git(repo, "init", "-q")
        _git(repo, "add", "-A")
        _git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init")
        yield SimpleNamespace(
            base=base,
            home=home,
            repo=repo,
            stub=stub,
            actions=bin_dir / "actions.sh",
            state=base / "state",
        )
    finally:
        shutil.rmtree(base, ignore_errors=True)


def set_actions(world, body: str) -> None:
    world.actions.write_text(body)


def run(world, script_path: Path, *args: str, env=None):
    full_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("AGY_", "FAKE_")) and k not in ("ALLOW_DIRTY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_STATE_HOME")
    }
    full_env.update(
        HOME=str(world.home),
        AGY_BIN=str(world.stub),
        XDG_STATE_HOME=str(world.state),
        GIT_CEILING_DIRECTORIES=str(world.base),
    )
    full_env.update(env or {})
    return subprocess.run(
        [str(script_path), *args],
        cwd=str(world.repo),
        env=full_env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def run_repo(world, script: str, *args: str, env=None):
    return run(world, world.repo / "scripts" / script, *args, env=env)


def run_code(world, *args: str, scope: str = "src", env=None):
    e = {"AGY_SCOPE": scope}
    e.update(env or {})
    return run_repo(world, CODE, *args, env=e)


def stub_argv(stdout: str) -> list[str]:
    """The argv the stub printed (tagged "ARGV|"), ignoring wrapper output."""
    return [line[len("ARGV|"):] for line in stdout.splitlines() if line.startswith("ARGV|")]


# --- usage, secrets -------------------------------------------------------------

@pytest.mark.parametrize("script", [REVIEW, CODE])
def test_no_args_is_usage_error(world, script):
    res = run_repo(world, script, env={"AGY_SCOPE": "src"})
    assert res.returncode == 2


@pytest.mark.parametrize(
    "prompt",
    [
        SECRET_PROMPT,
        "Password: hunter2xx",
        "api_key=abcdefgh12",
        "AKIAABCDEFGHIJKLMNOP",
        "bearer abcdefghijklmnopqrstu",
        "xoxb-1234567890-abc",
    ],
)
@pytest.mark.parametrize("script", [REVIEW, CODE])
def test_secret_in_prompt_is_refused_before_agy(world, script, prompt):
    res = run_code(world, prompt) if script == CODE else run_repo(world, script, prompt)
    assert res.returncode == 4
    assert stub_argv(res.stdout) == []


# --- review ---------------------------------------------------------------------

def test_review_flags_are_read_only(world):
    res = run_repo(world, REVIEW, "check the layout code")
    assert res.returncode == 0, res.stderr
    argv = stub_argv(res.stdout)
    assert argv[argv.index("--mode") + 1] == "plan"
    assert "--sandbox" in argv
    assert argv[argv.index("--model") + 1] == "gemini-4-neon-high"
    assert argv[argv.index("--print-timeout") + 1] == "300s"
    assert "accept-edits" not in argv
    assert not any("dangerously" in a for a in argv)
    assert argv[-1].startswith("--print=")


def test_review_settings_allow_read_only_search(world):
    res = run_repo(world, REVIEW, "check the layout code", env={"AGY_MODEL": "gemini-test-model"})
    assert res.returncode == 0, res.stderr
    argv = stub_argv(res.stdout)
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert settings == {"permissions": {"allow": [
        "command(grep)", "command(cat)", "command(head)", "command(tail)",
        "command(ls)", "command(wc)", "command(nl)",
    ]}}


def test_review_settings_include_agy_allow_extras(world):
    res = run_repo(world, REVIEW, "check", env={"AGY_MODEL": "gemini-test-model", "AGY_ALLOW": "make lint"})
    assert res.returncode == 0, res.stderr
    argv = stub_argv(res.stdout)
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert settings["permissions"]["allow"][-1] == "command(make lint)"


def test_review_model_override_and_exit_code(world):
    set_actions(world, "exit 7\n")
    res = run_repo(world, REVIEW, "hi", env={"AGY_MODEL": "gemini-test-model"})
    assert res.returncode == 7
    argv = stub_argv(res.stdout)
    assert argv[argv.index("--model") + 1] == "gemini-test-model"


def test_review_cannot_write_into_repo(world):
    probe = world.repo / "review_probe.txt"
    set_actions(world, f'echo x > "{probe}" 2>/dev/null || echo WRITE_DENIED\n')
    res = run_repo(world, REVIEW, "hi")
    assert stub_argv(res.stdout)  # the stub really ran
    assert "WRITE_DENIED" in res.stdout
    assert not probe.exists()


def test_agy_cannot_read_unbound_home_files(world):
    secret = world.home / "secret-probe"
    secret.write_text("TOPSECRET-123\n")
    set_actions(world, f'cat "{secret}" 2>&1 || true\n')
    res = run_repo(world, REVIEW, "hi")
    assert stub_argv(res.stdout)
    assert "TOPSECRET-123" not in res.stdout


def test_caller_env_secrets_are_not_passed_to_agy(world):
    set_actions(world, "env\n")
    res = run_repo(world, REVIEW, "hi", env={"FOO_SECRET": "xyz"})
    assert stub_argv(res.stdout)
    assert "FOO_SECRET" not in res.stdout
    assert "xyz" not in res.stdout


# --- code: scope ------------------------------------------------------------------

@pytest.mark.parametrize(
    "scope", ["", "/etc", "src/../tests", "..", "does-not-exist", ".git"]
)
def test_code_scope_validation_is_usage_error(world, scope):
    res = run_repo(world, CODE, "do it", env={"AGY_SCOPE": scope})
    assert res.returncode == 2
    assert stub_argv(res.stdout) == []


def test_code_missing_scope_is_usage_error(world):
    res = run_repo(world, CODE, "do it")
    assert res.returncode == 2


def test_code_refuses_dirty_tree(world):
    (world.repo / "dirty.txt").write_text("x\n")
    res = run_code(world, "do it")
    assert res.returncode == 1
    assert stub_argv(res.stdout) == []


def test_code_allow_dirty_proceeds(world):
    (world.repo / "dirty.txt").write_text("x\n")
    res = run_code(world, "do it", scope=".", env={"ALLOW_DIRTY": "1"})
    assert res.returncode == 0, res.stdout + res.stderr
    assert stub_argv(res.stdout)


def test_code_writes_allowed_inside_scope_only(world):
    set_actions(
        world,
        f'echo ok > "{world.repo}/src/x.py"\n'
        f'echo DENIED_TESTS=$(echo y > "{world.repo}/tests/y.py" 2>/dev/null || echo denied)\n',
    )
    res = run_code(world, "do it", scope="src")
    assert res.returncode == 0, res.stdout + res.stderr
    assert (world.repo / "src" / "x.py").exists()
    assert not (world.repo / "tests" / "y.py").exists()
    assert "AGY CHANGES" in res.stdout
    assert "src/x.py" in res.stdout


def test_code_scope_dot_keeps_scripts_and_git_read_only(world):
    script = world.repo / "scripts" / "agy_code.sh"
    before = script.read_bytes()
    set_actions(
        world,
        f'echo evil > "{script}" 2>/dev/null\n'
        f'echo evil > "{world.repo}/.git/evil" 2>/dev/null\n',
    )
    res = run_code(world, "do it", scope=".")
    assert res.returncode == 0, res.stdout + res.stderr
    assert stub_argv(res.stdout)
    assert script.read_bytes() == before
    assert not (world.repo / ".git" / "evil").exists()


def test_code_cannot_write_outside_repo(world):
    target = world.home / "outside.txt"
    set_actions(world, f'echo x > "{target}"\n')
    res = run_code(world, "do it")
    assert stub_argv(res.stdout)
    assert not target.exists()


def test_post_run_scope_report_flags_out_of_scope_without_reverting(world):
    (world.repo / "src" / "dirty.py").write_text("y = 2\n")  # pre-existing, untracked
    (world.repo / "src" / "old.log").write_text("old\n")  # pre-existing ignored
    res = run_code(world, "do it", scope="tests", env={"ALLOW_DIRTY": "1"})
    assert res.returncode == 3
    assert "OUT OF SCOPE: src/dirty.py" in res.stdout
    assert "OUT OF SCOPE: src/old.log" not in res.stdout
    assert (world.repo / "src" / "dirty.py").exists()


def test_post_run_scope_report_handles_renames(world):
    _git(world.repo, "mv", "src/base.py", "src/moved.py")
    res = run_code(world, "do it", scope="tests", env={"ALLOW_DIRTY": "1"})
    assert res.returncode == 3
    assert "OUT OF SCOPE: src/moved.py" in res.stdout
    assert "OUT OF SCOPE: src/base.py" not in res.stdout


def test_code_requires_git_repo(world):
    plain = world.base / "plain"
    (plain / "scripts").mkdir(parents=True)
    for name in LIB_FILES:
        shutil.copy2(REPO_ROOT / "scripts" / name, plain / "scripts" / name)
    res = run(world, plain / "scripts" / CODE, "do it", env={"AGY_SCOPE": "src"})
    assert res.returncode == 6


# --- code: settings, env, tamper, logs ----------------------------------------------

def test_code_settings_allowlist_has_no_pytest_by_default(world):
    res = run_code(world, "do it")
    assert res.returncode == 0, res.stdout + res.stderr
    argv = stub_argv(res.stdout)
    assert argv[argv.index("--mode") + 1] == "accept-edits"
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert settings == {"permissions": {"allow": []}}


def test_code_settings_allowlist_includes_agy_allow(world):
    res = run_code(world, "do it", env={"AGY_ALLOW": "make lint"})
    assert res.returncode == 0, res.stdout + res.stderr
    argv = stub_argv(res.stdout)
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert settings == {"permissions": {"allow": ["command(make lint)"]}}


def test_log_goes_to_state_dir_not_repo(world):
    res = run_code(world, "do it")
    assert res.returncode == 0, res.stdout + res.stderr
    logs = list((world.state / "agy_logs" / "repo").glob("*-code.log"))
    assert len(logs) == 1
    assert not (world.repo / "data").exists()


def test_log_refused_when_log_dir_is_symlink(world):
    (world.state / "agy_logs").mkdir(parents=True)
    target = world.base / "elsewhere"
    target.mkdir()
    (world.state / "agy_logs" / "repo").symlink_to(target)
    res = run_repo(world, REVIEW, "hi")
    assert res.returncode == 7


def test_tamper_check_warns_when_agy_changes_its_config(world):
    set_actions(world, f'mkdir -p "{world.home}/.gemini/antigravity-cli/hooks"\n'
                       f'echo x > "{world.home}/.gemini/antigravity-cli/hooks/x"\n')
    res = run_repo(world, REVIEW, "hi")
    assert res.returncode == 0
    assert "changed its own config" in res.stdout


# --- quota-aware model routing ------------------------------------------------------

def test_auto_review_picks_routed_model(world):
    set_usage(world, gem=[0.10], third=[1.0])
    res = run_repo(world, REVIEW, "hi")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "STUB_USAGE_CALLED" in res.stderr
    argv = stub_argv(res.stdout)
    assert argv[argv.index("--model") + 1] == "claude-sonnet-5-5-high"


def test_auto_code_picks_routed_model(world):
    set_usage(world, gem=[0.19], third=[1.0])
    res = run_code(world, "do it")
    assert res.returncode == 0, res.stdout + res.stderr
    argv = stub_argv(res.stdout)
    assert argv[argv.index("--model") + 1] == "claude-sonnet-5-5-medium"


def test_explicit_model_skips_usage_call(world):
    res = run_repo(world, REVIEW, "hi", env={"AGY_MODEL": "gemini-test-model"})
    assert res.returncode == 0, res.stdout + res.stderr
    assert "STUB_USAGE_CALLED" not in res.stderr
    argv = stub_argv(res.stdout)
    assert argv[argv.index("--model") + 1] == "gemini-test-model"


def test_router_exit_8_aborts_before_main_run(world):
    set_usage(world, gem=[0.0], third=[0.0])
    res = run_code(world, "do it")
    assert res.returncode == 8
    assert stub_argv(res.stdout) == []


def test_router_exit_9_on_bad_usage_json(world):
    (world.home / ".local" / "bin" / "usage.json").write_text("not json")
    res = run_repo(world, REVIEW, "hi")
    assert res.returncode == 9
    assert stub_argv(res.stdout) == []


def test_invalid_code_invocation_does_not_call_usage(world):
    res = run_repo(world, CODE, "do it")  # AGY_SCOPE missing
    assert res.returncode == 2
    assert "STUB_USAGE_CALLED" not in res.stderr
