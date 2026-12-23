#!/usr/bin/env bash
# Real-time 4-camera clips (5 frames a second, nothing drawn on them) for the store page. CPU VM, Drive mounted, /content/src_cli.tar.gz and
# /content/calibration.json uploaded. Only the finished mp4 files are downloaded.   SCENES="retail_0 retail_2" bash colab_clip.sh
# Another room: CAMS="1 2 3 4" CALIB=/path/calibration.json
set -euo pipefail
ZIP=${ZIP:-/content/drive/MyDrive/datasets/MMPTracking/MMPTracking_validation.zip}
mkdir -p /content/c2d /content/clips; tar xzf /content/src_cli.tar.gz -C /content/c2d; export PYTHONPATH=/content/c2d/src
one() {
  python3 - "$ZIP" "$1" <<'PY'
import re, shutil, sys, zipfile
z = zipfile.ZipFile(sys.argv[1]); s = sys.argv[2]
hit = [n for n in z.namelist() if re.fullmatch(rf"[^/]+/images/[^/]+/{s}\.zip", n)]
assert len(hit) == 1, hit
with z.open(hit[0]) as a, open(f"/content/{s}.zip", "wb") as b: shutil.copyfileobj(a, b, 16 << 20)
print("COPIED", hit[0], z.getinfo(hit[0]).file_size)
PY
  python3 -m camera2d.mmp_clip --images "/content/$1.zip" --scene "$1" --calib "${CALIB:-/content/calibration.json}" --cams ${CAMS:-1 2 3 5} --step 3 --fps 5 --plain --crf "${CRF:-32}" --out "/content/clips/$1.mp4"
}
for s in ${SCENES:-retail_0 retail_2}; do one "$s" & done; wait; echo CLIPS_DONE
