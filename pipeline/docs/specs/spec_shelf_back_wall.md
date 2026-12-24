# Spec: shelves against a wall (`shelf_back`)

Why (user, on MMPTrack retail_0): obstacle 1 is a shelf row standing against the wall. Behind it there is no
free space, only a wall. The map now treats shelf and wall as two separate things: shelf 1 is a thin strip
(only its front face is triangulated), and behind it the outline encloses ~20 m² of "unknown floor" that no
camera sees. Rule: a one-sided shelf with unseen floor behind it backs onto a wall. The outline stops at the
shelf's back, the shelf gets full depth, and that wall stretch is drawn as an ASSUMED wall (dashed), so the
walkway in front is kept as it is.

All work is in the Manhattan frame (angle `a`), in `src/camera2d/vectorize_map.py`.

## 1. Which shelves
Candidates: final obstacles (after `merge_boxes`) with `source == "tri"` and `extruded in ("lo", "hi")`
(a single face extruded to one side; "lo"/"hi" = towards lower/higher coordinate on the short axis `sx`).
For each one take its axis-aligned box in the frame (`rot(polygon_px, a)` min/max; long axis `ax`, short axis
`sx`). The **face line** is the box side opposite to the extrusion side, and the **back line** is
`face + d` on the extrusion side, where `d = store tri d_est` (`tri_info["d_est_m"]`). The shelf box becomes
[face, back] on `sx` (full depth d, not the carved/clipped depth).

## 2. Is there a wall behind it
Behind region R: along `ax` the shelf's extent, along `sx` from the back line outward up to `max_behind_m`
(default 5.0), clipped to the outline (`room` raster). It backs onto a wall if both hold:
* seen floor (`floor_votes >= 1`) covers < `max_seen_frac` (default 0.05) of R ∩ room;
* no other obstacle overlaps R ∩ room by more than 10 % of that obstacle's area.
If R ∩ room is empty (the back line already on the outline) the shelf is still marked wall-backed (no cut).

## 3. Extend the wall line along the axis
Walls are longer than the shelf. Grow the cut along `ax` in 25 cm steps on each end, as long as the new strip
(25 cm along `ax`, same `sx` range as R) satisfies the same two conditions and lies at least half inside the
room. Stop at the first failing step on each end. Cut C = the grown rectangle from the back line outward.

## 4. Cut the outline
Rasterise the outline polygons in the Manhattan frame on 5 cm cells (same helper as `rectify_outline`,
`_raster_cells`, or an equivalent fill of all polygons). Clear the cells of every cut C (only the part beyond
the back line; never clear cells of the shelf box itself or seen floor in front of it). Re-trace with
`_trace_grid` (min piece 1 m², `remove_steps` at 20 cm). New outline edges that lie on a back line (parallel,
within 10 cm, overlapping the cut range) get info `{"push_px": 0.0, "hit": 0.0, "evidence": "shelf_back"}`.
The other edges get the info of the closest parallel old edge (reuse `_rectify_info`-style matching).
Guard: if the cut removes more than 60 % of the outline area, or the re-trace has outline problems
(`_outline_problem_count > 0`), skip that cut and log a warning.

## 5. Pipeline order in `vectorize`
Right after `merge_boxes`, when `obstacle_source == "tri"`:
```python
polys, info, backed = shelf_back_walls(polys, info, obstacles, bev, a, cm, d_est, room, (ox, oy))
```
Then rebuild everything that depends on the outline: the canvas `room` raster, floor layers, the `walls` list
(move the walls loop into a helper `_walls_list(polys, info, ...)` called once before obstacles as now and
again after the cut), `floor_outline_m2`, `outline`. Re-run `tidy`/clipping is NOT needed, but the wall-backed
shelves' polygons are replaced by their full-depth boxes (4 corners) and get `"wall_backed": True`
(add `"wall_backed"` to `TRI_KEYS`).
Wall entries with evidence `"shelf_back"` have `kind = "wall"`, `snapped = False`.
`store["counts"]["assumed_walls"]` = number of those entries.

## 6. Render
`render`: a wall with `evidence == "shelf_back"` is drawn dashed in dark grey (60, 60, 60), thickness 3,
dash 12 px (use `_dashed`). Legend: new row `"wall (assumed: shelf against wall)"` in that style, below the
bracket/bridge row.

## 7. `assert_clean`
No new check needed; obstacle vertices must still be inside the outline (the back line is on the outline:
make sure the full-depth box's back side lies on or inside the cut line, tolerance as now).

## 8. Tests (`tests/test_vectorize.py`)
Synthetic bev in the style of the existing tri tests (`tri_xyz` points; reuse their helpers):
a 10 × 8 m room, seen floor everywhere except a 2 m deep strip along the south wall; one shelf row whose only
triangulated face is its north face 2.4 m from the south wall (so behind the face: d_est and then unseen
floor up to the wall); plus one double-sided island in the middle (gives the pair, so d_est is measured).
1. `test_shelf_back_cuts_unseen_floor_behind_a_one_sided_shelf`: the south row gets `wall_backed` True,
   depth == d_est (±5 cm), the outline area drops by about the unseen strip, there is ≥ 1 wall with
   evidence `"shelf_back"`, `floor_unknown_m2` drops, `store["problems"] == []`.
2. `test_shelf_back_keeps_shelf_with_seen_floor_behind`: same room but floor seen behind the row:
   no `wall_backed`, outline unchanged.
3. `test_shelf_back_ignores_paired_shelves`: the island is never wall-backed.
4. `test_render_draws_assumed_wall_dashed`: render of case 1 runs and the legend has the new row
   (check via a small helper or that render returns an image; keep it light).

## Constraints
- Only `src/camera2d/vectorize_map.py` and `tests/test_vectorize.py` change. numpy + OpenCV only.
- obstacle_source other than "tri": behaviour byte-identical (the walls refactor must not change output).
- Existing tests must pass unchanged.

## Acceptance
`python3 -m pytest -q` passes (186 existing + new).
