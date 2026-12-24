"""Tests for scripts/opencode_run.sh with a fake opencode binary (no network, no model calls)."""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap not installed")

FAKE = """#!/usr/bin/env bash
# test double: `models` lists $FAKE_MODELS; `run ... <prompt>` evals the prompt (test-only) inside the sandbox
if [ "$1" = models ]; then printf '%s\\n' $FAKE_MODELS; exit 0; fi
echo "MODEL_ARGS: $*" | cut -d' ' -f1-5 >&2
eval "${@: -1}"
"""


@pytest.fixture
def box(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    for name in ("opencode_run.sh", "_agy_lib.sh"):
        shutil.copy(SCRIPTS / name, repo / "scripts" / name)
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("x = 1\n")
    (repo / "src" / "b.py").write_text("y = 2\n")
    (repo / "scripts" / "keep.sh").write_text("#!/bin/sh\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"], cwd=repo, check=True)
    tools = tmp_path / "tools"
    tools.mkdir()
    fake = tools / "fakeoc"
    fake.write_text(FAKE)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)

    def run(prompt, role="code", scope="src", models="deepseek-v4.1-flash-free hy4-flash-free", extra=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("OC_", "FAKE_"))}
        env.update(OC_BIN=str(fake), OC_EXTRA_RO=str(tools), FAKE_SECRET="s3cret-value",
                   FAKE_MODELS=" ".join("opencode/" + m for m in models.split()))
        if role:
            env["OC_ROLE"] = role
        if scope is not None:
            env["OC_SCOPE"] = scope
        env.update(extra or {})
        return subprocess.run([str(repo / "scripts" / "opencode_run.sh"), prompt], capture_output=True,
                              text=True, env=env, timeout=60, cwd=repo)

    run.repo = repo
    return run


def test_role_is_required(box):
    res = box("hello", role=None)
    assert res.returncode == 2 and "OC_ROLE" in res.stderr


def test_secret_prompt_is_refused(box):
    res = box("use token hf_" + "a" * 30)
    assert res.returncode == 4


def test_picker_takes_first_listed_preference_and_falls_back(box):
    assert "model=opencode/deepseek-v4.1-flash-free" in box("true").stderr
    res = box("true", models="flint-v1.1-free")
    assert "model=opencode/flint-v1.1-free" in res.stderr


def test_no_listed_model_is_exit_6_and_override_works(box):
    assert box("true", models="something-else").returncode == 6
    res = box("true", models="something-else", extra={"OC_MODEL": "opencode/custom-free"})
    assert res.returncode == 0 and "model=opencode/custom-free" in res.stderr


def test_code_role_writes_only_inside_scope(box):
    repo = box.repo
    res = box(f"echo 'y = 3' > {repo}/src/a.py; echo X >> {repo}/src/b.py 2>/dev/null && echo B_WRITTEN; "
              f"echo Z > {repo}/new.txt 2>/dev/null && echo NEW_WRITTEN; true", scope="src/a.py")
    assert res.returncode == 0, res.stderr
    assert (repo / "src" / "a.py").read_text() == "y = 3\n"
    assert (repo / "src" / "b.py").read_text() == "y = 2\n"
    assert not (repo / "new.txt").exists()
    assert "B_WRITTEN" not in res.stdout and "NEW_WRITTEN" not in res.stdout


def test_code_role_refuses_dirty_tree_and_bad_scopes(box):
    assert box("true", scope=None).returncode == 2
    assert box("true", scope="missing.py").returncode == 2
    assert box("true", scope="scripts").returncode == 2
    assert box("true", scope="../etc").returncode == 2
    (box.repo / "src" / "a.py").write_text("dirty\n")
    assert box("true").returncode == 1


def test_research_role_cannot_see_the_repo_or_the_environment(box):
    repo = box.repo
    res = box(f"ls {repo} >/dev/null 2>&1 && echo SEES_REPO || echo REPO_HIDDEN; "
              f"echo SECRET_COUNT=$(env | grep -c s3cret-value); echo HOME_FILES=$(ls -A $HOME | wc -l)",
              role="research", scope=None)
    assert res.returncode == 0, res.stderr
    assert "REPO_HIDDEN" in res.stdout and "SEES_REPO" not in res.stdout
    assert "SECRET_COUNT=0" in res.stdout


def test_a_wide_scope_does_not_open_the_protected_files(box):
    repo = box.repo
    assert box("true", scope="scripts").returncode == 2
    res = box(f"echo 'x = 9' > {repo}/src/a.py; echo X >> {repo}/scripts/keep.sh 2>/dev/null && echo SCRIPT_WRITTEN; true", scope=".")
    assert res.returncode == 0, res.stderr
    assert (repo / "src" / "a.py").read_text() == "x = 9\n"
    assert "SCRIPT_WRITTEN" not in res.stdout and (repo / "scripts" / "keep.sh").read_text() == "#!/bin/sh\n"
