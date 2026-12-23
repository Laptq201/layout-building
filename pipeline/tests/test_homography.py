import json

import cv2
import numpy as np

from camera2d.calibration import Camera, load_calibration
from camera2d.homography import Grid, build_bev, splat_points, valid_region

W, H = 640, 360


def make_cam(cid, centre, yaw_deg, tilt_deg, f=400.0):
    """Camera at `centre` (m), looking along yaw (0 = +Y), pitched down by tilt."""
    yaw, tilt = np.radians(yaw_deg), np.radians(tilt_deg)
    fwd = np.array([np.sin(yaw) * np.cos(tilt), np.cos(yaw) * np.cos(tilt), -np.sin(tilt)])
    right = np.array([np.cos(yaw), -np.sin(yaw), 0.0])
    down = np.cross(fwd, right)
    R = np.stack([right, down, fwd])
    t = -R @ np.asarray(centre, float)
    K = np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]])
    Rt = np.c_[R, t]
    P = K @ Rt
    return Camera(cid, K, Rt, P, (W, H))


def render_floor(cam, fn):
    """Image of the floor: fn(X, Y) -> uint8 per pixel; 0 above the horizon."""
    v, u = np.mgrid[0:H, 0:W]
    xy, ok = cam.image_to_floor(np.c_[u.ravel(), v.ravel()])
    out = np.where(ok, fn(xy[:, 0], xy[:, 1]), 0)
    return out.reshape(H, W).astype(np.uint8), ok.reshape(H, W)


def square(x, y):  # floor square X in [-1, 1], Y in [3, 5]
    return ((np.abs(x) <= 1) & (y >= 3) & (y <= 5)).astype(np.uint8)


def checker(x, y):
    return np.where((np.floor(x / 0.25) + np.floor(y / 0.25)) % 2 == 0, 200, 40)


def test_floor_roundtrip_and_horizon():
    cam = make_cam("C", (0, 0, 3), 0, 15)
    pts = np.array([[0, 4], [1.5, 6], [-2, 10]])
    xy, ok = cam.image_to_floor(cam.floor_to_image(pts))
    assert ok.all() and np.allclose(xy, pts, atol=1e-6)
    _, ok = cam.image_to_floor(np.array([[W / 2, 0]]))  # top row, 15 deg tilt, ~24 deg half-fov: sky
    assert not ok[0]
    assert np.allclose(cam.centre, [0, 0, 3])


def test_load_calibration(tmp_path):
    cam = make_cam("Camera_0000", (1, 2, 3), 30, 35)
    P = cam.P * 7.0  # file scale is arbitrary
    sensor = {"type": "camera", "id": cam.id, "intrinsicMatrix": cam.K.tolist(),
              "extrinsicMatrix": cam.Rt.tolist(), "cameraMatrix": P.tolist(),
              "attributes": [{"name": "frameWidth", "value": str(W)}, {"name": "frameHeight", "value": str(H)}]}
    p = tmp_path / "calibration.json"
    p.write_text(json.dumps({"calibrationType": "cartesian", "sensors": [sensor, {"type": "lidar", "id": "x"}]}))
    cams = load_calibration(p)
    assert list(cams) == ["Camera_0000"]
    c = cams["Camera_0000"]
    assert c.size == (W, H) and np.allclose(c.P, cam.P) and np.allclose(c.centre, [1, 2, 3])


def test_floor_mask_lands_in_the_right_place():
    cam = make_cam("C", (0, 0, 3), 0, 35)
    floor, _ = render_floor(cam, square)
    grid, layers, _, _ = build_bev({"C": cam}, {"C": {"floor": floor}}, {}, max_range=20, cm_per_px=2)
    got = layers["floor_votes"] > 0
    cols, rows = np.meshgrid(np.arange(grid.w), np.arange(grid.h))
    xy = grid.to_world(np.c_[cols.ravel(), rows.ravel()]).reshape(grid.h, grid.w, 2)
    want = square(xy[..., 0], xy[..., 1]).astype(bool)
    iou = (got & want).sum() / (got | want).sum()
    assert iou > 0.95


def test_contact_edge_points_are_on_the_floor_line():
    cam = make_cam("C", (0, 0, 3), 0, 35)
    floor, _ = render_floor(cam, square)
    edge = np.zeros_like(floor)
    line = cam.floor_to_image(np.c_[np.linspace(-1, 1, 50), np.full(50, 5.0)]).round().astype(int)
    edge[line[:, 1], line[:, 0]] = 1
    grid = Grid(-3, 3, 0, 8, 1.0)
    out = splat_points(edge, cam, grid, valid_region(cam, grid, 20), radius_cm=1)
    r, c = np.nonzero(out)
    y = grid.to_world(np.c_[c, r])[:, 1]
    assert len(y) and np.abs(y - 5).max() < 0.05


def test_residual_shift_measures_calibration_error():
    a = make_cam("A", (0, 0, 3), 0, 40)
    b = make_cam("B", (4, 0, 3), -30, 40)   # both look at the floor around (1, 4)
    rng = np.random.default_rng(0)
    blobs = rng.uniform(-3, 9, (300, 2))      # random floor markings: no periodic pattern

    def marks(x, y):
        d = np.min(np.hypot(x[:, None] - blobs[:, 0], y[:, None] - blobs[:, 1]), axis=1)
        return np.where(d < 0.08, 230, 60)

    imgs, seg = {}, {}
    for cam in (a, b):
        tex, ok = render_floor(cam, marks)
        imgs[cam.id] = cv2.cvtColor(tex, cv2.COLOR_GRAY2BGR)
        seg[cam.id] = {"floor": ok}
    for err in (0.0, 0.3):
        bb = make_cam("B", (4 + err, 0, 3), -30, 40)  # B's calibration is `err` m off
        _, _, _, rep = build_bev({"A": a, "B": bb}, seg, imgs, max_range=8, cm_per_px=2)
        pair = rep["pairs"][0]
        assert abs(pair["shift_cm"] - 100 * err) < 5, pair


def test_grid_leaves_room_for_the_wall_shadow():
    """The shadow lies behind the wall base, i.e. past the floor's bounding box: with wall masks the grid
    must reach wall_margin m further on every side."""
    cam = make_cam("C", (0, 0, 3), 0, 35)
    floor, _ = render_floor(cam, square)
    g0, _, _, _ = build_bev({"C": cam}, {"C": {"floor": floor}}, {}, max_range=20, cm_per_px=2)
    g1, _, _, _ = build_bev({"C": cam}, {"C": {"floor": floor, "wall": np.zeros_like(floor)}}, {},
                            max_range=20, cm_per_px=2)
    assert abs((g1.w - g0.w) * 2 / 100 - 6.0) < 0.1 and abs((g1.h - g0.h) * 2 / 100 - 6.0) < 0.1
    assert abs((g0.x0 - g1.x0) - 3.0) < 1e-6 and abs((g1.y1 - g0.y1) - 3.0) < 1e-6
