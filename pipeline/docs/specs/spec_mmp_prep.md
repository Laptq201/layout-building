# Spec: MMPTrack adapter (`camera2d.mmp_prep`) + map-less evaluation

Goal: run the existing pipeline (segmentation → refine_homography → homography → vectorize_map →
evaluate_map) on the user's own data, MMPTrack (Microsoft Multi-camera Multiple People Tracking),
starting with the `retail` scenes. Everything runs on Colab, reading from the Drive copy; nothing is
downloaded to the local machine.

## Input layout (verified on Colab, MMPTracking_validation.zip, 51 GB)

```
validation/calibrations/<env>/calibrations.json        env ∈ retail, lobby, office, cafe_shop, industry_safety
validation/images/64pm/<scene>.zip                     scene = retail_0 … retail_7, lobby_0 …
validation/labels/64pm/<scene>.zip
validation/topdown_labels/64pm/<scene>.zip
```
(training zip: same with `train/`; the split folder name is the first path part.)

* inner images zip: `<scene>/rgb_<frame:05d>_<cam>.jpg`, 640×360, cams 1..6, ~5 300 frames.
* inner labels zip: `<scene>/rgb_<frame:05d>_<cam>.json` = `{"<person id>": [x1, y1, x2, y2], ...}` image
  pixels, boxes may stick out of the image (negative / > size).
* inner topdown zip: `<scene>/topdown_<frame:05d>.csv`, lines `id, x, y, z` (e.g. `8, 213.00, 77.00, 993.33`).
  Units/frame of x, y are NOT documented here: fit them (see C).
* calibrations.json: `{"Cameras": [{"CameraId": 3, "ExtrinsicParameters": {"Rotation": [9 floats, row-major],
  "Translation": [3 floats, mm]}, "IntrinsicParameters": {"Fx", "Fy", "Cx", "Cy"}}, ...]}`.
  Translation z ≈ 2 500 mm for every camera, so it is probably the camera centre, but the convention
  must be detected, not assumed (see B).

Nested zips: the outer zip is on Drive (FUSE). If the inner member is STORED, open it with
`zipfile.ZipFile(outer.open(member))`; otherwise extract the inner zip to a temp dir (`--tmp`,
default `/content/mmp_tmp`) first and delete it at the end.

## New module `src/camera2d/mmp_prep.py`

CLI:
```
python -m camera2d.mmp_prep --zip <outer.zip> --scene retail_0 [--frames 80] [--out-root data] [--tmp DIR]
```
Writes (scene name is used unchanged as the folder name everywhere, downstream takes the scene from
`calibration.json`'s parent folder):
* `data/hf/MMPTrack/<split>/<scene>/calibration.json`: NVIDIA format that `calibration.load_calibration`
  already reads: `{"sensors": [{"type": "camera", "id": "Camera_000<k>", "intrinsicMatrix": K,
  "extrinsicMatrix": [R|t] world→camera in **metres**, "cameraMatrix": K[R|t],
  "attributes": [{"name": "frameWidth", "value": "640"}, {"name": "frameHeight", "value": "360"}]}]}`.
  Width/height from the first image of that camera.
* `data/hf/MMPTrack/<split>/<scene>/ground_truth.json`: `{"<frame>": [{"object id": id,
  "3d location": [x, y, 0], "3d bounding box scale": [0.5, 0.5, 1.7]}]}` in world metres, from topdown
  labels mapped with the fitted transform (C). Same shape as NVIDIA's, so `evaluate_map.walked_mask` works.
* `data/raw/<scene>/Camera_000<k>_bg.png` (median background) and `_frame.png` (one raw frame).
* `data/hf/MMPTrack/<split>/<scene>/mmp_check.json`: the diagnostics below.

### A. Backgrounds
`--frames` evenly spaced frames per camera; mask every label box (pad 10 px, clipped to the image) and
use `data_prep.median_background(frames, masks)` (reuse, do not copy).

### B. Calibration convention (detect, then check)
Candidates for (R, T) → world→camera [R_wc | t_wc] in metres (T/1000):
1. x_c = R X + T 2. x_c = R (X − T) 3. x_c = Rᵀ (X − T) 4. x_c = Rᵀ X + T.
Score each:
* hard filter: camera centre z > 0.5 m for all cameras, and the image centre pixel's ray hits Z = 0 in
  front of the camera;
* multi-view spread: over ≥ 200 sampled frames, for every person id seen by ≥ 2 cameras with a box
  whose bottom is inside the image (y2 ≤ H − 3, x1 ≥ 2, x2 ≤ W − 3), back-project the bottom-centre to
  Z = 0 per camera; spread = distance of each projection to the per-id median. Score = median spread.
Pick the lowest score among candidates passing the filter. Record all scores. If the best median
spread > 0.5 m, still write the files but put `"calibration_ok": false` in mmp_check.json and print a
loud warning. (Expect the true convention to give roughly 0.1–0.3 m: feet are not exactly at the box
bottom.)
Also try Z-up flips only if no candidate passes the filter (some datasets use Z down): then also test
with world z negated, and record which.

### C. Topdown → world
For the same frames, pair each id's multi-view median floor point (from B, only ids seen by ≥ 2 cams)
with its topdown (x, y). Fit a 2D similarity (scale, rotation, translation; allow a reflection: try
both, keep the lower residual) with RANSAC + least squares. Record scale (world m per topdown unit),
reflection, median residual (m) and inlier count. Use it to write ground_truth.json. If the median
residual > 0.4 m, set `"topdown_ok": false`.

mmp_check.json also holds: chosen convention, per-candidate scores, camera centres (m), number of
pairs used, image size, frames used.

## `evaluate_map.py`: scenes without map.png
Today `run()` exits when map.png is missing. New behaviour: if map.png is missing **and**
ground_truth.json exists, evaluate walkways only:
* MapFrame with s = 50 px/m; tx, ty and height chosen so all ground-truth points and the store
  outline fit with 1 m margin (y flipped as now);
* map_img = uniform dark grey canvas (40, 40, 40);
* metrics: outline_m2 and `walkways` exactly as now; skip room_interior, walls, perimeter and
  registration (keys absent, add `"map": false`);
* overlay: same draw_overlay without the interior edge / gaps.
Scenes with map.png must give byte-identical eval.json to before (test it on a synthetic scene).

## Constraints
* Only `src/camera2d/mmp_prep.py` (new), `src/camera2d/evaluate_map.py`, `tests/test_mmp_prep.py`
  (new), `tests/test_evaluate_map.py` (create if missing) may change.
* No network, no dataset download in tests; tests build tiny synthetic zips (nested, both STORED and
  DEFLATED inner) with known cameras (convention 2), synthetic people moving on the floor, labels made
  by projecting a 0.5×0.5×1.7 m box, and topdown labels = world·k + offset with a reflection.
* numpy / opencv / stdlib only (+ existing project modules).

## Acceptance
* Synthetic test: detected convention = 2; median spread < 0.05 m; topdown fit residual < 0.05 m,
  reflection detected; written calibration.json loads with `load_calibration` and projects a known
  world point to within 0.5 px of the synthetic camera; background has no person pixels (people are
  drawn as a solid colour on a textured floor).
* Synthetic test with convention 1 data also picks 1.
* evaluate_map: map-less scene gives walkways metrics + overlay; map scene unchanged.
* `python3 -m pytest -q` all green.
