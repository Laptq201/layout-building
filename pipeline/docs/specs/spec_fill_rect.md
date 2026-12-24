# Spec: fill the store rectangle (floor / filled floor / object / wall)

## Why
The rectangle around the main map (spec_rect_outline.md) leaves 18–29 m² of buffer and 2–4 m² of unknown floor.
The user's rule (2026-12-18): let the floor fill every place it can; where it cannot because something stands there,
that place is an object, or a wall when it is at the store's edge. Cells no camera sees become *assumed floor*
(user's choice), drawn apart from seen floor. The heatmap needs a closed map: every cell is floor, object or wall.

## Where
`vectorize(..., fill_rect: bool = False)`, tri branch only (`zoned`), right after the rectangle is built
(`R = rect_outline(...)`, `buffer`, `join`, `rect_outside`). Off by default: stores and tests without the flag are
unchanged. CLI flag `--fill-rect` (and `run_scene(..., fill_rect=False)`) passes it through.

## Inputs (canvas-shaped, same shift as `floor_c`; a missing bev layer counts as zeros)
- `room` (the rectangle), `L["seen"]`, `L["free"]`, `row_end`, `obst_m` (tri shelves), `occl_m`.
- `cover` = `bev["seen"] > 0` (some camera's image covers the cell's ground point).
- `hull` = `bev["hull"] > 0`, `shadow` = `bev["wall_shadow"] > 0`.

## New function `fill_rect(room, seen, free, row_end, obst, occl, cover, hull, shadow, cm, edge_m=0.3,
## open_cm=10, min_m2=0.25, shelf_gap_m=0.3) -> dict`
All masks bool, canvas-shaped. Steps:
1. `floor_known = (seen | free | row_end) & room`.
2. `blocked0 = (hull | shadow) & room & ~floor_known & ~obst & ~occl & cover`, opened by a disk of `open_cm`.
3. Drop the components of `blocked0` that touch `obst` dilated by `shelf_gap_m` (the shelf already explains them:
   its multi-view shadow) and those under `min_m2`. What is left is `objects`.
4. `edge_band` = room minus room eroded by `edge_m`. A component of `objects` that overlaps `edge_band` is a wall
   piece (`walls_fill`), the others are object pieces (`objects_fill`).
5. `filled = room & ~floor_known & ~obst & ~occl & ~objects` (everything else; the floor fills it).
   `filled_cam = filled & cover`, `filled_assumed = filled & ~cover`.
-> `{"objects": objects_fill, "walls": walls_fill, "filled_cam": ..., "filled_assumed": ...}`.
Partition check (assert in a test): `floor_known | obst | occl | objects_fill | walls_fill | filled_cam |
filled_assumed == room`, pairwise disjoint except `obst`/`occl` overlap as today.

## Store (only with fill_rect)
- `"floor_filled"`: `_export(filled_cam)` items with `"inferred": "fill_camera"` plus `_export(filled_assumed)`
  items with `"inferred": "fill_assumed"`; `"floor_filled_m2"`, `"floor_assumed_m2"`.
- `"fill_objects"`: `_export(objects_fill)` items with `"kind": "object"`, then `_export(walls_fill)` with
  `"kind": "wall"`; `counts["fill_objects"]`, `counts["fill_walls"]`.
- `buffer_zones` = [], `floor_buffer_m2` = 0, `counts["buffer_zones"]` = 0; `floor_unknown` = [],
  `floor_unknown_m2` = 0 (the rectangle has no unknown floor left). `main_map` is kept as it is (entrances anchor
  on it). `outside_zones` unchanged.

## Render
- `fill_camera`: pale green (200, 235, 200) BGR-ish like seen floor but lighter, no hatch.
- `fill_assumed`: very light beige (225, 240, 245) with sparse hatch (200, 215, 225); legend
  "assumed floor (no camera)".
- `fill_objects` kind object: obstacle blue fill at lower saturation (225, 200, 170) with a thin outline; legend
  "object (multi-view, no shelf points)". kind wall: dark grey fill (90, 90, 90); legend "wall (multi-view at edge)".
- Legend rows only when the keys are present; stores without them render byte-identically.

## Tests (tests/test_vectorize.py)
1. `fill_rect` unit test on a hand-made 100×100 canvas: room all True; seen floor left half; a hull blob in the
   middle-right (not touching the edge, ≥ 0.25 m²) → object; a hull blob touching the right edge → wall; a hull blob
   next to an `obst` box → dropped; an uncovered corner → filled_assumed; the rest → filled_cam; partition check.
2. `vectorize(_align_bev(corner_unseen=True), obstacle_source="tri", fill_rect=True)`: `floor_buffer_m2 == 0`,
   `floor_unknown_m2 == 0`, `floor_assumed_m2 > 0` (the unseen corner; give the synthetic bev a `seen` layer that is
   0 in that corner and 1 elsewhere), `problems == []`, and render works.
3. Same bev with `fill_rect=False` gives the same store as before (buffer > 0).
