"""Tests for camera2d.consistency on a synthetic two-camera scene with a known floor correction."""
import json

import numpy as np

from camera2d import consistency
from camera2d.calibration import Camera


def make_cam(cid, shift):
    K = np.array([[1000., 0, 960], [0, 1000., 540], [0, 0, 1]])
    R = np.array([[1., 0, 0], [0, -1., 0], [0, 0, -1.]])      # looking down
    t = np.array([-shift[0], shift[1], 5.0])
    Rt = np.c_[R, t]
    return Camera(id=cid, K=K, Rt=Rt, P=K @ Rt, size=(1920, 1080))


def test_correction_recovers_a_known_translation_and_measure_reports_it(tmp_path, monkeypatch):
    cam = make_cam("a", (0, 0))
    C_true = np.array([[1., 0, 0.05], [0, 1., -0.02], [0, 0, 1.]])  # moves the floor by (5, -2) cm
    ref = Camera(id="a", K=cam.K, Rt=cam.Rt, P=cam.P.copy(), size=cam.size)
    G2 = cam.G @ np.linalg.inv(C_true)
    ref.P[:, [0, 1, 3]] = G2
    C = consistency.correction(cam, ref)
    assert np.allclose(C, C_true, atol=1e-9)

    xy = np.array([[1.0, 1.0], [2.0, 0.5]])
    d = consistency.apply_h(C, xy) - xy
    assert np.allclose(d, [[0.05, -0.02]] * 2, atol=1e-9)

    monkeypatch.setattr(consistency, "load_calibration", lambda p: {"a": cam} if "orig" in str(p) else {"a": ref})
    xyz = np.c_[xy, [0.5, 1.0]].astype(np.float32)
    np.savez(tmp_path / "tri.npz", xyz=xyz, pair=np.zeros(2, np.int16), pairs=np.array(["a&a"]))
    res = consistency.measure(tmp_path / "orig.json", tmp_path / "ref.json", tmp_path / "tri.npz")
    assert res["overall"]["median_cm"] == round(float(np.hypot(5, 2)), 2)
    assert res["overall"]["mean_dx_cm"] == 5.0 and res["overall"]["mean_dy_cm"] == -2.0
    assert res["verdict"].startswith("check footprints")
    consistency.write_outputs(res, tmp_path / "out")
    assert json.loads((tmp_path / "out" / "homography_consistency.json").read_text())["n_points"] == 2
    assert (tmp_path / "out" / "displacement_per_camera.csv").exists()


def test_no_points_is_reported_not_crashed(tmp_path, monkeypatch):
    cam = make_cam("a", (0, 0))
    monkeypatch.setattr(consistency, "load_calibration", lambda p: {"a": cam})
    np.savez(tmp_path / "tri.npz", xyz=np.zeros((0, 3), np.float32), pair=np.zeros(0, np.int16),
             pairs=np.array(["a&b"]))
    assert "error" in consistency.measure(tmp_path / "o", tmp_path / "r", tmp_path / "tri.npz")


def _shelf_store():
    # shelf 0: 2 m x 0.5 m along X at y 0..0.5; shelf 1: far away, same size; one occluded item that must be ignored
    box = lambda x0, y0: [[x0, y0], [x0 + 2, y0], [x0 + 2, y0 + 0.5], [x0, y0 + 0.5]]
    return {"obstacles": [{"kind": "obstacle", "source": "tri", "polygon": box(0, 0)},
                          {"kind": "obstacle", "source": "tri", "polygon": box(5, 5)},
                          {"kind": "occluded", "source": "tri", "polygon": box(9, 9)}]}


def test_shelf_axes_and_association():
    shelves = consistency.shelf_polygons(_shelf_store())
    assert [s["id"] for s in shelves] == [0, 1]                       # occluded one is skipped
    for s in shelves:
        assert abs(abs(s["axis"][0]) - 1) < 1e-6 and abs(abs(s["n"][1]) - 1) < 1e-6   # long axis along X
    xy = np.array([[1.0, 0.25], [1.0, 0.6], [1.0, 0.9], [6.0, 5.2], [3.0, 3.0]])
    got = consistency.associate(xy, shelves, 0.15)
    assert got.tolist() == [0, 0, -1, 1, -1]                          # 10 cm outside is still shelf 0; 40 cm is not
    assert consistency.associate(xy[:1], [], 0.15).tolist() == [-1]


def test_ambiguous_when_two_shelves_touch():
    a = {"kind": "obstacle", "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]]}
    b = {"kind": "obstacle", "polygon": [[1.02, 0], [2, 0], [2, 1], [1.02, 1]]}
    shelves = consistency.shelf_polygons({"obstacles": [a, b]})
    assert consistency.associate(np.array([[1.01, 0.5]]), shelves, 0.15).tolist() == [-2]


def test_per_shelf_splits_normal_and_tangent():
    shelves = consistency.shelf_polygons(_shelf_store())
    n = 40
    xy = np.c_[np.linspace(0.2, 1.8, n), np.full(n, 0.25)]
    dxy = np.tile([3.0, 4.0], (n, 1))                                  # 3 cm along the shelf, 4 cm across it
    arr = {"xy": xy, "dxy": dxy, "d": np.full(n, 5.0), "cam": np.array(["a"] * n), "pair": np.array(["a&b"] * n),
           "pid": np.arange(n)}
    res = consistency.per_shelf(arr, shelves, 0.15)
    s0 = res["shelves"]["shelf_00"]
    assert s0["points"] == n and s0["median_cm"] == 5.0
    assert s0["median_abs_tangent_cm"] == 3.0 and s0["median_abs_normal_cm"] == 4.0
    assert s0["worst_pair"] == "a&b"
    assert res["shelves"]["shelf_01"]["n"] == 0
    assert res["share_points"] == {"ambiguous": 0, "unassigned": 0, "assigned": n}
