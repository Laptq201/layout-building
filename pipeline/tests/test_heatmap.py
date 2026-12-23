"""Tests for camera2d.heatmap: speeds, accumulation, engagement and rendering on a small layout."""
import json

import numpy as np

from camera2d import heatmap as hm
from camera2d.retail_layout import build_layout


def layout():
    store = {"scene": "t", "outline": [[[0, 0], [6, 0], [6, 4], [0, 4]]], "floor_seen": [[[0, 0], [6, 0], [6, 4], [0, 4]]]
             and [{"exterior": [[0, 0], [6, 0], [6, 4], [0, 4]], "holes": []}], "entrances": [],
             "obstacles": [{"id": 0, "kind": "obstacle", "source": "tri", "polygon": [[1, 2.5], [3, 2.5], [3, 3], [1, 3]]}]}
    return build_layout(store)


def tracks(fps=10):
    walk = [(f, 0.5 + 0.2 * f / fps * 5, 1.0) for f in range(30)]                # 1 m/s along y=1 (far from the shelf)
    stand = [(f, 2.0 + 0.01 * (f % 2), 2.2) for f in range(100)]                  # 10 s standing 0.3 m below the shelf
    return {1: walk, 2: stand}


def test_speeds_walking_and_standing():
    sp = hm.speeds(tracks(), 10)
    assert abs(np.median(sp[1][2]) - 1.0) < 0.05 and sp[2][2].max() < 0.3


def test_density_conserves_person_seconds_and_dwell_ignores_walkers():
    L = layout()
    sp = hm.speeds(tracks(), 10)
    d, lo, c = hm.accumulate(sp, L, 10, 0.2)
    assert abs(d.sum() * c * c - (30 + 100) / 10) < 0.5                    # blur keeps the total, up to the grid edge
    w, _, _ = hm.accumulate(sp, L, 10, 0.2, slow_only=True)
    assert abs(w.sum() * c * c - 10.0) < 0.6                               # only the standing person counts (about 10 s)


def test_engagement_counts_only_slow_people_near_the_shelf():
    L = layout()
    e = {r["id"]: r for r in hm.engagement(hm.speeds(tracks(), 10), L, 10)}
    assert e["S00"]["visitors"] == 1 and abs(e["S00"]["slow_person_seconds"] - 10.0) < 0.5


def test_run_writes_images_and_json(tmp_path):
    res = hm.run(layout(), tracks(), tmp_path, 10, "demo")
    assert res["persons"] == 2 and res["samples"] == 130
    for n in ("heatmap_density.svg", "heatmap_density.png", "heatmap_dwell.svg", "heatmap_dwell.png", "engagement.json"):
        assert (tmp_path / n).stat().st_size > 200
    assert 'class="heat' in (tmp_path / "heatmap_dwell.svg").read_text() or "heat" in (tmp_path / "heatmap_dwell.svg").read_text()
    assert json.loads((tmp_path / "engagement.json").read_text())["fps_assumed"] == 10
