"""Tests for camera2d.mmp_clip: camera choice, frame sampling, mosaic, video file, and an end-to-end run on a fake zip."""
import io
import json
import zipfile

import cv2
import numpy as np

from camera2d import mmp_clip as mc
from camera2d.calibration import Camera


def make_cam(cid, dx):
    K = np.array([[800., 0, 640], [0, 800., 360], [0, 0, 1]])
    R = np.array([[1., 0, 0], [0, -1., 0], [0, 0, -1.]])
    Rt = np.c_[R, np.array([-dx, 0., 5.])]
    return Camera(id=cid, K=K, Rt=Rt, P=K @ Rt, size=(1280, 720))


def box(x0, y0, w, h):
    return [[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]]


LAYOUT = {"boundary": {"polygon": box(-2, -1, 4, 2)}, "shelves": [{"id": "S00", "polygon": box(-1, -0.5, 1.5, 0.4)}],
          "checkouts": [], "zone_x": [{"id": "X01", "footprints": [box(0.5, 0.2, 0.4, 0.4)]}]}


def test_pick_cameras_prefers_cameras_that_see_the_footprints():
    cams = {"Camera_0001": make_cam("Camera_0001", 0), "Camera_0002": make_cam("Camera_0002", 0.2),
            "Camera_0003": make_cam("Camera_0003", 40.0), "Camera_0004": make_cam("Camera_0004", -40.0)}
    assert mc.pick_cameras(cams, LAYOUT, 2) == ["Camera_0001", "Camera_0002"]       # the far ones see nothing


def test_sample_frames_even_and_short_lists():
    assert mc.sample_frames(list(range(100)), 5) == [0, 25, 50, 74, 99]
    assert mc.sample_frames([3, 1, 2], 10) == [1, 2, 3]


def test_mosaic_and_video(tmp_path):
    tiles = [np.full((36, 64, 3), 40 * (i + 1), np.uint8) for i in range(4)]
    m = mc.mosaic(tiles)
    assert m.shape == (72, 128, 3) and m[0, 0, 0] == 40 and m[0, -1, 0] == 80 and m[-1, 0, 0] == 120
    path = tmp_path / "c.mp4"
    mc.write_video([m, m, m], path, 3)
    assert path.stat().st_size > 500 and not path.with_suffix(".tmp.mp4").exists()


def _jpg(v):
    ok, buf = cv2.imencode(".jpg", np.full((720, 1280, 3), v, np.uint8))
    return buf.tobytes()


def test_run_on_a_fake_dataset_zip(tmp_path):
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_STORED) as z:
        for frame in range(0, 50, 5):
            for cam in (1, 2):
                z.writestr(f"retail_0/rgb_{frame:05d}_{cam}.jpg", _jpg(60 + frame))
    outer = tmp_path / "MMPTracking_validation.zip"
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_STORED) as z:
        z.writestr("validation/images/64pm/retail_0.zip", inner.getvalue())
    calib = {"sensors": [{"id": f"Camera_000{k}", "type": "camera", "cameraMatrix": make_cam(f"c{k}", 0).P.tolist(),
                          "intrinsicMatrix": make_cam("c", 0).K.tolist(), "extrinsicMatrix": make_cam("c", 0).Rt.tolist(),
                          "attributes": [{"name": "frameWidth", "value": "1280"}, {"name": "frameHeight", "value": "720"}]}
                         for k in (1, 2)]}
    (tmp_path / "calibration.json").write_text(json.dumps(calib))
    (tmp_path / "layout.json").write_text(json.dumps(LAYOUT))
    res = mc.run(outer, "retail_0", tmp_path / "calibration.json", tmp_path / "layout.json", tmp_path / "clip.mp4",
                 n=4, fps=2, cams_sel=[1, 2], tile_w=320)
    assert res["cameras"] == ["Camera_0001", "Camera_0002"] and res["frames_total"] == 10 and res["frames_used"] == 4
    assert res["first"] == 0 and res["last"] == 45 and res["size_px"] == [640, 180] and res["mb"] > 0
    cap = cv2.VideoCapture(str(tmp_path / "clip.mp4"))
    assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 4


def test_plain_real_time_clip_from_the_scene_zip_keeps_the_clock(tmp_path):
    with zipfile.ZipFile(tmp_path / "r.zip", "w", zipfile.ZIP_STORED) as z:
        for frame in [f for f in range(0, 31) if f != 9]:              # frame 9 is missing in the recording
            for cam in (1, 2):
                z.writestr(f"retail_0/rgb_{frame:05d}_{cam}.jpg", _jpg(60 + frame))
    calib = {"sensors": [{"id": f"Camera_000{k}", "type": "camera", "cameraMatrix": make_cam("c", 0).P.tolist(), "intrinsicMatrix": make_cam("c", 0).K.tolist(),
                          "extrinsicMatrix": make_cam("c", 0).Rt.tolist(), "attributes": []} for k in (1, 2)]}
    (tmp_path / "calibration.json").write_text(json.dumps(calib))
    res = mc.run(None, "retail_0", tmp_path / "calibration.json", None, tmp_path / "c.mp4", fps=5, cams_sel=[1, 2], tile_w=320, images=tmp_path / "r.zip", step=3, plain=True)
    assert res["frames_used"] == 11 and res["missing"] == 1 and (res["first"], res["last"]) == (0, 30)
    cap = cv2.VideoCapture(str(tmp_path / "c.mp4"))
    assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 11
