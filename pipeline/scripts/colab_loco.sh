# Leave-one-camera-out on one MMPTrack validation scene, from the Drive caches (CPU), on a Colab VM via the colab CLI.
# Usage on the VM: SCENE=retail_0 bash /content/colab_loco.sh   (needs /content/src_cli.tar.gz and the Drive mount)
# Variants: "none" (baseline through the same code path) and each camera dropped in turn. For a variant the segmentation
# dir, the calibration and matches.npz lose that camera, the refinement is solved again from the remaining pairs, then
# homography, furniture, shelf_points, vectorize_map and evaluate_map run unchanged (retail parameters).
# Output: /content/loco/<variant>/{store_map.json,eval.json}. Prints LOCODONE.
set -x
B=/content/drive/MyDrive/c2d_results/mmp_cache
mkdir -p /content/c2d /content/loco && cd /content/c2d && rm -rf src && tar xzf /content/src_cli.tar.gz
export PYTHONPATH=/content/c2d/src
tar xzf $B/mmp_cache.tar.gz
S=${SCENE:-retail_0}
CAL=data/hf/MMPTrack/validation/$S/calibration.json
CAMS=$(ls data/output/seg_mmp2/${S}_Camera_*_seg.npz | grep -oE 'Camera_[0-9]+')
for V in none $CAMS; do
  T=$V; SEG=data/output/seg_loco_$T; RF=data/output/refine_loco_$T; BV=data/output/bev_loco_$T; BD=$BV/$S
  rm -rf $SEG $RF $BV; mkdir -p $SEG $RF/$S $BV /content/loco/$T
  V=$V S=$S SEG=$SEG RF=$RF CAL=$CAL python - <<'P'
import json, os, shutil, numpy as np
from pathlib import Path
v, s, seg, rf, cal = os.environ["V"], os.environ["S"], Path(os.environ["SEG"]), Path(os.environ["RF"]), Path(os.environ["CAL"])
for f in Path("data/output/seg_mmp2").glob(f"{s}_Camera_*_seg.npz"):
    if v == "none" or v not in f.name:
        shutil.copy(f, seg / f.name)
d = json.loads(cal.read_text())
sensors = d["sensors"] if isinstance(d, dict) else d
keep = [x for x in sensors if x.get("id") != v]
out = {**d, "sensors": keep} if isinstance(d, dict) else keep
Path(rf / "calibration_reduced.json").write_text(json.dumps(out))
src = Path("data/output/refine_mmp2") / s
m = np.load(src / "matches.npz")
np.savez_compressed(rf / s / "matches.npz", **{k: m[k] for k in m.files if v not in k.split("&")})
info = json.loads((src / "matches_info.json").read_text())
(rf / s / "matches_info.json").write_text(json.dumps([i for i in info if v not in i["cams"]]))
P
  RC=$RF/calibration_reduced.json
  python -m camera2d.refine_homography --calib $RC --seg $SEG --raw data/raw --out $RF --scene $S --model homography > /content/loco/$T/refine.log 2>&1 || echo REFFAIL_$T
  python -m camera2d.shelf_points --calib $RC --refine $RF --seg $SEG --scene $S --out $BV > /content/loco/$T/sp.log 2>&1 || echo SPFAIL_$T
  python -m camera2d.homography --seg $SEG --scene $S --calib $RF/$S/calibration_refined.json --out $BV --max-range 12 --hull-max-free 1 --hull-min-angle 45 > /content/loco/$T/h.log 2>&1 || echo BEVFAIL_$T
  timeout 900 python -m camera2d.furniture --seg $SEG --scene $S --calib $RF/$S/calibration_refined.json --bev $BV --max-range 12 > /content/loco/$T/fu.log 2>&1 || echo FURNFAIL_$T
  timeout 600 python -m camera2d.vectorize_map --bev $BV --scene $S --outline-min-votes 2 --obstacle-source tri --outline-near-fixtures 2.0 --fill-rect --furniture > /content/loco/$T/v.log 2>&1 || echo VECFAIL_$T
  python -m camera2d.evaluate_map --scene-dir data/hf/MMPTrack/validation/$S --bev $BD > /content/loco/$T/e.log 2>&1 || echo EVFAIL_$T
  cp $BD/store_map.json $BD/eval.json /content/loco/$T/ 2>/dev/null || echo NOOUT_$T
  echo VARIANT_DONE_$T
done
# cached full-camera map as a second reference
mkdir -p /content/loco/cached && tar xzf $B/bev_tri.tar.gz && cp data/output/bev_tri/$S/store_map.json /content/loco/cached/ 2>/dev/null; cp data/output/bev_tri/$S/eval.json /content/loco/cached/ 2>/dev/null
python -m camera2d.loco --base /content/loco/none/store_map.json $(for d in /content/loco/*/; do t=$(basename $d); [ $t = none ] || [ ! -f $d/store_map.json ] || echo --variant $t=$d/store_map.json; done) --out /content/loco/report > /content/loco/report.txt 2>&1
echo LOCODONE
