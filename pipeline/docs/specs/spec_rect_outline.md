# Spec: rectangular store outline (`rect_outline`)

Why (user, 2026-12-17): the store is a rectangle (square-ish), but the outline follows camera coverage and has
notches and steps where cameras do not see. With the main map + buffer design, the store becomes the smallest
Manhattan rectangle around the main map; unseen parts inside it are buffer; parts of the old outline outside it
are only noted.

`obstacle_source == "tri"` only (the path that has main/buffer). Other sources byte-identical.
Files: `src/camera2d/vectorize_map.py`, `tests/test_vectorize.py`.

## 1. Function
```python
def rect_outline(main: np.ndarray, room: np.ndarray, walls: list[dict], a: float, cm: float, origin, world,
                 min_seg_m: float = 0.3, tol_m: float = 0.3) -> dict:
```
* `main`, `room`: canvas masks (after `main_and_buffer`). Rectangle = axis-aligned box, in the Manhattan frame
  (angle `a`), of all `main` pixels (pixel corners, not centres). Corners in map px (canvas px − origin).
* Returns `{"poly": (4, 2) map px float, "room": canvas mask of the rectangle, "outside": room & ~rect canvas mask,
  "walls": [...]}`.
* Walls of the rectangle: each of the 4 edges is split by the old walls (`walls`, world metres, entries with
  `kind == "wall"`) that are parallel to it (angle within 5°), within `tol_m` of its line and overlap it: the
  overlapped interval (projection of the old wall onto the edge, clipped to the edge) becomes a wall entry that
  copies the old wall's `kind`, `evidence`, `support`, `shadow_hit`, ... ; the uncovered intervals become
  `{"kind": "boundary", "evidence": "rect"}` entries. Intervals shorter than `min_seg_m` are absorbed into their
  neighbour. Each entry has `p1`, `p2` (world), `length_m`, `polygon: 0`, `zone: "main"`, and the other keys of
  `_walls_list` entries (None when unknown).

## 2. Pipeline (in `vectorize`, tri only, after `main_and_buffer` and the row_end step)
* `R = rect_outline(main, room, walls, a, cm, (ox, oy), world)`.
* `polys = [R["poly"]]`, `room = R["room"]`, `walls = R["walls"]`; buffer = room & ~main (recomputed; buffer
  pieces < 0.25 m² join main as before).
* `floor_outline_m2` = rectangle area. New store keys: `"outside_zones"` (export of `R["outside"]`, items with
  `area_m2`), `"floor_outside_m2"`, `"outline_source": "rect"`. The old traced outline is kept as
  `"outline_traced"` (world polygons) for reference.
* `counts["walls"]` / `["boundary_edges"]` / `["assumed_walls"]` recomputed from the new walls.
* Obstacles are unchanged; if an obstacle sticks out of the rectangle (it cannot: main contains obstacles), the
  normal `assert_clean` catches it.

## 3. Render
If `outside_zones` is present: draw each outside zone as a thin dashed outline in light grey (190, 190, 190) with
the small label "outside (seen edge)" when ≥ 1 m², not filled. Walls with `evidence == "rect"` draw like the
existing boundary (thin dashed grey). Legend row "outside the store rectangle" only when present.
Old stores render byte-identically.

## 4. Tests
1. `test_rect_outline_is_one_rectangle`: a synthetic tri scene whose seen floor has a notch at one corner →
   `store["outline"]` is a single 4-vertex polygon, axis-aligned in the Manhattan frame, area = bbox of the main
   map (± 2 %); the notch is a buffer zone; `problems == []`.
2. `test_rect_outline_keeps_measured_walls`: a scene with a wall (wall_contact) along part of one side → that part
   of the rectangle edge is a `kind == "wall"` entry with the same evidence; the rest of that edge is
   `evidence == "rect"` boundary.
3. `test_rect_outline_notes_outside_parts`: an outline lobe beyond the main map's bbox that is not main (unseen,
   e.g. the `_align_bev(corner_unseen=True)` / east_unseen style) → `floor_outside_m2 > 0`, `outside_zones` non-empty.
4. Non-tri scene: store has no `outline_source` key and is unchanged.

## Constraints
numpy + OpenCV. Existing tests that assert on tri outline shape/vertex counts/wall counts may need to follow the
new outline: list every such test and the reason in the report instead of silently editing; do edit them only to
account for the rectangle (not to loosen unrelated checks).
