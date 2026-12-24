# Spec: clean store map (straight walls, floor layers, tidy obstacles, legend)

Repo `pipeline/`, file src/camera2d/vectorize_map.py (+ tests/test_vectorize.py).
Do not touch other modules. No commit. Full `python3 -m pytest -q` must stay green (currently 118).

## Observed defects (Warehouse_009 output, real data)
1. Walls not straight: in store_map.json, after `close_walls`, edges that should be axis-aligned (Manhattan frame,
   orientation 89.74°) are tilted: 18.8 m bottom wall tilted -1.35° (endpoints y -19.59 vs -20.12, 53 cm apart),
   8.8 m left wall 3.5°, a 5.2 m top wall 2.36°, a 2.3 m edge 6.35°. Cause: `push_walls` accepts edges within
   `max_tilt_deg`=10° and moves shared vertices by a mean, but nothing straightens the edge afterwards; `close_walls`
   keeps per-edge coordinates from endpoints. Ground truth room is a perfect axis-aligned rectangle.
2. Floor display: the map only shows the outline filled grey; the user cannot see which floor was seen by cameras
   and which free floor is only inferred (aisles between racks that no camera saw).
3. Obstacle shapes are ragged (trapezoids, slanted sides) although racks are axis-aligned boxes.
4. No legend: colours are not explained.

## Changes

### A. `straighten_edges(polys, info, a, floor, shadow, cm, max_tilt_deg=10, step_cm=10)` (new, called at the end of the
`push`/`close` branch in `vectorize`, after `close_walls`; also when close=False)
For every polygon in the Manhattan frame (use `rot`), for each edge whose tilt from its axis is ≤ max_tilt_deg and
> 0.05° (already-straight edges untouched):
- Constant coordinate c for the edge (ax = coordinate constant along the edge, outward normal sign as in push_walls):
  sample the edge every `step_cm`; at each sample walk outward along the normal up to 3 m (same as push_walls) and
  record the first `shadow` pixel distance → candidate coordinate. Lower bound per sample: the outermost seen-`floor`
  pixel within 50 cm inward/outward of the edge line at that sample (the wall cannot stand on seen floor).
  c = median of shadow candidates if ≥ 30 % of samples hit, clipped to ≥ max(lower bounds) on the outward side;
  otherwise c = the endpoint coordinate that lies farther outward if both endpoints are within the lower bound
  constraint, else the mean of the endpoints.
- Set both endpoints' `ax` coordinate to c, then rebuild the polygon with the existing `_segments`/`_rebuild`
  machinery (or equivalent) so neighbours stay connected with axis-aligned jogs — never introduce diagonals.
- info entries keep evidence; add `"straightened_deg": <old tilt>` for edges changed.
- Return (polys, info). Must be fast (crop like close_walls does; whole call < 5 s on a 3000×3000 grid).

### B. Floor layers in store_map.json
Add to the vectorize output:
- `"floor_seen"`: list of polygons (world metres) of the cleaned seen floor (`floor` from clean_floor), simplified with
  cv2.approxPolyDP at 10 cm, holes ignored, pieces < 0.25 m² dropped.
- `"floor_free_inferred"`: polygons of (outline interior) − (seen floor) − (all obstacle and occluded polygons, dilated
  10 cm); pieces < 0.25 m² dropped; same simplification. These are aisles/floor not seen by any camera but enclosed
  by the room and not claimed by an obstacle. Name says "inferred" on purpose.
- `"floor_free_inferred_m2"` and keep `floor_seen_m2`.

### C. Tidy obstacle polygons
For each obstacle/occluded entry: replace the raster-traced `polygon_px` by a rectilinear polygon in the Manhattan
frame: rasterise the original polygon, then use `rectilinear_outline` on that mask with a 10 cm cell and
`remove_steps` min edge 30 cm. If the result has ≤ 4 vertices or covers ≥ 85 % of its Manhattan box, use the box
(`corners`). Keep the original as `"polygon_raw"`. area_m2 recomputed from the new polygon.

### D. render() with layers and legend
Draw order: white paper + 1 m grid; outline fill very light grey (245); `floor_free_inferred` pale green
(210,240,210 BGR-equivalent of a pale green) with thin diagonal hatch; `floor_seen` green (150,215,150);
occluded: grey hatch (as now); obstacles: blue fill + dark outline + id; walls: by evidence — `base` solid black 4 px,
`bracket`/`bridge` black dashed 4 px, `None` wall kind solid dark grey 3 px; boundary edges thin grey dashed.
Legend box in the top-right corner listing: seen floor, inferred free floor, obstacle, occluded/unknown,
wall (camera saw base), wall (inferred: bracket/bridge), boundary of view. Title line as now + "seen X m² / inferred Y m²".

## Tests (tests/test_vectorize.py)
- Synthetic: square room whose outline edge is tilted 2° with a straight shadow line outside → after straighten_edges
  the edge is exactly axis-aligned (tilt < 0.05°) and at the shadow line ± 1 cell; polygon has no diagonals
  (every edge axis-aligned) and stays closed.
- Edge with no shadow → endpoints set to a common coordinate (axis-aligned), not moved inside seen floor.
- floor_free_inferred is empty when the whole room is seen; equals the unseen aisle (± 5 %) in a synthetic room with one
  unseen corridor and no obstacles; never overlaps obstacles.
- Obstacle tidy: a slightly ragged rectangle mask becomes a 4-corner box; an L-shaped mask stays an L (6 vertices).
- render() returns an image; legend present (pixels in the top-right box are not all white).
Report: files changed, test summary, and per test what it covers.

## Revisions after agy review (these OVERRIDE the sections above where they conflict)
A. straighten_edges
- Compute every eligible edge's c from the ORIGINAL polygon first, then cluster parallel same-side edges whose c differ
  ≤ 30 cm into one length-weighted c; set all of them, then call `_rebuild` ONCE. Afterwards run `_drop_collinear`
  and `remove_steps(min_edge = 30 cm)` in the Manhattan frame.
- Shadow candidate: scan from 50 cm inward to 3 m outward along the side given by the `_segments` normal (`sgn`), take
  the first run of ≥ 3 consecutive shadow samples; c = 20th percentile (pct=20, like push_walls) over samples, only if
  ≥ 30 % of samples hit AND the edge has ≥ 5 samples (L ≥ 50 cm).
- Lower bound: 95th percentile of per-sample outermost seen-floor coordinate, window max(50 cm, |Δendpoints| + 20 cm),
  needs ≥ 3 samples. If lower bound exceeds the shadow c by > 50 cm → conflict: keep edge unchanged, info
  `straighten_rejected = "conflict"`.
- No shadow (or short edge): c = max(lower_bound, mean of endpoints) on the outward side (never the farther endpoint).
- Post-check per polygon: simple (no self-intersection), no seen floor cut (< 0.5 % of edge band), area change per edge
  ≤ L × 50 cm. On failure revert that edge to its original c (`straighten_rejected = "check"`) and rebuild again.
- Call site: inside the `if push and shadow` branch only. Wall dict copies `straightened_deg`, `straighten_rejected`.
- Tests compare tilt in the Manhattan frame on the raw polygons (not rounded world coords).
B. Floor layers — compute on rasters, AFTER C:
- canvas = BEV grid padded to contain the outline; room = fillPoly(outline).
- `floor_seen` = cleaned seen floor (export with holes: {"exterior", "holes"} via RETR_CCOMP).
- `floor_free_inferred` = (env − floor − dilate(obstacles ∪ occluded, 10 cm)), opened by 30 cm, keep pieces with
  ≥ 50 % of perimeter touching seen floor and ≥ 0.25 m²; each piece gets `adjacent_seen_frac`, `inferred: true`.
- `floor_unknown` = room − floor_seen − floor_free_inferred − obstacles − occluded (the wall band and the rest).
- Export `floor_seen_m2`, `floor_free_inferred_m2`, `floor_unknown_m2`; they plus obstacle+occluded areas sum to the
  outline area (± 2 %) — add a test.
C. Obstacles: remember the crop offset (as `_carve` does at L585); 10 cm cell but skip the 3×3 opening for thin pieces
  (fallback to the raw polygon simplified, not to the box); box rule ≥ 90 % fill; clip to the outline; merge boxes that
  overlap > 50 % of the smaller one. Test L-shape with a ≥ 25 % notch.
D. Render: legend in a side panel to the right (widen canvas), not over the map; dashed-line helper; hatch built once;
  outline fill grey 235, grid 225; use store.get(...) so old store_map.json still renders; legend rows also include
  "wall (contact only)" for walls without evidence and "unknown" (floor_unknown, light grey hatch). Test legend by
  checking a swatch colour inside the side panel.
E. Add `assert_clean(store)` (returns list of problems): outline closed & simple, every outline edge axis-aligned in the
  Manhattan frame (< 0.1°), obstacles inside outline, floor layers not overlapping. vectorize() runs it and stores
  `store["problems"]`; run_scene prints them. Test on synthetic data that it returns [] for a clean result.
