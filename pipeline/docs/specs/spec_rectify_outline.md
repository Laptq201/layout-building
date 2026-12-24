# Spec: final outline clean-up (`rectify_outline`)

Why: on the 8 MMPTrack retail scenes (tri shelves v8) `assert_clean` still reports outline problems in
several scenes: the outline self-intersects, and some edges are tilted 3–10° off the Manhattan frame.
Both come from the wall steps (`push_walls` moves edges independently, so a short unpushed edge between
two pushed ones tilts, and two edges can pass each other; `straighten_edges` reverts a whole polygon when
straightening would add problems). Shelves are already exactly axis-aligned; the outline must be too.

Goal: one last outline step that guarantees, for every outline polygon, `_outline_problem_count(poly, a)
== 0` (simple and exactly axis-aligned in the frame of `a`), changing the outline as little as possible,
and leaving already-clean polygons byte-for-byte unchanged.

## 1. New function in `src/camera2d/vectorize_map.py`

```python
def rectify_outline(polys: list[np.ndarray], info: list[list[dict]] | None, a: float, cm: float,
                    cell_cm: float = 5.0, min_step_cm: float = 20.0, max_tilt_deg: float = 10.0,
                    max_area_change: float = 0.10,
                    ) -> tuple[list[np.ndarray], list[list[dict]] | None]:
```
Place it in the "straight walls (clean outline)" section, after `straighten_edges`. Per polygon `k`:

0. If `_outline_problem_count(polys[k], a) == 0`: keep `polys[k]` (same object) and `info[k]` unchanged.
1. **Snap** (Manhattan frame, `P = rot(poly, a)`): every edge whose tilt from its nearest axis is
   ≤ `max_tilt_deg` becomes exactly axis-aligned. Its constant coordinate is the mean of its two
   endpoints' coordinate on that axis. Consecutive edges snapped to the same axis are first merged into
   one edge (constant coordinate = length-weighted mean of theirs). Each vertex between a horizontal and
   a vertical snapped edge becomes the intersection of their lines. Edges tilted more than
   `max_tilt_deg` are not snapped: keep their endpoints as they were (if an endpoint is shared with a
   snapped edge, project it onto that edge's line along the other axis). Use the original info of each
   edge; a merged edge keeps the info of its longest member (same rule as `_drop_collinear_tracked`).
2. **Union and re-trace**: rasterise the snapped polygon on a grid of `cell_cm` cells in the Manhattan
   frame (the grid must cover the whole polygon plus 2 cells of padding; it must NOT be limited to the
   map image, pushed walls lie outside it). Fill with `cv2.fillPoly`, then fill holes (a self-intersection
   leaves the overlap as a hole), then a 3×3 close. Trace external contours exactly the way
   `rectilinear_outline` does (4× upsampled `findContours`, vertices on cell borders, `remove_steps`
   with `min_step_cm / cell_cm` cells). Refactor: move the tracing tail of `rectilinear_outline`
   (from the occupancy grid `occ` and its `lo` offset to the list of polygons) into a private helper
   `_trace_grid(occ, lo, cell_px, a, min_cells, min_edge_cells)` and call it from both places;
   `rectilinear_outline` must keep exactly its current output (all existing tests must pass).
   Keep pieces of at least 1 m²; if several remain, keep all of them in order of decreasing area
   (the first one replaces polygon k, the others are appended after all input polygons).
3. **Edge info**: every new edge gets a copy of the info of the old (snapped) edge that is parallel
   to it and closest (mean distance from 5 points sampled on the new edge to the old segment), plus
   `"rectified": True`. If no parallel old edge lies within 30 cm, use
   `{"push_px": 0.0, "hit": 0.0, "rectified": True}`. With `info=None` return `None` for info.
4. **Guard**: if the result still has `_outline_problem_count > 0` for any piece, or the total area
   differs from the input polygon's area by more than `max_area_change` (relative; for a
   self-intersecting input use the area of its filled raster, step 2 before tracing), keep the input
   polygon and its info and log a warning `rectify_outline: polygon %d kept (...)`, giving the reason.

## 2. Use it in `vectorize`

Right after the `if push and shadow is not None and shadow.any(): ...` block (so it runs whether or not
the wall steps ran), add:
```python
polys, info = rectify_outline(polys, info, a, cm)
```
Everything after it (walls, room raster, `floor_outline_m2`, `outline`) uses the rectified polygons.
The walls loop must work when `info` is None (it already does) and when an edge info has no "support"
key (it already uses `.get`).

## 3. Tests (`tests/test_vectorize.py`)

Use `cm = 2.0` (cm per map px) and work in map px; polygons as float arrays.
1. `test_rectify_keeps_a_clean_polygon`: an axis-aligned rectangle with `a = 0` and with `a = 0.3`
   (rotated by `rot(..., -a)`): output polygon `is` the input object, info list unchanged.
2. `test_rectify_snaps_a_tilted_edge`: a 300×200 px rectangle with one long edge tilted 4°; output has
   4 vertices, `_outline_problem_count == 0`, area within 3 % of the input area. Repeat with `a = 0.3`.
3. `test_rectify_removes_a_self_intersection`: a rectilinear polygon where one edge has been moved past
   another so the boundary crosses itself (e.g. an L-shape whose notch edge is pushed beyond the outer
   edge); output `_is_simple`, `_outline_problem_count == 0`, area ≥ 0.97 × the area of the filled
   raster of the input.
4. `test_rectify_maps_edge_info`: rectangle whose 4 edges carry info `{"tag": i, "push_px": 0.0,
   "hit": 0.0}`, one edge tilted 3°; every output edge has `"rectified": True` and the tag of the input
   edge on the same side.
5. `test_rectify_guard_keeps_the_input_when_area_changes_too_much`: call with `max_area_change=0.0`
   on the tilted rectangle of test 2: output is the input object.
6. In an existing end-to-end synthetic `vectorize` test that uses push / shadow (pick one), assert that
   no entry of `store["problems"]` starts with `"outline"`.

## Constraints
- Only `src/camera2d/vectorize_map.py` and `tests/test_vectorize.py` may change.
- numpy + OpenCV only (no shapely). Keep the existing code style: short docstrings that say why,
  type hints, no new module-level constants needed beyond the defaults above.
- Do not change any other function's behaviour (apart from the `_trace_grid` refactor, which must be
  output-identical).

## Acceptance
`python3 -m pytest -q` passes (180 existing tests + the new ones).
