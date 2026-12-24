# Spec: functional zones (`camera2d/zones.py`)

## Why
Segmenting every object from the cameras is fragile (chairs missing, a table box and a shelf box overlap, people
sit under table edges). A store map is easier to read and to use as the base of a people heatmap when it is a set
of functional zones: shelving clusters, seating areas, counters, storage against a wall, free objects, and the
walkway that remains. Objects say *where* something stands; people tracks say *what kind* of place it is
(people stop and stay at shelves, tables and counters; they do not at boxes against a wall).

## Inputs
- `store_map.json` (vectorize_map, with `--fill-rect`; optional `--furniture`): `outline` (store rectangle),
  `obstacles` (kind "obstacle" = members; "occluded" ignored), each with `polygon`, `source` ("tri", "hole",
  "hull", "furniture") and for furniture `shape`, `z_m` and (new) `class`.
- People tracks `{id: [(frame, x, y)]}` (world m) via `entrances.load_tracks` (MMPTrack ground truth now, our own
  detector + tracker later). No frame rate needed: dwell = number of track points per area.

## furniture.py: item class (small change)
Each item gets `"class"` (one of the FURN_CLASSES present) and `"class_share"` ({class: share}). Computed in image
space: the item polygon at height `z_m` is projected into every camera (`height_homography`), and the mask
pixels of each class inside the projected polygon are summed over cameras; class = the largest sum; shares =
sums / total (rounded to 2 decimals); no mask pixels -> class "unknown". `run()` loads the per-class masks for
this (keep the union mask for the sweep). vectorize_map: add "class" to FURN_KEYS and copy it into the furniture
obstacle dict, so the store obstacle carries it.

## Constants (zones.py)
```
ZONE_CELL_M = 0.05      # raster
ZONE_LINK_M = 0.6       # members closer than this form one cluster
ZONE_REACH_M = 0.6      # zone = members grown by this (where people stand / pull a chair)
ZONE_WALL_M = 0.5       # cluster within this of the outline boundary is "against a wall"
ZONE_DWELL_RATIO = 1.5  # ring dwell / walkway dwell at or above this: people interact here
ZONE_TABLE_Z = (0.55, 0.95)  # furniture of class "furniture" with z_m in this range is a table
```

## Algorithm `build_zones(store, tracks) -> (zones, walkway_m2, info)`
1. Raster frame: bounding box of the outline (+1 m), ZONE_CELL_M per cell (y up -> rows down, like Grid).
   `room` = filled outline polygons.
2. Members = obstacles with kind "obstacle". Each member raster (filled polygon). Clusters = connected
   components of the union of members dilated by ZONE_LINK_M / 2 (a member belongs to the component containing
   its pixels).
3. Zone mask per cluster = (members of the cluster dilated by ZONE_REACH_M) & room, morphological close 0.2 m.
   Where two zone masks overlap, the overlap goes to the zone whose member is nearer (distance transform of each
   cluster's members; assign by argmin), so zones do not overlap.
4. Dwell: rasterise every track point (all frames) into a count image `occ` (np.add.at). Ring = zone mask minus
   its members. `walk_ref` = median of `occ` over walkway cells with occ > 0, walkway = room minus all zones
   (fallback: room cells with occ > 0 if the walkway has none). `dwell_ratio` = mean(occ over ring) / walk_ref
   (0 when walk_ref is 0).
5. `against_wall` = the members of the cluster come within ZONE_WALL_M of the outline boundary (distance
   transform of `room`).
6. Kind, first rule that holds:
   - "counter": dwell_ratio >= ZONE_DWELL_RATIO and a furniture member has class "cabinet";
   - "seating": dwell_ratio >= ZONE_DWELL_RATIO and a furniture member has class "furniture" and z_m in
     ZONE_TABLE_Z;
   - "shelving": dwell_ratio >= ZONE_DWELL_RATIO and a member has source "tri";
   - "storage": against_wall;
   - "interaction": dwell_ratio >= ZONE_DWELL_RATIO (people stop at an object of unknown kind);
   - "object".
7. Zone item: `{"id", "kind", "polygon": [[x, y], ...]` (largest outer contour of the zone mask, world m,
   simplified 0.05 m), `"area_m2", "members": [obstacle ids], "dwell_ratio" (2 decimals), "against_wall"}`.
   `walkway_m2` = area of room minus all zones. `info` = {"walk_ref", "track_points"}.

## Store and drawing
- `zones.py` CLI: `python -m camera2d.zones --scene-dir <scene> --map <store_map.json> [--png out.png]`:
  adds `store["zones"]`, `store["walkway_m2"]`, `store["zones_info"]`, `counts["zones"]` and
  `counts["zones_by_kind"]`, rewrites the json, re-renders with `vectorize_map.render`, prints
  `ZONES <scene> <json of [(kind, area_m2, dwell_ratio, members)]>`.
- `vectorize_map.render`: when `store["zones"]` exists, draw each zone filled with a light colour per kind
  under the obstacles (seating light orange, shelving light blue, counter light purple, storage light grey,
  interaction light yellow, object very light grey), a thin darker border and the kind name at the zone
  centroid; legend rows for the kinds present. Without zones the drawing is unchanged.

## Tests (`tests/test_zones.py`, synthetic, fast)
- Two tri boxes 0.4 m apart -> one cluster; a third box 3 m away -> its own zone.
- Dwell: tracks that stand still next to a table (furniture member, class "furniture", z_m 0.75) -> "seating";
  tracks that only pass by a box touching the outline edge -> "storage"; a tri box with people stopping -> "shelving";
  a cabinet-class furniture member with people stopping -> "counter".
- Zones do not overlap; walkway_m2 + sum(zone areas) == room area (within 1 %).
- render() with zones returns an image and leaves the zone-less drawing identical.
- furniture class: an item whose projected polygon covers only "goods" mask pixels gets class "goods".

## Revision 2 (after run zones1)
1. Furniture over a shelf (vectorize_map `_furniture_obstacles`): an item is also skipped when its overlap with
   the tri obstacles (source "tri") is more than `FURN_TRI_OVERLAP = 0.2` of the item's area or of any single tri
   box's area. Reason: on retail the sweep turns shelves full of goods into large false boxes.
2. One zone per shelf row (zones.py clustering): members are linked pairwise when their rasters come within
   ZONE_LINK_M of each other (each dilated by ZONE_LINK_M / 2 and overlapping), except that two tri members are
   never linked directly. Clusters = connected components of that graph (a non-tri member near two shelves can
   still join them). The nearest-member assignment of overlapping zone cells stays (the aisle between two rows
   is split at its middle).
3. Dwell from stopped points (zones.py): per track (sorted by frame, split where frames jump by more than
   2 * ZONE_STOP_K), point i is "stopped" when the points ZONE_STOP_K before and after it exist in the same piece
   and both lie within ZONE_STOP_M of it. `ZONE_STOP_K = 5`, `ZONE_STOP_M = 0.2`. `stop` = count image of stopped
   points. dwell_ratio = (stops in ring / ring area) / (stops on walkway / walkway area); if the walkway has no
   stops, the denominator is stops in the room / room area; 0 when the room has none. info gets "stop_points"
   and "walk_stop_density" (per m², 3 decimals) instead of the median "walk_ref" (keep "walk_ref" = the same
   density for compatibility of downstream readers).

## Revision 3 (after run zones2)
Run zones2: shelf rows are now separate zones, but (a) small furniture next to a shelf row decides its kind
(retail rows labelled counter / seating), and (b) in the second room the table item is dropped by the tri-overlap rule, so
the tri box at the table (tri points of the table top) becomes "shelving".
1. Tag instead of losing (vectorize_map `_furniture_obstacles`): when an item is skipped by the tri-overlap rule,
   copy its "class" and "z_m" into the tri obstacle it overlaps most (by overlap pixels) as "furn_class" and
   "furn_z" (first tag wins if several items hit one box; keep the one with the larger overlap). Exported with the
   obstacle (add both to TRI_KEYS export, or export them wherever tri obstacle keys are exported).
2. Kind from the main member (zones `_kind`): main = the member with the largest raster area in the cluster.
   A member "is a table" when (class == "furniture" and z_m in ZONE_TABLE_Z) or (source == "tri" and furn_class ==
   "furniture" and furn_z in ZONE_TABLE_Z and its area <= ZONE_TABLE_MAX_M2 = 2.5 and the long / short side of its
   minAreaRect <= ZONE_TABLE_ASPECT = 2.5). With dwell high (ratio >= ZONE_DWELL_RATIO):
   main is a table -> seating; main is tri -> shelving; main class cabinet -> counter; otherwise interaction.
   Without dwell: against_wall -> storage, else object. Other members no longer change the kind.
3. Tests: a long tri row with a small cabinet item beside it and dwell high -> shelving; a compact tri box tagged
   furn_class furniture / furn_z 0.75 with dwell -> seating; a long tri row with the same tag -> shelving; a skipped
   furniture item tags the tri box (vectorize, reuse the stubbed tri test in test_furniture.py).

## Revision 4 (after run zones3)
Run zones3, second room: (a) second_room_0's main table tri box got no tag: its round table item was skipped by the older
"more than half covered" rule, which runs before the tri rule and tags nothing; (b) second_room_1's second table
box (0.4 x 1.1 m, tagged furniture / 0.75) failed the aspect test (2.75 > 2.5): tri points of a table top give
partial boxes.
1. `_furniture_obstacles`: run the tri-overlap test (and its tagging) before the "more than half covered" test, so
   an item skipped for covering a tri box always tags it.
2. zones `_is_table` for a tagged tri box: area <= ZONE_TABLE_MAX_M2 (2.5) and long side of its minAreaRect <=
   ZONE_TABLE_MAX_LEN_M = 1.6 m (shelf rows are longer); the aspect test is dropped (remove ZONE_TABLE_ASPECT).
