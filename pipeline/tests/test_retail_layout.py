"""Tests for camera2d.retail_layout on synthetic store maps (no scene data, no hardcoded retail_0 numbers)."""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

from camera2d import retail_layout as rl

TOL_M2 = 0.06      # raster simplification keeps polygons within about one 5 cm cell of the mask


def box(x0, y0, w, h):
    return [[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]]


def obs(i, poly, source="tri", kind="obstacle", **extra):
    return {"id": i, "kind": kind, "source": source, "polygon": poly, "corners": poly,
            "area_m2": rl.polygon_area(poly), **extra}


def store(obstacles, seen=None, entrances=None, unknown=None, outline=None):
    s = {"scene": "synthetic", "units": "m", "outline": [outline or box(0, 0, 10, 8)], "obstacles": obstacles,
         "floor_seen": seen if seen is not None else [{"exterior": box(0, 0, 10, 8), "holes": []}]}
    if entrances is not None:
        s["entrances"] = entrances
    if unknown is not None:
        s["floor_unknown"] = unknown
    return s


def test_classes_from_evidence_only():
    s = store([obs(0, box(1, 1, 3, 0.6)), obs(1, box(6, 5, 0.6, 0.6), "furniture", **{"class": "goods"}),
               obs(2, box(8, 1, 0.5, 0.5), "furniture", kind="occluded")])
    L = rl.build_layout(s)
    assert [x["id"] for x in L["shelves"]] == ["S00"]
    assert [z["member_ids"] for z in L["zone_x"]] == [[1]]
    assert [u["source_id"] for u in L["unverified"]] == [2]
    assert L["checkouts"] == [] and "no checkout found" in L["warnings"]
    assert all(2 not in z["member_ids"] for z in L["zone_x"])


def test_counter_class_is_checkout_and_shelf_geometry_kept():
    s = store([obs(4, box(2, 2, 2.0, 0.5), "furniture", **{"class": "Counter"}), obs(5, box(5, 5, 4, 1))])
    L = rl.build_layout(s)
    assert [c["id"] for c in L["checkouts"]] == ["C04"] and "no checkout found" not in L["warnings"]
    sh = L["shelves"][0]
    assert sh["id"] == "S05" and sh["polygon"] == box(5, 5, 4, 1)
    assert sh["oriented_rect"]["size_m"] == [4.0, 1.0] and sh["oriented_rect"]["angle_deg"] == 0.0
    assert sh["oriented_rect"]["center"] == [7.0, 5.5]


def test_zone_x_grouping_by_gap():
    near = store([obs(0, box(1, 1, 0.5, 0.5), "furniture"), obs(1, box(2.0, 1, 0.5, 0.5), "furniture")])   # 0.5 m apart
    far = store([obs(0, box(1, 1, 0.5, 0.5), "furniture"), obs(1, box(3.5, 1, 0.5, 0.5), "furniture")])    # 2 m apart
    assert [z["member_ids"] for z in rl.build_layout(near)["zone_x"]] == [[0, 1]]
    assert [z["member_ids"] for z in rl.build_layout(far)["zone_x"]] == [[0], [1]]
    assert len(rl.build_layout(far, gap_m=2.5)["zone_x"]) == 1


def test_zone_x_never_covers_confirmed_floor_and_footprints_unchanged():
    fa, fb = box(1, 1, 0.5, 0.5), box(3, 3, 0.5, 0.5)       # hull spans the seen floor between them
    seen = [{"exterior": box(0, 0, 10, 8), "holes": []}]
    L = rl.build_layout(store([obs(0, fa, "furniture"), obs(1, fb, "furniture")], seen=seen), gap_m=5.0)
    z = L["zone_x"][0]
    assert z["footprints"] == [fa, fb]
    assert L["checks"]["zone_x_overlap_confirmed_walkable_m2"] <= TOL_M2
    assert L["checks"]["walkable_overlaps_obstacle_m2"] <= TOL_M2
    assert z["display_m2"] < 1.5 * z["footprint_m2"] + 0.5       # not the whole hull (about 5.6 m2)


def test_zone_x_may_cover_unseen_floor_between_objects():
    seen = [{"exterior": box(0, 0, 1, 8), "holes": []}]       # almost nothing seen: hull area is allowed
    fa, fb = box(3, 3, 0.5, 0.5), box(4.4, 3, 0.5, 0.5)         # 0.9 m apart
    L = rl.build_layout(store([obs(0, fa, "furniture"), obs(1, fb, "furniture")], seen=seen), gap_m=1.0)
    assert len(L["zone_x"]) == 1 and L["zone_x"][0]["display_m2"] > L["zone_x"][0]["footprint_m2"]


def test_occluded_and_unknown_never_become_zone_x():
    unknown = [{"exterior": box(6, 1, 2, 2), "holes": []}]
    s = store([obs(0, box(1, 1, 0.5, 0.5), "furniture"), obs(1, box(1.2, 1.7, 0.5, 0.5), "furniture", kind="occluded")],
              unknown=unknown)
    L = rl.build_layout(s, gap_m=5.0)
    assert [z["member_ids"] for z in L["zone_x"]] == [[0]]
    pts = [p for z in L["zone_x"] for d in z["display"] for p in d["exterior"]]
    assert all(not (6 <= x <= 8 and 1 <= y <= 3) for x, y in pts)
    covered = [w for w in L["walkable"]["confirmed"] + L["walkable"]["inferred"]]
    area = sum(rl.polygon_area(w["exterior"]) - sum(rl.polygon_area(h) for h in w["holes"]) for w in covered)
    assert area < 80 - 4 + 0.2            # the unknown 2x2 m block is not walkable


def test_portals_from_entrances_and_empty_cases():
    s = store([obs(0, box(1, 1, 3, 0.6))], entrances=[{"p1": [0, 2], "p2": [0, 3.2], "events": 7, "evidence": "tracks"}])
    L = rl.build_layout(s)
    assert L["portals"][0]["id"] == "P01" and L["portals"][0]["width_m"] == 1.2 and L["portals"][0]["inferred"]
    assert "no portal found" not in L["warnings"]
    assert "no portal found" in rl.build_layout(store([obs(0, box(1, 1, 3, 0.6))], entrances=[]))["warnings"]


def test_other_scene_with_other_counts_and_empty_inputs():
    many = store([obs(i, box(0.5, 0.5 + 1.0 * i, 2.4, 0.4)) for i in range(5)] + [obs(9, box(1, 6, 0.5, 0.5), "furniture")])
    L = rl.build_layout(many)
    assert L["counts"]["shelves"] == 5 and L["counts"]["zone_x"] == 1
    for empty in ({}, {"obstacles": []}, {"outline": [box(0, 0, 4, 4)]}):
        out = rl.build_layout(empty)
        assert out["schema"] == rl.SCHEMA and out["shelves"] == [] and out["zone_x"] == []


def test_deterministic_and_cli(tmp_path):
    s = store([obs(0, box(1, 1, 3, 0.6)), obs(1, box(6, 5, 0.6, 0.6), "furniture")])
    assert json.dumps(rl.build_layout(s)) == json.dumps(rl.build_layout(s))
    f = tmp_path / "store_map.json"
    f.write_text(json.dumps(s))
    src = Path(rl.__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-m", "camera2d.retail_layout", "--map", str(f), "--out", str(tmp_path / "o")],
                       capture_output=True, text=True, env={"PYTHONPATH": str(src), "PATH": ""}, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads((tmp_path / "o" / "retail_layout.json").read_text())["counts"]["shelves"] == 1


def test_min_polygon_distance():
    assert rl.min_polygon_distance(box(0, 0, 1, 1), box(2, 0, 1, 1)) == 1.0
    assert rl.min_polygon_distance(box(0, 0, 2, 2), box(1, 1, 3, 3)) == 0.0
    assert rl.min_polygon_distance(box(0, 0, 4, 4), box(1, 1, 1, 1)) == 0.0
    assert abs(rl.min_polygon_distance(box(0, 0, 1, 1), box(2, 2, 1, 1)) - np.sqrt(2)) < 1e-9


def test_movable_obstacles_leave_the_map_and_the_floor_is_walkable():
    store = {"scene": "t", "outline": [[[0, 0], [6, 0], [6, 4], [0, 4]]], "floor_seen": [], "entrances": [],
             "obstacles": [
                 {"id": 0, "kind": "obstacle", "source": "tri", "polygon": [[0.5, 0.5], [3, 0.5], [3, 1], [0.5, 1]]},
                 {"id": 1, "kind": "obstacle", "source": "furniture", "z_m": 0.75, "polygon": [[4, 2], [4.5, 2], [4.5, 3], [4, 3]]},
                 {"id": 2, "kind": "obstacle", "source": "furniture", "z_m": 1.0, "polygon": [[1, 3], [1.5, 3], [1.5, 3.5], [1, 3.5]]}]}
    base = rl.build_layout(store)
    assert base["counts"]["zone_x"] == 2 and base["counts"]["transient"] == 0
    pers = {"1": {"stability": 0.2}, "2": {"stability": 0.9}, "0": {"stability": 0.0}}      # shelf is never filtered
    lay = rl.build_layout(store, persistence=pers)
    assert lay["counts"]["shelves"] == 1 and lay["counts"]["zone_x"] == 1 and lay["zone_x"][0]["member_ids"] == [2]
    assert [t["source_id"] for t in lay["transient"]] == [1]
    assert lay["walkable"]["inferred_m2"] > base["walkable"]["inferred_m2"] + 0.4          # the cart's floor came back


def test_small_objects_with_3d_points_are_zone_x_not_shelves():
    store = {"scene": "t", "outline": [[[0, 0], [8, 0], [8, 5], [0, 5]]], "floor_seen": [], "entrances": [],
             "obstacles": [
                 {"id": 0, "kind": "obstacle", "source": "tri", "polygon": [[1, 3], [5, 3], [5, 3.6], [1, 3.6]]},       # 4.0 x 0.6: shelf
                 {"id": 1, "kind": "obstacle", "source": "tri", "polygon": [[6, 1], [6.8, 1], [6.8, 1.8], [6, 1.8]]},    # 0.8 x 0.8: table
                 {"id": 2, "kind": "obstacle", "source": "tri", "polygon": [[1, 1], [3.5, 1], [3.5, 2.4], [1, 2.4]]}]}   # 2.5 x 1.4: too square
    L = rl.build_layout(store)
    assert [s["source_id"] for s in L["shelves"]] == [0]
    assert sorted(m for z in L["zone_x"] for m in z["member_ids"]) == [1, 2]
    assert any("too short or too square" in w for w in L["warnings"])
    assert rl.build_layout(store, shelf_min_length_m=0.5, shelf_min_aspect=1.0)["counts"]["shelves"] == 3
