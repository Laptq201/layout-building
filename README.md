# layout-building

From several fixed, calibrated store cameras to a metric top-down map of the shop, and the people walking on it.

![The store at noon](docs/store-day.jpg)
![The same store at night, with a made-up neighbourhood](docs/street-night.jpg)

| Folder | What it does | Needs |
| --- | --- | --- |
| [`pipeline/`](pipeline) | Python: camera images → floor map (shelves, checkout, doors, walkable floor) → people tracks in metres | Colab T4 for the three GPU steps, otherwise a CPU |
| [`viewer/`](viewer) | three.js page: 2D plan and 3D shop, people in sync with the camera video, day / sunset / night, service simulation | Node 20+ to build; the result is one HTML file |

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
| cafe_shop_0 | 8:21 | 94.2% | 0.989 | 1 | yes, another room and other cameras |

Code and settings were frozen before either recording was scored. In the cafe every error is one or two people too many, mostly in the first
21 seconds, where the labels hold 5 or 6 people and the tracks 7. Both are staged recordings with a fixed group of actors: no real shop with
people coming and going has been tested yet.

## What is real and what is not

- Measured: shelf positions, store boundary, the paths of the people.
- Placed by hand on the camera images: tables, counter and other loose furniture.
- Assumed: the door, wall height, what the shelves sell.
- Made up: speech bubbles (the video has no sound), the stock room, windows, plants, the street, and everything in "Mô phỏng phục vụ".

## Not in this repository

The dataset, camera video, model weights and access keys. The scene files hold only positions of the dataset's people, no images.

## Credits

- The look of the 3D shop was inspired by My Office by khanh020905 (MIT). It served as a reference: its modules, models, character rig and city
  are not included; a few short helper lines and style rules follow it, so its licence is kept in `viewer/THIRD_PARTY.md`.
- three.js (MIT), Be Vietnam Pro (SIL OFL, `viewer/fonts/OFL.txt`).
- Models downloaded at run time, under their own licences: SAM 3, FlexGlue / LightGlue, RT-DETR v2, OSNet-AIN. Dataset: MMPTrack.
