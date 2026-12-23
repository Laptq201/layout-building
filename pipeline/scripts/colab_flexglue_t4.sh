# FlexGlue floor-homography refinement of one validation scene on a Colab T4 (no HF token needed).
# Run on the VM:  SCENE=retail_0 nohup bash /content/colab_flexglue_t4.sh > /content/fgrun.log 2>&1 &
# Needs: /content/src_cli.tar.gz and Drive mounted. Uses the cached seg_mmp2 masks; compares the refined calibration
# with the cached refine_mmp2 when it has the scene (max abs difference), then FGDONE.
set -x
S=${SCENE:-retail_0}
B=/content/drive/MyDrive/c2d_results/mmp_cache
pip install -q git+https://github.com/cvg/LightGlue.git git+https://github.com/cvg/FlexGlue.git 2>&1 | tail -2
mkdir -p /content/c2d && cd /content/c2d && rm -rf src && tar xzf /content/src_cli.tar.gz
tar xzf $B/mmp_cache.tar.gz data/raw/$S data/output/seg_mmp2 data/output/refine_mmp2 data/hf/MMPTrack/validation/$S
export PYTHONPATH=/content/c2d/src
unset HF_TOKEN
python -m camera2d.refine_homography --calib data/hf/MMPTrack/validation/$S/calibration.json --seg data/output/seg_mmp2 --scene $S --model homography --out data/output/refine_new --rematch > /content/fg.log 2>&1 || echo REFFAIL
tail -5 /content/fg.log | cut -c1-300
SCENE=$S python - <<'P'
import json, os, numpy as np
S = os.environ["SCENE"]
def leaves(x, p=""):
    if isinstance(x, dict):
        for k, v in x.items(): yield from leaves(v, p + "/" + str(k))
    elif isinstance(x, list):
        try: yield p, np.array(x, dtype=float)
        except Exception:
            for i, v in enumerate(x): yield from leaves(v, p + f"[{i}]")
    elif isinstance(x, (int, float)): yield p, np.array(float(x))
fa = f"data/output/refine_new/{S}/calibration_refined.json"; fb = f"data/output/refine_mmp2/{S}/calibration_refined.json"
if os.path.exists(fa) and os.path.exists(fb):
    a, b = dict(leaves(json.load(open(fa)))), dict(leaves(json.load(open(fb))))
    d = [float(np.abs(a[k] - b[k]).max()) for k in a if k in b and a[k].shape == b[k].shape]
    print("COMPARE leaves", len(d), "max abs diff", max(d) if d else None)
P
echo FGDONE
