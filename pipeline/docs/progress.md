# Progress log

> Brought over from the earlier repository `camera-2d-layout` on 2026-12-24. `second_room_N` are the sample recordings now shown as store 2.
> Older entries name files where they stood then: `src/`, `tests/`, `scripts/` are now under `pipeline/`, `my-office/store` is now `viewer/`,
> and commit ids belong to the earlier repository. AGENTS.md, CLAUDE.md and the agent scripts stayed there.

Newest first. Numbers are measured, not estimated. Large outputs live on Drive
(`MyDrive/c2d_results/...`), never in the repo.

## 2026-12-16 (evening) — switched to MMPTrack, shelves from triangulation

**Data.** Main dataset is now the user's MMPTrack copy on Drive
(`MyDrive/datasets/MMPTracking/MMPTracking_{validation,training}.zip`). Store scenes: `retail_0..7`
(validation): 6 cameras each, 640×360, ~5 300 frames, calibration in mm, per-frame person boxes and
top-down positions. No floor plan / map.png. Wide-angle lenses, and no distortion coefficients in
the calibration.

**Adapter `camera2d.mmp_prep`** (commit 73da95c). It writes a NVIDIA-style calibration.json and
ground_truth.json (walked floor from the top-down labels), plus people-free median backgrounds. It
checks the calibration on its own:
- Calibration convention `x_c = Rᵀ(X − T)` was picked by multi-view consistency of person foot
  points.
- All 8 retail scenes pass: median spread 9.4–11.9 cm (other conventions 1.6–3.7 m). The top-down
  fit residual is 5–10 cm, at 2.12 cm per unit, mirrored.
- Spread grows towards the image edge: 8.5 cm in the centre, ~15 cm at the edge, 46 cm at the edge
  of camera 3 (lens distortion).
- `evaluate_map` works without map.png: it measures walkway metrics only.

**retail_0, v9 pipeline unchanged** (first run):

| | value |
|---|---|
| FlexGlue refine | all 6 cameras linked, 10/15 pairs, residual 0.3–1.2 cm |
| walked floor covered | 100 % |
| false obstacle on walkway | 2.2 % |
| obstacle core on walkway | 0 % |
| outline | 102 m², spills into the lab around the store |

Problems found: there are no walls (open store inside a lab), edge shelves are missing, and
tables/carts are not obstacles.

**Tried: visual-hull obstacles** (commits 3f74d71, 6f700a4).
- Seg prompts gained `furniture` (table, desk, shopping cart).
- `homography` gained hull layers (`occ_votes`, `hull`, `--hull-max-free`, `--hull-min-angle`).
- `vectorize_map` gained `--outline-min-votes`, `--obstacle-source holes|hull|both` and
  `--outline-near-fixtures`.

Results on retail_0:
- The central island becomes a clean box.
- Occlusion "shadows" behind shelves still become fake obstacles, e.g. a large block south of the
  south shelf row. The 45° angle test does not stop it: two cameras on the same side but far apart
  pass it.
- Walkway metrics stay good: coverage 100 %, false obstacle 1.4 %.

**Tried: triangulating FlexGlue matches on obstacle masks** (prototype script, then spec
`docs/specs/spec_tri_shelves.md`, commit fe4175e).
- 9 924 3D points pass the filters (reprojection ≤ 2 px, 0.05–2.6 m, ray angle ≥ 5°).
- They trace both faces of the central island and the north face of the south row, with nothing
  in the occluded lab area.
- The prototype clustering was too loose: it made one 15.5 m² blob.
- This is now being built into the pipeline as `obstacle_source="tri"`: faces, double-sided
  pairing, thickness estimate, extrusion of one-sided rows.
- Images: `MyDrive/c2d_results/mmp_v2/` (`r0_flexglue.jpg`, `r0_tri.png`, `r0_v3_*`).

**Answers to the user's three questions (retail_0):**
- Segmentation: shelves and floor are good. Tables and carts were missed (fixed with prompts). The
  "wall" class picks up lab clutter. The camera-4 background still has faint people in the aisle.
- Camera connection: good, see the numbers above.
- Floor: walkways are fully seen. The store outline was the problem: no walls, so it spilled into
  the lab.

**NVIDIA warehouses (earlier today, for the record).** The clean-map vectorize change regressed
wall accuracy:
- 008 perimeter within 25 cm went 0.90 → 0.71; 009 went 0.73 → 0.59, with tilted edges.
- Obstacle-on-walkway improved (008: 0.244 → 0.146).
- 5/12 cameras in 008/009 never link by FlexGlue.
- 027 refine moves camera floors by up to 3.8 m.
- Not pursued further after the switch to MMPTrack.


**Sources checked (opencode research, verified against the helper code):**
- MMPTrack is WACV 2023 / arXiv 2111.15157. The official helper is
  github.com/iccv2021-mmp/mmp-tracking-helper.
- Calibration is camera-to-world: the helper computes `inv(Rotation) @ (world - Translation)`,
  T in mm. This confirms the convention `mmp_prep` detected (3).
- Calibration is "Pinhole mode": only Fx, Fy, Cx, Cy, no distortion coefficients.
- `calibrations.json` also has `Space` (Min/Max U, V, W and `VoxelSizeInMM` = 20).
- Top-down labels are on a 20 mm grid: world = topdown·20 mm + Min, with x/y columns swapped in
  the helper. Our fitted scale was 21.2 mm, with a reflection that matches the swap.
- Next: use `Space` for an exact top-down → world mapping and check why the fit is 6 % off.


**Sources on shelf/occupancy methods (opencode, 2026-12-16; not all verified in full text):**
- Visual hull and space carving (Laurentini 1994; Kutulakos & Seitz 2000; Schick & Stiefelhagen
  2009). Free-space carving only removes a shadow if some camera actually sees free space there.
  That explains our south-row false block: no camera sees past that row. Visibility reasoning
  needs an occluder model, which is what the triangulated faces give us.
- Multi-view people occupancy (POM, Fleuret 2008; MVDet/SHOT/MVDeTr/3DROM 2021–22).
  - These use several height planes; 3DROM uses 0/15/30/60/90 cm, close to our HULL_Z.
  - Phantoms are rejected by consistency across views, not by the angle between views alone.
- Footprints from sparse points:
  - Convex hull and rotating calipers give minimum-area or δ-covered rectangles (rectangles with no
    large empty part), which matters so a box does not cover aisles.
  - Adaptive alpha shapes use α = 1.4 × the mean distance to the 8 nearest neighbours (BFEL 2026).
  - ProxyRecon 2024 uses a layered convex hull of SfM points as the footprint.
- Retail with fixed cameras: CVPR 2026 tutorial on checkout-free retail. It calibrates a fixed
  ceiling camera network from empty-store frames (LoFTR → GLOMAP SfM → metric floor plane →
  per-height homographies). This is the closest public pipeline to ours.
  - MVRackLay / RackLay (2021–22) predict rack footprints, but from moving monocular cameras.
- Implication: our tri approach (faces → paired / extruded Manhattan boxes) fits this literature.
  If a box covers aisles, use δ-coverage / alpha shapes for irregular fixtures.


### 2026-12-16 (night): tri shelves on all 8 MMPTrack retail scenes

**Settings:**
- `shelf_points` uses the original calibration and FlexGlue `--rematch`.
- homography: `--max-range 12 --hull-max-free 1`.
- vectorize: `--obstacle-source tri --outline-min-votes 2 --outline-near-fixtures 2.0`.
- Faces come from Manhattan line extraction (histogram peaks per axis, runs split at 0.4 m gaps).
- The first version used 20 cm component linking. On retail_0 it gave 3 faces, 0 pairs and 1 big fake block, so it was replaced.
- Outputs are on Drive in `MyDrive/c2d_results/mmp_tri_8scenes/`:
  - per scene: `<scene>_store_map.png`, `eval_overlay.png`, `store_map.json`, `eval.json`, `tri_report.json`, `mmp_check.json`.

| scene | outline m² | coverage | false_obstacle | obstacle_on_walkway | core_on_walkway | obstacles | faces / pairs | d_est m | problems |
|---|---|---|---|---|---|---|---|---|---|
| retail_0 | 71.2 | 1.000 | 0.015 | 0.055 | 0.000 | 3 | 20 / 2 | 0.43 | 5 |
| retail_1 | 61.3 | 0.815 | 0.035 | 0.087 | 0.000 | 4 | 18 / 4 | 0.55 | 6 |
| retail_2 | 65.1 | 0.897 | 0.002 | 0.007 | 0.000 | 2 | 19 / 2 | 0.63 | 0 |
| retail_3 | 70.2 | 0.890 | 0.059 | 0.181 | 0.272 | 3 | 28 / 3 | 0.39 | 0 |
| retail_4 | 69.6 | 0.999 | 0.004 | 0.019 | 0.000 | 2 | 19 / 3 | 0.45 | 1 |
| retail_5 | 70.2 | 1.000 | 0.038 | 0.163 | 0.064 | 3 | 20 / 3 | 0.68 | 1 |
| retail_6 | 72.6 | 1.000 | 0.001 | 0.003 | 0.000 | 3 | 19 / 3 | 0.40 | 1 |
| retail_7 | 69.9 | 0.969 | 0.006 | 0.015 | 0.000 | 2 | 21 / 4 | 0.75 | 2 |

**retail_0 compared with the hull (v3):**
- false_obstacle 0.014 → 0.015; obstacle_on_walkway 0.027 → 0.055. The walkway numbers are similar.
- The map is much better:
  - The central island is now one clean box (0).
  - The south row is a thin strip (1).
  - The fake block south of the row is gone.
- Remaining problems:
  - A small leftover box (2) near the aisle.
  - The outline still self-intersects and has tilted edges, both inherited from the outline step.

**Weak scenes:**
- retail_3: core_on_walkway 0.272. Obstacle 0 is a wedge, not a box: carving cut a diagonal, so people walk through it. Next: take the box from the faces and do not carve it diagonally, or carve only by whole cells along the axes.
- retail_5: obstacle_on_walkway 0.163. Not inspected yet.
- retail_1: coverage 0.815. The outline misses part of the walk area.

**Spread of d_est:** 0.39–0.75 m across scenes. Each scene has 2–4 pairs, so the estimate is noisy.

### 2026-12-16: monocular depth test (retail_0, 6 backgrounds; diagnostic script `c2d_depth_test.py` on Drive root)
- Method:
  - Scale each camera's depth to the calibrated floor (median ratio over floor pixels within 12 m).
  - Then compare it with the triangulated FlexGlue points that are the visible surface (within 30 % of the depth).
- **Depth-Anything-V2-Metric-Indoor-Large:**
  - Floor error after scaling is small: median relative error 0.8–5.7 %, worse at the image edge on cams 3 and 6. Scale 0.69–0.75.
  - Against the triangulated shelf points the error is large: **median 0.22–0.75 m, p80 0.37–1.13 m**.
  - Only 61–88 % of points are within 30 %.
- **DepthPro-hf:**
  - Floor error is 22–35 % even after scaling.
  - The scale is about 20, so the output is probably not metric in our usage; check before trusting it.
- **Conclusion:**
  - Monocular depth fits the floor but puts shelves 20–75 cm off.
  - It is too coarse for shelf faces (target ≤ 10–15 cm), so it is not used as a point source.
  - It could still give a rough "something tall here" occupancy prior, or walls on NVIDIA scenes (which have real walls). Not pursued.


### 2026-12-17: tri shelves v8 (axis-only shelves), 8 MMPTrack scenes

**What changed and why (each step measured on the same rebuilt data):**
- Pipeline cache: the Colab runtime was deleted after the first 8-scene run, so prep, SAM 3 seg and FlexGlue refine
  were rebuilt (`c2d_rebuild.sh`, ~35 min on T4).
  - The cache is now on Drive at `c2d_results/mmp_cache/mmp_cache.tar.gz` (64 MB: data/hf, data/raw, seg_mmp2, refine_mmp2).
    Untar it into /content/c2d to skip the rebuild.
  - The rebuilt data gives exactly the same v6 numbers.
- Axis carving (`_carve_axis`), free-band pair validation, and skipping tidy for tri: **worse** in every scene
  (obstacle_on_walkway up to 0.31). Tidy's clipping to floor and outline is what keeps boxes off walkways.
- Tidy back, plus strip-free threshold 0.3: better, but tidy re-introduced diagonal edges (up to 43°).
- **v8** = tidy, then `_axisify_tri`: rasterise at 10 cm in the Manhattan frame, close/open, axis contours, then remove
  steps < 20 cm. All 180 tests pass.

| scene | coverage | false_obstacle | obstacle_on_walkway | core_on_walkway | obstacles | pairs | d_est m | v6 walkway / core |
|---|---|---|---|---|---|---|---|---|
| retail_0 | 1.000 | 0.006 | 0.026 | 0 | 2 | 2 | 0.43 | 0.055 / 0 |
| retail_1 | 0.815 | 0.012 | 0.036 | 0 | 3 | 4 | 0.55 | 0.087 / 0 |
| retail_2 | 0.897 | 0.004 | 0.016 | 0 | 2 | 3 | 0.41 | 0.007 / 0 |
| retail_3 | 0.890 | 0.021 | 0.083 | 0 | 3 | 5 | 0.39 | 0.181 / 0.272 |
| retail_4 | 0.999 | 0.001 | 0.003 | 0 | 2 | 4 | 0.68 | 0.019 / 0 |
| retail_5 | 1.000 | 0.017 | 0.055 | 0 | 2 | 3 | 0.68 | 0.163 / 0.064 |
| retail_6 | 1.000 | 0.001 | 0.004 | 0 | 2 | 3 | 0.40 | 0.003 / 0 |
| retail_7 | 0.969 | 0.000 | 0.000 | 0 | 2 | 4 | 0.50 | 0.015 / 0 |

- No obstacle problems in any scene; all shelf edges are axis-aligned.
- Images are on Drive in `c2d_results/mmp_tri_v4/` (store_map.png, eval_overlay.png, json per scene).
- Open:
  - **Outline:** still self-intersecting, with 3–10° tilted edges in several scenes.
  - **retail_1 coverage:** 0.815.
  - **retail_3 island:** the island box covers only the left half; the right half is unknown floor.
  - **Run extents:** a stray point within 7.5 cm of a face line can extend the run by up to 0.5 m.
  - **d_est:** varies 0.39–0.68 m between scenes.

### 2026-12-22 (evening): people from a detector, Vinamilk look, street

**Person detection, retail_0** (`people_detect.py`, `people_track.py`, `scripts/colab_people_t4.sh`; Colab T4, pretrained RT-DETR v2 r50, no
training): 6 cameras, every 3rd frame, 10,548 images, 64,132 boxes. Against the MMPTrack labels (7 people, 12,262 positions, match within 0.5 m):

| Setting | Recall | Precision | MOTA | IDF1 | ID switches | Tracks | Mean error |
| --- | --- | --- | --- | --- | --- | --- | --- |
| first run (fuse within 0.6 m, one camera enough) | 0.986 | 0.367 | -0.75 | 0.08 | 416 | 68 | 0.19 m |
| now (1.2 m, >= 2 cameras, a track starts with 3, score >= 0.6) | 0.951 | 0.911 | 0.85 | 0.41 | 61 | 26 | 0.17 m |

- The extra people were mostly one person placed > 0.6 m apart by different cameras (feet hidden behind shelves).
- **The settings were chosen on this same recording**: not yet checked on another one, so expect lower numbers elsewhere.
- Position is usable, identity is not: 7 people become 26 tracks. The torso colour histogram is too weak; next step is a person re-ID model.
- Staff / customer is still set by hand. MMPTrack has no Vinamilk uniforms, so that classifier needs the company's own images.

**Store page** (`~/code/my-office/store`): `retail_0.html` (labels) and `retail_0_ai.html` (detector). "Cả phố" puts My Office's city around the
store (illustration only). Look after Vinamilk's stores since 12/2023: sources and colours in that folder's README; shelf geometry unchanged.
Drawing a frame takes about 15 ms at 1440 x 860 on the laptop's AMD GPU, street on or off.

### 2026-12-22 (late): store page restyled after My Office
- Light page, office lighting, walls and door on the measured boundary, smooth floor, goods with real shapes, short person labels.
  Shelf position and size are unchanged. Wall height, door, plants and goods are illustration (`my-office/store/README.md`).
- Checked in the browser: 2D, tilted, street, simulated customers, phone width. Store tests 10/10.

### 2026-12-22 (late): what each shelf sells (`my-office/store/plan.js`, `plans/retail_0.json`)
- Shelf -> face ('up' / 'down' on the 2D plan) -> sections left to right, each with one kind of goods and product names. The retail_0 plan is a made-up
  sample: cameras measure the shelf's place, nothing reads the goods yet.
- Used for: labels and packs on the shelf, the log, the choice of advice script, seconds and stops (>= 3 s) of customers per section.
- A section is chosen by where the person stands, not by where they look. With the AI tracks, seconds do not need correct ids; the number of stops
  still suffers from broken tracks.

### 2026-12-22 (night): people keep their id better (OSNet-AIN re-ID), checked on a recording not used for tuning
- `people_reid` (OSNet-AIN x1.0, MSMT17 weights, one vector per box) + `people_identity` (cut tracks where two people come within 0.6 m, then join the
  pieces by appearance; never two pieces at the same time, never faster than 2.5 m/s). Run: `scripts/colab_people_t4.sh`, then `people_track --reid`.
- 7 real people in both recordings, 0.5 m match radius. retail_2 was named as the test recording before any result was seen.

| | IDF1 | id switches | MOTA | precision | recall | ids |
|---|---|---|---|---|---|---|
| retail_0, colour only | 0.471 | 56 | 0.844 | 0.904 | 0.949 | 24 |
| retail_0, re-ID | 0.839 | 19 | 0.905 | 0.957 | 0.949 | 10 |
| retail_2, colour only | 0.355 | 54 | 0.656 | 0.821 | 0.845 | 24 |
| retail_2, re-ID | 0.757 | 38 | 0.721 | 0.870 | 0.852 | 10 |

- `near_m` 1.0 -> 0.6 and `link_sim` 0.6 -> 0.5 were chosen on retail_0 from 144 settings (IDF1 0.710 -> 0.839); on retail_2 they give 0.748 -> 0.757.
- Table rows are without the store boundary; the store page uses it (retail_0: IDF1 0.839, 19 switches, precision 0.958).
- Left on retail_0: 3 of 7 people keep one id throughout; two people (labels 5 and 6) are still mixed up at times, two others get a second id.
- Detector resize on the GPU: about 32 images/s (was about 15). Both recordings: about 15 min of T4, 0.8 CU.
- OSNet weights come from research data (MSMT17): check the terms before commercial use.
- Store page: made-up furniture on floor no camera sees (`my-office/store/mock.js`), dashed outline, can be switched off, never used by rules or counts.

### 2026-12-22 (night): store page for retail_2
- Same room and identical calibration file as retail_0: a second recording of one shop, NOT a second shop. (second_room is the other environment.)
- Layout from the newest retail_2 store map (2026-12-22 checkout run): 2 shelves, 2 furniture footprints (one Zone X), nothing removed by track evidence
  (labels). People: RT-DETR + re-ID inside the store boundary, IDF1 0.757, 38 switches, recall 0.852, precision 0.870, 10 ids for 7 people.
- Files: `data/output/verify_retail_2/`, `my-office/store/scenes/retail_2_ai.json`, `plans/retail_2.json` (made-up goods, copy of retail_0),
  page `data/output/store_view/retail_2_ai.html`. No camera clip on this page yet (needs Colab: `mmp_clip`).
- Footprints projected on the background frames (`obstacles_2_3_on_cameras.jpg`): #3 is a parked cart, #2 lies mostly on another cart. The wooden desk with the
  register (about (-0.2, -1.0)) is between them and is on no layout: the checkout is still missing in retail_0 and retail_2.

### 2026-12-22 (late night): surroundings measured, door guessed, stock room and houses instead of made-up furniture
- User's decision: no fake shelves or furniture inside the shop. `mock.js` (same day) is removed; the space is filled by a closed stock room (no camera, only
  simulated staff walk in and out) and by row houses around the shop in the street view. Both are labelled as simulated on the page.
- Measured by hand on the 6 background images with the calibration (`my-office/store/surroundings/mmp_retail.json`): checkout desk 1.5 x 0.76 m at (-0.25, -1.11)
  (the +x front leg from 3 cameras agrees within 4 cm), white desk, 2 round tables, 2 stacks of crates, clothes rail, and for retail_2 two parked carts
  (they explain its Zone X; retail_0's X01 is an item on the desk). Only the desk leg was checked across cameras; the other items come from 1-2 cameras, about 0.3 m.
  These are page inputs, not pipeline output (the checkout became automatic on 2026-12-23, below).
- Yellow tape on the floor marks the sales area: about x -1.4..4.8, y up to 2.6. Recorded people stay inside it up to 0.3 m.
- Door: guessed (`guessDoor`): the widest free lane on the street wall, near where people walk, on seen floor: (5.3, 4.5) in retail_0, (5.2, 4.9) in retail_2.
- Recorded positions inside the desk footprint: 405 of 12,136 (retail_0) and 158 of 10,139 (retail_2), median 0.10 and 0.04 m deep; carts in retail_2: 438, 0.12 m.
- The floor no camera saw is drawn like the rest; "Vùng camera không thấy" shows it on request (off by default).
- Checks: 15 store tests pass; one frame takes 9.8 ms inside, 17 ms in the street view (850 x 804, laptop AMD GPU, median of 40). Frame rates read in the
  app's browser pane are throttled and mean nothing.

### 2026-12-23: checkout counter found automatically; analysis pane on the store page
- `python -m camera2d.checkout desks` (GPU, all desk / table / counter instances per image) and `checkout counter` (CPU, a few seconds): register located by
  2+ cameras -> desk mask under it per camera -> rectangle + top height that explain the masks (`fit_counter`) -> median over recordings of the room.
- Masks: Grounding DINO base + SAM 2.1 large (ungated, no Drive needed) on the clean images recovered from the register check JPEGs; T4, about 4 s per image.
  Not run with SAM 3. Raw calibration (the same file for all recordings), not the refined one.
- Per recording: retail_0, 5, 6, 7 fit well (cost 0.06-0.12) and agree within 4 cm of each other; 1, 2, 3, 4 fit badly (0.20-0.29) because a bag, cart or
  person hides the top. `GOOD_COST = 0.15` separates them; it was chosen on these same 8 recordings, so it is not validated elsewhere.
- Room counter: centre (-0.303, -1.064), 1.53 x 0.75 m, 1.9 deg, top 0.96 m. Hand measurement: (-0.25, -1.11), 1.5 x 0.76 m: centres 7 cm apart. Projected on
  cameras 1, 2, 5 it follows the desk's edges in the 6 recordings drawn (0-5), so the desk did not move.
- Checkouts per layout, retail_0..7: before 0 1 0 2 2 1 0 0, now 1 in each (`data/output/counter/`). retail_3 still has 1 shelf of 2 (the lump that used to be
  labelled checkout is now transient). The counter is written into finished maps (`put_counter`), not yet part of the Colab scene script.
- second_room: only one camera sees a register, so no counter there (2 are needed).
- Store page: "Phân tích" pane (people over time, use of time, sections looked at longest, one strip per person), 5 figures, heat and path layers, CSV. Recorded people
  only, those marked as staff left out. retail_0: 6.9 people on average, peak 8, 142 looks of 3 s or more, 11 counter visits (5 s or more within 1 m).
  Ids are tracker ids (10 for 7 real people), so per-person figures are per id. Goods names are the sample plan. 16 store tests pass.

### 2026-12-23: do the people on the map move when the real ones do?
- The page's earlier video was a time-lapse (100 pictures for 351 s, one every 3.5 s), so movement could not be compared with it.
- `python -m camera2d.people_motion` pairs tracks with the dataset's labels frame by frame (closest pairs, at most 1 m apart; speed over +-0.5 s):
  | | retail_0 | retail_2 |
  |---|---|---|
  | labelled people with a track within 1 m | 97.4% | 91.7% |
  | label walks (>= 0.4 m/s), track moves (> 0.25 m/s) | 91.8% | 93.8% |
  | label stands (<= 0.15 m/s), track stands | 88.1% | 85.9% |
  | position error, median / 90% | 0.15 / 0.34 m | 0.16 / 0.43 m |
  | correlation of speed, best time shift | 0.70, 0.2 s | 0.71, 0.2 s |
  Identity is not checked here (see IDF1); pairs are made anew each frame. The 0.2 s shift is one tracker step and the correlation hardly depends on it.
- Head count checked once a second (people on the map vs labelled): equal in 76% of seconds for retail_0 (too many 9%, too few 15%) and only 39% for
  retail_2 (too many 25%, too few 36%). Example, retail_2 at 75 s: track 9 has no labelled person, track 7 is 1.1 m off. Fixed the same day, see below.
- `scripts/colab_clip.sh`: real-time clips (every 3rd frame at 5 fps, cameras 1, 2, 3, 5: together they have 99.9% of labelled positions in view, occlusion not counted),
  nothing drawn on them. The store page draws each person's place from the map on the video (`store/overlay.js`), so a mismatch shows directly.

### 2026-12-23 (later): right number of people (`people_follow.py`)
- Causes found on the video: (1) every frame was fused on its own and whoever fewer than 2 cameras saw was dropped, though at least one camera has a box
  on 99% of labelled people; (2) in retail_2 a person SITS on a chair, and a fixed head height of 1.65 m put them somewhere else for each camera;
  (3) raw OSNet vectors overlap between people (same 0.66-0.80, others up to 0.70).
- Now: known people take their box in each camera first (one is enough), leftovers from 2+ cameras start somebody new; each box has its own error (sharp
  across the line of sight, poor along it; sizes measured on retail_0); each person has their own height; the recording's mean is removed from the
  re-ID vectors (same ~0.5, others 95% below 0.17); a track no second camera confirms for 6 s, or for 60% of its life, is dropped; hidden up to 10 s and
  back within 1 m = stayed there. `people_track --reid` uses it; without `--reid` the old tracker runs.

  | inside the store boundary | retail_0 before | now | retail_2 before | now |
  |---|---|---|---|---|
  | seconds with the right head count | 76% | 97% | 39% | 92% |
  | ids for 7 people | 10 | 7 | 10 | 7 |
  | id switches | 19 | 2 | 38 | 0 |
  | IDF1 | 0.839 | 0.988 | 0.757 | 0.971 |
  | MOTA | 0.906 | 0.976 | 0.721 | 0.942 |
  | walks when the person walks / stands when they stand | 92 / 88% | 95 / 94% | 94 / 86% | 98 / 94% |
  | median error, best time shift | 15 cm, 0.2 s | 12 cm, 0 s | 16 cm, 0.2 s | 13 cm, 0 s |

- What is left: retail_0's 2.5% "too many" equals the share of frames where the labels have 6 people instead of 7. In retail_2 label 4 is missing from
  89 to 106 s while a track is there that is label 4 afterwards; one person is lost for some seconds around 1:20-1:50.
- NOT an independent test: the causes were looked for on retail_2 too. about 10 variations of single settings give 95-97% / 78-92%; without the own height
  retail_2 falls to 44%. The clean number is retail_4's, below. All 7 people are the same room and cameras.
- Tracking takes seconds on a laptop CPU (it was 20-28 s). Old results: `data/output/people/before/`.

### 2026-12-23: independent check on retail_4 (written BEFORE any people result of it was seen)
- Frozen: `people_follow.py` e556e1f5, `people_identity.py` 81595b44, `people_track.py` 69238edd (sha256), default settings, boundary from
  `data/output/counter/retail_4/retail_layout.json`. Main number: share of seconds with the right head count; then IDF1, id switches, MOTA.
  Scored once; whatever comes out is reported, and later fixes made from it do not count as independent.
- Result (461 s, 7 people, same code hashes): **right head count in 89.7% of seconds** (too many 3.3%, too few 6.9%), **IDF1 0.970**, 8 id switches,
  MOTA 0.968, recall 0.981, precision 0.987, 8 ids for 7 people, median error 11 cm (90% below 25 cm); walks 96% / stands 95% agreement, no time shift.
  Without the store boundary the scores are the same, so the layout did not help. Colour-only tracker on the same boxes: IDF1 0.433, 80 switches, 29 ids.
- Longest mistakes: one person missing at 93-106 s and 219-238 s; a person too many for 2-5 s at 194, 264, 299, 307 s (33 of 2305 frames have 6 labels).
- Still the same room, cameras and kind of actors: says nothing yet about another shop (second_room is the next honest test).
- Run: `scripts/colab_people_clip_t4.sh` (people on the T4, clip on its CPU, side by side): about 13 min, 0.4 CU. Page: `store_view/retail_4_ai.html`
  (made-up goods; seen/unseen floor taken from retail_0, same cameras).

### 2026-12-23: another shop, second_room_0 (written BEFORE any people result of it was seen)
- First test outside the retail room: other room, other 4 cameras, people sitting at tables. Frozen: the same `people_follow.py` e556e1f5,
  `people_identity.py` 81595b44, `people_track.py` 69238edd, default settings, boundary from `data/output/new_cafe/retail_layout.json`.
- Main number: share of seconds with the right head count; then IDF1, id switches, MOTA. Scored once and reported whatever it is; also without the boundary.
- Result (501 s, 7 people, same three code hashes): **right head count in 94.2% of frames** (too many 5.8%, too few 0%), **IDF1 0.989**, 1 id switch, MOTA 0.979,
  recall 0.994, precision 0.985, 8 ids for 7 people, median error 19 cm (90% below 37 cm); walks 95% / stands 99% agreement, no time shift.
  Without the boundary the same (IDF1 0.989, same head count). Longest errors: one or two people too many in the first 21 s, where the labels hold 5-6 people.
- Position error is larger than in the retail room (19 vs 11 cm). People mostly sit or stand here (695 walking against 15118 standing samples), so this is an easier
  test of identity than a busy shop. Still MMPTrack: staged, a fixed group; no shop with people coming and going has been tested.
- Head count is now a tool with tests: `python -m camera2d.people_count` (gives retail_4's 89.7 / 3.3 / 6.9% again).

### 2026-12-23: separate project `~/code/layout-building` (GitHub Laptq201/layout-building, private)
- `pipeline/` = the modules of this repo that are in use, their tests and the Colab/Kaggle scripts; `viewer/` = the 3D page with its own characters, light (day, sunset, night)
  and street, no modules of My Office. No data, video or agent files. The GitHub repository uses SHA-256 objects: a clone made with `git init` needs `--object-format=sha256`.

### 2026-12-23: store page redesigned

Video and map side by side, one timeline lane per person, linked selection, automatic best camera, guided tour. Interactions (stood together,
walked together, met at the counter) come from positions only; the words in the bubbles are illustration (the videos have no sound) and are
labelled so. Checked: 23 store tests, desktop 1440 and 1280, phone 390 px, video-map gap at most 0.15 s, 59 fps. Interactions were
compared with the video on 12 still frames by eye, not measured. Details: `my-office/store/README.md`.

## Open items / next
1. Review and test Haiku's `shelf_points` + `obstacle_source=tri`, run retail_0, then all 8 retail
   scenes. Report a table (coverage, false obstacle, obstacle on walkway, outline m², shelves found).
2. Read the opencode research (MMPTrack calibration and distortion docs; shelf mapping and
   visual-hull shadow handling), then adjust the spec.
3. Lens distortion: decide whether to estimate it (edge spread up to 46 cm).
4. Outline self-intersection / tilted-edge problems that `assert_clean` still reports.

### 2026-12-17: outline clean-up (`rectify_outline`) and the `_trace_grid` diagonal bug
- `rectify_outline` (spec `docs/specs/spec_rectify_outline.md`): a last outline step. It snaps near-axis edges, rasterises at 5 cm, and re-traces the outline (which unions self-intersection loops). A guard keeps the input if the result still has problems or the area moves > 10 %.
- On real data the guard rejected every outline. The re-traced piece itself had tilted edges.
- **Root cause, in `_trace_grid` (used by `rectilinear_outline` since the start):**
  - `findContours` runs through pixel centres, so every concave corner gets a 1-px diagonal step.
  - `remove_steps` assumes axis edges and turned these diagonals into edges tilted up to ~40°.
  - Fix: insert an axis corner for each diagonal step. Commit "_trace_grid: replace 1-px diagonal contour steps".
- 186 tests pass. One synthetic test now counts only walls ≥ 1 m, because a rotated room corner keeps a 0.5 m jog.
- Same BEV, `--obstacle-source tri --outline-min-votes 2 --outline-near-fixtures 2.0`. Outputs are on Drive in `c2d_results/mmp_outline_rect2/`; the v8 baseline is in `mmp_outline_v8/`. The BEV cache is in `c2d_results/mmp_cache/bev_tri.tar.gz`.

| scene | outline m² v8 → new | coverage v8 → new | obstacle_on_walkway v8 → new | core v8 → new | problems v8 → new |
|---|---|---|---|---|---|
| retail_0 | 71.1 → 60.1 | 1.000 → 0.876 | 0.026 → 0.013 | 0 → 0 | 5 → 0 |
| retail_1 | 60.8 → 57.3 | 0.815 → 0.755 | 0.036 → 0.024 | 0 → 0 | 6 → 0 |
| retail_2 | 64.6 → 58.6 | 0.897 → 0.887 | 0.016 → 0.016 | 0 → 0 | 0 → 0 |
| retail_3 | 69.8 → 58.5 | 0.891 → 0.801 | 0.085 → 0.105 | 0 → 0.039 | 0 → 0 |
| retail_4 | 69.1 → 60.1 | 0.999 → 0.958 | 0.003 → 0.013 | 0 → 0 | 1 → 0 |
| retail_5 | 69.1 → 58.7 | 1.000 → 0.961 | 0.055 → 0.036 | 0 → 0 | 1 → 1 (obstacle vertex outside outline) |
| retail_6 | 72.2 → 58.2 | 1.000 → 0.947 | 0.005 → 0.005 | 0 → 0 | 1 → 0 |
| retail_7 | 69.5 → 61.5 | 0.969 → 0.959 | 0.000 → 0.006 | 0 → 0 | 2 → 0 |

- All outline problems are gone: no self-intersection, every edge axis-aligned.
- But the outline lost 4–14 m² per scene, and walkway coverage dropped by up to 0.12 (retail_0, retail_3).
  - The old diagonal artefacts, through `manhattanize` (which picks the corner outside the envelope), were inflating the outline. That happened to cover walk area the cameras saw with fewer than 2 votes.
- Next:
  - Find where the area goes, stage by stage: envelope → trace → manhattanize → push → close → straighten.
  - Then decide how to extend the outline to real walls (shadow, or the hull) instead of relying on the artefact.

### 2026-12-17: shelves against a wall (`shelf_back`, spec `docs/specs/spec_shelf_back_wall.md`)
- **Idea (from the user, who knows the scenes):** the south shelf row stands against the wall, so there is no floor behind it.
  - Rule: an elongated tri shelf qualifies when its back side shows almost no seen floor (< 5 % within 5 m, no other obstacle there) and its front side faces a walkway (≥ 30 % seen floor).
  - The outline is cut at its back line, and grown along the shelf while the same test holds.
  - That wall is drawn dashed as an assumed wall ("wall (assumed: shelf against wall)").
- **First version** took only one-sided (extruded) shelves and selected nothing.
  - In all scenes the wall row is detected as PAIRED (faces = 2, about 0.4 m).
  - On retail_0 its back side has 3.2 % seen floor and its front 81 %. The island has seen floor on both sides.
  - Rule widened: paired shelves too; the back is the less-seen side, and the shelf keeps its measured depth. 193 tests pass.
- **8 scenes, compared with the rect2 run on the same BEV.** Outputs are on Drive in `c2d_results/mmp_outline_sb2/`.

| scene | backed | outline m² | unknown m² | coverage | obstacle_on_walkway | problems |
|---|---|---|---|---|---|---|
| retail_0 | 1 | 60.1 → 52.0 | 19.8 → 11.7 | 0.876 → 0.877 | 0.013 → 0.015 | 0 |
| retail_1 | 1 | 57.3 → 49.0 | 22.3 → 14.0 | 0.755 → 0.759 | 0.024 → 0.024 | 0 |
| retail_2 | 1 | 58.6 → 51.3 | 19.7 → 12.3 | 0.887 → 0.893 | 0.016 → 0.015 | 0 |
| retail_3 | 0 | 58.5 | 21.7 | 0.801 | 0.105 | 0 |
| retail_4 | 1 | 60.1 → 54.0 | 20.5 → 14.2 | 0.958 → 0.961 | 0.013 → 0.009 | 0 |
| retail_5 | 1 | 58.7 → 53.4 | 18.8 → 13.1 | 0.961 → 0.965 | 0.036 → 0.036 | 1 → 0 |
| retail_6 | 1 | 58.2 → 51.7 | 18.3 → 11.6 | 0.947 → 0.951 | 0.005 → 0.005 | 0 |
| retail_7 | 1 | 61.5 → 55.3 | 19.0 → 12.7 | 0.959 → 0.960 | 0.006 → 0.004 | 0 |

- About 6–8 m² of unseen floor behind the row is removed per scene, and coverage does not drop.
  - So no one walks behind the row, which supports the user's hypothesis.
  - The lab "walls" 2–3 m behind the row are no longer in the outline.
- Still open:
  - retail_0: a gray unknown block remains south-east of the row. The cut stops at the row's east end, because the strip beyond it has seen floor.
  - retail_3: no shelf qualifies. Check its row.
  - Possibly: snap the wall row's length to the parallel island (user: the two rows are parallel).

### 2026-12-17: walls from monocular depth (YOLO26-depth x, Depth-Anything-V2 Metric Indoor Large)
- Why: FlexGlue finds no matches on plain white walls, so the wall behind a shelf is only assumed (shelf_back).
- Method (diagnostic script `c2d_depth_wall.py` on Drive root; outputs in `c2d_results/depth_walls/`):
  - Per camera, the depth is scaled to the calibrated floor.
  - SAM "wall" pixels and unlabeled pixels are back-projected to 3D (0.3–2.6 m high, < 12 m away).
  - Vertical planes are found in the store frame: histogram peaks per axis, needing ≥ 2 cameras with ≥ 300 points each and ≥ 1 m extent.
  - The planes are compared with the shelf_back line.
- Accuracy against the triangulated shelf points (median over cameras and scenes):

  | model | error vs triangulated points | floor error after scaling |
  |---|---|---|
  | YOLO26-depth | 0.40–0.60 m | 2.9–4.6 % |
  | DA-V2 | 0.30–0.44 m | 1.8–2.6 % |

- Planes behind the shelf_back line (7 scenes with a wall-backed row):
  - YOLO26: one plane 0–0.3 m behind the back line in every scene (2–5 cameras).
  - DA-V2: first plane 0.26–0.6 m behind (2–3 cameras), a second one at 0.9–1.1 m. In retail_2 and retail_4 a third plane appears at 2.1–2.3 m.
- Reading:
  - Both models agree that something vertical stands within about 0.6 m behind the row. That fits "shelf against a wall", or a wall with a narrow gap.
  - But the offset is within the depth error (0.3–0.6 m), so they cannot separate the wall from the back of the shelf.
  - Many "planes" also cut through the walkway inside the store. These are smeared depth points, not walls. So plane detection on depth alone is not reliable.
- Decision: depth is not used as a wall source. It is at most weak support that the wall-backed rule is right (no clear free space behind the row).

### 2026-12-17: depth fused with triangulation (`c2d_depth_fuse.py`, outputs in `c2d_results/depth_fuse/`)
- User's point: depth should complement triangulation, not replace it.
- Per camera, the depth is corrected with known-depth anchors:
  - floor pixels (calibrated plane, weight 0.3);
  - the triangulated FlexGlue points from pairs that include this camera (weight 1).
- Model: log(z/d) = smooth quadratic in (u, v) + b·log d, Huber-robust least squares.
- Held-out test: tri anchors in one of 5 vertical image strips are hidden, then predicted. The median error is compared with floor-only scaling.

  | model | floor-only scaling | fused | fused p80 |
  |---|---|---|---|
  | DA-V2 | 0.36–0.47 m | **0.13–0.15 m** | 0.24–0.27 m |
  | YOLO26-depth | 0.44–0.75 m | 0.14–0.37 m | 0.49–0.86 m |

- Multi-view free-space check on wall and unlabeled points:
  - A point is dropped if another camera sees farther through it, and kept if at least one other camera agrees within 0.25 m + 5 %.
  - This keeps about 25 % of the points (DA-V2).
  - It cuts the planes found from 12 to 5–12, and the planes lying on a GT walkway from 4–7 to 2–7. Some smear remains.
- Plane behind the shelf_back line (DA-V2, after the check):
  - 6 of 7 scenes: 0.12–0.34 m behind it (2–3 cameras).
  - retail_1 and retail_6 also show a plane at about 0 m, which is the shelf back itself.
- Reading:
  - DA-V2 fused with triangulation is about 3× more accurate than floor scaling, at about 0.13 m.
  - That is good enough to see a wall standing 0.1–0.35 m behind the row, i.e. a narrow gap or a wall against the shelf.
  - YOLO26-depth is clearly worse here.
  - Planes from depth alone still give some false walls on walkways. Use depth as evidence near the outline (confirm or place an assumed wall), not as a free-standing wall source.

### 2026-12-17: align parallel shelf rows (align_rows, spec_align_rows.md), run al2
- Rule (agreed with the user): extend the shorter of two parallel rows to the longer row's end, unless the extension covers seen floor (≥ 10 %).
- First run (al1): 0 rows aligned.
  - The wall row's missing west end lies in an unseen corner, outside the seen outline, so the "inside the outline" check refused it.
  - Fix: the strip must lie inside the outline's convex hull, and the outline grows to hold the aligned row (`grow_outline_to_rows`, 5 cm grid, re-trace guarded against outline problems).
- Results (al2):

  | scene | row extended (m) | coverage (sb2 → al2) | obstacle on walkway |
  |---|---|---|---|
  | retail_0 | 12.07 → 10.50 (1.57) | 0.877 → 0.889 | 0.014 → 0.034 |
  | retail_1 | 1.48 | 0.759 → 0.764 | 0.023 → 0.028 |
  | retail_2 | 1.37 | 0.893 → 0.888 | 0.015 → 0.013 |
  | retail_3 | no wall row | 0.801 | 0.105 |
  | retail_4 | 1.51 | 0.961 → 0.962 | 0.009 → 0.008 |
  | retail_5 | 0.99 | 0.965 → 0.966 | 0.037 → 0.032 |
  | retail_6 | 1.25 | 0.951 → 0.949 | 0.005 → 0.004 |
  | retail_7 | 1.49 | 0.960 → 0.960 | 0.004 → 0.004 |

- Every scene: the island's other end stays short. Its strip is 92–100 % seen floor, so there is a real walkway past the island's end.
- 0 outline problems everywhere.
- retail_0's obstacle-on-walkway rose by 0.02: some GT people tracks pass the extended end. Watch it when people tracks feed the layout.
- Images: `c2d_results/mmp_outline_al2/`.

### 2026-12-17: main map + buffer zones, floor at shelf-row ends (spec_main_map_buffer.md), run mb1
- Main map = seen floor + inferred floor + shelves + row-end floor, closed by 0.5 m and with holes filled.
- Row-end floor continues the band across a pair of parallel rows (both rows and the aisle) past the shorter row's end, up to 3 m.
- Buffer = the rest of the outline. It is not filled: drawn as a dashed outline with a "buffer" label, and walls along it are drawn thin and dashed.

  | scene | main m² | buffer m² (zones) | row-end m² | unknown inside main m² (was) |
  |---|---|---|---|---|
  | retail_0 | 45.2 | 7.7 (1) | 1.4 | 2.7 (12.3) |
  | retail_1 | 41.1 | 8.6 (2) | 3.4 | 2.0 (14.5) |
  | retail_2 | 44.9 | 7.4 (1) | 1.4 | 3.6 (12.1) |
  | retail_3 | 39.6 | 19.1 (2) | 0 | 2.6 (21.7) |
  | retail_4 | 46.5 | 8.5 (3) | 3.4 | 2.2 (14.6) |
  | retail_5 | 46.5 | 7.7 (3) | 2.6 | 2.8 (13.1) |
  | retail_6 | 44.1 | 8.2 (3) | 1.1 | – |

- retail_0: the south-east block behind the wall row's east end is now a buffer zone; the strip at the row's end is row-end floor.
- Walkway metrics are unchanged (coverage, obstacle-on-walkway as in al2).

### 2026-12-17: entrances from people tracks (`c2d_entrances.py`, outputs in `c2d_results/entrances/`)
- A track that starts (birth) or ends (death) more than 30 frames away from the clip's first or last frame marks a place where people enter or leave. Events are clustered at 0.6 m.
- MMPTrack has only 7–10 actor tracks per clip, so there are few events.
- Clusters of ≥ 3 events appear in retail_1 (4 events), retail_4 (4) and retail_6 (6). All three sit at the same world spot, about (−1.3, −0.3) m, within 0.1–0.3 m of the west outline edge, at the west end of the aisle between the island and the wall row.
- retail_0, 2, 5, 7 have 1 birth and 1 death each (no cluster); retail_3 has none.
- No SAM "door" blobs were found (0 in all scenes), so there is no second source.
- Reading: the entrance is at the west end of the row pair (the aisle mouth), not in the south-east buffer block. It is consistent across three recordings of the same store.

### 2026-12-17 (paused): rectangular outline + entrances, not run yet
- Code committed (214 tests pass): `rect_outline` (spec_rect_outline.md) and `camera2d.entrances` (spec_entrances.md).
- Ready on Drive: `c2d_src_rect1.tar.gz`, `c2d_outline5.sh`, `c2d_rect_ent.sh`.
- To resume: on Colab (CPU), mount Drive, then `bash /content/drive/MyDrive/c2d_rect_ent.sh > /content/re.log`. Outputs go to `c2d_results/mmp_outline_rect1/`.
- Check after the run: the outline is 4 vertices; there are thin slivers outside the rectangle (the traced outline sits about 0.2 m outside the floor, pre-existing); the entrance lands on the west edge in retail_1/4/6.

### 2026-12-18: rectangular outline + entrances run (rect1, outputs in `c2d_results/mmp_outline_rect1/`)
- The Colab runtime dropped after the entrance step of retail_6, so retail_7 has no entrance pass (it had no cluster in the diagnostic anyway). Maps for all 8 scenes are on Drive.
- Outline: 4 vertices in all 8 scenes (`outline_source: rect`). Rectangles are 66.8–76.2 m², close to the traced outline (65.4–72.9 m²).
- Buffer = rectangle minus main map: 17.8–29.4 m² (was 7–9 m² inside the traced outline), because the rectangle's corners are unseen.
- Outside the rectangle (traced outline beyond main's bbox, the south-east seen edge): 6.6–7.9 m², 15.1 in retail_3.
- Entrances: found only in retail_6, a 0.9 m segment on the west edge at the aisle between the island and the wall row (6 events, 0.54 m from the edge).
  - retail_1 and retail_4 have the same cluster at about (−1.3, −0.3), but the rectangle's west edge there is at x ≈ −2.6 / −2.8 (main map reaches further west elsewhere), so the cluster is 1.3–1.5 m from the edge and over the 1 m snap limit.
  - Diagnostic distances were 0.1–0.3 m because they were measured to the traced outline, which follows the floor shape.
  - Possible fix: snap to the main map's boundary (where people actually appear), not to the rectangle.
- Walkway metrics not re-checked (the run's SUMMARY line was lost with the runtime; obstacles are unchanged by rect_outline).

### 2026-12-18: entrances anchored on the main map (runs ent2, ent3; outputs in `c2d_results/mmp_outline_ent3/`)
- ent2 (anchor on the main map boundary, direction from the nearest outline edge): entrances in retail_1, 4, 6 (was only 6). retail_4 came out horizontal, the others vertical: the cluster is almost equally far from the west (1.65 m) and south (1.62 m) rectangle edges.
- ent3 (direction from walking, spec_entrances.md §5b): one entrance in retail_1, retail_4 and retail_6, all at the same place:
  - a 0.9 m segment along y ≈ −0.4, x ≈ −1.8 … −0.7 (retail_1 −1.84 … −0.94, retail_4 −1.58 … −0.68, retail_6 −1.69 … −0.79);
  - 0.12–0.27 m from the main map boundary, 4–6 events each.
- Reading: people enter and leave walking north–south across the edge of the seen floor, from the unseen pocket in the south-west corner beside the west end of the wall row (shelf 1). Whether that is a real door or a camera blind spot cannot be told from the data (no SAM door blob).
- retail_0, 2, 3, 5, 7: no cluster of ≥ 3 events (as in the diagnostic).

### 2026-12-18: fill the store rectangle (run fill1, `--fill-rect`, outputs in `c2d_results/mmp_outline_fill1/`)
- Rule (user): the floor fills every place it can; where something stands it is an object, or a wall at the edge; cells no camera sees are assumed floor (spec_fill_rect.md).
- All 8 scenes: the rectangle is now closed: seen floor 30–38 m², filled floor 20.6–31.6 m², the two shelves, buffer 0, unknown 0, no problems.
- New objects / walls from the multi-view hull: none in any scene. The hull cells off the floor (11–12 m² per scene) all lie within 0.3 m of a triangulated shelf (its multi-view shadow) or are under 0.25 m².
- Assumed floor: 0 everywhere. The bev `seen` layer counts cameras whose *image footprint* covers a cell (no occlusion test); with a 12 m range it covers 252 m², far beyond the store. So "camera covers" vs "no camera" does not separate anything yet; a visibility test (ray not blocked by a shelf or wall) would be needed.
- Walkway metrics unchanged (coverage 0.99–1.0, obstacle-on-walkway 0.004–0.035, retail_3 0.10 as before).
- Entrances (anchored on the main map): retail_1, 4, 6 as in ent3.

### 2026-12-18: second store, MMPTrack second_room_0..3 (run second room fill1, outputs in `c2d_results/mmp_cafe_fill1/`)
- MMPTrack has one retail store (retail_0..7 are the same room); second_room (validation split, 4 cameras) is the nearest other shop. Same pipeline as retail fill1 (prep → SAM 3 → FlexGlue refine → tri → bev → vectorize `--fill-rect` → evaluate → entrances). Cache: `c2d_results/mmp_cache/mmp_cache_cafe.tar.gz` (raw bg, seg_cafe, refine_cafe), so map runs no longer need a GPU.
- First run failed at refine: the fresh runtime had no `flexglue` (now installed by `c2d_cafe.sh`).
- Results (rect m² / seen / filled / obstacles / coverage / obstacle-on-walkway):
  - second_room_0: 42.1 / 24.6 / 15.9 / 3 / 0.98 / 0.28
  - second_room_1: 42.5 / 22.9 / 18.2 / 3 / 1.00 / 0.09
  - second_room_2: 40.0 / 24.3 / 14.5 / 2 / 0.92 / 0.08
  - second_room_3: 34.6 / 21.6 / 12.8 / 1 / 0.93 / 0.15
- No walls, no fill objects, no entrances in any scene.
- Reading: the floor and rectangle are usable (one room of about 6 × 7 m), but the furniture is mostly missed. The room has round tables with chairs and boxes / a cart along the west wall; the tri branch looks for shelf rows (triangulated points on tall planar fronts) and finds only 1–3 small boxes (0.5–1.4 m), not always at the tables. Obstacle-on-walkway is high because people walk and sit right next to the tables.
- Next idea: a furniture path for non-retail rooms: obstacle footprint from the multi-view intersection of SAM table/chair/furniture masks projected at table height (~0.75 m) instead of the floor plane, then round/box fit.

### 2026-12-18: furniture branch on second_room_0..3 (run furn1, `--fill-rect --furniture`, outputs in `c2d_results/mmp_cafe_furn1/`)
- New `camera2d.furniture` (spec_furniture.md): plane sweep of the SAM furniture / goods / cabinet masks at 0.3–1.05 m, multi-view intersection, footprint at the most consistent height, circle or rotated rectangle. CPU, about 1 min per scene from the cached seg.
- SAM on the backgrounds: the round tables are segmented well (furniture 9–11 % of the image); chairs are not a class and some are labelled `person`.
- Footprints are stable across the four recordings (world m, size l × w, z):
  - table at (−1.4, 1.55), 1.25 × 1.0 m, z 0.75: all 4 scenes;
  - long low object at (1.07, −1.07), 1.75 × 0.5 m, z 0.45: all 4 (also a tri box before);
  - boxes / cart along the west wall at (−3.3, 1.9), 1.6–2.1 × 0.84 m, z 0.6: all 4, but outside the store rectangle, so not added to the map;
  - second table near (0.0…0.2, 1.3…1.6): 1.3 × 1.0 m in second_room_0, smaller pieces in 1–3;
  - small piece near (−1.8…−2.2, −1.9): 0.17–0.57 m².
- Map: obstacles 6 / 7 / 5 / 4 (was 3 / 3 / 2 / 1), furniture added 3 / 4 / 3 / 3. Rectangle 40.6–45.0 m².
- Walkway metrics get worse: obstacle-on-walkway 0.42 / 0.25 / 0.27 / 0.15 (was 0.28 / 0.09 / 0.08 / 0.15), false obstacle 0.02–0.105. People sit at these tables, so their foot tracks run under the table edges; in a second room this metric counts seating as a walkway error.
- Open: round tables come out as rectangles (the footprints are ragged, so the circle fill test fails); objects outside the rectangle are dropped instead of growing it; chairs missing.

### 2026-12-18: furniture rev 2 on second_room_0..3 (run furn2, outputs in `c2d_results/mmp_cafe_furn2/`)
- Shape from the convex hull: the main table at (−1.37, 1.52) is now a circle, r = 0.56–0.58 m, in second_room_0 and 1 (second_room_2 still a 1.26 × 0.97 rect: aspect > 1.3). In second_room_0 the circle is not drawn: a tri box already covers more than half of it, so it is skipped as a duplicate.
- Furniture near the outline: the boxes / cart against the west wall (−3.3, 1.9, about 1.8 × 0.84 m) are now on the map in all four scenes. They were inside the store rectangle but outside the traced outline, so the rectangle area does not change (44.1 / 45.0 / 42.0 / 41.1 m²).
- Obstacles 6 / 8 / 6 / 5, furniture 3 / 5 / 4 / 4.
- Walkway metrics improve against furn1: obstacle-on-walkway 0.235 / 0.113 / 0.167 / 0.095 (furn1 0.42 / 0.25 / 0.27 / 0.15; before furniture 0.28 / 0.09 / 0.08 / 0.15), false obstacle 0.02–0.072, coverage unchanged (0.92–1.0).
- Open: a tri box overlapping a furniture circle wins (should furniture replace the tri box in non-shelf rooms?); chairs still missing (SAM has no chair class).
- Colab: new clean runner notebook `MyDrive/c2d_runner.ipynb` (repo `notebooks/colab_runner.ipynb`); the old `sam3_quicktest.ipynb` (223 debug cells) is left as it is.

### 2026-12-18: functional zones, first run (zones1: retail_0..7 + second_room_0..3, `--furniture` everywhere, outputs in `c2d_results/mmp_zones1/`)
- New `camera2d.zones` (spec_zones.md): clusters of obstacles -> zones grown 0.6 m, kind from members + people dwell (track points per 5 cm cell, ring around the members vs the walkway median). Furniture items now carry a SAM class.
- second room works as intended:
  - seating zone around the main table in second_room_0, 1, 2 (dwell ratio 5.7–7.8, 5–7 m²); second_room_3 has none (its table footprint was not found);
  - boxes against the west wall -> storage (dwell 0.0); the long low object and others -> object (dwell ≈ 0);
  - second_room_0 also has a "shelving" zone (a tri box at the second table, dwell 8.9).
  - walkway 22.5–25.7 m² of 41–45 m².
- Retail is not right yet:
  - furniture on retail adds large false boxes over the shelf rows (e.g. retail_1: a 2.7 × 1.3 m box over the island row, class cabinet -> a "counter" zone; retail_4 gets a "seating" zone);
  - the two shelf rows and the furniture bits between them merge into one cluster: one 15–31 m² zone that swallows the aisle, labelled storage (it touches the edge band) with dwell 0.6–1.3;
  - shelving never fires: people walk around the whole store, so the ring dwell is only 0.6–1.7 × the walkway median (walk_ref is 2–5 points per cell, coarse).
- obstacle-on-walkway on retail rose with the false furniture (0.08–0.34, was 0.004–0.035 in fill1).
- Next: drop furniture items that overlap a tri shelf; one zone per shelf row (do not link shelf rows through the aisle); dwell from stopped points (slow track segments) instead of all points.

### 2026-12-18: functional zones rev 2 + 3 (zones2, zones3; outputs in `c2d_results/mmp_zones2/`, `mmp_zones3/`)
- Rev 2 (bbd2612): furniture overlapping a tri shelf by > 20 % is dropped; tri boxes never link directly (one zone
  per shelf row); dwell = density of stopped points (within 0.2 m for ±5 frames) in the ring vs the walkway.
  - Retail: false furniture boxes gone (rect 65–73 m², was 78–89), shelf rows are separate zones, "shelving" now
    fires (stop density ratio 2–7). But a small item beside a row still set the kind (counter / seating rows), and
    the second room table item was dropped by the tri rule, so the table zone read "shelving".
- Rev 3 (bf2a1fe): kind from the main (largest) member; a skipped furniture item tags the tri box it overlaps
  (furn_class / furn_z), and a compact tagged box (≤ 2.5 m², aspect ≤ 2.5) at table height is a table.
- zones3 result:
  - retail_0..6: every shelf row is "shelving" (retail_6 one row + a storage zone); retail_7 rows below the dwell
    threshold (ratio 1.2–1.3) -> storage / object. retail_3 still has one "seating" (a furniture item at table
    height, likely a cart or display table). retail_0 has one small "interaction" zone.
  - second_room_0, 1, 2: the main table is "seating" (ratio 4–5); the second table in 0 and 1 is a tri box with no
    furniture tag -> "shelving" (should be seating); boxes on the west wall -> storage; the long low object -> object.
    second_room_3: no seating (table never detected).
  - walkway: retail 47–54 m², second room 24–28 m². obstacle-on-walkway retail 0.004–0.22, second room 0.02–0.14.
- Open: tri boxes in a second room-like room that no furniture item tags (second table); retail_7 dwell threshold.

### 2026-12-18: functional zones rev 4 (zones4, outputs in `c2d_results/mmp_zones4/`)
- Rev 4 (57418b0): a furniture item covering a tri box tags it even when the "half covered" rule would skip it;
  a tagged tri box is a table when area <= 2.5 m2 and long side <= 1.6 m (aspect test dropped).
- second room: both tables are now "seating" in second_room_0 (ratio 5.1, 8.2) and second_room_1 (4.6, 6.1); second_room_2
  one seating; second_room_3 still none (table never detected). West-wall boxes storage, low object = object.
- Retail unchanged from zones3 (all rows shelving in retail_0..6; retail_3 one "seating" item, likely a cart).
- Work split by quota from now on (CLAUDE.md "Phân bổ việc theo quota"): agy -> opencode -> Haiku for code.

### 2026-12-18: what MMPTrack holds (zip listing, `c2d_results/mmp_list.txt`; central directories only)
- Validation (session 64pm): second_room 0–3, industry_safety 0–4, lobby 0–3, office 0–2, retail 0–7.
- Training: sessions 63am and 64am. Retail: 63am retail_0, 2, 3, 4, 5, 6, 8 (7 scenes); 64am retail_0..8 (9 scenes).
- Retail in total: 24 recordings in 3 sessions, 6 cameras each, about 2,750–6,900 frames per scene; every scene has
  images, labels and topdown_labels. Cameras: retail 6, office 5, others 4.
- Not checked yet: whether 63am / 64am / 64pm are the same room layout and the same camera calibration (shelves may
  have been moved between sessions).

### 2026-12-18: retail_0 from training sessions 63am / 64am (train2, GPU; `c2d_results/mmp_train2/`, cache `mmp_cache_train2.tar.gz`)
- mmp_prep `--session` (bfd6593, written by agy): output ids `retail_0_63am`, `retail_0_64am`, split `train`.
- Same calibration in all 3 sessions: camera centres identical to 64pm (shift 0.000 m for all 6 cameras).
- Same store layout: camera-1 backgrounds show the same island shelf, wall shelf on the right and a cashier table
  with a cash register in the right foreground. Movable things differ: in 63am a shopping cart stands parked in the
  aisle by the wall shelf; the lab desks / chairs at the left are moved between sessions.
- Maps:
  - island shelf: tri 4.2 x 0.9 m at (2.07, 0.80) in both, same as 64pm (2.09, 0.79);
  - wall row: 64am 4.67 x 0.6 m at (2.32, -1.80) (64pm 4.57 x 0.4 at (2.30, -1.69)); 63am only a 1.5 x 0.9 box at
    (1.70, -1.46) + a furniture box - the parked cart hides most of the row;
  - rectangle 61.6 m2 (63am) / 90.3 m2 (64am) / 70.6 m2 (64pm): the outline is the least stable part;
  - ow 0.004 / 0.001; zones 63am counter + shelving, 64am shelving + storage.
- So MMPTrack retail = one store, 24 recordings with one calibration: good for a fused map, not for testing other
  layouts. The cashier table is never mapped as its own object (worth a look: a real "counter" zone).

### 2026-12-19: Colab CLI (`google-colab-cli` 0.8.1) replaces clicking the notebook
- Why: driving the notebook by mouse cost many screenshots and tokens; Google ships an official CLI (Linux/macOS) that
  creates a runtime, runs code, mounts Drive and stops it. A Drive job worker (`colab_worker.py`, spec_colab_worker.md)
  was built first and verified on Colab (job done, STOP works); it stays as the fallback.
- Verified, all with retail_0 against the cached results:
  - CPU: `colab new`, `exec`, `upload` (src tarball ~1 s), `drivemount`, `download`, `stop`; the whole map step from the
    caches ran in under 90 s and gave the same store map and zones as zones4 (rect 70.6 m2, walkway 50.11 m2, shelving + interaction).
  - SAM 3 on a T4, offline from the Drive copy (`hf_weights/sam3`, 3.4 GB, fetched once in the notebook with the Colab
    secret `HF_TOKEN`; `C2D_SAM3` env var, commit 39de46e): six cameras, IoU 1.0 for every class vs `seg_mmp2`;
    about 145 s (model load from Drive ~65 s), ~0.23 compute units.
  - FlexGlue on a T4 (`refine_homography --model homography --rematch`): 36 s; refined calibration within 0.007 of the
    cache (one pair 675 vs 677 matches, GPU non-determinism).
- Drive consent: every new VM needs one tap (Google asks per VM). The CLI opens the page in a browser the user does not
  see, so the agent reads the link from the log and pastes it in chat; this worked from a phone. Mount fails if the tap
  comes more than ~2 min after the request; re-running `drivemount` then works without a new tap.
- Not done: a brand-new scene with no cache run from `mmp_prep` through zones on the CLI.

### 2026-12-19: consistency of shelf triangulation (original calibration) vs the refined floor (retail_0)
- Tool: `python -m camera2d.consistency` (measure only). `shelf_points` triangulates with the ORIGINAL calibration on
  purpose (the refined one only rewrites the floor columns of P); the floor map uses G' = G.C^-1. A shelf foot (X,Y,0)
  therefore sits in the refined floor frame at C_c(X,Y), so its displacement is C_c(X,Y) - (X,Y), one value per camera.
- retail_0, 10 004 triangulated points (15 pairs, 20 008 point-camera values), floor shift of the shelf feet:
  median 2.9 cm, mean 4.3, P90 8.9, P95 10.3, max 30.4 cm; mean signed shift (-0.7, +1.7) cm, so no common drift.
  Median of the 15 pair medians 4.3 cm. Verdict by the planned thresholds: acceptable for a heatmap (2-5 cm).
- Per camera (median / P95 cm): 0001 3.2/14.2, 0002 1.4/9.7, 0003 5.5/8.2, 0004 1.9/5.9, 0005 2.7/11.8, 0006 5.8/9.7.
  Cameras 0003 and 0006 shift the feet systematically (+1.5 cm X, +4 to +4.6 cm Y); 0001 and 0005 shift them the other
  way in X (-2.5, -3.9). The worst pairs (0001&0006, 0005&0006, 0003&0005, 0001&0003) have medians of 9-10 cm
  because the two cameras pull in opposite directions.
- Reading: the mismatch is small against a 70 m2 store, but pairs of cameras that disagree by ~10 cm are the likely source of
  doubled or thick shelf faces. Not fixed; per-shelf statistics need store_map polygons and are not done yet.
- Colab CPU, about 3 min, machine stopped (177.15 compute units left).

### 2026-12-19: per-shelf view of the shelf-vs-refined-floor shift (retail_0, commit 9c7ec78)
- Same 10 004 points, ~20 k point-camera values, now grouped by the 5 obstacles of store_map.json (point-to-shelf
  tolerance 15 cm; no stored point membership, so it is geometric). Assigned 8 043 (80%), ambiguous 9, unassigned
  1 952 (20%); at 10 cm 42% are unassigned, at 20 cm 7%, so the shares move a lot with the tolerance.
- Two shelves hold 98% of the assigned points and differ clearly:
  - shelf_00 (4 145 pts, 9 camera pairs): median 2.1 cm, P95 3.5, normal 0.9 / tangent 1.9 cm, mean signed normal +0.1: good.
  - shelf_01 (3 661 pts, all 15 pairs): median 6.7 cm, P95 12.3, normal median 2.4 and P95 8.8, mean signed normal +3.2 cm
    (a one-sided push across the shelf, not noise); worst pair Camera_0001&Camera_0006 at 9.9 cm.
- Small ones (shelf_02 37 pts, shelf_03 191, shelf_04 9) have too few points for conclusions; shelf_03 normal 2.9 cm.
- So the overall 2.9 cm median hides one shelf near 7 cm, as expected. Not fixed. Point-to-plane residual (is the
  triangulated cluster itself thick?) not measured: the cache does not keep plane fits or point membership.
- Colab CPU, two consent taps (first mount was late: re-ran drivemount, no new tap). Machine stopped, 177.14 compute units.

### 2026-12-19: leave-one-camera-out on retail_0 (scripts/colab_loco.sh, src/camera2d/loco.py, commit e3f8e70)
- Method: for each camera, drop it from the segmentation dir, the calibration and matches.npz (pairs with it removed), solve
  the floor refinement again from the other pairs, then shelf_points, homography, furniture, vectorize_map (retail
  parameters unchanged) and evaluate_map. Baseline "none" goes through the same path: 5 obstacles, outline 71.25 m2,
  seen floor 35.22 m2, obstacle area 7.14 m2, walkway coverage 1.0. Colab CPU, 7 variants in about 9 min, machine stopped
  (177.12 compute units). Could not compare with the cached map: bev_tri.tar.gz has no store_map.json.
- Whole map (variant vs baseline; IoU of outline / seen floor / obstacles; obstacle count):
  drop 1: 0.92 / 0.74 / 0.56, 6 obstacles; drop 2: 0.60 / 0.71 / 0.35, 7; drop 3: 0.67 / 0.78 / 0.31, 7;
  drop 4: 0.94 / 0.87 / 0.73, 3; drop 5: 0.60 / 0.61 / 0.39, 13; drop 6: 0.86 / 0.74 / 0.75, 2.
  Outline area moves between -9.9 and +6.9 m2 (about +-14%); seen floor falls 2.5-12.3 m2 (real loss of evidence).
  Walkway coverage stays 0.99-1.0 (it does not discriminate here).
- The two triangulated shelves (0 and 1): stable only without camera 4 or 6 (IoU 0.80-0.98). Dropping 1, 2, 3 or 5 gives IoU
  0.11-0.28: shelf 1 loses about 3 m of length, or shelf 0 splits in two. Both rest on the joint evidence of cameras 1, 2, 3, 5.
- The three furniture items vanish easily: item 4 is missing without camera 3, 4, 5 or 6, item 2 without 3, 4 or 6.
  Dropping camera 5 fragments the map into 13 obstacles.
- Reading: the layout is NOT stable against losing a camera, and the fragile part is the same two long shelves and the
  furniture. Not separated: loss of evidence vs instability of the algorithm (thresholds unchanged, voting needs 2 cameras).
  The earlier shelf-shift finding (shelf_01 off by ~7 cm) does not explain this: shelf 1 survives dropping camera 6.
  Held-out validation (reproject into the dropped camera) not done.

### 2026-12-19: retail layout (shelf / checkout / portal / zone_x) from the existing store_map.json
- Goal change recorded in docs/decision.md. `camera2d.retail_layout` (adapter, read-only on store_map.json) and
  `camera2d.layout_svg` (renderer) produce retail_layout.json, retail_layout.svg/.png (layout mode: ids, dimension lines,
  scale bar, legend), retail_analytics.svg (analytics mode: 1 m grid, shelving/interaction zones, data-* attributes) and
  world_to_svg.json (forward + inverse transform, +Y up). Run from the retail_0 store_map in about a second on CPU.
- retail_0 result: 2 shelves (tri obstacles), 2 Zone X (3 furniture obstacles grouped within 0.8 m: 2 + 1), no checkout and no
  portal (the data has neither: no counter class, entrances list empty), 0 unverified. Walkable: 35.0 m2 seen, 29.4 m2 inferred.
  Checks: Zone X over confirmed floor 0.0 m2, walkable over obstacles 0.0 m2.
- Limits: checkout only if an obstacle's class says counter/cashier/checkout/register (the pipeline has no such class yet, so
  cashier detection remains open); portals only from `entrances` (tracks); polygons come from a 5 cm raster, areas within
  1-2% of the mask. agy timed out (10 min, nothing written) on the adapter task, so adapter and renderer were written directly.

### 2026-12-19: verification, movable objects, heatmap and demos (retail_0)
- Verification set (`camera2d.verify_overlay`, Colab): layout, triangulated points and tracks projected into the 6 cameras.
  Both shelves sit on the real shelf feet; the Zone X footprints lie on carts or empty floor. `camera2d.mmp_clip` makes a
  4-camera time-lapse clip (48 frames over 5273) from the dataset zip on Drive; it showed carts coming and going in the Zone X areas.
  retail_0 has no checkout (confirmed by the user).
- Two persistence measures failed and are not used for decisions (`camera2d.persistence` keeps the multi-view one):
  background difference scored an empty-floor object as 0.99 stable; multi-view NCC had floor NCC about 0 (-0.23 to 0.04) and only
  10-24 of 60 valid frames. Both outputs in data/output/verify_retail_0 (pers_*, persistence_mv.json).
- Track evidence (`camera2d.track_refine`, tracks from ground_truth.json, 7 persons, 36 779 samples): obstacles 0 and 1 (shelves)
  0 samples inside; obstacle 2: 6 persons / 777 samples, obstacle 3: 3 persons / 457 -> removed; obstacle 4: 1 person / 4 samples ->
  kept, unvalidated. Final retail_0: 2 shelves, 1 Zone X (unvalidated), 2 removed, no checkout, no portal.
  Thresholds (2 persons, 10 samples, 10 cm depth) are guesses.
- `camera2d.heatmap`: density and dwell (person-s/m2, slow < 0.3 m/s) and per-object engagement (reach 0.8 m shelf, 1.5 m checkout).
  Time uses 15 fps, an assumption. retail_0: S00 709.8 slow person-s, S01 492.9, 7 visitors each (only 7 people in one recording).
- `camera2d.retail_demo`: simulated 12 x 8 m store (8 shelves, 2 checkouts, 2 portals, 3 furniture -> 2 Zone X) and 60 simulated
  customers through the same adapter, track evidence, renderer and heatmap; `camera2d.demo_html`: one HTML page with layer toggles
  (walkable, density, dwell, flow, dimensions, removed objects), engagement table and notes. All simulated outputs are labelled.
- Not done: new scene end to end (also the untested GPU scripts), checkout and portal detection, Obstacle Violation Rate for all
  scenes, multi-recording fusion (needs recordings in the same coordinates: unchecked), legend still lists behaviour zones in heatmap images.

### 2026-12-19: second environment, second_room_0 (4 cameras), and the SAM 3 script check
- second_room_0 (validation, 4 cameras) had SAM 3 and FlexGlue results in the Drive cache (mmp_cache_cafe.tar.gz); the rest of the
  pipeline ran on it unchanged (colab_scene_cpu.sh with CACHE2=mmp_cache_cafe.tar.gz SEGD=data/output/seg_cafe RFD=data/output/refine_cafe):
  shelf_points 1698 points from 6 camera pairs, homography, furniture, vectorize_map (outline 44.1 m2, floor seen 24.6 m2,
  5 obstacles), evaluate_map (obstacle_core_on_walkway 0.025), then track_refine, retail_layout, heatmap, demo_html.
  This is not a raw-video end-to-end run: the GPU steps came from the cache.
- Track evidence (7 persons, 52 231 samples): nothing removed; obstacle 1 (tri) has 51 samples from one person (below the
  2-person rule). Layout: 3 shelves, 2 Zone X, no checkout, no portal (entrances empty; a second room, so not informative).
- Finding: the adapter calls every obstacle with 3D points a shelf. In the second room the three "shelves" are 0.5 x 0.5, 1.1 x 0.9 and
  1.4 x 0.7 m (tables or furniture), so the class rule fitted to retail_0 does not generalise. Open: a shape criterion
  (elongated, minimum length) with thresholds not tuned on one scene.
- `colab_sam3_t4.sh` checked on a T4 with retail_1: IOU 1.0 against the cache for the classes present (the printed 0.0 are classes empty
  in both, an artefact of the IOU formula). `colab_flexglue_t4.sh` is still untested. About 1.8 compute units for the session.
- Outputs (not committed): data/output/new_cafe/ (demo.html, retail_layout.png, heatmap_density.png, evidence.json, retail_layout.json).

### 2026-12-19: shelf shape rule from 13 store maps
- Built store_map.json for retail_1..7 and second_room_0..3 on a Colab CPU (about 9 minutes for all 11, cached SAM 3 / FlexGlue) and
  tabulated every obstacle with 3D points. Retail shelves 4.2-5.3 m long (aspect 4.2-15); retail fragments 0.8-1.2 m; second room objects
  0.5-1.4 m. Nothing between 1.4 and 4.2 m. Rule: shelf only if length >= 2.0 m and aspect >= 3.0 (docs/decision.md).
- Counts rule off -> on: second_room_0..3 shelves 3,3,2,1 -> 0; retail_0,2,4,5,6,7 unchanged (2); retail_1 3 -> 2; retail_3 3 -> 1
  (island fragments become Zone X). Tests 331 pass. Maps saved only in the scratchpad (not committed).

### 2026-12-20: why the second room tables were missing (furniture step vs tri boxes)
- Diagnosis on a Colab CPU (second_room_0): SAM 3 masks cover the tables; the furniture sweep finds 5 items including both round tables and the long table
  at every free-mask setting (2 / 3 votes / off), so the free-floor mask was not the cause. They were dropped later in vectorize_map by the tri-overlap rule.
  Fix and 13-map check in docs/decision.md (2026-12-20). Tests 333 pass (3 new in tests/test_vectorize_furniture_replace.py).
- New second room clip (100 frames): round tables now drawn round (X03 etc.). Track evidence (7 persons) removed obstacle 2 (a 1.3 x 1.0 m box on a table people sit
  at; 4 persons, 95 samples) as "transient". That is a wrong removal: seated people stand inside a fixed table's footprint. Open: require a person to cross the
  footprint (track passing through) or exclude seated/stationary tracks.
- Tables at the right edge of Camera 0002 / 0004 are still missing (single-camera coverage).

### 2026-12-21: track evidence needs walk-throughs (seated table kept)
- `track_refine` now counts crossings (enter, reach 0.6 x inradius deep, leave >= max(0.3 m, half the short side) from the entry) instead of
  samples inside; >= 2 crossing persons remove a furniture obstacle. 12 maps rebuilt from cache and re-checked on a Colab CPU through the CLI
  (about 0.02 compute units): retail_0 carts still removed, second_room_0 table kept. Old -> new per scene in docs/decision.md (2026-12-21).
  Tests 337 pass (4 new in tests/test_track_refine.py). Five objects the old rule removed are now kept and not yet checked in the cameras.
- Camera check of the 5 objects the new rule keeps (contact sheets in data/output/verify_track_rule/, Colab CPU via CLI): retail_2 #3 and
  retail_5 #2 are the cash counter (right to keep; also a lead for checkout detection, open item 3), retail_1 #5 a cart parked all recording
  (acceptable), retail_3 #1 and #2 empty floor (false footprints now kept: wrong). Details in docs/decision.md (2026-12-21).

### 2026-12-21: furniture ghost check (camera sees floor through the top)
- Diagnosis on a Colab CPU (CLI, about 0.04 compute units): for all 29 furniture footprints of 12 maps, the share of floor-mask pixels in each
  camera's projection of the top; plus contact sheets of every footprint (data/output/verify_track_rule/all_furniture/, furn_diag.json).
  Ghosts 0.78-1.00, real objects <= 0.39. New `furniture.see_through` drops items at >= 0.7: retail_1 2 and retail_3 1 dropped, all other maps
  unchanged (furniture, vectorize_map, track_refine rerun on 12 maps). Tests 340 pass (3 new in tests/test_furniture.py). Details in docs/decision.md.

### 2026-12-22: checkout detection from cash registers (partial)
- New `camera2d.checkout` (segment on GPU, label on CPU), `retail_layout` shelf shape before class tags. Register located at about (-0.2, -1.0) in all 8
  retail recordings; checkout on the layout in retail_1, 3, 4 only (furniture footprint of the desk unreliable). Tests 345 pass (5 new in
  tests/test_checkout.py). Details and open questions in docs/decision.md (2026-12-22).

### 2026-12-22: store view (2D top-down simulation on the retail_0 layout)
- `camera2d.store_scene` writes a scene file: layout, 0.1 m floor grid (seen by a camera / hidden / blocked) and tracks resampled to 0.2 s. The page is in
  `~/code/my-office/store` (local clone of khanh020905/my-office, MIT; nothing pushed), output `data/output/store_view/retail_0.html`.
- retail_0: 34.8 m2 seen, 29.9 m2 hidden. 22 % of the track samples are on floor no camera sees; that floor appears once a tracked person walks there.
- Rules (greet, approach, advise by script, hand over product, restock, observe) run on simulated staff. Recorded people are never moved or given words.
  On the 351 s recording with 1 simulated staff member: 25 approaches, 21 finished talks, 3 cut. This tests the rules, it says nothing about real shoppers.
- Assumptions: entry, stock and staff points, shelf heights, 15 fps. Roles are set by hand. Not done: person detection, staff/customer model.
- `track_clip.html` rebuilt: its first version used the layout from before cart removal (3 Zone X shapes instead of 1).
