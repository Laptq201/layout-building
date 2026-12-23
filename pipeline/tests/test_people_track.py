"""CPU-only unit tests for camera2d.people_track (no torch/transformers, no dataset files)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from camera2d.calibration import Camera
from camera2d.people_track import TrackOpts, evaluate, fuse, ground_points, load_gt, track


def _make_cam(
    cid: str,
    pos: tuple[float, float, float],
    target: tuple[float, float, float] = (0.0, 0.0, 0.0),
    w: int = 1280,
    h: int = 720,
    f: float = 800.0,
) -> Camera:
    c = np.array(pos, dtype=float)
    fwd = np.array(target, dtype=float) - c
    fwd /= np.linalg.norm(fwd)
    up = np.array([0.0, 0.0, 1.0])
    right = np.cross(fwd, up)
    if np.linalg.norm(right) < 1e-6:
        right = np.array([1.0, 0.0, 0.0])
    right /= np.linalg.norm(right)
    down = np.cross(fwd, right)
    r = np.vstack([right, down, fwd])
    t = -r @ c
    k = np.array([[f, 0.0, w / 2.0], [0.0, f, h / 2.0], [0.0, 0.0, 1.0]], dtype=float)
    rt = np.column_stack([r, t])
    return Camera(id=cid, K=k, Rt=rt, P=k @ rt, size=(w, h))


def _project_pt(cam: Camera, xyz: tuple[float, float, float]) -> tuple[float, float]:
    p = cam.P @ np.array([xyz[0], xyz[1], xyz[2], 1.0], dtype=float)
    return float(p[0] / p[2]), float(p[1] / p[2])


def _app(index: int) -> np.ndarray:
    v = np.zeros(24, dtype=np.float32)
    v[index] = 1.0
    return v


def _det(x: float, y: float, app: np.ndarray, n_cams: int = 3, score: float = 0.9) -> dict:
    return {"x": float(x), "y": float(y), "n_cams": n_cams, "score": float(score), "app": app.copy()}


# ---------------------------------------------------------------- ground_points

def test_ground_points_standing_person() -> None:
    cam = _make_cam("Camera_0001", (0.0, -4.0, 3.0), (0.0, 0.0, 0.0))
    uf, vf = _project_pt(cam, (0.0, 0.0, 0.0))
    uh, vh = _project_pt(cam, (0.0, 0.0, 1.65))
    box = np.array([[min(uf, uh) - 25.0, vh, max(uf, uh) + 25.0, vf]])
    xy, qual = ground_points(box, cam, head_z=1.65)
    assert qual[0] == pytest.approx(1.0)
    assert np.linalg.norm(xy[0] - np.array([0.0, 0.0])) < 0.1


def test_ground_points_cutoff_edges() -> None:
    cam = _make_cam("Camera_0001", (0.0, -4.0, 3.0), (0.0, 0.0, 0.0))
    uh, vh = _project_pt(cam, (0.0, 0.0, 1.65))
    uf, vf = _project_pt(cam, (0.0, 0.0, 0.0))

    # Cut off feet -> uses head, quality 0.6
    box_bot = np.array([[uh - 20.0, vh, uh + 20.0, cam.size[1] - 1.0]])
    xy_b, q_b = ground_points(box_bot, cam, head_z=1.65)
    assert q_b[0] == pytest.approx(0.6)
    assert np.linalg.norm(xy_b[0] - np.array([0.0, 0.0])) < 0.1

    # Cut off top -> uses foot, quality 0.8
    box_top = np.array([[uf - 20.0, 1.0, uf + 20.0, vf]])
    xy_t, q_t = ground_points(box_top, cam, head_z=1.65)
    assert q_t[0] == pytest.approx(0.8)
    assert np.linalg.norm(xy_t[0] - np.array([0.0, 0.0])) < 0.1

    # Both edges cut -> unusable, quality 0
    box_both = np.array([[uf - 20.0, 0.0, uf + 20.0, float(cam.size[1])]])
    _, q_both = ground_points(box_both, cam, head_z=1.65)
    assert q_both[0] == pytest.approx(0.0)


# ---------------------------------------------------------------- fuse

def test_fuse_merges_two_cameras_not_same_camera() -> None:
    a1, a2 = _app(0), _app(1)
    # Two cameras see the same person at ~ (1.0, 2.0)
    pts = np.array([[1.0, 2.0], [1.2, 2.0]])
    fused = fuse(pts, cams=[1, 2], scores=[0.8, 0.9], apps=np.stack([a1, a1]), radius=0.6)
    assert len(fused) == 1
    assert fused[0]["n_cams"] == 2
    assert fused[0]["score"] == pytest.approx(1.0 - (1.0 - 0.8) * (1.0 - 0.9))

    # Two close detections from the SAME camera must never merge
    fused_same = fuse(pts, cams=[1, 1], scores=[0.8, 0.9], apps=np.stack([a1, a2]), radius=0.6)
    assert len(fused_same) == 2
    assert all(p["n_cams"] == 1 for p in fused_same)


# ---------------------------------------------------------------- track

def test_track_crossing_paths_keep_ids() -> None:
    fps = 10.0
    frames = list(range(0, 61))
    app_a, app_b = _app(0), _app(10)
    people = []
    for f in frames:
        xa = -2.0 + 4.0 * (f / 60.0)
        xb = 2.0 - 4.0 * (f / 60.0)
        people.append([_det(xa, 0.0, app_a), _det(xb, 0.0, app_b)])

    tracks = track(frames, people, fps, TrackOpts())
    assert len(tracks) == 2
    gt = {
        "a": [[f, -2.0 + 4.0 * (f / 60.0), 0.0] for f in frames],
        "b": [[f, 2.0 - 4.0 * (f / 60.0), 0.0] for f in frames],
    }
    ev = evaluate(tracks, gt, frames, radius=0.5)
    assert ev["id_switches"] == 0
    assert ev["mota"] == pytest.approx(1.0)
    assert ev["idf1"] == pytest.approx(1.0)


def test_track_fills_one_second_gap() -> None:
    fps = 10.0
    frames = list(range(0, 51))
    app_a = _app(2)
    people = []
    for f in frames:
        if 20 < f < 30:  # 1.0 s gap (frame 20 to 30)
            people.append([])
        else:
            people.append([_det(0.05 * f, 0.0, app_a)])

    tracks = track(frames, people, fps, TrackOpts())
    assert len(tracks) == 1
    pts = next(iter(tracks.values()))
    got_frames = [p[0] for p in pts]
    assert got_frames == frames
    by_f = {p[0]: p[1] for p in pts}
    assert by_f[25] == pytest.approx(0.05 * 25, abs=0.1)


def test_track_ignores_single_one_camera_blip() -> None:
    fps = 10.0
    frames = list(range(0, 51))
    people = [[] for _ in frames]
    people[10] = [_det(1.0, 1.0, _app(3), n_cams=1, score=0.4)]
    assert track(frames, people, fps, TrackOpts()) == {}


def test_track_stitches_four_second_gap() -> None:
    fps = 10.0
    frames = list(range(0, 121))  # 12 s
    app_a = _app(5)
    people = []
    for f in frames:
        # Visible 0..30 (3 s), missing 31..69 (~4 s gap), visible 70..120 (5 s)
        if 31 <= f <= 69:
            people.append([])
        else:
            people.append([_det(0.05 * f, 0.0, app_a)])

    tracks = track(frames, people, fps, TrackOpts(max_gap_s=2.0, stitch_gap_s=6.0, stitch_mps=1.6))
    assert len(tracks) == 1
    pts = next(iter(tracks.values()))
    assert [p[0] for p in pts] == frames


# ---------------------------------------------------------------- evaluate

def test_evaluate_perfect_and_id_switch_and_empty() -> None:
    frames = [0, 1, 2, 3, 4]
    gt = {
        "a": [[f, float(f) * 0.2, 0.0] for f in frames],
        "b": [[f, float(f) * 0.2, 2.0] for f in frames],
    }
    ev_perfect = evaluate(gt, gt, frames, radius=0.5)
    assert ev_perfect["mota"] == pytest.approx(1.0)
    assert ev_perfect["idf1"] == pytest.approx(1.0)
    assert ev_perfect["id_switches"] == 0

    # Swap track ids halfway through -> 1 id switch per person
    swapped = {
        "1": [[0, 0.0, 0.0], [1, 0.2, 0.0], [2, 0.4, 2.0], [3, 0.6, 2.0], [4, 0.8, 2.0]],
        "2": [[0, 0.0, 2.0], [1, 0.2, 2.0], [2, 0.4, 0.0], [3, 0.6, 0.0], [4, 0.8, 0.0]],
    }
    ev_swap = evaluate(swapped, gt, frames, radius=0.5)
    assert ev_swap["id_switches"] == 2

    # Empty input: no division by zero
    ev_empty = evaluate({}, {}, [], radius=0.5)
    assert ev_empty["gt"] == 0
    assert ev_empty["mota"] == 0.0
    assert ev_empty["idf1"] == 0.0
    assert ev_empty["precision"] == 0.0
    assert ev_empty["recall"] == 0.0


# ---------------------------------------------------------------- load_gt

def test_load_gt_both_forms(tmp_path: Path) -> None:
    p1 = tmp_path / "gt_tracks.json"
    p1.write_text(json.dumps({"tracks": {"1": [[0, 1.0, 2.0], [3, 1.5, 2.5]]}}))
    assert load_gt(p1) == {"1": [[0, 1.0, 2.0], [3, 1.5, 2.5]]}

    p2 = tmp_path / "gt_mmp.json"
    p2.write_text(json.dumps({
        "3": [{"object id": 7, "3d location": [1.5, 2.5, 0.0]}],
        "0": [{"object id": 7, "3d location": [1.0, 2.0, 0.0]}],
    }))
    assert load_gt(p2) == {"7": [[0, 1.0, 2.0], [3, 1.5, 2.5]]}
