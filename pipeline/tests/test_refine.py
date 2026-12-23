import json

import numpy as np

from camera2d.calibration import Camera, load_calibration
from camera2d.refine_homography import (apply_h, correction, disagreement, floor_pairs, refined_calibration,
                                        solve_corrections)
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_homography import H, W, make_cam  # noqa: E402

rng = np.random.default_rng(0)


def miscalibrate(cam, dx, dy, rot_deg, pivot):
    """Camera whose believed floor homography is off: it maps the true floor point X to E(X)."""
    th = np.radians(rot_deg)
    A = np.array([[np.cos(th), -np.sin(th), dx], [np.sin(th), np.cos(th), dy], [0, 0, 1.0]])
    T = np.array([[1, 0, pivot[0]], [0, 1, pivot[1]], [0, 0, 1.0]])
    E = T @ A @ np.linalg.inv(T)
    P = cam.P.copy()
    G2 = cam.G @ np.linalg.inv(E)       # believed G maps E(X) to where the true G maps X
    P[:, 0], P[:, 1], P[:, 3] = G2[:, 0], G2[:, 1], G2[:, 2]
    return Camera(cam.id, cam.K, cam.Rt, P, cam.size)


def matches(true_a, true_b, n=300, outliers=40):
    """Floor points seen by both cameras -> pixel matches (with noise and some wrong matches)."""
    xy = np.c_[rng.uniform(-4, 4, 4000), rng.uniform(2, 12, 4000)]
    ua, ub = true_a.floor_to_image(xy), true_b.floor_to_image(xy)
    _, oka = true_a.image_to_floor(ua)
    _, okb = true_b.image_to_floor(ub)
    inside = lambda u: (u[:, 0] >= 0) & (u[:, 0] < W) & (u[:, 1] >= 0) & (u[:, 1] < H)
    k = np.flatnonzero(oka & okb & inside(ua) & inside(ub))[:n]
    pa, pb = ua[k] + rng.normal(0, 0.7, (len(k), 2)), ub[k] + rng.normal(0, 0.7, (len(k), 2))
    pb[:outliers] = rng.uniform([0, 0], [W, H], (outliers, 2))
    return pa, pb


def test_one_bad_camera_is_corrected_and_good_ones_stay():
    true = {"A": make_cam("A", (-3, 0, 3), 15, 30), "B": make_cam("B", (3, 0, 3), -15, 30),
            "C": make_cam("C", (0, 14, 3), 180, 30)}
    pivot = np.array([0.0, 8.0])
    believed = dict(true, C=miscalibrate(true["C"], 0.5, -0.3, 2.0, pivot))
    full = np.ones((H, W), bool)
    pairs = []
    for a, b in [("A", "B"), ("A", "C"), ("B", "C")]:
        pa, pb = matches(true[a], true[b])
        xa, xb, info = floor_pairs(believed[a], believed[b], pa, pb, full, full, erode_px=0)
        assert info["inliers"] > 150
        pairs.append((a, b, xa, xb))
    before = disagreement(pairs)
    assert before["A&C"] > 0.2 and before["A&B"] < 0.08
    centres = {c: np.array([0.0, 7.0]) for c in true}
    C = solve_corrections(pairs, ["A", "B", "C"], centres)
    after = disagreement(pairs, C)
    assert max(after.values()) < 0.07                # = pixel-noise level (A&B before)
    grid = np.c_[rng.uniform(-3, 3, 200), rng.uniform(3, 11, 200)]
    for c in "AB":                                   # good cameras barely move
        assert np.linalg.norm(apply_h(C[c], grid) - grid, axis=1).max() < 0.03
    # bad camera: corrected floor point of a pixel = the true floor point
    uv = true["C"].floor_to_image(grid)
    xy, _ = believed["C"].image_to_floor(uv)
    assert np.linalg.norm(apply_h(C["C"], xy) - grid, axis=1).max() < 0.03


def test_homography_model_fixes_a_wrong_camera_height():
    """Camera C believes it hangs 3.3 m high instead of 3 m: its floor is scaled ~10 % about its foot point
    (not a rigid error). The rigid model cannot fix that; the homography model can."""
    true = {"A": make_cam("A", (-3, 0, 3), 15, 30), "B": make_cam("B", (3, 0, 3), -15, 30),
            "C": make_cam("C", (0, 14, 3), 180, 30)}
    wrong = make_cam("C", (0, 14, 3.3), 180, 30)
    believed = dict(true, C=Camera("C", wrong.K, wrong.Rt, wrong.P, wrong.size))
    full = np.ones((H, W), bool)
    pairs = []
    for a, b in [("A", "B"), ("A", "C"), ("B", "C")]:
        pa, pb = matches(true[a], true[b], outliers=0)
        xa, xb, _ = floor_pairs(believed[a], believed[b], pa, pb, full, full, erode_px=0, ransac_m=2.0)
        pairs.append((a, b, xa, xb))
    centres = {c: np.array([0.0, 7.0]) for c in true}
    rigid = disagreement(pairs, solve_corrections(pairs, list(true), centres, model="rigid"))
    Ch = solve_corrections(pairs, list(true), centres, model="homography")
    homog = disagreement(pairs, Ch)
    assert max(rigid.values()) > 0.1 and max(homog.values()) < 0.07
    # no collapse: every floor stays near where the calibration put it (the 10 % error is shared, at most ~1 m)
    grid = np.c_[rng.uniform(-3, 3, 200), rng.uniform(3, 11, 200)]
    for c in true:
        assert np.linalg.norm(apply_h(Ch[c], grid) - grid, axis=1).max() < 1.0


def test_correction_identity_and_refined_calibration(tmp_path):
    for model, n in [("translation", 2), ("rigid", 3), ("similarity", 4), ("homography", 8)]:
        assert np.allclose(correction(np.zeros(n), model, np.array([3.0, 4.0])), np.eye(3))
    cam = make_cam("Camera_0001", (1, 2, 3), 30, 35)
    sensor = {"type": "camera", "id": cam.id, "intrinsicMatrix": cam.K.tolist(),
              "extrinsicMatrix": cam.Rt.tolist(), "cameraMatrix": (cam.P * 5).tolist()}
    p = tmp_path / "calibration.json"
    p.write_text(json.dumps({"sensors": [sensor]}))
    Cm = correction(np.array([0.4, -0.2, 0.03]), "rigid", np.array([2.0, 6.0]))
    out = tmp_path / "refined.json"
    out.write_text(json.dumps(refined_calibration(p, {cam.id: Cm}, load_calibration(p))))
    new = load_calibration(out)[cam.id]
    uv = np.array([[320.0, 250.0], [100.0, 300.0]])
    old_xy, _ = cam.image_to_floor(uv)
    new_xy, ok = new.image_to_floor(uv)
    assert ok.all() and np.allclose(new_xy, apply_h(Cm, old_xy), atol=1e-6)
