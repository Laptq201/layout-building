"""Colab job worker over Google Drive (standard library only).

Runs `inbox/<id>.sh` jobs one at a time and keeps a small `status.json` up to date.
Upload this file alone to Drive and run: python c2d_worker.py
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

DEFAULT_ROOT = "/content/drive/MyDrive/c2d_jobs"
DEFAULT_LOCAL = "/content/jobs"
DEFAULT_TIMEOUT = 3600
KILL_GRACE = 30.0  # seconds between SIGTERM and SIGKILL (monkeypatchable)
KEEP_FILES = 50
LOG_TAIL_LINES = 200
STATUS_LINES = 20
LINE_CUT = 300
HEARTBEAT_IDLE = 60.0
SUBDIRS = ("inbox", "running", "done", "failed", "interrupted", "logs")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def gpu_probe() -> Optional[str]:
    """First line of `nvidia-smi -L`, or None when there is no GPU (monkeypatchable)."""
    try:
        res = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    lines = res.stdout.strip().splitlines()
    return lines[0] if lines else None


def atomic_write(path: str, data: str) -> None:
    """Write via a temp file in the same folder, then os.replace."""
    folder = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_tail(path: str, n: int) -> List[str]:
    """Last n lines of a text file (reads at most the final 1 MB)."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 1_000_000))
            raw = fh.read()
    except OSError:
        return []
    return raw.decode("utf-8", errors="replace").splitlines()[-n:]


def parse_header(path: str) -> Dict[str, Any]:
    """Read `# timeout:` and `# gpu:` from the first 20 lines."""
    timeout, gpu = DEFAULT_TIMEOUT, False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            head = [fh.readline() for _ in range(20)]
    except OSError:
        return {"timeout": timeout, "gpu": gpu}
    for line in head:
        m = re.match(r"\s*#\s*timeout:\s*(\d+)", line)
        if m:
            timeout = int(m.group(1))
        m = re.match(r"\s*#\s*gpu:\s*(yes|no)\b", line, re.IGNORECASE)
        if m:
            gpu = m.group(1).lower() == "yes"
    return {"timeout": timeout, "gpu": gpu}


class Worker:
    def __init__(self, root: str, local: str, poll: float = 15.0, sync: float = 10.0) -> None:
        self.root = root
        self.local = local
        self.poll = max(5.0, poll)
        self.sync = max(0.05, sync)
        self.state = "idle"
        self.job: Optional[str] = None
        self.started_at: Optional[str] = None
        self.exit_code: Optional[int] = None
        self.gpu: Optional[str] = None
        self.last_lines: List[str] = []
        self.history: List[Dict[str, Any]] = []
        self.last_error: Optional[str] = None
        for d in SUBDIRS:
            os.makedirs(os.path.join(root, d), exist_ok=True)
        os.makedirs(local, exist_ok=True)
        self._load_history()

    # ---- paths / status ----
    def p(self, *parts: str) -> str:
        return os.path.join(self.root, *parts)

    def _load_history(self) -> None:
        try:
            with open(self.p("status.json"), "r", encoding="utf-8") as fh:
                hist = json.load(fh).get("history", [])
            if isinstance(hist, list):
                self.history = hist[-20:]
        except (OSError, ValueError, AttributeError):
            pass

    def write_status(self) -> None:
        data = {
            "state": self.state,
            "job": self.job,
            "started_at": self.started_at,
            "updated_at": now_iso(),
            "exit_code": self.exit_code,
            "gpu": self.gpu,
            "pid": os.getpid(),
            "last_lines": self.last_lines,
            "history": self.history[-20:],
        }
        if self.last_error:
            data["last_error"] = self.last_error
        atomic_write(self.p("status.json"), json.dumps(data, indent=1))

    def log_error(self, msg: str) -> None:
        self.last_error = msg[:500]
        try:
            with open(os.path.join(self.local, "worker.err"), "a", encoding="utf-8") as fh:
                fh.write(f"{now_iso()} {msg}\n")
        except OSError:
            pass

    def add_history(self, job: str, state: str, code: Optional[int], reason: Optional[str],
                    started: Optional[str]) -> None:
        self.history.append({"job": job, "state": state, "exit_code": code, "reason": reason,
                             "started_at": started, "ended_at": now_iso()})
        self.history = self.history[-20:]

    def sync_log(self, job: str) -> None:
        tail = read_tail(os.path.join(self.local, job + ".log"), LOG_TAIL_LINES)
        atomic_write(self.p("logs", job + ".log"), "\n".join(tail) + ("\n" if tail else ""))
        self.last_lines = [ln[:LINE_CUT] for ln in tail[-STATUS_LINES:]]

    # ---- recovery / cleanup ----
    def recover(self) -> None:
        rdir = self.p("running")
        for name in sorted(os.listdir(rdir)):
            if name.startswith("."):
                continue
            try:
                os.replace(os.path.join(rdir, name), self.p("interrupted", name))
            except OSError as exc:
                self.log_error(f"recover {name}: {exc}")
                continue
            self.add_history(os.path.splitext(name)[0], "interrupted", None, "worker restarted", None)

    def cleanup(self) -> None:
        for d in ("done", "failed", "interrupted", "logs"):
            folder = self.p(d)
            files = []
            for name in os.listdir(folder):
                full = os.path.join(folder, name)
                if name.startswith(".") or not os.path.isfile(full):
                    continue
                try:
                    files.append((os.path.getmtime(full), name, full))
                except OSError:
                    pass
            files.sort()
            old = files[:-KEEP_FILES] if len(files) > KEEP_FILES else []
            for _, _, full in old:
                try:
                    os.unlink(full)
                except OSError:
                    pass

    # ---- jobs ----
    def next_job(self) -> Optional[str]:
        names = sorted(n for n in os.listdir(self.p("inbox")) if n.endswith(".sh") and not n.startswith("."))
        for name in names:
            src, dst = self.p("inbox", name), self.p("running", name)
            try:
                os.replace(src, dst)
            except OSError:
                continue
            return name[:-3]
        return None

    def finish(self, job: str, ok: bool, code: Optional[int], reason: Optional[str]) -> None:
        folder = "done" if ok else "failed"
        try:
            os.replace(self.p("running", job + ".sh"), self.p(folder, job + ".sh"))
        except OSError as exc:
            self.log_error(f"move {job}: {exc}")
        self.add_history(job, "done" if ok else "failed", code, reason, self.started_at)
        self.state, self.job, self.exit_code = "idle", None, code
        self.started_at = None

    def run_job(self, job: str) -> None:
        script = self.p("running", job + ".sh")
        hdr = parse_header(script)
        self.started_at = now_iso()
        self.exit_code = None
        self.gpu = gpu_probe()
        if hdr["gpu"] and not self.gpu:
            self.last_lines = []
            self.finish(job, False, None, "no gpu")
            return
        self.state, self.job = "running", job
        self.write_status()
        log_path = os.path.join(self.local, job + ".log")
        code: Optional[int]
        reason: Optional[str] = None
        with open(log_path, "wb") as logf:
            proc = subprocess.Popen(["bash", script], cwd=self.local, stdout=logf,
                                    stderr=subprocess.STDOUT, start_new_session=True)
            deadline = time.monotonic() + hdr["timeout"]
            code = None
            while code is None:
                wait = min(self.sync, max(0.01, deadline - time.monotonic()))
                try:
                    code = proc.wait(timeout=wait)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if time.monotonic() >= deadline:
                    self.terminate(proc)
                    code, reason = 124, "timeout"
                    break
                self.safe_sync(job)
        try:
            self.sync_log(job)
        except OSError as exc:
            self.log_error(f"final log sync: {exc}")
        self.finish(job, code == 0, code, reason)

    def safe_sync(self, job: str) -> None:
        try:
            self.sync_log(job)
            self.write_status()
        except OSError as exc:
            self.log_error(f"sync: {exc}")

    @staticmethod
    def terminate(proc: "subprocess.Popen[bytes]") -> None:
        for sig, grace in ((signal.SIGTERM, KILL_GRACE), (signal.SIGKILL, 10.0)):
            try:
                os.killpg(proc.pid, sig)
            except OSError:
                pass
            try:
                proc.wait(timeout=grace)
                return
            except subprocess.TimeoutExpired:
                continue

    def round(self) -> bool:
        """Process at most one job; return True if one was run."""
        job = self.next_job()
        if job is None:
            return False
        self.run_job(job)
        self.cleanup()
        self.write_status()
        return True

    def stop_requested(self) -> bool:
        return os.path.exists(self.p("STOP"))

    def serve(self, once: bool) -> int:
        self.gpu = gpu_probe()
        self.recover()
        self.write_status()
        if once:
            self.round()
            self.state, self.job = "idle", None
            self.write_status()
            return 0
        while True:
            try:
                if self.stop_requested():
                    try:
                        os.unlink(self.p("STOP"))
                    except OSError:
                        pass
                    self.state, self.job = "idle", None
                    self.write_status()
                    return 0
                self.last_error = None
                if self.round():
                    continue  # check STOP again before sleeping
                self.write_status()
            except Exception as exc:  # keep the worker alive on any I/O error
                self.log_error(f"{type(exc).__name__}: {exc}")
                self.state, self.job = "idle", None
                try:
                    self.write_status()
                except Exception:
                    pass
            time.sleep(min(self.poll, HEARTBEAT_IDLE))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Colab job worker")
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--local", default=DEFAULT_LOCAL)
    ap.add_argument("--poll", type=float, default=15.0)
    ap.add_argument("--sync", type=float, default=10.0)
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args(argv)
    return Worker(a.root, a.local, a.poll, a.sync).serve(a.once)


if __name__ == "__main__":
    sys.exit(main())
