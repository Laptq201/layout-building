import json
import sys
from pathlib import Path

import cv2
import numpy as np

from camera2d.shelf_points import pair_points, run, triangulate_pair

sys.path.insert(0, str(Path(__file__).parent))
from test_homography import H, W, make_cam  # noqa: E402

rng = np.random.default_rng(1)
TARGET = np.array([3.0, 4.0, 0.75])     # centre of a 0.6 x 2 m shelf (x 2.7-3.3, y 3-5, z 0-1.5)


def look_at_cam(cid: str, centre) -> object:
    d = TARGET - np.asarray(centre, float)
    yaw = np.degrees(np.arctan2(d[0], d[1]))
    tilt = np.degrees(np.arctan2(-d[2], np.hypot(d[0], d[1])))
    return make_cam(cid, centre, yaw, tilt)


def project(cam, X):
    h = np.c_[X, np.ones(len(X))] @ cam.P.T
    return h[:, :2] / h[:, 2:3], h[:, 2] > 0


def visible(cam, uv, front):
    return front & (uv[:, 0] >= 0) & (uv[:, 0] < W) & (uv[:, 1] >= 0) & (uv[:, 1] < H)


def silhouette(cam, lo, hi):
    """Filled projection of the box [lo, hi] (convex hull of its 8 corners): the obstacle mask of that camera."""
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    uv, _ = project(cam, corners)
    m = np.zeros((H, W), np.uint8)
    cv2.fillPoly(m, [cv2.convexHull(np.round(uv).astype(np.int32))], 1)
    return m.astype(bool)


def make_scene():
    A = look_at_cam("Camera_0001", (0.0, 2.0, 2.5))
    B = look_at_cam("Camera_0002", (0.0, 6.0, 2.5))
    face = np.c_[np.full(300, 2.7), rng.uniform(3, 5, 300), rng.uniform(0.2, 1.5, 300)]   # west face of the shelf
    floor = np.c_[rng.uniform(-1, 1, 100), rng.uniform(2, 6, 100), np.zeros(100)]        # z = 0: floor
    truth = np.r_[face, floor]
    label = np.r_[np.zeros(300, int), np.ones(100, int)]
    return A, B, truth, label


def test_triangulate_keeps_face_points_and_rejects_floor_and_garbage():
    A, B, truth, label = make_scene()
    ua, fa = project(A, truth)
    ub, fb = project(B, truth)
    ok = visible(A, ua, fa) & visible(B, ub, fb)
    n_g = 50
    garbage_a = np.c_[rng.uniform(0, W, n_g), rng.uniform(0, H, n_g)]
    garbage_b = np.c_[rng.uniform(0, W, n_g), rng.uniform(0, H, n_g)]
    pa = np.r_[ua[ok], garbage_a]
    pb = np.r_[ub[ok], garbage_b]
    lab = np.r_[label[ok], np.full(n_g, 2)]
    truth_m = np.r_[truth[ok], np.zeros((n_g, 3))]
    X, keep = triangulate_pair(A, B, pa, pb)
    assert keep[lab == 1].sum() == 0                              # floor: Z = 0
    assert keep[lab == 2].sum() <= 2                              # garbage pixel pairs
    face_ok = keep & (lab == 0)
    assert face_ok.sum() >= 0.95 * (lab == 0).sum()
    assert np.abs(X[face_ok] - truth_m[face_ok]).max() < 0.01     # within 1 cm of the truth


def test_angle_rule_rejects_nearly_parallel_cameras():
    C = look_at_cam("Camera_0001", (0.0, 2.0, 2.5))
    D = look_at_cam("Camera_0002", (0.02, 2.0, 2.5))              # 2 cm baseline: rays < 5 deg apart
    face = np.c_[np.full(100, 2.7), rng.uniform(3, 5, 100), rng.uniform(0.2, 1.5, 100)]
    uc, fc = project(C, face)
    ud, fd = project(D, face)
    ok = visible(C, uc, fc) & visible(D, ud, fd)
    _, keep = triangulate_pair(C, D, uc[ok], ud[ok])
    assert keep.sum() == 0


def test_pair_points_uses_obstacle_masks():
    A, B, truth, label = make_scene()
    lo, hi = np.array([2.7, 3.0, 0.0]), np.array([3.3, 5.0, 1.5])
    ua, fa = project(A, truth)
    ub, fb = project(B, truth)
    ok = visible(A, ua, fa) & visible(B, ub, fb)
    m = np.c_[ua[ok], ub[ok]]
    sil_a, sil_b = silhouette(A, lo, hi), silhouette(B, lo, hi)
    X, n_on = pair_points(A, B, m, sil_a, sil_b)
    assert 0 < n_on <= len(m)
    assert len(X) > 0.9 * (label[ok] == 0).sum()
    empty = np.zeros((H, W), bool)                                # no obstacle in camera B: nothing counts
    X0, n0 = pair_points(A, B, m, sil_a, empty)
    assert n0 == 0 and len(X0) == 0


def test_run_writes_tri_points_and_report(tmp_path):
    A, B, truth, label = make_scene()
    lo, hi = np.array([2.7, 3.0, 0.0]), np.array([3.3, 5.0, 1.5])
    ua, fa = project(A, truth)
    ub, fb = project(B, truth)
    ok = visible(A, ua, fa) & visible(B, ub, fb)
    scene = "Synth"
    cams = [A, B]
    calib = {"sensors": [{"id": c.id, "type": "camera", "intrinsicMatrix": c.K.tolist(),
                          "extrinsicMatrix": c.Rt.tolist(), "cameraMatrix": c.P.tolist(),
                          "attributes": [{"name": "frameWidth", "value": str(W)},
                                         {"name": "frameHeight", "value": str(H)}]} for c in cams]}
    calib_path = tmp_path / "calibration.json"
    calib_path.write_text(json.dumps(calib))
    refine = tmp_path / "refine" / scene
    refine.mkdir(parents=True)
    np.savez(refine / "matches.npz", **{"Camera_0001&Camera_0002": np.c_[ua[ok], ub[ok]].astype(np.float32)})
    seg = tmp_path / "seg"
    seg.mkdir()
    for c in cams:
        np.savez(seg / f"{scene}_{c.id}_bg_seg.npz", obstacle=silhouette(c, lo, hi))
    rep = run(calib_path, tmp_path / "refine", seg, scene, tmp_path / "bev")
    z = np.load(tmp_path / "bev" / scene / "tri_points.npz")
    xyz = z["xyz"]
    assert len(xyz) == rep["total"] > 0.9 * (label[ok] == 0).sum()
    assert np.all(xyz[:, 2] >= 0.05) and np.all(np.abs(xyz[:, 0] - 2.7) < 0.01)
    assert list(z["pairs"]) == ["Camera_0001&Camera_0002"] and set(z["pair"].tolist()) == {0}
    assert rep["pairs"][0]["on_obstacle"] >= rep["total"]
    assert json.loads((tmp_path / "bev" / scene / "tri_report.json").read_text())["total"] == rep["total"]
