"""Synthetic people seen by four cameras (numpy only)."""
from __future__ import annotations

import numpy as np
import pytest

from camera2d.people_follow import centred, follow, locate, prepare, view
from camera2d.people_identity import IdentityOpts, resolve
from tests.test_people_track import _make_cam

CAMS = {f"Camera_{i + 1:04d}": _make_cam(f"Camera_{i + 1:04d}", p, f=500.0)
        for i, p in enumerate([(-4, -3, 2.6), (4, -3, 2.6), (4, 3, 2.6), (-4, 3, 2.6)])}
LOOK = np.eye(8, dtype=np.float32)


def _box(cam, x, y, h):
    """Box of a thin person of height h whose top centre and bottom centre are the projected head and feet."""
    uv = [(cam.P @ [x, y, z, 1.0]) for z in (0.0, h)]
    (u0, v0), (u1, v1) = [(p[0] / p[2], p[1] / p[2]) for p in uv]
    u = (u0 + u1) / 2
    return [u - 20, v1, u + 20, v0]


def _dets(people, n=60, hide=lambda f, k, c: False):
    """people: [(function frame -> (x, y), height, look)]"""
    rows = [(c + 1, f * 3, _box(cam, *at(f), h), LOOK[look]) for f in range(n) for k, (at, h, look) in enumerate(people)
            for c, cam in enumerate(CAMS.values()) if not hide(f, k, c)]
    d = {"cam": np.array([r[0] for r in rows]), "frame": np.array([r[1] for r in rows]), "box": np.array([r[2] for r in rows]),
         "score": np.full(len(rows), 0.9), "frames": np.arange(n) * 3}
    return d, np.array([r[3] for r in rows])


def _run(people, **kw):
    d, e = _dets(people, **kw)
    fr = [int(f) for f in d["frames"]]
    return resolve(follow(fr, prepare(d, e, CAMS), 15.0), fr, 15.0, IdentityOpts(link_sim=0.3, stay_s=10.0))


def still(x, y):
    return lambda f: (x, y)


def test_view_and_locate_find_the_floor_point():
    cam = CAMS["Camera_0001"]
    v = view(np.array([_box(cam, 0.5, 0.2, 1.65)]), cam)
    xy, q, R = locate(v)
    assert q[0] == 1.0 and np.allclose(xy[0], (0.5, 0.2), atol=0.12)
    d = np.array([4.5, 3.2]) / np.hypot(4.5, 3.2)
    assert d @ R[0] @ d > 4 * (np.array([-d[1], d[0]]) @ R[0] @ [-d[1], d[0]])     # far less sure along the line of sight


def test_sitting_person_is_one_person_in_the_right_place():
    tr = _run([(still(0.6, 0.3), 1.2, 0), (still(-1.5, -0.5), 1.65, 1)])
    assert len(tr) == 2
    assert min(np.hypot(r[-1][1] - 0.6, r[-1][2] - 0.3) for r in tr.values()) < 0.2


def test_one_camera_is_enough_once_known():
    tr = _run([(still(0.5, 0.0), 1.65, 0), (still(-1.5, 0.5), 1.65, 1)], hide=lambda f, k, c: k == 0 and 20 <= f < 40 and c != 1)
    assert len(tr) == 2 and all(len(r) == 60 for r in tr.values())


def test_thing_seen_by_one_camera_is_nobody():
    tr = _run([(still(0.5, 0.0), 1.65, 0), (still(-1.5, 0.5), 1.65, 1)], hide=lambda f, k, c: k == 1 and c != 0)
    assert len(tr) == 1


def test_crossing_people_keep_their_identity():
    a, b = (lambda f: (-1.5 + f * 0.05, 0.05)), (lambda f: (1.5 - f * 0.05, -0.05))
    tr = _run([(a, 1.7, 0), (b, 1.6, 1)])
    assert len(tr) == 2
    for r in tr.values():
        s = np.sign(r[0][1])
        assert np.sign(r[-1][1]) == -s and abs(r[-1][1]) > 1.0


def test_hidden_then_back_at_the_same_spot_is_filled():
    tr = _run([(still(0.5, 0.0), 1.65, 0), (still(-1.5, 0.5), 1.65, 1)], n=80, hide=lambda f, k, c: k == 0 and 30 <= f < 60)
    assert sorted(len(r) for r in tr.values()) == [80, 80]


def test_centred_separates_what_everybody_shares():
    e = np.ones((4, 6)) * 5 + np.eye(6)[[0, 0, 1, 1]]
    c = centred(e)
    assert c[0] @ c[1] == pytest.approx(1, abs=1e-5) and c[0] @ c[2] < 0


def test_no_boxes():
    assert _run([(still(0, 0), 1.65, 0)], hide=lambda f, k, c: True if f else c > 0) == {}
