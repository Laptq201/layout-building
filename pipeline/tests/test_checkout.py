"""Tests for camera2d.checkout: a register seen on a table top by several cameras makes the table a checkout."""
import numpy as np

from camera2d import checkout as co
from tests.test_furniture import CAMS, H, TOP_Z, W, top_mask

TABLE = {"id": 0, "polygon": [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]], "z_m": TOP_Z, "class": "cabinet"}
FAR = {"id": 1, "polygon": [[1.5, 1.5], [2.0, 1.5], [2.0, 2.0], [1.5, 2.0]], "z_m": TOP_Z, "class": "furniture"}
# a low table behind the register on camera A's line of sight: A (-4, -4, 3) through the register top meets Z = 0.3 near (1, 1)
SIGHT = {"id": 2, "polygon": [[0.75, 0.75], [1.3, 0.75], [1.3, 1.3], [0.75, 1.3]], "z_m": 0.3, "class": "furniture"}


def register_masks(cams=("A", "B", "C", "D")):
    """A 0.3 m register at the table centre, drawn as its footprint on the top plane."""
    reg = {cid: np.zeros((H, W), bool) for cid in CAMS}
    for cid in cams:
        reg[cid] = top_mask(CAMS[cid], TOP_Z + 0.05, lambda x, y: (np.abs(x) <= 0.15) & (np.abs(y) <= 0.15))
    return reg


def items():
    return [dict(TABLE), dict(FAR), dict(SIGHT)]


def test_register_on_the_top_labels_a_checkout():
    its = items()
    assert co.label(its, CAMS, register_masks()) == [0]
    assert its[0]["class"] == "checkout" and its[0]["class_before"] == "cabinet"
    assert len(its[0]["register_px"]) == 4 and its[1]["class"] == "furniture" and its[0]["register_m2"] > 0.05


def test_a_table_on_the_line_of_sight_is_not_a_checkout():
    its = items()
    co.label(its, CAMS, register_masks())
    assert its[2]["register_px"].get("A", 0) > 100  # camera A does see the register over this table ...
    assert its[2]["class"] == "furniture" and its[2]["register_m2"] == 0.0  # ... but no second camera agrees


def test_one_camera_alone_is_not_enough():
    its = items()
    assert co.label(its, CAMS, register_masks(("A",))) == []
    assert its[0]["class"] == "cabinet" and set(its[0]["register_px"]) == {"A"}


def test_too_small_a_register_area_does_not_count():
    its = items()
    assert co.label(its, CAMS, register_masks(), min_m2=10.0) == []


def test_no_registers_no_checkout():
    its = items()
    assert co.label(its, CAMS, {cid: np.zeros((H, W), bool) for cid in CAMS}) == []
    assert its[0]["register_px"] == {}


def desk_masks(rect, legs=("A", "B", "C", "D")):
    """The table top, for some cameras with everything below it too, as detectors do."""
    out = {}
    for cid in legs:
        k = 1.0
        foot = np.c_[co._rect(rect), np.zeros(4)]
        top = np.c_[co._rect(rect), np.full(4, rect[5])]
        m = co._draw_poly(CAMS[cid], top, (H, W), k)
        if cid in ("A", "C"):
            m = co._draw_poly(CAMS[cid], np.r_[top, foot], (H, W), k, hull=True)
        out[cid] = (np.array([m, ~m]), np.array([0.6, 0.9]))
    return out


def test_counter_rectangle_is_recovered_from_masks():
    rect = np.array([0.2, 0.05, 1.5, 0.75, 0.5, TOP_Z])
    got = co.find_counter(CAMS, register_masks(), desk_masks(rect), items())
    assert got is not None and got["cost"] < 0.05
    assert np.allclose(got["center"], rect[:2], atol=0.05) and np.allclose(got["size_m"], rect[2:4], atol=0.08)
    assert abs((got["angle_deg"] - np.degrees(0.5) + 90) % 180 - 90) < 4


def test_no_counter_without_a_register_or_with_one_desk_view():
    rect = np.array([0.2, 0.05, 1.5, 0.75, 0.5, TOP_Z])
    none = {cid: np.zeros((H, W), bool) for cid in CAMS}
    assert co.find_counter(CAMS, none, desk_masks(rect), items()) is None
    assert co.find_counter(CAMS, register_masks(), desk_masks(rect, ("A",)), items()) is None


def test_room_counter_ignores_hidden_and_stray_recordings():
    f = lambda x, a, c: {"center": [x, 0.0], "size_m": [1.5, 0.7], "angle_deg": a, "z_m": 0.9, "cost": c}
    r = co.room_counter([f(0.0, 179.0, 0.08), f(0.04, 1.0, 0.1), f(0.02, 2.0, 0.1), f(0.4, 90.0, 0.28), f(3.0, 40.0, 0.1), None])
    assert r["recordings"] == 3 and abs(r["center"][0] - 0.02) < 1e-6 and r["angle_deg"] == 1.0 and r["spread_m"] <= 0.03
    assert co.room_counter([f(0.0, 0.0, 0.08), f(0.4, 90.0, 0.28)]) is None


def test_put_counter_replaces_what_lay_on_the_desk():
    box = lambda i, x, y, w, d, **k: {"id": i, "source": "furniture", "polygon": [[x, y], [x + w, y], [x + w, y + d], [x, y + d]], **k}
    store = {"obstacles": [box(0, 0.1, 0.1, 0.4, 0.4, **{"class": "goods"}), box(1, 1.2, 0, 3, 1, **{"class": "checkout"}), box(2, 0, 0, 1.4, 0.7)]}
    store["obstacles"][2]["source"] = "tri"
    c = {"center": [0.75, 0.35], "size_m": [1.5, 0.7], "z_m": 0.9, "polygon": [[0, 0], [1.5, 0], [1.5, 0.7], [0, 0.7]]}
    got = co.put_counter(store, c)["obstacles"]
    assert [o["id"] for o in got] == [1, 2, 3] and [o.get("class") for o in got] == ["furniture", None, "checkout"]
    assert store["obstacles"][1]["class"] == "checkout"      # the input is left alone
