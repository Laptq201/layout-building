# Spec: entrances from people tracks (`camera2d.entrances`)

Why (user): mark the store entrance on the layout; the layout is the base map for a people heatmap. Diagnostic
(progress 2026-12-17): track births/deaths cluster at one spot on the west outline edge in retail_1/4/6.
Tracks now come from MMPTrack ground truth; later from our own detector + tracker, so the core takes a plain
track list.

New files: `src/camera2d/entrances.py`, `tests/test_entrances.py`. Changes in `src/camera2d/vectorize_map.py`:
only `render` (and `_legend`) to draw entrances. No other file.

## 1. Core
```python
def track_events(tracks: dict, edge_frames: int = 30, gap_frames: int = 30, min_len: int = 5
                 ) -> tuple[list[np.ndarray], list[np.ndarray]]:
```
`tracks`: {track_id: [(frame, x, y), ...]} (any order; sort by frame). A track is split where it vanishes for more
than `gap_frames` frames. A piece with ≥ `min_len` points gives a birth at its first point if that frame is
> first clip frame + `edge_frames`, and a death at its last point if < last clip frame − `edge_frames` (clip frames
= min / max over all tracks). Returns (births, deaths) as lists of xy arrays.

```python
def cluster_points(P: np.ndarray, radius: float = 0.6) -> list[tuple[np.ndarray, np.ndarray]]:
```
Greedy mean-shift: take the point with most neighbours within `radius`, shift the centre to the mean of the
remaining points within `radius` (5 iterations), assign them, repeat. Returns [(centre, member_index_array)],
most members first.

```python
def find_entrances(tracks: dict, store: dict, radius: float = 0.6, min_events: int = 3,
                   snap_m: float = 1.0, min_width: float = 0.9) -> list[dict]:
```
* Events = births + deaths, clustered. Keep clusters with ≥ `min_events` events.
* Snap each kept cluster to the nearest outline edge (`store["outline"]` polygons, world metres) if the centre is
  within `snap_m` of it; otherwise skip it (log it).
* Entrance segment on that edge: project the cluster's events onto the edge line; span = [min, max] of the
  projections, widened symmetrically to at least `min_width`, clipped to the edge.
* Output item: `{"p1": [x, y], "p2": [x, y], "center": [x, y], "width_m", "events", "births", "deaths",
  "edge": [poly_index, edge_index], "dist_m" (cluster centre to edge), "evidence": "tracks"}` (rounded 3 dp).
* Two entrances on the same edge whose segments overlap are merged (union span, summed counts).

## 2. CLI
`python -m camera2d.entrances --scene-dir <dir with ground_truth.json> --map <store_map.json> [--png out.png]`
* Reads MMPTrack-style ground_truth.json: {frame: [{"object id", "3d location": [x, y, z]}, ...]} → tracks.
* Adds `store["entrances"]` (list, possibly empty) and `store["counts"]["entrances"]`, rewrites the json, and
  re-renders the drawing with `vectorize_map.render` to `--png` (default: `store_map.png` next to the json).
* Prints one line `ENTRANCES <scene> <json list>`.

## 3. Render (vectorize_map.render)
If `store.get("entrances")`: draw each as a thick orange segment (BGR (0, 140, 255), thickness 6) from p1 to p2
over the walls, with short perpendicular end ticks (8 px), and the label "entrance" next to its centre. Legend row
"entrance (people tracks)" (line, that colour), added only when the store has entrances. Stores without the key
render byte-identically to now.

## 4. Tests (`tests/test_entrances.py`)
1. `track_events`: clip-edge births/deaths are ignored; a gap > gap_frames splits a track (two births/deaths).
2. `cluster_points`: two separated groups + one outlier → clusters of the right sizes, centres within 5 cm.
3. `find_entrances` on a 10 × 8 m square outline: 4 tracks that start/end near (0.2, 4.0) (west edge) and
   2 tracks that start/end mid-room at clip edges → one entrance on the west edge, `p1`/`p2` x ≈ 0, centred near
   y = 4.0, width ≥ 0.9, events = 8 (4 births + 4 deaths).
4. A cluster farther than `snap_m` from every edge → no entrance.
5. `render` with and without `entrances` (no crash; without key the image equals the current output).
6. CLI on a tmp_path with a tiny ground_truth.json + store_map.json (from `vectorize` of a synthetic bev, or a
   hand-made minimal store with the keys render needs) → json gains `entrances`, png written.

## Constraints
numpy + OpenCV + stdlib. All existing tests (203) pass unchanged.

## 5. Revision (2026-12-18): anchor entrances on the main map, not the rectangle
Run rect1 showed the store rectangle's west edge 1.3–1.5 m away from the people cluster in retail_1/4 (the main map
reaches further west elsewhere), so the cluster missed the 1 m snap. People appear where the main map ends, so the
entrance sits on the main map's boundary; the outline edge only gives its direction.

`find_entrances` when `store.get("main_map")` is non-empty (list of `{"exterior": [[x, y], ...], "holes": [...]}`):
1. Nearest point `q` on the exterior rings of `main_map` (all edges of all exteriors; holes ignored) to the cluster
   centre `c`, distance `d`. Skip the cluster (same log line, saying "main map") when `d > snap_m`.
2. Direction: `_nearest_edge(c, outline)` with no distance limit gives edge `(pi, ei, A, B)` and `u = (B-A)/|B-A|`.
   No outline or zero-length edge → skip the cluster.
3. Span: `t = (events - q) @ u`, `t0, t1 = min, max`, widen symmetrically to `min_width` around the middle.
   No clipping to the edge's length. `p1 = q + t0 u`, `p2 = q + t1 u`.
4. Item fields as now; `edge = [pi, ei]` (the outline edge), `dist_m = d`, plus `"anchor": "main"`.
5. Merging: spans on the same outline edge merge when their `t` ranges overlap after expressing both in one frame
   (use the projection onto `u` of p1/p2 from a common origin `A`); the merged segment keeps the anchor line
   (`q`'s offset along the edge normal) of the item with more events.
Without `main_map` (old stores, the synthetic tests) behaviour is unchanged (anchor on the outline edge, clipped to
it) and items carry `"anchor": "outline"`.

Tests (add to tests/test_entrances.py; existing tests pass unchanged except for the new "anchor" key):
- A 10 × 8 m square outline with a main_map exterior that is the square shrunk to x ∈ [1.5, 10] on the west side;
  cluster at (1.7, 4.0) (1.7 m from the outline, 0.2 m from main) → one entrance with p1/p2 x ≈ 1.5, vertical
  (x equal for p1 and p2), centred near y = 4, width ≥ 0.9, anchor "main", edge = the west outline edge.
- Same store, cluster at (3.5, 4.0) (2 m inside main from its west boundary, > snap_m from every main edge) → none.
- A main_map with a notch: west boundary x = 1.5 for y < 4 and x = 2.0 for y ≥ 4, cluster at (1.6, 3.8) → the
  entrance is still vertical (direction from the outline, not from the short horizontal notch edge).

### 5b. Direction from walking (2026-12-18, after run ent2)
Taking the direction from the nearest outline edge failed in retail_4: the cluster is 1.65 m from the west edge and
1.62 m from the south edge, so the pick was a coin flip. The direction now comes from how people walk there:
`track_events(..., motions=list)` gives each event a unit vector into the room (event → first point of the piece
0.5 m away); `_edge_across_motion` scores outline edges by `sum |motion · edge normal|` and, among the top-scored
(parallel) edges, takes the one nearest to the anchor. No motion → nearest outline edge as before.
