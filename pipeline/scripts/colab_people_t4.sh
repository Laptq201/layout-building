#!/usr/bin/env bash
# Person detection + re-ID (GPU) and floor tracks (CPU) for one MMPTrack validation scene, on a Colab T4 with Drive mounted.
# Needs /content/src_cli.tar.gz (tar czf src_cli.tar.gz src). No token: RT-DETR v2 (Apache 2.0) and OSNet-AIN (MIT) are open.
#   cafe_shop_*: GTCACHE=mmp_cache_cafe.tar.gz (which cache holds the labels and the calibration)
#   SCENE=retail_0 STRIDE=3 bash colab_people_t4.sh   -> /content/out_people/${SCENE}_{dets.npz,reid.npz,tracks.json} + a copy on Drive
set -euo pipefail
S=${SCENE:-retail_0}; STRIDE=${STRIDE:-3}
D=/content/drive/MyDrive; OUT=/content/out_people; GT=/content/gt/data/hf/MMPTrack/validation/$S; W=/content/osnet
ZIP=${ZIP:-$D/datasets/MMPTracking/MMPTracking_validation.zip}    # a local copy holding the same member is much faster
mkdir -p "$OUT" "$W" /content/c2d /content/gt "$D/c2d_results/people"
tar xzf /content/src_cli.tar.gz -C /content/c2d
[ -f "$GT/ground_truth.json" ] || tar xzf "$D/c2d_results/mmp_cache/${GTCACHE:-mmp_cache.tar.gz}" -C /content/gt --wildcards "*validation/$S/ground_truth.json" "*validation/$S/calibration.json"
python3 -c "import transformers, scipy" || pip install -q transformers scipy
PTH=osnet_ain_x1_0_msmt17_256x128_amsgrad_ep50_lr0.0015_coslr_b64_fb10_softmax_labsmth_flip_jitter.pth
[ -s "$W/osnet_ain.pth" ] || curl -sfL -o "$W/osnet_ain.pth" "https://huggingface.co/kaiyangzhou/osnet/resolve/main/$PTH"
[ -s "$W/osnet_ain.py" ] || curl -sfL -o "$W/osnet_ain.py" https://raw.githubusercontent.com/KaiyangZhou/deep-person-reid/master/torchreid/models/osnet_ain.py
export PYTHONPATH=/content/c2d/src
[ -f "$OUT/${S}_dets.npz" ] || python3 -m camera2d.people_detect --zip "$ZIP" --scene "$S" --stride "$STRIDE" --out "$OUT/${S}_dets.npz"
[ -f "$OUT/${S}_reid.npz" ] || python3 -m camera2d.people_reid --zip "$ZIP" --scene "$S" --dets "$OUT/${S}_dets.npz" --weights "$W/osnet_ain.pth" --arch "$W/osnet_ain.py" --out "$OUT/${S}_reid.npz"
cp "$OUT/${S}_dets.npz" "$OUT/${S}_reid.npz" "$D/c2d_results/people/"
for R in "" "--reid $OUT/${S}_reid.npz"; do
  python3 -m camera2d.people_track --dets "$OUT/${S}_dets.npz" $R --calib "$GT/calibration.json" --gt "$GT/ground_truth.json" --out "$OUT/${S}_tracks.json"
done
echo PEOPLE DONE
