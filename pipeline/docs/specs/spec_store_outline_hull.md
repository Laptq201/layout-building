# Spec: open-plan store outline + multi-view obstacle hull + table/cart prompts

Context: MMPTrack `retail_0` (6 cameras around a mock store inside a lab, no walls) gives
(see store_map.png from 2026-12-16):
* the outline balloons into the surrounding lab (102 m² vs ~65 m² seen floor), because `clean_floor`
  takes every floor pixel any camera saw, including far lab floor seen by one camera at a grazing angle;
* shelves at the store's edge are missing: obstacles come only from floor *holes* next to *contact
  edges*, and an edge shelf seen from one side leaves no closed hole;
* the cashier table, desks and parked carts are not obstacles (no prompt for them).

All three fixes are RGB-only and must keep the NVIDIA warehouse path working (defaults unchanged
unless said otherwise).

## 1. Segmentation prompts (`segmentation.py`)
Add a class `furniture` with prompts `["table", "desk", "shopping cart"]`, add it to `OBSTACLE`, and
give it a colour. Nothing else changes.

## 2. Obstacle hull layer (`homography.py`)
Visual-hull carving on the floor grid from the full obstacle masks (the seg npz already stores
`obstacle`; `load_scene` must also load it when present).

For each camera c and each map cell inside `valid_region(c)`:
* project the column points (X, Y, z) for z in `HULL_Z = (0.15, 0.5, 0.9)` m with the full projection
  `P` (not the floor homography; `Camera.P` is K[R|t], world metres, Z up);
* the camera **sees through** the cell if the z = 0 point lands on its (warped) floor mask (this is
  the existing floor vote);
* the camera **supports occupancy** if every column point that falls inside the image lands on the
  obstacle mask dilated by 3 px, and at least the lowest one falls inside the image.
New uint8 layers in bev.npz: `occ_votes` (cameras supporting occupancy), `view_count` (cameras whose
valid region contains the cell; the existing `seen` layer is this, reuse it).
`hull = (occ_votes >= 2) & (floor_votes <= max_free) & (occ_votes >= ceil(0.6 * seen))`, `max_free = 0` by default
(`--hull-max-free`; floor masks bleed a few px into shelf bases, so 1 may be needed on real data).
Note: calibration_refined.json corrects only the floor columns; use its P as is for all heights.
Store `hull` as a uint8 layer too. Do the projection in row chunks as `valid_region` does (memory).
Performance: a 2000×2000 grid with 6 cameras must stay well under a minute on CPU; use the
`warpPerspective` trick per height: for a fixed z the map→image mapping is a homography
`H_z = [P[:,0], P[:,1], P[:,3] + z·P[:,2]]` (since P·(X,Y,z,1) = H_z·(X,Y,1))), so each height is one inverse warp of the obstacle mask plus
an "inside image" warp of a ones-image. No per-cell Python loops.

`render_map` draws hull cells in orange.

## 3. Vectorize (`vectorize_map.py`)
New keyword args on `vectorize` and CLI flags on the module:
* `outline_min_votes: int = 1` (`--outline-min-votes`). The outline envelope is built from
  `floor_votes >= outline_min_votes` united with `hull` (when the layer exists), then the existing
  `clean_floor` morphology. With 1 and no hull this is exactly today's behaviour. The *seen floor*
  layer (`floor`) stays `floor_votes >= 1` (only the envelope changes), clipped to the outline.
  Keep only the largest connected envelope piece plus pieces ≥ 20 % of it.
* `obstacle_source: str = "holes"` (`--obstacle-source holes|hull|both`). `hull`: obstacles are the
  connected components of `hull` after a 10 cm opening, area ≥ 0.2 m², each turned into an obstacle
  dict exactly like `find_obstacles` makes (kind "obstacle", source "hull", corners via
  `manhattan_box`, polygon via `rectilinear_outline` at `cell_cm`, `contact_clusters` = number of
  contact clusters touching it); then the usual `tidy_obstacles` / `merge_boxes`. `both`: union of
  the two lists, dropping a hole-obstacle that overlaps a hull obstacle by > 50 % of its area.
  "Occluded" items stay as today (holes with no contact and no hull).
* When there is no `hull` layer and `obstacle_source != "holes"`, raise a clear error.
* `store_map.json` gets `"params": {"outline_min_votes": .., "obstacle_source": ..}`.

## 4. Tests
* homography: synthetic 3-4 cameras around a box (0.6 × 3 × 1.5 m) on a textured floor, masks
  rendered by projecting the box and the floor exactly: the hull covers ≥ 90 % of the box footprint
  and ≤ 10 % extra area; a cell behind the box seen as floor by another camera is not hull.
* `H_z` warp equals direct projection of (X, Y, z) to < 0.01 px.
* vectorize: `outline_min_votes=2` drops a strip seen by one camera only; default unchanged
  (existing tests); `obstacle_source="hull"` returns one obstacle ≈ the box.
* segmentation: CLASSES/OBSTACLE contain furniture (no model run).
* Full `python3 -m pytest -q` green.

## Files
Only `src/camera2d/segmentation.py`, `src/camera2d/homography.py`, `src/camera2d/vectorize_map.py`,
`tests/test_homography*.py`, `tests/test_vectorize.py`, `tests/test_segmentation*.py` (whichever exist;
create `tests/test_hull.py` for the new hull tests).
