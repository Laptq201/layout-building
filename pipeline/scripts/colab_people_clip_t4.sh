#!/usr/bin/env bash
# People (GPU) and the real-time clip (CPU) of one MMPTrack validation recording, side by side on one Colab T4 with Drive mounted.
# Needs in /content: src_cli.tar.gz, colab_people_t4.sh, colab_clip.sh.   SCENE=retail_4 bash colab_people_clip_t4.sh
# cafe_shop_0: SCENE=cafe_shop_0 GTCACHE=mmp_cache_cafe.tar.gz CAMS="1 2 3 4"
set -euo pipefail
S=${SCENE:?}; D=/content/drive/MyDrive/datasets/MMPTracking/MMPTracking_validation.zip; L=/content/local_$S.zip
# only this recording's images, on the VM's own disk: reading them through Drive is much slower
[ -s "$L" ] || python3 - "$D" "$S" "$L" <<'PY'
import os, re, shutil, sys, zipfile
z = zipfile.ZipFile(sys.argv[1]); s = sys.argv[2]
hit = [n for n in z.namelist() if re.fullmatch(rf"[^/]+/images/[^/]+/{s}\.zip", n)]
assert len(hit) == 1, hit
with zipfile.ZipFile(sys.argv[3] + ".part", "w", zipfile.ZIP_STORED, allowZip64=True) as o, z.open(hit[0]) as a, o.open(hit[0], "w", force_zip64=True) as b:
    shutil.copyfileobj(a, b, 16 << 20)
os.rename(sys.argv[3] + ".part", sys.argv[3]); print("LOCAL", hit[0])
PY
G=/content/gt/data/hf/MMPTrack/validation/$S; mkdir -p /content/gt
[ -f "$G/ground_truth.json" ] || tar xzf "/content/drive/MyDrive/c2d_results/mmp_cache/${GTCACHE:-mmp_cache.tar.gz}" -C /content/gt --wildcards "*validation/$S/ground_truth.json" "*validation/$S/calibration.json"
(CALIB=$G/calibration.json ZIP=$L SCENES=$S bash /content/colab_clip.sh > /content/clip.log 2>&1
 ffmpeg -y -loglevel error -i /content/clips/$S.mp4 -vf hqdn3d=3:3:6:6 -c:v libx264 -preset medium -crf 35 -g 20 -pix_fmt yuv420p -movflags +faststart /content/clips/${S}_cameras.mp4
 echo CLIP_READY) & C=$!
ZIP=$L SCENE=$S bash /content/colab_people_t4.sh
wait $C; echo ALL DONE
