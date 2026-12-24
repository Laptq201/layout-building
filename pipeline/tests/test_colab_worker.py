"""Tests for the Colab job worker (tmp root, no Drive/Colab/GPU)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from camera2d import colab_worker as cw


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(cw, "gpu_probe", lambda: None)
    monkeypatch.setattr(cw, "KILL_GRACE", 1.0)
    root, local = tmp_path / "root", tmp_path / "local"
    cw.Worker(str(root), str(local))  # create the folder layout
    return root, local


def run_once(root: Path, local: Path) -> dict:
    assert cw.main(["--root", str(root), "--local", str(local), "--once", "--sync", "0.2"]) == 0
    return json.loads((root / "status.json").read_text())


def put(root: Path, name: str, body: str) -> None:
    (root / "inbox" / f"{name}.sh").write_text(body)


def test_done(dirs):
    root, local = dirs
    put(root, "j1", "echo hello; exit 0\n")
    st = run_once(root, local)
    assert (root / "done" / "j1.sh").exists()
    assert "hello" in (root / "logs" / "j1.log").read_text()
    h = st["history"][-1]
    assert h["job"] == "j1" and h["state"] == "done" and h["exit_code"] == 0
    assert st["state"] == "idle"


def test_failed(dirs):
    root, local = dirs
    put(root, "j2", "exit 3\n")
    st = run_once(root, local)
    assert (root / "failed" / "j2.sh").exists()
    assert st["history"][-1]["state"] == "failed" and st["history"][-1]["exit_code"] == 3


def test_timeout(dirs):
    root, local = dirs
    put(root, "j3", "# timeout: 1\nsleep 30\n")
    t0 = time.monotonic()
    st = run_once(root, local)
    assert time.monotonic() - t0 < 15
    h = st["history"][-1]
    assert (root / "failed" / "j3.sh").exists()
    assert h["exit_code"] == 124 and h["reason"] == "timeout"


def test_no_gpu(dirs):
    root, local = dirs
    put(root, "j4", "# gpu: yes\necho x\n")
    st = run_once(root, local)
    h = st["history"][-1]
    assert (root / "failed" / "j4.sh").exists()
    assert h["state"] == "failed" and h["reason"] == "no gpu" and h["exit_code"] is None


def test_interrupted(dirs):
    root, local = dirs
    (root / "running" / "old.sh").write_text("sleep 1\n")
    st = run_once(root, local)
    assert (root / "interrupted" / "old.sh").exists()
    assert not (root / "running" / "old.sh").exists()
    assert st["history"][-1]["job"] == "old" and st["history"][-1]["state"] == "interrupted"


def test_stop(dirs):
    root, local = dirs
    (root / "STOP").write_text("")
    rc = cw.main(["--root", str(root), "--local", str(local)])
    assert rc == 0
    assert not (root / "STOP").exists()
    assert json.loads((root / "status.json").read_text())["state"] == "idle"


def test_cleanup_keeps_50(dirs):
    root, local = dirs
    base = time.time() - 1000
    for i in range(60):
        f = root / "done" / f"old{i:02d}.sh"
        f.write_text("")
        os.utime(f, (base + i, base + i))
    put(root, "new", "exit 0\n")
    run_once(root, local)
    names = sorted(p.name for p in (root / "done").iterdir())
    assert len(names) == 50
    assert "new.sh" in names and "old00.sh" not in names and "old59.sh" in names


def test_no_env_in_status(dirs, monkeypatch):
    root, local = dirs
    monkeypatch.setenv("FAKE_TOKEN", "s3cr3t-token-value")
    put(root, "j8", "echo ok\n")
    run_once(root, local)
    assert "s3cr3t-token-value" not in (root / "status.json").read_text()
