# pipeline

Cameras must be calibrated. World coordinates are metres with the floor at z = 0.

| Step | Command | Where |
| --- | --- | --- |
| 1. Clean backgrounds and calibration of one recording | `python -m camera2d.mmp_prep --zip MMPTracking_validation.zip --scene retail_0` | CPU |
| 2. Masks of floor, walls, shelves (SAM 3) | `scripts/colab_sam3_t4.sh` | T4 |
| 3. Correct the floor homographies between cameras (FlexGlue) | `scripts/colab_flexglue_t4.sh` | T4 |
| 4. Shelf points, top-down raster, furniture, vector map, evaluation | `scripts/colab_scene_cpu.sh` | CPU |
| 5. Shelf / checkout / portal / zone_x layout, as JSON, SVG and PNG | `python -m camera2d.layout_svg --map store_map.json --out out/retail_0` | CPU |
| 6. People: boxes, appearance, tracks | `scripts/colab_people_t4.sh` | T4, tracks on CPU |
| 7. Scene file for the viewer | `python -m camera2d.store_scene --help` | CPU |

Checks: `people_track --gt` (IDF1, switches), `people_count` (right number of people), `people_motion` (moves when the person does),
`verify_overlay` and `mmp_clip` (the map drawn back into every camera), `evaluate_map` (map against labels).

Staff and customers: `interactions --scene scene.json [--truth truth.json] --out events.json` (needs `zones` and roles, see `docs/staff-customer.md`).

Optional: `checkout` finds counters by the cash register on top; `track_refine` drops obstacles people walk through; `entrances`, `zones`,
`heatmap` and `demo_html` add behaviour layers.

The Colab scripts expect the code in `/content/src_cli.tar.gz` (`tar czf src_cli.tar.gz src`) and Google Drive mounted; the paths are at the
top of each script. Masks and matches are read from archives in `MyDrive/c2d_results/mmp_cache`, which steps 1 to 3 fill once.
`scripts/kaggle_job.sh <name> '<command>'` runs any CPU step in a private Kaggle notebook and never sends `data/`.
SAM 3 is gated: keep its token in Colab Secrets, or load saved weights through `C2D_SAM3=<folder> HF_HUB_OFFLINE=1`.

## Other tools

| Tool | What it does |
| --- | --- |
| `capture`, `layout` | save frames from a local camera; flatten one image to a simple floor drawing |
| `retail_demo` | a simulated store sent through the same chain, labelled as simulated |
| `clip_track_html` | the four-camera clip beside the tracks and a growing heatmap |
| `consistency`, `persistence` | experiments: do the cameras agree, what stays in place. `persistence` did not hold up on retail_0 and decides nothing |
| `loco` | compares the map made without one camera with the map from all cameras (`scripts/colab_loco.sh`) |
| `colab_worker` | fallback: runs jobs dropped into a Google Drive folder |
| `scripts/kaggle_push.sh`, `kaggle_run.sh`, `kaggle_pull.sh` | work on a Kaggle machine over SSH (`docs/kaggle-ssh-guide.md`) |
| `scripts/make_colab_nb.py`, `make_pipeline_nb.py` | write the notebooks in `notebooks/` |

## Documents

[Progress log](docs/progress.md), [decisions](../docs/decision.md), [map evaluation](docs/eval-map.md), [SAM 3 test](docs/sam3-test.md), steps
[3](docs/step3-homography.md), [3b](docs/step3b-refine.md) and [4](docs/step4-vectorize.md), and the [specs](docs/specs) the modules were written from.
