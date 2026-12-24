"""Tests for camera2d.loco on synthetic store maps."""
import json

from camera2d import loco


def box(x0, y0, w, h):
    return [[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]]


def store(shelf_polys, outline=None):
    outline = outline or box(0, 0, 10, 8)
    return {"outline": [outline], "floor_seen": [{"exterior": outline, "holes": []}], "floor_unknown": [],
            "obstacles": [{"id": i, "kind": "obstacle", "source": "tri", "polygon": p} for i, p in enumerate(shelf_polys)]}


def write(tmp_path, name, s):
    d = tmp_path / name
    d.mkdir()
    (d / "store_map.json").write_text(json.dumps(s))
    return d / "store_map.json"


def test_identical_map_is_perfect(tmp_path):
    s = store([box(1, 1, 3, 0.6), box(5, 5, 3, 0.6)])
    res = loco.compare(write(tmp_path, "b", s), {"x": write(tmp_path, "x", s)})
    v = res["variants"]["x"]
    assert v["map"]["outline"]["iou"] == 1.0 and v["map"]["obstacle"]["iou"] == 1.0
    assert [r["status"] for r in v["shelves"]] == ["ok", "ok"]
    assert all(r["centre_shift_cm"] == 0 and r["angle_change_deg"] == 0 for r in v["shelves"])


def test_shift_resize_missing_split_and_merge(tmp_path):
    base = store([box(1, 1, 3, 0.6), box(5, 1, 3, 0.6), box(1, 5, 3, 0.6), box(5, 5, 1.5, 0.6), box(6.6, 5, 1.5, 0.6)])
    var = store([box(1.1, 1.0, 3.2, 0.6),                                       # shifted 10 cm, 20 cm longer
                 # base shelf 1 is gone
                 box(1, 5, 1.4, 0.6), box(2.6, 5, 1.4, 0.6),                      # base shelf 2 split in two
                 box(5, 5, 3.1, 0.6)])                                            # base 3 and 4 merged
    res = loco.compare(write(tmp_path, "b", base), {"x": write(tmp_path, "x", var)})
    rows = {r["shelf"]: r for r in res["variants"]["x"]["shelves"]}
    assert rows[0]["status"] == "ok" and rows[0]["length_change_cm"] == 20.0 and 19 <= rows[0]["centre_shift_cm"] <= 21
    assert rows[1]["status"] == "missing"
    assert rows[2]["status"] == "split"
    assert rows[3]["status"] == "merged" and rows[4]["status"] == "merged"
    assert res["variants"]["x"]["map"]["obstacle_count"] == {"base": 5, "var": 4}


def test_smaller_outline_changes_area_and_iou(tmp_path):
    s0 = store([box(1, 1, 3, 0.6)])
    s1 = store([box(1, 1, 3, 0.6)], outline=box(0, 0, 10, 4))
    res = loco.compare(write(tmp_path, "b", s0), {"x": write(tmp_path, "x", s1)})
    m = res["variants"]["x"]["map"]["outline"]
    assert abs(m["change_m2"] + 40) < 1 and abs(m["iou"] - 0.5) < 0.02


def test_write_outputs(tmp_path):
    s = store([box(1, 1, 3, 0.6)])
    res = loco.compare(write(tmp_path, "b", s), {"x": write(tmp_path, "x", s)})
    table = loco.write(res, tmp_path / "out")
    assert "x |" in table and (tmp_path / "out" / "loco_shelves.csv").exists()
