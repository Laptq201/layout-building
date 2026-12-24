# Spec: main map + buffer zones, floor at shelf-row ends

Why (user): the seen area is the **main map**. Shelf-derived knowledge (aligned rows, the floor at the ends of a
pair of parallel rows) is applied to it. Everything else inside the outline (unseen blocks far from the shelves)
is a **buffer**: it is not drawn as map content, only noted with a dashed line. The layout is the base map for a
people heatmap. The user also believes the two parallel rows are equally long and the ends of the rows are floor
that the cameras do not see (GT people walk around both island ends).

`obstacle_source == "tri"` only. Other sources are byte-identical. Files: `src/camera2d/vectorize_map.py`,
`tests/test_vectorize.py`.

## 1. Floor at row ends: `row_end_floor`
```python
def row_end_floor(obstacles: list[dict], a: float, cm: float, room: np.ndarray, known: np.ndarray,
                  origin: tuple[int, int], max_m: float = 3.0) -> np.ndarray:
```
* Pairs of parallel rows: same rule as `align_rows` (tri, kind obstacle, elongated, same long axis, overlap
  ≥ 0.5 × the shorter length, no overlap on the short axis). Reuse its pairing code: factor it out into a helper
  (e.g. `_row_pairs(obstacles, a, s, min_overlap)` returning `[(i, j, ax, lo_i, hi_i, lo_j, hi_j)]`) so both use it.
* For a pair, band across (short axis `sx`) = [min(lo_i[sx], lo_j[sx]), max(hi_i[sx], hi_j[sx])]: both rows and
  the aisle between them.
* At each end the band continues outward from where the SHORTER row ends: hi end from min(hi_i[ax], hi_j[ax]) to
  that + `max_m`; lo end from max(lo_i[ax], lo_j[ax]) down to that − `max_m`.
* Returned canvas mask = those rectangles ∩ `room` ∩ ~`known`, where `known` = seen floor | inferred free floor |
  obstacles | occluded. Then keep only connected components (8-conn) that touch (after 1 px dilation) seen floor or
  a row of the pair; drop components < 0.25 m².
* Result is a new floor layer `row_end` (inferred floor from shelf rows).

## 2. Main map and buffer: `main_and_buffer`
```python
def main_and_buffer(room, seen, free, row_end, obst, occl, cm, close_m: float = 0.5,
                    min_m2: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
```
* core = seen | free | row_end | obst | occl, all ∩ room.
* main = morphological close of core with a disk of diameter `close_m`, then fill holes (holes fully enclosed by
  main become main), then ∩ room. Keep components ≥ `min_m2` that contain seen floor.
* buffer = room & ~main. Drop buffer components < 0.25 m² (they are added to main).
* Return (main, buffer) canvas bool masks. main | buffer == room, main & buffer == 0.

## 3. Pipeline / store (in `vectorize`, tri only)
After `L = floor_layers(...)`:
* `row_end = row_end_floor(obstacles, a, cm, room, L["seen"] | L["free"] | obst_m | occl_m, (ox, oy))`
* `main, buffer = main_and_buffer(room, L["seen"], L["free"], row_end, obst_m, occl_m, cm)`
* `floor_unknown` becomes unknown ∩ main (unknown pockets inside the main map); buffer cells are not in it.
* New store keys: `"floor_row_end"` (export like floor_unknown, items with `"inferred": "row_end"`),
  `"floor_row_end_m2"`, `"main_map"` (export of main), `"main_map_m2"`, `"buffer_zones"` (export of buffer, each item
  with `"area_m2"`), `"floor_buffer_m2"`.
* Each wall gets `"zone"`: `"main"` if its midpoint is within 0.3 m of the main mask, else `"buffer"`.
* `counts["buffer_zones"]` = number of buffer items.
* `outline`, obstacles and the other keys are unchanged (evaluate_map must keep working as is).

## 4. Render
If the store has `main_map`:
* fill the main map polygons with the background grey instead of the full outline (buffer stays paper white);
* draw `floor_row_end` as inferred floor with a different tint: fill (215, 235, 245), hatch (150, 190, 210);
* draw each buffer zone outline as a thin dashed grey line (150, 150, 150), thickness 1, with the label "buffer"
  at its centroid (small grey text) when the zone is ≥ 1 m²;
* walls with `zone == "buffer"` are drawn as thin dashed grey (120, 120, 120), thickness 1, whatever their evidence;
* legend rows: "inferred floor (shelf row end)" (hatch with the colours above) and "buffer zone (not mapped)"
  (dashed grey line). Title line 2: add `/ buffer X m2`.
Old stores without these keys render exactly as before.

## 5. Tests
Reuse the `_align_bev` scenes (`corner_unseen` variant has an unseen corner).
1. `test_row_end_floor_continues_the_row_pair_band`: two parallel rows in a room whose stretch past the rows' east
   end (inside the outline) is unseen → `floor_row_end_m2 > 0`, the row_end polygons lie within the band
   (Y between the rows' outer faces ± 5 cm) and east of the shorter row's end.
2. `test_main_map_and_buffer_partition_the_room`: a room with an unseen block far from the shelves (≥ 1.5 m from any
   row, not in a row band) → that block is a buffer zone; `main_map_m2 + floor_buffer_m2 ≈ floor_outline_m2`
   (± 3 %); `problems == []`.
3. `test_buffer_walls_are_marked`: a wall along the buffer block has `zone == "buffer"`, walls along the seen area
   `zone == "main"`.
4. Unit test of `main_and_buffer` on small hand-made masks (hole filling and the < 0.25 m² rule).
5. `render` runs on a store with and without the new keys.

## Constraints
numpy + OpenCV. All 198 existing tests pass unchanged (only `floor_unknown` semantics change for tri: if an existing
tri test asserts on `floor_unknown_m2`, report it instead of editing it).
