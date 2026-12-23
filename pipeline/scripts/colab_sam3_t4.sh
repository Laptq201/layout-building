# SAM 3 segmentation of one validation scene on a Colab T4, loaded offline from the Drive copy (no HF token).
# Run on the VM:  SCENE=retail_0 nohup bash /content/colab_sam3_t4.sh > /content/segrun.log 2>&1 &
# Needs: /content/src_cli.tar.gz, Drive mounted, `pip install -q -U transformers accelerate` done once on the VM.
# Prints IOU per class against the cached seg_mmp2 when that cache has the scene, then SEGDONE.
set -x
S=${SCENE:-retail_0}
B=/content/drive/MyDrive/c2d_results/mmp_cache
mkdir -p /content/c2d && cd /content/c2d && rm -rf src && tar xzf /content/src_cli.tar.gz
tar xzf $B/mmp_cache.tar.gz data/raw/$S data/output/seg_mmp2 data/output/refine_mmp2 data/hf/MMPTrack/validation/$S
export PYTHONPATH=/content/c2d/src C2D_SAM3=/content/drive/MyDrive/c2d_results/hf_weights/sam3 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
unset HF_TOKEN
python -m camera2d.segmentation data/raw/$S/Camera_*_bg.png --out data/output/seg_new > /content/seg.log 2>&1 || echo SEGFAIL
python - <<'P'
import numpy as np, glob, os, json
res = {}
for f in sorted(glob.glob("data/output/seg_new/*_seg.npz")):
    g = f.replace("seg_new", "seg_mmp2")
    if not os.path.exists(g): res[os.path.basename(f)] = "no ref"; continue
    a, b = np.load(f, allow_pickle=True), np.load(g, allow_pickle=True)
    res[os.path.basename(f)] = {k: round(float((a[k] & b[k]).sum() / max((a[k] | b[k]).sum(), 1)), 3)
                                for k in a.files if k in b.files and a[k].dtype == bool and a[k].shape == b[k].shape}
print("IOU", json.dumps(res))
P
echo SEGDONE
