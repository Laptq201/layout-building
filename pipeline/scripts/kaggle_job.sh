#!/usr/bin/env bash
# Chạy một lệnh trên CPU Kaggle qua Kaggle CLI (không cần tunnel/SSH): gửi code, chờ xong, kéo kết quả về.
#   scripts/kaggle_job.sh <tên-job> '<lệnh>'      vd: scripts/kaggle_job.sh pytest 'python -m pytest -q'
#   scripts/kaggle_job.sh <tên-job> --get         không gửi lại, chỉ chờ và lấy kết quả lần chạy mới nhất (vd sau khi rớt mạng)
#   DRY=<thư mục> scripts/kaggle_job.sh ...       chỉ đóng gói vào thư mục đó, không gửi
# Lệnh chạy ở gốc repo; file nào cần lấy về thì ghi vào $OUT. Kết quả: data/output/kaggle/<tên-job>/.
# Notebook luôn private. Chỉ gửi src/, tests/, scripts/, notebooks/, pyproject.toml, README.md (không gửi data/). Đăng nhập một lần: kaggle auth login
set -euo pipefail
cd "$(dirname "$0")/.."
NAME="${1:-}"; CMD="${2:-}"; WAIT="${KAGGLE_WAIT:-3600}"
[[ $NAME =~ ^[a-z0-9]([a-z0-9-]{1,30})[a-z0-9]$ && -n $CMD ]] || { echo "dùng: $0 <tên-job: a-z 0-9 -, 3-32 ký tự> '<lệnh>'" >&2; exit 2; }
if [ -n "${DRY:-}" ]; then WHO=dry-run; else
  WHO=$(kaggle config view 2>/dev/null | sed -n 's/^- username: //p' || true); [[ -n $WHO && $WHO != None ]] || { echo "chưa đăng nhập Kaggle: chạy 'kaggle auth login'" >&2; exit 3; }; fi
SLUG="c2d-$NAME"; OUT="data/output/kaggle/$NAME"; T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
REF="$WHO/$SLUG"
if [ "$CMD" != --get ]; then
tar czf "$T/code.tgz" --exclude=__pycache__ --exclude='*.egg-info' --exclude='.env*' src tests scripts notebooks pyproject.toml README.md
python3 - "$T" "$WHO/$SLUG" "$SLUG" "$CMD" <<'PY'
import base64, json, pathlib, sys
t, ref, title, cmd = pathlib.Path(sys.argv[1]), *sys.argv[2:]
code = base64.b64encode((t / "code.tgz").read_bytes()).decode()
(t / "job").mkdir()
(t / "job/job.py").write_text(f'''import base64, io, os, subprocess, sys, tarfile
repo, out = "/tmp/repo", os.environ.get("C2D_OUT", "/kaggle/working/out")
os.makedirs(repo, exist_ok=True); os.makedirs(out, exist_ok=True)
tarfile.open(fileobj=io.BytesIO(base64.b64decode({code!r}))).extractall(repo, filter="data")
env = dict(os.environ, OUT=out, PYTHONPATH=repo + "/src")
with open(out + "/job.log", "w") as log:
    p = subprocess.Popen(["bash", "-c", {cmd!r}], cwd=repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in p.stdout: print(line, end="", flush=True); log.write(line)
rc = p.wait(); open(out + "/exit_code", "w").write(str(rc)); print("exit", rc)
''')
(t / "job/kernel-metadata.json").write_text(json.dumps(dict(id=ref, title=title, code_file="job.py", language="python", kernel_type="script",
    is_private=True, enable_gpu=False, enable_internet=True, dataset_sources=[], competition_sources=[], kernel_sources=[], model_sources=[])))
print("gói gửi đi: %.0f KB" % ((t / "job/job.py").stat().st_size / 1e3))
PY
if [ -n "${DRY:-}" ]; then mkdir -p "$DRY"; cp "$T"/job/* "$DRY/"; echo "xem ở $DRY"; exit 0; fi
R=$(kaggle kernels push -p "$T/job" -t "$WAIT"); echo "$R"
grep -qi 'successfully pushed' <<<"$R" || { echo "Kaggle không nhận job" >&2; exit 4; }
V=$(sed -n 's/.*[Vv]ersion \([0-9]*\) successfully.*/\1/p' <<<"$R"); REF="$REF${V:+/$V}"
fi
# chỉ tin dòng trạng thái của Kaggle; lỗi mạng thì chờ rồi hỏi lại
END=$((SECONDS + WAIT + 600)); ST=
while ((SECONDS < END)); do ST=$(kaggle kernels status "$REF" 2>/dev/null | grep -oiE 'has status.*' || true)
  case "${ST,,}" in *complete*) break ;; *error*|*cancel*) echo "$ST" >&2; kaggle kernels logs "$REF" | tail -30; exit 5 ;; esac; sleep 15; done
[[ ${ST,,} == *complete* ]] || { echo "quá giờ chờ, job có thể vẫn chạy: $REF" >&2; exit 6; }
mkdir -p "$OUT"; rm -f "$OUT/out/exit_code"; for n in 1 2 3 4; do kaggle kernels output "$REF" -p "$OUT" -o -q && [ -f "$OUT/out/exit_code" ] && break; sleep 10; done
[ -f "$OUT/out/exit_code" ] || { echo "chưa kéo được kết quả, thử lại: $0 $NAME --get" >&2; exit 7; }
tail -20 "$OUT/out/job.log"; RC=$(cat "$OUT/out/exit_code"); echo "kết quả -> $OUT (exit $RC)"; exit "$RC"
