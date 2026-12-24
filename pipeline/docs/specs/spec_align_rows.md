# Spec: align parallel shelf rows (`align_rows`)

Why (user, MMPTrack retail_0): the island (obstacle 0, x 10.5–14.6 m) and the wall row (obstacle 1,
x 12.07–15.07 m) are two parallel rows that are aligned in reality. The wall row is short on the left because
that end is seen by fewer cameras, so fewer FlexGlue points are triangulated there. The layout is the base map
for a people heatmap, so rows must be complete and aligned. Rule agreed with the user: extend the shorter row to
the longer row's ends, unless the extension would cover floor that cameras saw (a walkway).

All in the Manhattan frame (angle `a`), in `src/camera2d/vectorize_map.py`, tri obstacles only.

## 1. Function
```python
def align_rows(obstacles: list[dict], a: float, cm: float, seen: np.ndarray, origin: tuple[int, int],
               room: np.ndarray, min_overlap: float = 0.5, max_seen_frac: float = 0.10,
               max_extend_m: float = 3.0) -> tuple[list[dict], list[dict]]:
```
`seen`, `room`: canvas-shaped bool masks (as in `vectorize` after tidy: `seen_c`, `room`), `origin` = (ox, oy).
Returns (obstacles, log) where log lists each change `{"id": i, "end": "lo"|"hi", "from_m", "to_m", "ref": j}`
or each refusal `{"id": i, "end": ..., "refused": "seen floor 0.xx" | "outside outline" | "too far"}`.

## 2. Pairs
Candidates: `source == "tri"`, `kind == "obstacle"`, elongated (long/short ≥ TRI_ELONG), each taken as its
axis-aligned frame box (lo, hi). Two candidates i, j are parallel rows if they have the same long axis `ax` and
their overlap along `ax` is ≥ `min_overlap` × the SHORTER one's length. (They are separate rows: their boxes do
not overlap on the short axis.)

## 3. Extension
For a pair where row i is shorter at an end (e.g. lo_i[ax] > lo_j[ax] + 0.10 m): the extension strip is
[lo_j[ax], lo_i[ax]] along `ax` × [lo_i[sx], hi_i[sx]] (row i's own depth). Accept it if
* its length ≤ `max_extend_m`,
* seen floor (`seen`) covers < `max_seen_frac` of the strip,
* the strip lies ≥ 90 % inside `room`,
* it does not overlap any other obstacle by more than 10 % of the strip.
Then set row i's end to row j's end. Same for the hi end. A row can be extended by several rows; use the
longest reference first. Do not shorten rows. Iterate until nothing changes (max 3 passes).
An extended row's polygon becomes its 4-corner frame box (`polygon_px`, `corners_px`, `size_px`, `area_px`
updated), with `"aligned": True` (add `"aligned"` to `TRI_KEYS`). Keep `wall_backed` and the other keys.

## 4. Pipeline
In `vectorize`, for obstacle_source "tri": call `align_rows` after `merge_boxes` and BEFORE `shelf_back_walls`
(so the wall cut grows along the aligned row). Use the current `seen_c`, `room`, `(ox, oy)`.
Put the log in `store["tri"]["align"]`.

## 5. Tests (`tests/test_vectorize.py`)
Reuse the shelf_back synthetic scenes and helpers.
1. `test_align_rows_extends_the_short_row_over_unseen_floor`: island 4 m long, parallel wall row 3 m long whose
   left end stops 1.5 m short, the floor at that 1.5 m stretch unseen → the row's left end moves to the
   island's (±5 cm), `aligned` True, `store["problems"] == []`.
2. `test_align_rows_refuses_over_seen_floor`: same, but the 1.5 m stretch is seen floor → row unchanged,
   a refusal in the log.
3. `test_align_rows_ignores_rows_with_little_overlap`: overlap < 50 % → nothing changes.
4. Unit test of `align_rows` alone on hand-made obstacle dicts (no full pipeline) for the "too far" refusal.

## Constraints
Only `src/camera2d/vectorize_map.py` and `tests/test_vectorize.py`. numpy + OpenCV. Non-tri paths byte-identical.
All existing tests (193) pass unchanged.
