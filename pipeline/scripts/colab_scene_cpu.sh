# One MMPTrack validation retail scene from the Drive caches (CPU), run on a Colab VM via the colab CLI.
# Usage on the VM (other environments: set CACHE2, SEGD, RFD, SPLIT=validation): SCENE=retail_0 bash /content/colab_scene_cpu.sh   (needs /content/src_cli.tar.gz and the Drive mount)
set -x
D=/content/drive/MyDrive; R=$D/c2d_results; B=$R/mmp_cache; OUT=/content/out_scene
mkdir -p /content/c2d $OUT && cd /content/c2d && rm -rf src && tar xzf /content/src_cli.tar.gz
export PYTHONPATH=/content/c2d/src
tar xzf $B/mmp_cache.tar.gz
tar xzf $B/bev_tri.tar.gz
[ -n "$CACHE2" ] && tar xzf $B/$CACHE2     # extra cache for other environments, e.g. CACHE2=mmp_cache_cafe.tar.gz SEGD=data/output/seg_cafe RFD=data/output/refine_cafe
S=${SCENE:-retail_0}; SEG=${SEGD:-data/output/seg_mmp2}; RF=${RFD:-data/output/refine_mmp2}; BV=data/output/bev_tri; BD=$BV/$S; C=data/hf/MMPTrack/validation/$S/calibration.json
[ -f $BD/tri_points.npz ] || python -m camera2d.shelf_points --calib $C --refine $RF --seg $SEG --scene $S --out $BV > /content/sp_$S.log 2>&1 || echo SPFAIL
[ -f $BD/bev.npz ] || python -m camera2d.homography --seg $SEG --scene $S --calib $RF/$S/calibration_refined.json --out $BV --max-range 12 --hull-max-free 1 --hull-min-angle 45 > /content/h_$S.log 2>&1 || echo BEVFAIL
timeout 900 python -m camera2d.furniture --seg $SEG --scene $S --calib $RF/$S/calibration_refined.json --bev $BV --max-range 12 > /content/fu_$S.log 2>&1 || { echo FURNFAIL; tail -3 /content/fu_$S.log; }
timeout 600 python -m camera2d.vectorize_map --bev $BV --scene $S --outline-min-votes 2 --obstacle-source tri --outline-near-fixtures 2.0 --fill-rect --furniture > /content/v_$S.log 2>&1 || { echo VECFAIL; tail -5 /content/v_$S.log; }
python -m camera2d.evaluate_map --scene-dir data/hf/MMPTrack/validation/$S --bev $BD > /content/e_$S.log 2>&1 || echo EVFAIL
timeout 300 python -m camera2d.entrances --scene-dir data/hf/MMPTrack/validation/$S --map $BD/store_map.json > /dev/null 2>&1 || echo ENTFAIL
timeout 300 python -m camera2d.zones --scene-dir data/hf/MMPTrack/validation/$S --map $BD/store_map.json 2>&1 | grep ZONES || echo ZONEFAIL
for f in store_map.png eval_overlay.png store_map.json eval.json furniture.json; do cp $BD/$f $OUT/${S}_$f; done
echo SCENE_DONE
