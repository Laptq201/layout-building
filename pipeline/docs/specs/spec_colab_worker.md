# Spec: Colab job worker over Google Drive

> Status (2026-12-19): fallback only. The default way to drive Colab is now the official `colab` CLI (see AGENTS.md).
> This worker was built and verified on Colab (job done, STOP works) and stays for when the CLI is not usable.

Goal: drive Colab with text only. Claude puts job scripts in a Drive folder (Drive connector `create_file`), a
worker in the Colab runtime runs them, and Claude reads one small status file. No browser clicks after the session
start (mount + consent + one cell), no screenshots, no open port or tunnel.

## Files
- `src/camera2d/colab_worker.py`: standard library only (no numpy, no camera2d imports), so it can be uploaded to
  Drive alone as `MyDrive/c2d_worker.py` and run with `python c2d_worker.py`.
- `tests/test_colab_worker.py`: runs the worker on a temporary root (no Drive, no Colab).
- `notebooks/colab_runner.ipynb`: one new cell, see "Notebook".

## Folder layout (root default `/content/drive/MyDrive/c2d_jobs`)
`inbox/`, `running/`, `done/`, `failed/`, `interrupted/`, `logs/`, `status.json`, optional `STOP`.
Created on start if missing. Local work dir `/content/jobs` (option `--local`) holds the full logs.

## Job
- `inbox/<id>.sh`, run in name order. `<id>` = file stem.
- Header lines anywhere in the first 20 lines: `# timeout: <seconds>` (default 3600), `# gpu: yes|no`
  (default no). `gpu: yes` and no GPU (`nvidia-smi -L` fails or is missing) -> moved to `failed/` at once,
  reason "no gpu", exit_code null.
- Claim: move `inbox/<id>.sh` -> `running/<id>.sh` (os.replace). If the move fails, skip it this round.
- Run: `bash running/<id>.sh` in its own process group (start_new_session), cwd = the local work dir,
  stdout+stderr to `<local>/<id>.log`. The job inherits the worker's environment; the worker never writes
  environment variables to any file.
- While it runs, every `--sync` seconds (default 10): copy the last 200 lines of the local log to
  `logs/<id>.log` (write to a temp file in the same folder, then os.replace) and refresh status.json.
- Timeout: SIGTERM to the process group, wait 30 s, then SIGKILL; exit_code 124, reason "timeout".
- End: exit 0 -> `done/`, otherwise `failed/` (move the .sh); final log tail copied to `logs/<id>.log`.

## status.json (the one file Claude reads; written atomically: temp file + os.replace)
```
{"state": "idle|running", "job": id or null, "started_at": ISO UTC or null, "updated_at": ISO UTC,
 "exit_code": int or null, "gpu": "nvidia-smi -L first line" or null, "pid": worker pid,
 "last_lines": [last 20 log lines of the running job, or of the last finished job],
 "history": [last 20 {"job", "state": "done|failed|interrupted", "exit_code", "reason", "started_at", "ended_at"}]}
```
- Heartbeat: `updated_at` refreshed at least every 60 s while idle, every `--sync` s while a job runs.
  Claude treats an `updated_at` older than 3 minutes as a dead runtime.
- Each line in last_lines is cut to 300 characters.

## Robustness
- The main loop body is wrapped in try/except (log the error to `<local>/worker.err` and into status
  "last_error"); the sleep (`--poll`, default 15 s, minimum 5) is outside the try, so one Drive I/O error
  never stops the worker.
- On start: every file left in `running/` is moved to `interrupted/` and added to history with state
  "interrupted" (never re-run automatically).
- `STOP` file in the root: the worker finishes the current job, deletes `STOP`, writes state idle and exits 0.
- Cleanup after each job: keep the newest 50 files in each of `done/`, `failed/`, `interrupted/`, `logs/`
  (by mtime); delete older ones.

## CLI
`python c2d_worker.py [--root DIR] [--local DIR] [--poll 15] [--sync 10] [--once]`.
`--once`: recover, process at most one inbox job to the end, write status, exit (for tests).

## Notebook
New code cell id `c2d06` after `c2d02`, titled `# worker: run jobs from MyDrive/c2d_jobs/inbox (text-only control)`:
copies `/content/drive/MyDrive/c2d_worker.py` to `/content/c2d_worker.py` and starts it in the background with
nohup (output to `/content/worker.out`), then prints the pid. Update the markdown cell `c2d00`: the default way is
"mount, (GPU setup), start the worker, keep the tab open"; the SCRIPT cell stays for manual use.

## Tests (tests/test_colab_worker.py, all with --once on a tmp root and a tmp local dir)
1. An `echo hello; exit 0` job ends in `done/`, logs/<id>.log contains hello, status history has state done,
   exit_code 0, state idle afterwards.
2. `exit 3` -> `failed/`, exit_code 3.
3. `# timeout: 1` + `sleep 30` -> failed, exit_code 124, reason timeout, finishes in well under 30 s
   (monkeypatch the 30 s grace period to ~1 s through a module constant).
4. `# gpu: yes` with no nvidia-smi on PATH (monkeypatch the GPU probe) -> failed, reason "no gpu".
5. A file left in running/ -> interrupted/ on start, history state interrupted.
6. STOP file -> worker exits, STOP removed.
7. Cleanup keeps 50 newest files in done/.
8. status.json never contains the value of an environment variable set in the test (e.g. a fake token).
