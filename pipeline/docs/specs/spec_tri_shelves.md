# Spec: shelves from triangulated FlexGlue matches (`obstacle_source="tri"`)

Why: on MMPTrack retail_0 the visual-hull obstacles still invent a large block behind the south
shelf row (two cameras on the same side but far apart pass the angle test), while triangulating the
FlexGlue matches that fall on obstacle masks gives ~9 900 3D points that trace every real shelf face
(central island: both faces; south row: its north face) and nothing in the occluded lab area.
Prototype: one Colab script, numbers above. Make it a pipeline step.

## 1. New module `src/camera2d/shelf_points.py`
CLI:
```
python -m camera2d.shelf_points --calib <scene calibration.json> --refine <refine dir> --seg <seg dir>
        --scene S --out <bev dir>       # writes <bev>/<S>/tri_points.npz and tri_report.json
```
Inputs: `<refine>/<S>/matches.npz` (keys `"<camA>&<camB>"`, arrays (N, 4) = uA vA uB vB pixels, as
written by refine_homography), `<seg>/<S>_<cam>_bg_seg.npz` (`obstacle` mask), the ORIGINAL scene
calibration (`load_calibration`; P = K[R|t], metres, Z up; the refined file only rewrites floor
columns, so its P is not a consistent 3D camera).
Per pair:
* keep matches whose both ends lie on the obstacle mask dilated by 2 px;
* `cv2.triangulatePoints(P_a, P_b, ...)`; keep a point if: in front of both cameras, reprojection
  error ≤ 2 px in both images, 0.05 ≤ Z ≤ 2.6 m, angle between the two rays ≥ 5°.
Output npz: `xyz` (M, 3) float32, `pair` (M,) int16 index into a `pairs` string array.
tri_report.json: per pair on-obstacle and kept counts, total, Z percentiles.

## 2. `vectorize_map.py`: `obstacle_source="tri"`
`vectorize` reads `bev["tri_xyz"]` (run_scene loads `tri_points.npz` from the scene dir when
present and passes `xyz` as `tri_xyz`; missing file + tri → clear error).
Steps, all in the Manhattan frame (angle `a` already computed from the envelope):
1. Points → map pixels → rotate into the frame. Rasterise on a 5 cm grid; a cell is "face" if it has
   ≥ 2 points. Close with a 10 cm square.
2. Faces: connected components after linking cells ≤ 20 cm apart; drop components with < 30 points.
   Each gets its axis-aligned box in the frame (long axis = shelf direction, aspect = long/short).
3. Pairing (double-sided shelves): two elongated components (aspect ≥ 3) with the same long axis,
   overlapping ≥ 50 % of the shorter one along that axis, gap between their facing sides 0.2–1.6 m,
   and < 20 % of the gap band seen as floor (`floor_votes ≥ 1`) → one shelf = union box.
   Thickness sample = outer distance of the pair.
4. `d_est` = median thickness over pairs (fallback 0.6 m if no pair; record which).
5. Unpaired elongated faces: extrude by `d_est` perpendicular to the long axis, towards the side whose
   band of width d_est has LESS seen floor; if both sides have > 50 % seen floor, keep it thin (0.2 m)
   and mark `"extruded": "none"`.
6. Compact components (aspect < 3): their box, each side at least 0.3 m.
7. Overlapping boxes (> 30 % of the smaller) merge into their union box.
8. Each box becomes an obstacle dict like find_obstacles makes (`kind "obstacle"`, `source "tri"`,
   `corners_px`, `polygon_px` = corners, `size_px`, `area_px`, `contact_clusters` counted as now),
   extra keys `"faces": 1|2`, `"thickness_m"`, `"points"`. Then `_carve` with `floor_votes`
   (carve_votes 2: a cell two cameras see as floor is free), then the usual tidy/merge.
9. Occluded items: holes as today, minus any overlapping a tri obstacle by > 50 %.
`outline_near_fixtures_m` with tri: fixtures = tri boxes ∪ obstacle_contact (not the hull).
`store["tri"] = {"d_est_m", "d_source": "pairs"|"default", "pairs": n, "faces": n}`.
CLI `--obstacle-source` gains `tri`.

## 3. Tests
* shelf_points: two synthetic cameras + a textured box; synthetic matches = projections of known 3D
  points on its faces (+ some floor points and 5 % garbage): kept points within 1 cm of truth, floor
  and garbage rejected.
* vectorize tri: synthetic points on both long faces of a 0.6 × 4 m shelf → one obstacle 0.6 × 4 m
  (± 10 cm); a second shelf with only one face seen, floor seen on its front side → extruded by d_est
  away from the floor; scattered noise points (< 30 per cluster) give nothing.
* Defaults unchanged; full `python3 -m pytest -q` green.

## Files
`src/camera2d/shelf_points.py` (new), `src/camera2d/vectorize_map.py`, `tests/test_shelf_points.py`
(new), `tests/test_vectorize.py`.
