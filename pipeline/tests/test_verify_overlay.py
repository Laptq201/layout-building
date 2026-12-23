"""Tests for camera2d.verify_overlay on a synthetic downward-looking camera."""
import json

import cv2
import numpy as np

from camera2d import verify_overlay as vo
from camera2d.calibration import Camera


def cam():
    K = np.array([[800., 0, 640], [0, 800., 360], [0, 0, 1]])
    R = np.array([[1., 0, 0], [0, -1., 0], [0, 0, -1.]])            # looks straight down from 5 m
    Rt = np.c_[R, np.array([0., 0., 5.])]
    return Camera(id="Camera_0001", K=K, Rt=Rt, P=K @ Rt, size=(1280, 720))


def box(x0, y0, w, h):
    return [[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]]


def layout():
    return {"boundary": {"polygon": box(-2, -1, 4, 2)},
            "shelves": [{"id": "S00", "polygon": box(-1, -0.5, 1.5, 0.4)}], "checkouts": [],
            "zone_x": [{"id": "X01", "footprints": [box(1.0, 0.2, 0.4, 0.4)]}],
            "walkable": {"confirmed": [], "inferred": []}}


def test_project_known_points():
    c = cam()
    uv, ok = vo.project(c.P, np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1.0]]))
    assert ok.all()
    assert np.allclose(uv[0], [640, 360]) and np.allclose(uv[1], [800 * 1 / 5 + 640, 360], atol=1e-6)
    assert np.allclose(uv[2], [640, 360 - 160]) and uv[3][0] == 640        # +Y world is up in the image, higher points move out
    assert not vo.project(c.P, np.array([[0, 0, 6.0]]))[1].any()            # above the camera: behind it


def test_draw_camera_marks_shelf_pixels_and_keeps_size():
    c = cam()
    img = np.zeros((720, 1280, 3), np.uint8)
    out = vo.draw_camera(img, c, layout(), np.array([[-0.5, -0.3, 1.0]]), shelf_top=1.5)
    assert out.shape == img.shape and out.any() and not img.any()
    u, v = vo.project(c.P, np.array([[-0.5, -0.3, 0.0]]))[0][0]
    assert tuple(out[int(v), int(u)]) != (0, 0, 0)                          # inside the shelf footprint: tinted
    assert (out[..., 1] > 200).any()                                        # yellow evidence point drawn


def test_run_writes_overlays_and_track_plot(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    cv2.imwrite(str(raw / "Camera_0001_bg.png"), np.full((720, 1280, 3), 90, np.uint8))
    c = cam()
    calib = {"sensors": [{"id": "Camera_0001", "type": "camera", "cameraMatrix": c.P.tolist(),
                          "intrinsicMatrix": c.K.tolist(), "extrinsicMatrix": c.Rt.tolist(),
                          "attributes": [{"name": "frameWidth", "value": "1280"}, {"name": "frameHeight", "value": "720"}]}]}
    (tmp_path / "calibration.json").write_text(json.dumps(calib))
    (tmp_path / "layout.json").write_text(json.dumps(layout()))
    (tmp_path / "gt.json").write_text(json.dumps({"0": [{"object id": 1, "3d location": [0.5, 0.5, 0]}],
                                                  "1": [{"object id": 1, "3d location": [0.6, 0.5, 0]}]}))
    np.savez(tmp_path / "tri.npz", xyz=np.array([[0.0, -0.3, 1.0]], np.float32))
    res = vo.run(tmp_path / "calibration.json", raw, tmp_path / "layout.json", tmp_path / "tri.npz", tmp_path / "gt.json",
                 tmp_path / "out", 1.5, width=640)
    assert res["cameras"] == ["Camera_0001_overlay.jpg"] and res["track_points"] == 2 and res["tri_points"] == 1
    assert cv2.imread(str(tmp_path / "out" / "Camera_0001_overlay.jpg")).shape[1] == 640
    assert (tmp_path / "out" / "tracks_on_map.png").stat().st_size > 3000
