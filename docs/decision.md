# Decisions

> Brought over from the earlier repository `camera-2d-layout` on 2026-12-24. `second_room_N` are the sample recordings now shown as store 2.
> Older entries name files where they stood then: `src/`, `tests/`, `scripts/` are now under `pipeline/`, `my-office/store` is now `viewer/`,
> and commit ids belong to the earlier repository. AGENTS.md, CLAUDE.md and the agent scripts stayed there.

One entry per decision: what, why, and what would change it. Newest first.

## 2026-12-23 — Staff-customer interactions: staged in a separate model store, detected from positions + roles
- **What:** `layout-building` has a fully simulated "Cửa hàng chuẩn" (`store_model`): fridge, freezer, till, pick-up shelf, tasting table, stock room, and
  13 staged situations with true events. `camera2d.interactions` (in `layout-building/pipeline`) finds them from the normal scene file plus `zones` and
  `role`. Recorded stores stay free of made-up equipment, as decided on 2026-12-22.
- **Why:** the user wants equipment and use cases ready before real video. Same file format, so real tracks run through the same command.
- **Measured (simulation only):** 38/38 events found, 2 false, both low confidence; at 0.15 m noise per axis precision 0.92, recall 0.94. The rules were
  corrected on the same script, so this is a check of logic, not accuracy.
- **Limits:** advice vs. standing near busy staff needs body direction; payment vs. pick-up needs till data; roles need a classifier trained on store images.
- **Update 2026-12-24:** uniforms, till, coolers and new areas (tasting bar, tables, children's corner) follow public photos on vinamilk.com.vn; 16 situations,
  47/47 events found, the same 2 low-confidence false ones; at 0.15 m noise precision 0.93, recall 0.95.
- **What would change it:** Vinamilk's own service procedure and thresholds, or an hour of hand-marked real video.

## 2026-12-23 — Scope: Vinamilk stores only; second_room_0 temporarily stands in as store 2
- **What:** all work is for Vinamilk stores. Because only one store room is available, the MMPTrack recording `second_room_0` is shown as "Cửa hàng 2"
  (`store_2` in `layout-building`); `retail_*` is store 1. It is never presented as a second room, and is marked as a temporary sample recording, not a real store.
- **Why:** the user's decision ("tạm thời là vậy vì ta đang chỉ có 1 store").
- **Layout of store 2 is corrected by hand:** S00/S01 were round tables and S02 boxes with a printer, not shelves. The one real shelf is seen by camera 3
  only: foot line (-4.45, 5.31) to (0.14, 5.01), depth 0.45 m assumed; the boundary was extended to y = 5.86 to include it. The desk called the counter
  is an assumption, so no counter figures are computed.
- **What would change it:** footage from a second real store.

## 2026-12-22 — Checkout = furniture footprint holding a cash register located from >= 2 cameras (partial)
- **What:** `camera2d.checkout`: SAM 3 ("cash register", "POS terminal") on the background images (GPU), then one plane sweep of the
  register masks per scene over Z 0.6-1.35 m, keeping the height where >= 2 cameras overlap most; each register blob goes to the one
  furniture item whose footprint (+0.15 m) holds most of it, which gets class "checkout". `retail_layout` now tests the shelf shape of a tri box
  before a class tag, so a checkout tag from overlapping furniture no longer turns a shelf into a checkout (it did in retail_6 and retail_7).
- **Why this way:** counting register pixels per camera labelled every item on the line of sight (2-3 per scene); sweeping at each item's own
  height did the same, because with two cameras the projected masks overlap at every height, only displaced.
- **Result on 12 scenes (Colab T4 + CPU, about 0.9 compute units):** SAM 3 finds the red register on the wooden desk in every retail scene;
  in the second room one false detection (one camera only), so no second room checkout. The register sits at about (-0.2, -1.0), z 0.85-1.1 m, in **all eight**
  retail recordings, retail_0 included. A checkout is on the layout in retail_1, 3, 4; missing in retail_0 (the desk item is skipped by
  vectorize_map), 2, 5, 6, 7 (the desk footprint is split, offset or merged with a cart/shelf, so the register falls outside it).
- **Open:** (1) retail_0 has this desk and register, which contradicts the earlier "retail_0 has no checkout" (2026-12-19): ask the user.
  (2) The checkout geometry depends on the furniture sweep finding the desk as one item; a checkout built around the located register would not.
  Overlays: data/output/checkout_check/.

## 2026-12-21 — A furniture footprint is dropped when a camera sees floor through its top (sweep ghosts)
- **What:** `furniture.see_through` projects each item's top (polygon at z_m) into every camera that holds enough of it and measures the
  share of the camera's floor mask; max share >= 0.7 -> dropped as a ghost (`FURN_SEE_THROUGH`, listed under "ghosts" in furniture.json).
- **Why:** the plane sweep accepts a cell when >= 60% of the cameras that see it vote, and never asked what the others see. Masks of
  different things (shelf goods in one camera, a cart in another) can meet at one height and make a footprint on empty floor; a camera
  outside the vote then looks through it at floor. Track evidence cannot remove such footprints when people only skirt them.
- **Chosen on 29 furniture footprints of 12 maps (retail_0..7, second_room_0..3), each checked in a 2-camera x 6-frame contact sheet:**
  ghosts (empty floor in every frame) reach 0.78, 0.83 and 1.00; every real object (tables, counters, parked and transient carts)
  stays <= 0.39. Dropped: retail_1 two (one is the aisle spot track evidence already removed), retail_3 one (the "#1" of the camera
  check above). Unchanged: retail_0, 2, 4..7 and all four second room maps (same furniture obstacles, same track-evidence result).
- **Limits:** three positives only, all in one store (same spot in retail_1 and retail_3); the 0.39-0.78 gap is wide but small-sample.
  retail_3 #2 (earlier "empty floor") is not a sweep ghost: cameras 4 and 5 see furniture there in the background image (likely a person
  standing long at the aisle end); it stays and is unresolved. A floor mask that misses floor (shadows, reflections) lets a ghost through;
  one that calls a low dark object floor would drop a real one.

## 2026-12-21 — Track evidence removes an object only when people walk through it (fixes the seated-table removal)
- **What:** `track_refine` marks a furniture obstacle as movable when >= 2 tracked persons each cross it at least once. A crossing is a run of
  samples inside the footprint with an outside sample before and after it, where entry and exit are >= max(0.3 m, half the short side) apart
  and the run reaches >= max(10 cm, 0.6 x the footprint's inradius) deep. Time spent inside no longer counts (the old rule: >= 2 persons with
  >= 10 samples deeper than 10 cm). Thresholds: `MIN_PERSONS`, `CROSS_MIN_M`, `CROSS_FRAC`, `CROSS_DEPTH_FRAC`.
- **Why:** people seated at a table stand inside its footprint and come and go on the same side; people walking past a table cut its corner
  (its top overhangs their tracked point). Neither is a walk-through. A cart that is gone is crossed near its middle.
- **Checked on 12 maps (retail_0..7, second_room_0..3, Colab CPU, ground-truth tracks):** carts reach 0.65-1.0 of the inradius when crossed;
  the second_room_0 table's 3 corner cuts reach at most 0.45 (0.16-0.23 m of 0.52 m). A chord-only rule still removed that table (3 persons),
  hence the depth condition. Removed, old -> new: retail_0 {2, 3} -> {2, 3} (the carts, unchanged); retail_1 {3, 5} -> {3}; retail_2 {3} -> {};
  retail_3 {1, 2, 3} -> {3}; retail_4 {2} -> {2}; retail_5 {2} -> {} (one person crossed it twice); second_room_0 {2} -> {} (the table, now kept);
  retail_6, 7 and second_room_1..3 nothing either way.
- **Camera check of the changed objects (2026-12-21, contact sheets: 2 cameras x 8 frames over the recording, data/output/verify_track_rule/):**
  - retail_2 #3 and retail_5 #2: the cash counter with the register (cashier and customers stand at it). Kept now: **right**; the old rule removed a checkout.
    Correction 2026-12-22: in the newest retail_2 map, #3 projected on the background frames is a cart parked beside the desk, not the desk (retail_5 #2 not re-checked).
  - retail_1 #5: a cart parked in the same place for the whole recording. Kept: acceptable (it blocks that floor while the recording lasts).
  - retail_3 #1 (0.55 x 0.47 m) and #2: empty floor in every frame (false furniture). Kept now: **wrong**; the old rule removed them by chance
    (2 persons stepped in, 24 and 123 samples), the new one sees no walk-through deep enough (one person, 0.12 m against 0.14 m needed).
  - Controls: retail_0 #2 and retail_1 #3 (removed by both) are aisle floor where carts come and go: right.
  Net: 3 of 5 changes right or acceptable, 2 wrong (later the same day: #1 is dropped by the furniture ghost check, entry above;
  #2 turned out ambiguous, see there). Track evidence cannot clear a false footprint that people only skirt; that needs other
  evidence (floor seen through it in the cameras). The margin between corner cuts (0.45) and crossings (0.65) still rests on one second room table.

## 2026-12-20 — Track evidence wrongly removes tables people sit at (fixed 2026-12-21, entry above)
- **What (old rule):** `track_refine` marked a furniture obstacle as movable when >= 2 tracked persons had >= 10 samples deeper than 10 cm inside its footprint.
  In second_room_0 this removed a table (4 persons, 95 samples) because they sit at it. In retail_0 it removed two carts correctly.
- **Why it fails:** seated people stand still inside a fixed table's footprint; the rule only checks "a person was inside", not "a person passed through".
- **Idea, untested:** require tracks that cross the footprint (enter and leave, moving) and ignore long stationary samples. Thresholds would be guesses;
  check on retail_0 (carts must still go) and second_room_0 before keeping. Until then, treat "removed" objects in non-retail scenes as unverified.

## 2026-12-20 — A furniture footprint replaces small non-shelf tri boxes inside it (table legs)
- **What:** in `vectorize_map._furniture_obstacles`, a tri box that lies >= 80% inside a furniture footprint, is at most 1/1.5 of its
  area and is not shelf-like (not both >= 2.0 m long and aspect >= 3.0) no longer blocks the footprint: the footprint is kept, the box dropped
  (`FURN_REPLACE_*`). Shelf-like boxes still block it, and a footprint the size of the box is still skipped.
- **Why:** in second_room_0 the plane sweep found the round tables (radius 0.56 and 0.62 m) and the long table, but the old rule dropped each footprint because a
  0.5 m box on the table leg lay inside it, so the map kept only the leg. Seen by the user in the camera clip (tables right of Camera 0002).
- **Checked on 13 maps (old vs new code, same machine):** retail_0, 1, 2, 4, 5, 6, 7 unchanged in obstacles and layout counts; retail_3 5 -> 4
  obstacles (island fragments merge, Zone X 3 -> 1); second_room_0..2 swap leg boxes for table footprints (tri/furniture 3/2 -> 1/4, 3/2 -> 2/3, 2/3 -> 1/4).
- **Not fixed:** tables at the edge of the view (right of Camera 0002 and 0004) have only one camera on them, so the multi-camera sweep gives no
  footprint. And track evidence now removes a table people sit at (see progress): the "people inside = movable" rule assumes nobody sits at a fixed object.

## 2026-12-19 — A shelf needs 3D evidence and an elongated shape (length >= 2.0 m, aspect >= 3.0)
- **What:** `retail_layout` classes an obstacle as a shelf only if it has triangulated points AND its oriented rectangle is at least
  2.0 m long with length/width >= 3.0 (`--shelf-min-length`, `--shelf-min-aspect`). Other obstacles with 3D points become Zone X
  candidates, with a warning.
- **Why:** the first rule (3D points = shelf) labelled tables in second_room_0 as shelves (seen in the camera clip). On the 13 store maps
  built (retail_0..7, second_room_0..3 plus the retail_0 map) every shelf-like object is 4.2-5.3 m long (aspect >= 4.2) and every other
  3D-evidence object is at most 1.4 m long: no object lies between 1.4 and 4.2 m, and the thresholds sit in that gap.
  Effect: second room 0 shelves in all four scenes; retail 2 shelves in six scenes; retail_1 3 -> 2 and retail_3 3 -> 1.
- **Limits:** only two environments; retail_1..7 are the same store as retail_0, so they add little shape information. A real short
  shelf (island, end cap) under 2 m would become Zone X. The retail_3 island is split into pieces by the pipeline (1.2 x 0.9 and
  0.8 x 0.5 m): they now show as Zone X. The only labels are eyeballed from two camera clips.
- **Revisit:** when a scene with real shelves shorter than 2 m or a third environment is available.

## 2026-12-19 — Movable objects (carts) are removed by person-track evidence; the project exists to pitch for company data
- **What:** a furniture-sourced obstacle that several tracked persons spend time inside is not a fixed object and is dropped from
  the layout (`camera2d.track_refine` -> `retail_layout --persistence`); floor people walked on becomes confirmed walkable
  (`--walked`). Shelves with 3D evidence are never dropped by this: crossing tracks only raise a warning. Zone X stays unvalidated
  unless there is evidence of persistence.
- **Why:** carts parked beside shelves stay in the temporal-median background and are detected as fixed furniture. Two measures
  that did not work: background difference (cannot tell a fixed object from empty floor: it kept an empty-floor object) and
  multi-view NCC at the top face (floor NCC was about 0 on real data, calibration without distortion terms). Person tracks are a
  direct physical test and need no photometry. On retail_0: shelves 0 samples inside; two furniture objects crossed by 6 and 3
  persons (777 and 457 samples) were removed; the third has 4 samples (little traffic), kept but unvalidated.
- **Context:** the project is a proof of concept to pitch a company for its own CCTV data. Priorities: honest numbers, breadth
  (new scene, simulated demo with all four classes through the same adapter and renderer), and clear limits. Simulated data is
  always labelled as such.
- **Revisit if:** a scene has a cart corral or a permanently parked cart (tracks never enter it, so it stays; needs a semantic
  class), thresholds (2 persons, 10 samples, 10 cm depth) prove wrong on more scenes, or several recordings allow fusing maps
  (keep objects that appear at the same place in most recordings).

## 2026-12-19 — The goal is a retail-analytics layout, not an architectural or interior reconstruction
- **Principle:** simple in semantics, accurate in geometry, complete for behaviour analysis.
- **What:** the product is a metric 2D vector layout that plugs straight into multi-camera person detection and
  tracking (density, trajectories, dwell time, shelf access, queues, layout efficiency). It shows four classes of object:
  1. `shelf`: footprint, position, orientation and ID kept as measured; geometric accuracy first.
  2. `checkout`: footprint and ID; nothing inside the counter is rebuilt.
  3. `portal`: a door or entry area as a segment or opening; may be inferred (a physical door is not required).
  4. `zone_x`: an area holding other objects that need no classification (tables, chairs, cabinet clusters, auxiliary equipment).
  Store boundary and walkable space are the base geometry and are not objects.
- **Rules:**
  - RGB-only pipeline unchanged. Segmentation, triangulation and reconstruction are not changed to simplify the drawing.
  - `store_map.json` keeps its schema. A read-only adapter turns it into `retail_layout.json`; a minimal SVG renderer
    (modes `layout` and `analytics`) and `world_to_svg.json` (forward and inverse transform for tracking and heatmaps) sit on top.
  - Zone X groups objects that are not shelf or checkout only where there is evidence of an object and they are close in space.
    Unknown or occluded areas are never turned into Zone X by default, and a confirmed walkway is never covered by one.
  - The Zone X shape shown on the drawing is separate from the true obstacle footprints, which stay in the data.
  - No interior or architectural detail without evidence. No hardcoded coordinates or object counts of a scene.
- **Why:** the user's decision. The map is the base for heatmaps and tracking analytics; detailed furniture or
  architecture adds work and error without helping that goal.
- **Revisit if:** an analytics use needs a class that is missing (e.g. queue area, fitting room), or a store has real walls
  that matter for tracking.
- **Note:** the "Work split between agents" entry below is out of date (Haiku no longer writes the code); the current split
  is in CLAUDE.md.

## 2026-12-16 — Shelves come from triangulated FlexGlue matches, not from the visual hull
- **What:** obstacles (shelves, counters) come from 3D points triangulated from FlexGlue matches
  that land on the obstacle masks of both cameras. Points are grouped into faces; two parallel
  faces make a double-sided shelf; one-sided rows are extruded by the median measured thickness.
  The visual hull stays in the code as an option and is not the default source.
- **Why:** on retail_0 the visual hull turns occlusion shadows into fake shelves, even with a 45°
  angle test, while the triangulated points lie only on real surfaces (9 924 points, every shelf
  face seen). This was the user's suggestion: "tam giác hoá điểm khớp trên kệ … convex hull để
  khoanh vùng kệ".
- **Revisit if:** a scene has textureless fixtures (few matches), or the 8-scene run shows shelves
  missing where the hull had them.

## 2026-12-16 — Open-plan store outline: no walls required
- **What:** for stores, the outline comes from floor seen by ≥ 2 cameras, kept near fixtures
  (`--outline-min-votes 2 --outline-near-fixtures 2.0`), not from wall evidence.
- **Why:** the MMPTrack stores sit inside a lab with no walls, and the wall-based outline spilled
  over 100 m².
- **Revisit if:** a store with real walls is added (the wall path is unchanged and still the
  default).

## 2026-12-16 — RGB only, 6–7 fixed cameras, no depth maps
- **What:** the pipeline must not use depth maps (the NVIDIA synthetic depth was considered only
  for evaluation).
- **Why:** this is the user's deployment assumption; real stores have only RGB. Depth files are
  4.5 GB per camera and could not be read remotely either.

## 2026-12-16 — Main dataset is MMPTrack (user's own copy), not NVIDIA PhysicalAI
- **What:** develop and evaluate on MMPTrack `retail_*` scenes from the user's Drive. NVIDIA
  warehouses are kept only as a regression check.
- **Why:** the user's request. The data is real stores with real cameras, has calibration and
  per-frame people positions (walkway ground truth).
- **Calibration convention:** `x_c = Rᵀ(X − T)`, T in mm. It is detected, not assumed, and
  rechecked per scene by `mmp_prep` (`mmp_check.json`).

## 2026-12-16 — Work split between agents
- **What:**
  - Claude writes specs, reviews, runs and tests.
  - Haiku writes the code.
  - opencode does web research and source collection only.
  - agy reviews or codes only through the sandboxed wrapper scripts.
  - Heavy compute runs only on Colab; the dataset is never downloaded locally.
- **Why:** the user's working rules (CLAUDE.md, AGENTS.md) and a correction from the user that
  Claude was doing too much itself.
