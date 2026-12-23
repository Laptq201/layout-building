import pytest

from camera2d.people_count import compare


def test_counts_right_many_and_few_frames():
    gt = {str(f): [{}] * (2 if f < 60 else 1) for f in range(0, 90)}
    tracks = {"1": [[f, 0, 0] for f in range(0, 90, 3)], "2": [[f, 1, 0] for f in range(15, 75, 3)]}
    r = compare(tracks, gt, (0, 89), 3)
    assert r["frames"] == 30 and r["right"] == pytest.approx(20 / 30, abs=1e-3)
    assert r["too_few"] == pytest.approx(5 / 30, abs=1e-3) and r["too_many"] == pytest.approx(5 / 30, abs=1e-3)
    assert sorted(x[2] for x in r["longest_errors_s"]) == [-1, 1]


def test_needs_a_common_frame():
    with pytest.raises(ValueError):
        compare({"1": [[0, 0, 0]]}, {}, (0, 3), 3)
