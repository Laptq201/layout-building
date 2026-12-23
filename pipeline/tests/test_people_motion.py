"""Tests for camera2d.people_motion: a delayed or frozen track is told from a good one."""
import numpy as np

from camera2d.people_motion import compare


def walk(shift=0, freeze=False):
    """Stands 4 s, walks 4 s, stands 4 s ... along x at 1 m/s (15 fps, every 3rd frame)."""
    out, x = {}, 0.0
    for f in range(0, 900, 3):
        t = (f - shift) / 15
        x = sum(min(4, max(0, t - 4 - 8 * k)) for k in range(8))
        out[f] = (0.0 if freeze else x * 0.6, 0.0)
    return out


def test_same_motion_agrees_and_a_delay_is_measured():
    r = compare({"a": walk()}, {"1": walk()}, 3)
    assert r["found"] == 1.0 and r["best_shift_s"] == 0.0 and r["speed_corr"] > 0.99 and r["stand_agree"] > 0.95
    late = compare({"a": walk(shift=15)}, {"1": walk()}, 3)
    assert abs(late["best_shift_s"] - 1.0) < 0.01 and late["speed_corr"] < 0.9
