"""Tests for camera2d.persistence: multi-view top-face evidence on rendered textured scenes."""
import io
import json
import zipfile

import cv2
import numpy as np

from camera2d import persistence as ps
from camera2d.calibration import Camera

W, H = 1280, 720


def make_cam(cid, cx, cy):
    """Camera 6 m up at (cx, cy), looking at the point (0, 0, 0)."""
    K = np.array([[900., 0, W / 2], [0, 900., H / 2], [0, 0, 1]])
    C = np.array([cx, cy, 6.0])
    f = -C / np.linalg.norm(C)                               # forward (world)
    r = np.cross(f, [0, 0, 1.0]); r /= np.linalg.norm(r)
    d = np.cross(f, r)                                       # image-down in world
    R = np.vstack([r, d, f])
    Rt = np.c_[R, -R @ C]
    return Camera(id=cid, K=K, Rt=Rt, P=K @ Rt, size=(W, H))


TEX = np.random.default_rng(0).random((400, 400)).astype(np.float32)


def tex(x, y):
    mx = (((x + 5) * 40) % 399).astype(np.float32).reshape(H, W)
    my = (((y + 5) * 40) % 399).astype(np.float32).reshape(H, W)
    return cv2.remap(TEX, mx, my, cv2.INTER_LINEAR).ravel()


def render(cam, plane_z=None, box=None, top=0.0):
    """Gray image: floor is a random texture; an optional box top at height `top` has its own texture, with identical world coordinates."""
    P = cam.P
    ys, xs = np.mgrid[0:H, 0:W]
    ray = np.linalg.inv(cam.K) @ np.stack([xs.ravel(), ys.ravel(), np.ones(W * H)])
    R, t = cam.Rt[:, :3], cam.Rt[:, 3]
    dirw = R.T @ ray
    C = -R.T @ t
    img = np.zeros(W * H, np.float32)
    for z, region, off in [(0.0, None, 0.0)] + ([(top, box, 3.0)] if box else []):
        s = (z - C[2]) / dirw[2]
        X = C[0] + s * dirw[0]; Y = C[1] + s * dirw[1]
        val = tex(X + off, Y + off)
        if region is None:
            img = val
        else:
            m = (X >= region[0]) & (X <= region[2]) & (Y >= region[1]) & (Y <= region[3]) & (s > 0)
            img = np.where(m, val, img)
    return (img.reshape(H, W) * 255).astype(np.uint8)


CAMS = {f"Camera_000{i + 1}": make_cam(f"Camera_000{i + 1}", cx, cy) for i, (cx, cy) in enumerate([(-3, -2), (3, -2), (0, 4)])}
POLY = [[-0.4, -0.4], [0.4, -0.4], [0.4, 0.4], [-0.4, 0.4]]


def evidence(box):
    grays = {c: cv2.GaussianBlur(render(cam, box=box, top=0.8).astype(np.float32), (0, 0), ps.BLUR_SIGMA) for c, cam in CAMS.items()}
    masks = {c: np.zeros((H, W), bool) for c in CAMS}
    return ps.frame_evidence(grays, masks, CAMS, POLY, 0.8)


def test_real_surface_at_height_is_present_and_empty_floor_is_not():
    s_top, s_floor = evidence((-0.4, -0.4, 0.4, 0.4))
    assert s_top > 0.8 and ps.present(s_top, s_floor)
    e_top, e_floor = evidence(None)                          # empty floor
    assert e_floor > 0.8 and e_top < 0.5 and not ps.present(e_top, e_floor)


def test_person_mask_removes_points():
    grays = {c: np.zeros((H, W), np.float32) for c in CAMS}
    masks = {c: np.ones((H, W), bool) for c in CAMS}
    assert ps.frame_evidence(grays, masks, CAMS, POLY, 0.8) is None


def _jpg(a):
    return cv2.imencode(".jpg", a, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()


def test_run_scores_fixed_and_missing_objects(tmp_path):
    inner, lab = io.BytesIO(), io.BytesIO()
    with zipfile.ZipFile(inner, "w") as zi, zipfile.ZipFile(lab, "w") as zl:
        for f in range(10):
            for i, (cid, cam) in enumerate(CAMS.items()):
                zi.writestr(f"retail_0/rgb_{f:05d}_{i + 1}.jpg", _jpg(render(cam, box=(-0.4, -0.4, 0.4, 0.4), top=0.8)))
                zl.writestr(f"retail_0/rgb_{f:05d}_{i + 1}.json", json.dumps({}))
    outer = tmp_path / "d.zip"
    with zipfile.ZipFile(outer, "w") as z:
        z.writestr("validation/images/64pm/retail_0.zip", inner.getvalue())
        z.writestr("validation/labels/64pm/retail_0.zip", lab.getvalue())
    sensors = [{"id": cid, "type": "camera", "cameraMatrix": c.P.tolist(), "intrinsicMatrix": c.K.tolist(),
                "extrinsicMatrix": c.Rt.tolist(),
                "attributes": [{"name": "frameWidth", "value": str(W)}, {"name": "frameHeight", "value": str(H)}]}
               for cid, c in CAMS.items()]
    (tmp_path / "cal.json").write_text(json.dumps({"sensors": sensors}))
    gone = [[1.5, 1.0], [2.3, 1.0], [2.3, 1.8], [1.5, 1.8]]       # nothing there in any frame
    store = {"obstacles": [{"id": 5, "kind": "obstacle", "source": "furniture", "z_m": 0.8, "polygon": POLY},
                           {"id": 6, "kind": "obstacle", "source": "furniture", "z_m": 0.8, "polygon": gone},
                           {"id": 7, "kind": "obstacle", "source": "tri", "polygon": POLY}]}
    (tmp_path / "store.json").write_text(json.dumps(store))
    r = ps.run(outer, "retail_0", tmp_path / "cal.json", tmp_path / "store.json", tmp_path / "p.json", n=6)
    assert r["5"]["stability"] == 1.0 and r["6"]["stability"] == 0.0 and "7" not in r
    assert r["5"]["s_top"] > 0.8 and r["6"]["s_floor"] > 0.8 and r["5"]["frames_valid"] == 6
