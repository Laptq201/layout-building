# Spec: furniture footprints by plane sweep (`camera2d/furniture.py`)

## Why
The tri branch finds shelf rows from triangulated points on tall planar fronts. In rooms with free-standing
furniture (MMPTrack second_room: round tables, boxes, a cart) it finds only 1–3 small boxes. The SAM masks of
the furniture already exist per camera (`*_seg.npz`, classes `furniture` = table/desk/shopping cart,
`goods`, `cabinet`). A table top is a horizontal surface at some height h: projected onto the plane Z = h,
every camera's mask lands on the same footprint, while at other heights the projections spread apart. So
the footprint is the multi-view intersection of the masks on a horizontal plane, swept over heights.

## Module `src/camera2d/furniture.py`

Constants:
```
FURN_CLASSES = ("furniture", "goods", "cabinet", "chair")  # npz keys used when present (not "shelf": tri)
FURN_Z = (0.3, 0.45, 0.6, 0.75, 0.9, 1.05)                  # sweep heights (m)
FURN_DILATE_PX = 3      # mask tolerance (image px)
FURN_MIN_VOTES = 2      # supporting cameras per cell
FURN_MIN_RATIO = 0.6    # supporting / cameras whose image holds the point
FURN_MIN_DEG = 30.0     # two supporting cameras with bearings this far apart (diverse_support), 0 = off
FURN_FREE_VOTES = 2     # cells seen as floor by >= this many cameras are free (bev floor_votes)
FURN_OPEN_CM = 5
FURN_MIN_M2 = 0.15
FURN_Z_TOL = 0.05       # z choice: highest z whose mean ratio is within this of the best
FURN_CIRCLE_FILL = 0.75 # area / enclosing-circle area >= this and rect aspect <= 1.3 -> circle
FURN_CM = 2.0           # sweep grid resolution (cm/px), never finer than the bev's
```

1. `sweep(cams, masks, grid, max_range, z_levels=FURN_Z, dilate_px=..., min_votes=..., min_ratio=..., min_deg=...)`
   - `masks`: cam id -> bool image mask (union of the FURN_CLASSES present).
   - Per z and camera, reuse `homography.height_homography`, `_warp_h`, `_ahead` (as in `hull_support`):
     `inside_z` = point (X, Y, z) ahead of the camera and inside the image, and the floor point (X, Y, 0)
     within max_range of the camera centre (2D); `on_z` = inside_z and the dilated mask at its pixel.
   - `votes[z] = sum(on_z)`, `n_in[z] = sum(inside_z)`;
     `occ[z] = (votes >= min_votes) & (votes >= ceil(min_ratio * n_in))`, and with min_deg > 0 also
     `diverse_support([on_z per cam], cams, grid, min_deg)`.
   - Returns `occ` (Z, h, w) bool and `ratio` (Z, h, w) float32 = votes / max(n_in, 1).
   - Vectorised (warps, no per-cell Python loops); row chunks only where homography.py already uses them.

2. `footprints(occ, ratio, free, grid, z_levels, ...)` -> list of items:
   - `free` (h, w) bool on the sweep grid. `union = any(occ, axis=0) & ~free`, opened by FURN_OPEN_CM,
     components with area >= FURN_MIN_M2.
   - Per component: mean ratio over the component for every z; `z* =` highest z whose mean is within
     FURN_Z_TOL of the best. Footprint = `occ[z*] & component & ~free`, opened again, largest piece kept;
     dropped if < FURN_MIN_M2.
   - Shape: `cv2.minAreaRect` (size, angle) and `cv2.minEnclosingCircle`. Circle when
     `area / (pi r_enc^2) >= FURN_CIRCLE_FILL` and rect aspect <= 1.3; then radius = sqrt(area / pi), centre =
     component centroid, polygon = 24-gon. Otherwise the rotated rectangle.
   - Item (world metres, y up, via `grid.to_world`): `{"id", "shape": "circle"|"rect", "center": [x, y],
     "radius_m"` (circle) or `"size_m": [l, w], "angle_deg"` (rect), `"polygon": [[x, y], ...], "z_m",
     "area_m2", "mean_ratio"}` (floats rounded to 3 decimals).

3. `run(seg_dir, calib, bev_dir, scene, max_range=12.0, cm=FURN_CM)`:
   - Loads calibration (`load_calibration`), `<seg_dir>/<scene>_Camera_*_seg.npz` (mask = OR of FURN_CLASSES
     keys present; a camera with none of them gets an all-False mask but still counts in n_in), and
     `<bev_dir>/<scene>/bev.npz`.
   - Sweep grid = the bev extent (`x0`, `y1`, `cm_per_px`, `floor_votes.shape`) at `max(cm, bev cm)`;
     `free` = bev `floor_votes >= FURN_FREE_VOTES` resampled to the sweep grid (nearest).
   - Writes `<bev_dir>/<scene>/furniture.json` (`{"scene", "params", "items"}`) and `furniture.png`
     (union occ grey, footprints coloured, ids), prints one line per item. Returns the dict.
   - CLI: `python -m camera2d.furniture --seg --calib --bev --scene [--max-range] [--cm]`.

## Vectorize integration (`vectorize_map.py`)
- `vectorize(..., furniture: list[dict] | None = None)`, tri branch only: after the `shelf_back_walls` block
  and before `obst_m` is built, each item becomes an obstacle dict
  `{"kind": "obstacle", "source": "furniture", "corners_px", "size_px", "polygon_px", "area_px",
  "contact_clusters": 0, "shape", "z_m"}` (+ `"radius_m"` for circles) with `polygon_px = _world_px(...)` of
  the item polygon, `corners_px`/`size_px` from `cv2.minAreaRect` of polygon_px.
  - Skipped when its centroid is outside `room` (canvas coordinates, shifted by ox, oy) or when more than
    50 % of its area is covered by an existing obstacle (`_poly_frac` against the filled existing obstacles).
  - No tidy / axisify / merge / align for furniture (round tables stay round).
- Export: `"shape"`, `"z_m"`, `"radius_m"` passed through to the store obstacles when present.
  `counts["furniture"]` = number added.
- `run_scene(..., furniture=False)`: reads `<scene_dir>/furniture.json` items; missing file with the flag ->
  FileNotFoundError naming `camera2d.furniture`. CLI `--furniture`.
- Without the flag nothing changes.

## Tests (`tests/test_furniture.py`, synthetic, CPU, fast)
Use `look_cam` / `ray_cast`-style helpers as in `tests/test_hull.py` (copy them; do not import tests).
- 4 cameras at ~3 m height around a round-ish table: a box top 1.0 × 1.0 m (or a disc) at z 0.70–0.75 m
  centred at the origin; masks by ray casting. `sweep` + `footprints` give one item, `z_m` in {0.6, 0.75, 0.9},
  centre within 0.1 m of the origin, area within 30 % of 1.0 m².
- A disc table (radius 0.5) gives `shape == "circle"`; a 1.6 × 0.6 m box gives `"rect"` with size within 0.15 m.
- Cells marked free are removed: free over the whole table -> no items.
- Only one camera sees the table -> no items (min votes).
- Vectorize: an existing tri test bev with `furniture=[one rect item inside the room]` adds one obstacle with
  source "furniture"; `furniture=None` leaves the store unchanged.

## Revision 2 (after second room run furn1)
1. Shape from the convex hull. In `_shape_item`, the circle test and the fit use the convex hull of the footprint
   pixels (`cv2.convexHull`): `fill = hull_area / (pi r_enc^2)`, aspect from `cv2.minAreaRect` of the hull.
   Circle: centre = hull centroid (`cv2.moments`), radius = sqrt(hull_area / pi). Rect: minAreaRect of the hull.
   `area_m2` stays the footprint pixel area. Reason: real footprints are ragged (chairs and people cut into
   them), so a round 1 m table failed the 0.75 fill test on the raw pixels.
2. Furniture just outside the traced outline. `_furniture_obstacles` keeps an item when its centroid is inside
   the traced outline or within `FURN_NEAR_M = 1.0` m of it (`cv2.pointPolygonTest` against the outline polygons
   in map px, signed distance >= -FURN_NEAR_M * px_per_m). After adding, the canvas (ox, oy, H, W), room and
   seen_c are rebuilt when a furniture polygon reaches outside the current canvas (as after shelf_back_walls).
   In the zoned branch the rectangle is fitted to `main | furniture mask` (furniture polygons filled on the canvas),
   so the store rectangle grows to hold boxes against a wall; main itself is unchanged.

## Ghost check (see_through, 2026-12-21)
After classify_items, every item's top (polygon at z_m) is projected into each camera that holds >= FURN_SEE_MIN_PX = 200 px and
>= half of it; `floor_through[cam]` = share of those pixels in the camera's "floor" mask (seg npz key "floor").
An item with max share >= FURN_SEE_THROUGH = 0.7 is dropped (written under "ghosts" in furniture.json); the remaining items
are renumbered. A real top hides the floor behind it from every camera; a sweep ghost (masks of different things meeting at one
height) leaves a camera looking at floor.
