# layout-building

From several fixed, calibrated store cameras to a metric top-down map of the shop, and the people walking on it.

Built for Vinamilk stores. Until store footage is available, public MMPTrack recordings stand in for it:
`retail_*` as store 1 and `store_2`, a room with a seating area, as store 2. Neither is a real Vinamilk store.

![The store at noon](docs/store-day.jpg)
![The same store at night, with a made-up neighbourhood](docs/street-night.jpg)

| Folder | What it does | Needs |
| --- | --- | --- |
| [`pipeline/`](pipeline) | Python: camera images → floor map (shelves, checkout, doors, walkable floor) → people tracks in metres | Colab T4 for the three GPU steps, otherwise a CPU |
| [`viewer/`](viewer) | three.js page: 2D plan and 3D shop, people in sync with the camera video, day / sunset / night, service simulation | Node 20+ to build; the result is one HTML file |

Why things are the way they are: [decisions](docs/decision.md). What was tried and measured, day by day: [progress log](pipeline/docs/progress.md).

`AGENTS.md`, `CLAUDE.md`, `.claude/`, `.mcp.json`, `scripts/` and `tests/` at the top are for the coding agents that work on this project; nothing in
`pipeline/` or `viewer/` needs them.

The two parts share only one file format: `viewer/scenes/<scene>.json`, written by `camera2d.store_scene`.

## Quick start

    cd viewer && npm install --ignore-scripts && npm test && npm run build     # open dist/retail_2_ai.html
    cd pipeline && pip install -e ".[dev]" && pytest -q     # one test measures speed: run it on an idle machine

The sample pages build without video. To add it, put `<scene>_cameras.mp4` in `clips/` (made by `pipeline/scripts/colab_clip.sh`).

## Measured so far

People tracking against the labels of MMPTrack (4 cameras, 7 people, 5 frames a second):

| Recording | Time | Right head count | IDF1 | Id switches | Independent test? |
| --- | --- | --- | --- | --- | --- |
| retail_4 | 7:41 | 89.7% | 0.970 | 8 | yes, same room as the tuning recordings |
| store_2 | 8:21 | 94.2% | 0.989 | 1 | yes, another room; people mostly sit, which is easier |

Code and settings were frozen before these recordings were scored. Both are
staged with a fixed group of actors: no real store with people coming and going has been tested yet.

## Staff and customers

`viewer/dist/store_model.html` is a made-up store with the equipment a Vinamilk store needs and 16 staged service situations (greeting, advice, waiting,
payment, queue, unattended till, tasting, sitting, a child playing apart, two traps). `camera2d.interactions` finds them from positions and roles, and is scored against the script.
Roles are given: a staff / customer classifier needs images from the store itself. See [docs/staff-customer.md](docs/staff-customer.md).

## What is real and what is not

- Measured: shelf positions, store boundary, the paths of the people.
- Placed by hand on the camera images: tables, counter and other loose furniture. In store_2 also the shelf and the room outline: the automatic
  layout took three pieces of furniture for shelves, and only one camera sees the foot of the real shelf (its depth is assumed).
- Guessed from positions: "sitting" means standing still beside a table. The store_2 counter is a desk assumed to be one; no counter figures are computed there.
- Assumed: the door, wall height, what the shelves sell.
- Drawn by us: the packs on the shelves imitate Vinamilk's range (`viewer/goods.js`); they are neither its artwork nor what the cameras saw.
- Made up: speech bubbles (the video has no sound), the stock room, windows, plants, the street, and everything in "Mô phỏng phục vụ".

## Not in this repository

The dataset, camera video, model weights and access keys. The scene files hold only positions of the dataset's people, no images.

## Credits

- The look of the 3D shop was inspired by My Office by khanh020905 (MIT). It served as a reference: its modules, models, character rig and city
  are not included; a few short helper lines and style rules follow it, so its licence is kept in `viewer/THIRD_PARTY.md`.
- three.js (MIT), Be Vietnam Pro (SIL OFL, `viewer/fonts/OFL.txt`).
- Models downloaded at run time, under their own licences: SAM 3, FlexGlue / LightGlue, RT-DETR v2, OSNet-AIN. Dataset: MMPTrack.
