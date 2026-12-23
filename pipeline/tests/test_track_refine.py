"""Tests for camera2d.track_refine and its effect on retail_layout."""
import numpy as np

from camera2d import retail_layout as rl
from camera2d import track_refine as tr


def box(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


STORE = {"scene": "t", "outline": [box(0, 0, 8, 5)], "floor_seen": [], "entrances": [],
         "obstacles": [{"id": 0, "kind": "obstacle", "source": "tri", "polygon": box(1, 3.5, 4, 4.1)},
                       {"id": 1, "kind": "obstacle", "source": "furniture", "z_m": 0.75, "polygon": box(5, 1, 5.5, 2.5)},
                       {"id": 2, "kind": "obstacle", "source": "furniture", "z_m": 1.0, "polygon": box(1, 0.5, 1.6, 1.0)}]}


def tracks():
    """Two people walk through obstacle 1; nobody enters obstacle 2 or the shelf."""
    a = [(f, 4.6 + 0.02 * f, 1.7) for f in range(60)]
    b = [(f, 5.25 + 0.0 * f, 0.7 + 0.03 * f) for f in range(70)]
    return {1: a, 2: b}


def test_evaluate_flags_only_violated_furniture():
    ev = tr.evaluate(STORE, tracks())
    assert ev["1"]["violated"] and ev["1"]["stability"] == 0.0 and ev["1"]["persons_inside"] == 2
    assert not ev["2"]["violated"] and ev["2"]["stability"] == 1.0
    assert not ev["0"]["violated"]


def test_a_crossed_shelf_is_kept_with_a_warning():
    t = {1: [(f, 2.0, 3.3 + 0.02 * f) for f in range(50)], 2: [(f, 3.0, 4.3 - 0.02 * f) for f in range(50)]}
    ev = tr.evaluate(STORE, t)
    assert ev["0"]["violated"] and ev["0"]["stability"] == 1.0 and ev["0"]["reason"].startswith("WARNING")


def seated(x_in, y, x_out, frames=200):
    """Walk to (x_in, y) inside the footprint edge, sit there for `frames`, leave the way one came."""
    walk = [(x_out + (x_in - x_out) * k / 10, y) for k in range(11)]
    pts = walk + [(x_in + 0.01 * ((k % 3) - 1), y) for k in range(frames)] + walk[::-1]
    return [(f, x, yy) for f, (x, yy) in enumerate(pts)]


def test_seated_people_do_not_remove_a_table():
    t = {i: seated(5.15, 1.2 + 0.3 * i, 4.5) for i in range(4)}
    t[9] = seated(5.35, 1.5, 6.0)
    ev = tr.evaluate(STORE, t)["1"]
    assert ev["persons_inside"] == 5 and ev["samples_inside"] > 500
    assert ev["crossings"] == 0 and not ev["violated"] and ev["stability"] == 1.0


def test_one_crossing_person_is_not_enough():
    t = {1: tracks()[1], 2: seated(5.15, 1.5, 4.5)}
    ev = tr.evaluate(STORE, t)["1"]
    assert ev["persons_crossing"] == 1 and not ev["violated"]


def test_crossings_need_entry_and_exit():
    poly = box(0, 0, 1, 1)
    through = [(f, -0.5 + 0.1 * f, 0.5) for f in range(21)]
    in_and_stop = [(f, -0.5 + 0.1 * f, 0.5) for f in range(10)]
    back = [(f, 0.5 - 0.1 * abs(f - 10), 0.5) for f in range(21)]  # in to x = 0.5 and out again on the left
    assert tr.crossings(through, poly) == 1
    assert tr.crossings(in_and_stop, poly) == 0
    assert tr.crossings(back, poly) == 0
    assert tr.min_chord(box(0, 0, 1.3, 1.0)) == 0.5 and tr.min_chord(box(0, 0, 0.4, 0.4)) == 0.3


def test_corner_cuts_do_not_count():
    poly = box(0, 0, 1.3, 1.0)                     # inradius 0.5 -> crossings must reach 0.3 deep
    corner = [(f, -0.3 + 0.05 * f, 0.5 - 0.05 * f) for f in range(30)]   # in on the left edge, out on the bottom edge
    assert tr.crossings(corner, poly, chord=0.3) == 0
    assert abs(tr.inradius(poly) - 0.5) < 0.02 and abs(tr.min_depth(box(0, 0, 0.3, 2)) - 0.1) < 0.01
    middle = [(f, -0.3 + 0.05 * f, 0.5) for f in range(40)]
    assert tr.crossings(middle, poly) == 1


def test_edge_walkers_do_not_trigger():
    t = {1: [(f, 5.0 - 0.02 + 0.0 * f, 1.0 + 0.03 * f) for f in range(40)], 2: [(f, 5.52, 1.0 + 0.03 * f) for f in range(40)]}
    assert not tr.evaluate(STORE, t)["1"]["violated"]


def test_walked_polygons_cover_the_paths():
    w = tr.walked_polygons(tracks())
    assert w and all("exterior" in p for p in w)
    n = rl.Raster(np.array(box(0, 0, 8, 5), float), 0.05)
    area = n.area(n.fill(w))
    assert 0.8 < area < 2.0


def test_layout_drops_violated_obstacle_and_confirms_walked_floor():
    ev = tr.evaluate(STORE, tracks())
    base = rl.build_layout(STORE)
    lay = rl.build_layout(STORE, persistence=ev, walked=tr.walked_polygons(tracks()))
    assert base["counts"]["zone_x"] == 2 and lay["counts"]["zone_x"] == 1 and lay["counts"]["transient"] == 1
    assert "tracked persons" in lay["transient"][0]["reason"]
    assert lay["walkable"]["confirmed_m2"] > base["walkable"]["confirmed_m2"] + 0.8
    assert lay["checks"]["zone_x_overlap_confirmed_walkable_m2"] == 0.0
