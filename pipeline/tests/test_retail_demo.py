"""Tests for camera2d.retail_demo: the simulated store goes through the real adapter; customers avoid obstacles."""
import cv2
import numpy as np

from camera2d import retail_demo as rd
from camera2d.retail_layout import build_layout


def test_simulated_store_has_all_four_classes():
    L = build_layout(rd.simulated_store())
    assert L["counts"]["shelves"] == 7 and L["counts"]["checkouts"] == 2 and L["counts"]["portals"] == 2
    assert 1 <= L["counts"]["zone_x"] <= 3 and L["warnings"] == []
    assert L["checks"]["walkable_overlaps_obstacle_m2"] == 0.0


def test_astar_goes_around_a_wall_and_none_when_blocked():
    g = np.zeros((10, 10), bool); g[:, 5] = True; g[8, 5] = False
    p = rd.astar(g, (0, 0), (0, 9))
    assert p and (8, 5) in p and all(not g[c] for c in p)
    g[8, 5] = True
    assert rd.astar(g, (0, 0), (0, 9)) is None


def test_customers_never_walk_through_shelves_and_runs_are_deterministic():
    L = build_layout(rd.simulated_store())
    a, b = rd.simulate(L, 6, seed=3), rd.simulate(L, 6, seed=3)
    assert a == b and len(a) > 1000
    mask = np.zeros((int(rd.H * 100), int(rd.W * 100)), np.uint8)
    for s in L["shelves"] + L["checkouts"]:
        cv2.fillPoly(mask, [np.round(np.asarray(s["polygon"]) * 100).astype(np.int32)], 1)
    pts = np.array([o["3d location"][:2] for objs in a.values() for o in objs])
    ij = np.round(pts * 100).astype(int)
    ij = ij[(ij[:, 0] >= 0) & (ij[:, 0] < mask.shape[1]) & (ij[:, 1] >= 0) & (ij[:, 1] < mask.shape[0])]
    assert mask[ij[:, 1], ij[:, 0]].mean() < 0.01


def test_run_writes_the_demo_set(tmp_path):
    r = rd.run(tmp_path, customers=5, seed=1)
    assert r["persons"] == 5
    for n in ("retail_layout.svg", "retail_layout.png", "heatmap_density.png", "heatmap_dwell.svg", "engagement.json"):
        assert (tmp_path / n).stat().st_size > 1000
