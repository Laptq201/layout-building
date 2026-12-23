import cv2
import pytest
import numpy as np

from camera2d.vectorize_map import align_rows, close_walls, fill_rect, main_and_buffer, manhattan_angle, manhattanize, outward_normals, push_walls, render, row_end_floor, vectorize

rng = np.random.default_rng(2)

CM = 2.0  # cm per map px


def scene(angle_deg=0.0):
    """Synthetic BEV: a 12 x 8 m room (rotated by angle_deg) with a 3 x 1 m rack in the middle.
    The rack hides the floor (hole); its front edge is an obstacle contact; two room sides are wall contacts."""
    size = 900
    floor = np.zeros((size, size), np.uint8)
    rack = np.zeros_like(floor)
    centre = (size / 2, size / 2)
    room = cv2.boxPoints((centre, (1200 / CM, 800 / CM), angle_deg)).astype(np.int32)
    cv2.fillPoly(floor, [room], 1)
    rk = cv2.boxPoints(((centre[0], centre[1] + 50), (300 / CM, 100 / CM), angle_deg)).astype(np.int32)
    cv2.fillPoly(rack, [rk], 1)
    floor[rack > 0] = 0
    contact = np.zeros_like(floor)
    cv2.line(contact, tuple(rk[0]), tuple(rk[3]), 1, 3)   # one long side of the rack
    wall = np.zeros_like(floor)
    cv2.line(wall, tuple(room[1]), tuple(room[2]), 1, 3)
    cv2.line(wall, tuple(room[2]), tuple(room[3]), 1, 3)
    # a thin far-away streak seen by one camera: must be cleaned away
    cv2.line(floor, (0, 20), (300, 60), 1, 4)
    return {"floor_votes": floor, "obstacle_contact": contact, "wall_contact": wall,
            "x0": np.float64(0), "y1": np.float64(size * CM / 100), "cm_per_px": np.float64(CM)}


def test_manhattan_angle_recovers_rotation():
    for deg in (0, 12, 33):
        _, env_floor = None, scene(deg)["floor_votes"] > 0
        got = np.degrees(manhattan_angle(env_floor))
        assert min(abs(got - deg % 90), 90 - abs(got - deg % 90)) < 1.0, (deg, got)


def test_vectorize_room_rack_and_walls():
    store = vectorize(scene(12), "synthetic")
    assert len(store["outline"]) == 1                      # streak removed, one room
    assert abs(store["floor_outline_m2"] - 96) < 6         # 12 x 8 m
    assert abs(store["orientation_deg"] - (90 - 12)) < 1 or abs(store["orientation_deg"] - 12) < 1
    racks = [o for o in store["obstacles"] if o["kind"] == "obstacle"]
    assert len(racks) == 1
    w, d = sorted(racks[0]["size_m"])
    assert abs(w - 1.0) < 0.15 and abs(d - 3.0) < 0.15     # 3 x 1 m rack
    assert len(racks[0]["polygon"]) == 4 and abs(racks[0]["area_m2"] - 3.0) < 0.4
    walls = [w for w in store["walls"] if w["kind"] == "wall"]
    long_walls = [w for w in walls if w["length_m"] >= 1.0]  # the rotated corner may keep a 2-cell (0.5 m) jog
    assert len(long_walls) == 2 and abs(sum(w["length_m"] for w in walls) - 20) < 1.5   # 12 m + 8 m sides
    img = render(store)
    assert img.ndim == 3 and img.shape[0] > 100


def test_small_hole_on_a_contact_loop_stays_small():
    """A 0.25 m2 hole touching a contact loop drawn around a 10 x 6 m floor area: the obstacle must not
    swallow the loop's interior (seen with 12 cameras on Warehouse_008)."""
    from camera2d.vectorize_map import find_obstacles
    cm = 5.0
    env = np.zeros((300, 400), bool)
    env[20:280, 20:380] = True
    floor = env.copy()
    floor[100:110, 100:110] = False                        # 0.5 x 0.5 m hole
    contact = np.zeros(env.shape, np.uint8)
    cv2.rectangle(contact, (98, 98), (298, 218), 1, 1)     # 10 x 6 m loop of contact points, 10 cm from the hole
    obs = find_obstacles(floor, env, contact, 0.0, cm)
    hole = [o for o in obs if o["source"] == "hole"]
    assert len(hole) == 1 and hole[0]["kind"] == "obstacle"
    poly_m2 = abs(cv2.contourArea(hole[0]["polygon_px"].astype(np.float32))) * (cm / 100) ** 2
    assert poly_m2 < 1.0
    assert hole[0]["size_px"].max() * cm / 100 < 2.8         # box: hole + contact within 1 m, not the 10 m loop


def test_walls_pushed_onto_the_wall_shadow():
    """Goods hide the last 1 m of floor before the right and bottom walls; the walls' pixels land on the floor
    plane behind their bases (wall_shadow). Those two edges must move out ~1 m, the others stay."""
    bev = scene(0)
    floor = bev["floor_votes"].copy()
    size = floor.shape[0]
    cx, cy = size / 2, size / 2
    right, bottom = int(cx + 600 / CM), int(cy + 400 / CM)            # true walls (12 x 8 m room)
    floor[:, right - int(100 / CM):] = 0                                 # 1 m strip of goods along the right wall
    floor[bottom - int(100 / CM):, :] = 0                                # and along the bottom wall
    shadow = np.zeros_like(floor)
    shadow[int(cy - 400 / CM):bottom, right:right + int(250 / CM)] = 1   # wall pixels warped behind the base
    shadow[bottom:bottom + int(250 / CM), int(cx - 600 / CM):right] = 1
    shadow[int(cy - 400 / CM) + 40:int(cy - 400 / CM) + 120, right:right + 60] = 0   # a gap: base hidden there
    bev.update(floor_votes=floor, wall_shadow=shadow)
    store = vectorize(bev, "synthetic")
    assert abs(store["floor_outline_m2"] - 96) < 4                       # back to 12 x 8 m (was ~11 x 7)
    pushed = sorted(w["pushed_m"] for w in store["walls"] if w["length_m"] > 2)
    assert pushed[:2] == [0.0, 0.0] and all(0.6 < p < 1.2 for p in pushed[2:]), pushed   # outline grid adds ~0.2 m
    assert all(w["kind"] == "wall" for w in store["walls"] if w["pushed_m"] > 0)   # shadow alone makes a wall
    xs = [c[0] for w in store["walls"] for c in (w["p1"], w["p2"])]
    assert abs(max(xs) - right * CM / 100) < 0.15
    no = vectorize(bev, "synthetic", push=False)
    assert no["floor_outline_m2"] < store["floor_outline_m2"] - 10


def test_slightly_tilted_edge_is_pushed():
    """Simplified outlines are not exactly Manhattan: a bottom edge tilted 2 deg must still move onto the
    shadow, and the two side edges keep their x (their shared vertices take only the bottom edge's push)."""
    cm = 5.0
    poly = np.array([[100, 100], [300, 100], [300, 207], [100, 200]], float)   # bottom edge 2 deg off axis
    env = np.zeros((400, 400), np.uint8)
    cv2.fillPoly(env, [poly.round().astype(np.int32)], 1)
    shadow = np.zeros_like(env)
    shadow[227:280, 80:320] = 1                                     # wall base ~20 px (1 m) below the edge
    (out,), (info,) = push_walls([poly], 0.0, env > 0, shadow, cm)
    assert info[2]["hit"] == 1.0 and 0.6 < info[2]["push_px"] * cm / 100 < 1.4, info
    assert out[2][1] > 220 and out[3][1] > 212                     # both bottom vertices moved down
    assert np.allclose(out[:, 0], poly[:, 0])                      # x unchanged


def test_manhattanize_splits_a_chamfered_corner():
    """Bottom-right corner of a 200 px square cut by a 45 deg chamfer: the corner comes back, because the floor
    envelope still covers it (the square), so the outline is the full square again."""
    square = np.array([[100, 100], [300, 100], [300, 300], [100, 300]], float)
    chamfered = np.array([[100, 100], [300, 100], [300, 250], [250, 300], [100, 300]], float)
    env = np.zeros((400, 400), np.uint8)
    cv2.fillPoly(env, [square.astype(np.int32)], 1)
    (out,) = manhattanize([chamfered], 0.0, env)
    assert any(np.allclose(v, [300, 300]) for v in out), out
    assert abs(abs(cv2.contourArea(out.astype(np.float32))) - 40000) < 1


# --- close_walls: direct tests on small polygons (identity frame a = 0)

CM5 = 5.0


def _seen(poly, shape=(400, 400), extra=None):
    """Seen floor = the polygon itself, plus an optional extra rectangle (r0, r1, c0, c1)."""
    m = np.zeros(shape, np.uint8)
    cv2.fillPoly(m, [np.round(np.asarray(poly, float)).astype(np.int32)], 1)
    if extra is not None:
        r0, r1, c0, c1 = extra
        m[r0:r1, c0:c1] = 1
    return m


def _close(poly, confirmed, floor, shadow=None, cm=CM5):
    """Run close_walls on one polygon; `confirmed` = edge indices whose base was confirmed by shadow (hit 1.0)."""
    info = [[{"push_px": 0.0, "hit": 1.0 if i in confirmed else 0.0} for i in range(len(poly))]]
    if shadow is None:
        shadow = np.zeros(floor.shape, np.uint8)
    (out,), (inf,) = close_walls([np.asarray(poly, float)], info, 0.0, floor, shadow, cm)
    return out, inf


def _max_tilt(poly):
    """Largest angle (deg) between an edge and its nearest axis."""
    P = np.asarray(poly, float)
    d = np.roll(P, -1, axis=0) - P
    lo, hi = np.minimum(abs(d[:, 0]), abs(d[:, 1])), np.maximum(abs(d[:, 0]), abs(d[:, 1]))
    ok = hi > 0
    return float(np.degrees(np.arctan2(lo, hi))[ok].max())


def test_close_bracket_moves_short_edge_onto_confirmed_wall_line():
    """Right side: the upper edge (x 280) stops 1 m short of the wall line x 300 that the lower edge confirms.
    Shadow of the wall base starts 40 cm behind that line, so the wall lies between seen floor and shadow."""
    poly = [(100, 100), (280, 100), (280, 200), (300, 200), (300, 300), (100, 300)]
    shadow = np.zeros((400, 400), np.uint8)
    shadow[100:200, 308:340] = 1
    out, inf = _close(poly, confirmed={3}, floor=_seen(poly), shadow=shadow)
    assert inf[1]["evidence"] == "bracket" and abs(inf[1]["push_px"] - 20) < 1e-6, inf[1]
    assert inf[1]["bound_cm"][0] < 10 and inf[1]["bound_cm"][1] > 0          # seen floor ends ~0, shadow ~140 cm
    assert np.allclose(out[1:3, 0], 300)                                      # the moved edge's two ends
    assert np.allclose(out[[0, -1], 0], 100)                                  # untouched corners stay
    assert _max_tilt(out) < 10.0


def test_close_moved_edge_next_to_unmoved_collinear_edge_makes_no_diagonal():
    """Regression: edge x 280 [y 100..150] is moved to x 300 by the bracket, its collinear neighbour x 280
    [y 150..200] is not (seen floor lies beyond x 300 there). The shared vertex must not be shifted alone (that
    gave a diagonal); the two lines are joined by a perpendicular jog instead."""
    poly = [(100, 100), (280, 100), (280, 150), (280, 200), (300, 200), (300, 300), (100, 300)]
    shadow = np.zeros((400, 400), np.uint8)
    shadow[100:150, 308:340] = 1
    floor = _seen(poly, extra=(150, 200, 280, 313))
    out, inf = _close(poly, confirmed={4}, floor=floor, shadow=shadow)
    assert inf[1]["evidence"] == "bracket" and abs(inf[1]["push_px"] - 20) < 1e-6, inf[1]
    assert any(e.get("jog") for e in inf)
    assert _max_tilt(out) < 10.0, out


def test_close_same_line_run_is_replaced_by_one_edge():
    """B1: confirmed wall x 10 m above and below a notch (3 edges, 2 m deep, 5 m long) that has no shadow and no
    seen floor beyond the wall line. The run becomes one straight edge on x 10 m, evidence bridge."""
    cm = 10.0
    poly = [(0, 0), (100, 0), (100, 50), (80, 50), (80, 100), (100, 100), (100, 200), (0, 200)]
    out, inf = _close(poly, confirmed={1, 5}, floor=_seen(poly), cm=cm)
    bridges = [e for e in inf if e.get("evidence") == "bridge"]
    assert len(bridges) == 1, inf
    assert not np.any(np.isclose(out[:, 0], 80)), out
    assert np.allclose(out[2:4, 0], 100)                     # the new edge runs from (10, 5) to (10, 10) m


def test_close_corner_run_restores_the_corner():
    """B2: confirmed top wall y 0 and right wall x 10 m, a staircase run cutting the corner. The corner comes back."""
    cm = 10.0
    poly = [(0, 0), (80, 0), (80, 20), (90, 20), (90, 40), (100, 40), (100, 100), (0, 100)]
    out, inf = _close(poly, confirmed={0, 5}, floor=_seen(poly), cm=cm)
    assert sum(e.get("evidence") == "bridge" for e in inf) == 2, inf
    assert any(np.allclose(v, [100, 0]) for v in out), out
    assert abs(cv2.contourArea(out.astype(np.float32)) - 10000) < 1, out


def test_close_one_sided_run_is_unchanged():
    """B3: the notch's two confirmed neighbours lie on lines 2.5 m apart (not one wall): nothing closes."""
    cm = 10.0
    poly = [(0, 0), (100, 0), (100, 40), (75, 40), (75, 100), (0, 100)]
    out, inf = _close(poly, confirmed={1, 3}, floor=_seen(poly), cm=cm)
    assert not any(e.get("evidence") == "bridge" for e in inf), inf
    assert np.allclose(out, poly)


def test_close_one_sided_gap_is_not_extended():
    """Gap x 280 below a wall confirmed only above it: the run has no second confirmed side, so it stays."""
    poly = [(100, 100), (300, 100), (300, 150), (280, 150), (280, 300), (100, 300)]
    out, inf = _close(poly, confirmed={1}, floor=_seen(poly))
    assert inf[3]["evidence"] is None and inf[3]["push_px"] == 0.0, inf[3]
    assert np.allclose(out[[3, 4], 0], 280)


def test_close_contradiction_seen_floor_beyond_line_blocks_run():
    """B4: the notch has seen floor 1.5 m beyond the wall line: closing it would cut away seen floor."""
    cm = 10.0
    poly = [(0, 0), (100, 0), (100, 50), (80, 50), (80, 100), (100, 100), (100, 200), (0, 200)]
    floor = _seen(poly, extra=(50, 100, 100, 115))
    out, inf = _close(poly, confirmed={1, 5}, floor=floor, cm=cm)
    assert not any(e.get("evidence") == "bridge" for e in inf), inf
    assert np.isclose(out[:, 0], 80).any()


def test_close_shadow_in_front_of_the_line_blocks_run():
    """B5: shadow inside the notch, well in front of the wall line: the wall is nearer, so the notch stays."""
    cm = 10.0
    poly = [(0, 0), (100, 0), (100, 50), (80, 50), (80, 100), (100, 100), (100, 200), (0, 200)]
    shadow = np.zeros((400, 400), np.uint8)
    shadow[60:90, 80:95] = 1
    out, inf = _close(poly, confirmed={1, 5}, floor=_seen(poly), shadow=shadow, cm=cm)
    assert not any(e.get("evidence") == "bridge" for e in inf), inf
    assert np.isclose(out[:, 0], 80).any()


def test_close_walls_is_fast_on_a_large_grid_with_many_notches():
    """Performance: a 3000 x 3000 px grid (1 cm/px, like a real BEV) with 10 notches in one wall, each a run that
    bridges back onto the confirmed wall. Full-image masks per run made this take minutes."""
    import time
    n = 3000
    pts = [(100, 100), (2900, 100)]
    for k in range(10):
        y0 = 200 + 250 * k
        pts += [(2900, y0), (2800, y0), (2800, y0 + 100), (2900, y0 + 100)]
    pts += [(2900, 2900), (100, 2900)]
    confirmed = {i for i in range(len(pts)) if pts[i][0] == 2900 and pts[(i + 1) % len(pts)][0] == 2900}
    floor = _seen(pts, shape=(n, n))
    t0 = time.perf_counter()
    out, inf = _close(pts, confirmed=confirmed, floor=floor, shadow=np.zeros((n, n), np.uint8), cm=1.0)
    elapsed = time.perf_counter() - t0
    assert elapsed < 5.0, elapsed
    assert sum(e.get("evidence") == "bridge" for e in inf) == 10, inf


# --- free-space carving of obstacle footprints (find_obstacles with floor_votes)

def _hole_scene(shape, hole, cm, strip=None):
    """Floor everywhere except `hole` (r0, r1, c0, c1); contact ring 2 px outside the hole; votes = seen floor
    everywhere except the hole (plus an optional strip of seen floor inside the hole)."""
    from camera2d.vectorize_map import find_obstacles  # noqa: F401  (import check)
    env = np.ones(shape, bool)
    floor = env.copy()
    r0, r1, c0, c1 = hole
    floor[r0:r1, c0:c1] = False
    contact = np.zeros(shape, np.uint8)
    cv2.rectangle(contact, (c0 - 2, r0 - 2), (c1 + 1, r1 + 1), 1, 1)
    votes = floor.astype(np.uint8)
    if strip is not None:
        votes[strip[0]:strip[1], strip[2]:strip[3]] = 1
    return env, floor, contact, votes


def test_carving_shrinks_a_small_hole_to_its_own_area():
    from camera2d.vectorize_map import find_obstacles
    cm = 5.0
    env, floor, contact, votes = _hole_scene((300, 400), (100, 108, 100, 110), cm)   # 0.2 m2 hole
    obs = find_obstacles(floor, env, contact, 0.0, cm, floor_votes=votes)
    assert len(obs) == 1 and obs[0]["carved"] is True, obs
    assert obs[0]["area_px"] * (cm / 100) ** 2 <= 0.3
    poly = obs[0]["polygon_px"]
    cell = 25 / cm  # the outline is on a 25 cm grid: hole +2 cells
    assert poly[:, 0].min() >= 100 - 2 * cell and poly[:, 0].max() <= 110 + 2 * cell
    assert poly[:, 1].min() >= 100 - 2 * cell and poly[:, 1].max() <= 108 + 2 * cell


def test_footprint_covered_by_seen_floor_gives_no_obstacle():
    from camera2d.vectorize_map import find_obstacles
    cm = 5.0
    shape = (300, 400)
    env = np.ones(shape, bool)
    contact = np.zeros(shape, np.uint8)
    contact[200, 100:200] = 1                                   # contact points on a line, no hole
    assert len(find_obstacles(env, env, contact, 0.0, cm)) == 1  # without votes: an obstacle
    votes = np.ones(shape, np.uint8)                            # seen floor under all of it
    assert find_obstacles(env, env, contact, 0.0, cm, floor_votes=votes) == []


def test_footprint_split_by_a_strip_of_seen_floor_gives_two_obstacles():
    from camera2d.vectorize_map import find_obstacles
    cm = 5.0
    env, floor, contact, votes = _hole_scene((300, 400), (100, 140, 100, 160), cm, strip=(90, 150, 128, 132))
    obs = find_obstacles(floor, env, contact, 0.0, cm, floor_votes=votes)
    assert len(obs) == 2 and all(o["carved"] and o["kind"] == "obstacle" for o in obs), obs
    assert all(o["carved_px"] == obs[0]["carved_px"] for o in obs)


def test_no_votes_gives_the_same_obstacles_as_before():
    from camera2d.vectorize_map import find_obstacles
    cm = 5.0
    env, floor, contact, votes = _hole_scene((300, 400), (100, 140, 100, 160), cm)
    plain = find_obstacles(floor, env, contact, 0.0, cm)
    none = find_obstacles(floor, env, contact, 0.0, cm, floor_votes=None)
    assert len(plain) == len(none) == 1
    for a_, b_ in zip(plain, none):
        assert a_.keys() == b_.keys()
        assert all(np.array_equal(a_[k], b_[k]) for k in a_), (a_, b_)
    assert not any("carved" in o for o in plain)


def test_carving_is_fast_on_a_large_grid_with_30_obstacles():
    import time
    from camera2d.vectorize_map import find_obstacles
    shape = (2800, 2800)
    env = np.ones(shape, bool)
    floor = env.copy()
    contact = np.zeros(shape, np.uint8)
    for k in range(30):
        r0, c0 = 200 + 300 * (k // 6), 200 + 420 * (k % 6)
        floor[r0:r0 + 60, c0:c0 + 60] = False
        cv2.rectangle(contact, (c0 - 2, r0 - 2), (c0 + 61, r0 + 61), 1, 1)
    votes = floor.astype(np.uint8)
    t0 = time.perf_counter()
    obs = find_obstacles(floor, env, contact, 0.0, 2.0, floor_votes=votes)
    elapsed = time.perf_counter() - t0
    assert elapsed < 5.0, elapsed
    assert len(obs) == 30, len(obs)


def test_manhattanize_keeps_info_aligned():
    """Same chamfered corner as above, with per-edge info: unsplit edges keep their dict, the two pieces of the
    split diagonal (edge 2) are flagged."""
    chamfered = np.array([[100, 100], [300, 100], [300, 250], [250, 300], [100, 300]], float)
    env = np.zeros((400, 400), np.uint8)
    cv2.fillPoly(env, [np.array([[100, 100], [300, 100], [300, 300], [100, 300]], np.int32)], 1)
    info = [[{"push_px": float(i), "hit": 0.0} for i in range(5)]]
    (out,), (inf,) = manhattanize([chamfered], 0.0, env, info=info)
    assert len(inf) == len(out) == 6
    assert [e.get("split", False) for e in inf] == [False, False, True, True, False, False]
    assert [inf[i]["push_px"] for i in (0, 1, 4, 5)] == [0.0, 1.0, 3.0, 4.0]


def test_outward_normals_point_out_of_a_square():
    sq = np.array([[0, 0], [10, 0], [10, 10], [0, 10]], float)
    assert np.allclose(outward_normals(sq)[0], [0, -1])       # bottom edge (y = 0) faces -y
    for P in (sq, sq[::-1]):                                  # either winding order
        n = outward_normals(P)
        mids = (P + np.roll(P, -1, axis=0)) / 2
        assert np.all(np.sum((mids - P.mean(0)) * n, axis=1) > 0)


# --- clean store map: straight walls, floor layers, tidy obstacles, legend

def _straight_case(shadow_rows=None, cm=5.0):
    """Room with a bottom edge tilted 2 deg (seen floor = the polygon); optional wall shadow rows below it."""
    poly = np.array([[100, 100], [300, 100], [300, 207], [100, 200]], float)
    env = np.zeros((400, 400), np.uint8)
    cv2.fillPoly(env, [poly.round().astype(np.int32)], 1)
    shadow = np.zeros_like(env)
    if shadow_rows is not None:
        shadow[shadow_rows[0]:shadow_rows[1], 80:320] = 1
    info = [[{"push_px": 0.0, "hit": 0.0} for _ in range(4)]]
    return poly, env, shadow, info, cm


def test_straighten_moves_tilted_edge_onto_shadow_line():
    """Bottom edge tilted 2 deg, wall shadow 32 cm below its mean line: the edge becomes exactly axis-aligned,
    on the shadow line (+-1 cell = 5 px at 5 cm/px), and the polygon stays a closed rectangle without diagonals."""
    from camera2d.vectorize_map import straighten_edges
    poly, env, shadow, info, cm = _straight_case(shadow_rows=(210, 270))
    (out,), (inf,) = straighten_edges([poly], info, 0.0, env, shadow, cm)
    assert _max_tilt(out) < 0.05, out
    assert abs(out[2, 1] - 210) <= 5 and abs(out[3, 1] - 210) <= 5, out   # both bottom vertices on the line
    assert np.allclose(out[:, 0], poly[:, 0])                              # x unchanged
    assert abs(inf[2]["straightened_deg"] - 2.0) < 0.1 and "straighten_rejected" not in inf[2], inf[2]
    assert _is_simple_poly(out) and len(out) == 4


def test_straighten_without_shadow_uses_common_coordinate_not_inside_floor():
    """No shadow: the tilted edge gets one coordinate for both endpoints, pushed out to the seen floor's edge,
    never moved inside the seen floor."""
    from camera2d.vectorize_map import straighten_edges
    poly, env, shadow, info, cm = _straight_case(shadow_rows=None)
    (out,), (inf,) = straighten_edges([poly], info, 0.0, env, shadow, cm)
    assert _max_tilt(out) < 0.05, out
    assert abs(out[2, 1] - out[3, 1]) < 1e-6
    assert out[2, 1] >= poly[:, 1].max() - 1.0, out                        # the seen floor reaches y ~ 207


def test_straighten_rejects_edge_when_shadow_is_far():
    """Shadow 1 m below the edge: the move exceeds 50 cm, so the edge is kept and marked rejected."""
    from camera2d.vectorize_map import straighten_edges
    poly, env, shadow, info, cm = _straight_case(shadow_rows=(227, 280))
    (out,), (inf,) = straighten_edges([poly], info, 0.0, env, shadow, cm)
    assert inf[2].get("straighten_rejected") == "check", inf[2]
    assert np.allclose(out, poly)


def _is_simple_poly(P):
    from camera2d.vectorize_map import _is_simple
    return _is_simple(np.asarray(P, float))


def test_straighten_is_fast_on_a_3000px_grid():
    import time
    from camera2d.vectorize_map import straighten_edges
    n = 3000
    poly = np.array([[300, 300], [2700, 300], [2700, 2500], [300, 2506]], float)  # bottom edge tilted
    env = np.zeros((n, n), np.uint8)
    cv2.fillPoly(env, [poly.round().astype(np.int32)], 1)
    shadow = np.zeros_like(env)
    shadow[2508:2560, 300:2700] = 1
    info = [[{"push_px": 0.0, "hit": 0.0} for _ in range(4)]]
    t0 = time.perf_counter()
    (out,), _ = straighten_edges([poly], info, 0.0, env, shadow, 1.0)
    assert time.perf_counter() - t0 < 5.0
    assert _max_tilt(out) < 0.05


def test_floor_free_inferred_is_empty_when_the_whole_room_is_seen():
    from camera2d.vectorize_map import floor_layers
    room = np.zeros((200, 300), bool)
    room[20:180, 20:280] = True
    no = np.zeros_like(room)
    L = floor_layers(room, room.copy(), no, no, 10.0)
    assert not L["free"].any() and not L["unknown"].any()
    assert L["seen"].sum() == room.sum()


def test_floor_free_inferred_is_the_unseen_corridor():
    """Unseen corridor 2.5 m wide (10 cm/px) between seen floor, no obstacles: free area = corridor (+-5 %)."""
    from camera2d.vectorize_map import floor_layers
    room = np.zeros((200, 400), bool)
    room[20:180, 20:380] = True                          # 36 x 16 m room
    floor = room.copy()
    floor[90:115, :] = False                             # 2.5 m strip never seen
    no = np.zeros_like(room)
    L = floor_layers(room, floor, no, no, 10.0)
    corridor_m2 = 25 * 360 * 0.01                        # 25 px x 360 px at 10 cm/px
    free_m2 = L["free"].sum() * 0.01
    assert abs(free_m2 - corridor_m2) / corridor_m2 < 0.05, (free_m2, corridor_m2)
    assert len(L["pieces"]) == 1 and L["pieces"][0][1] > 0.5


def test_floor_layers_partition_the_room_and_never_overlap_obstacles():
    from camera2d.vectorize_map import floor_layers
    room = np.zeros((200, 400), bool)
    room[20:180, 20:380] = True
    floor = room.copy()
    floor[90:115, :] = False                             # corridor
    obst = np.zeros_like(room)
    obst[40:70, 60:120] = True                           # rack
    occl = np.zeros_like(room)
    occl[140:160, 300:340] = True                        # occluded area
    floor[obst | occl] = False
    L = floor_layers(room, floor, obst, occl, 10.0)
    assert not (L["free"] & (obst | occl)).any()
    assert not (L["seen"] & (obst | occl)).any()
    total = L["seen"] | L["free"] | L["unknown"] | (room & (obst | occl))
    assert (total == room).all()                         # the layers tile the outline exactly
    assert abs(L["seen"].sum() + L["free"].sum() + L["unknown"].sum() + (room & (obst | occl)).sum()
               - room.sum()) <= 0.02 * room.sum()


def _tidy(poly, corners):
    from camera2d.vectorize_map import tidy_obstacles
    o = {"kind": "obstacle", "source": "hole", "corners_px": np.asarray(corners, float),
         "size_px": np.zeros(2), "polygon_px": np.asarray(poly, float), "area_px": 0.0,
         "contact_clusters": 1}
    return tidy_obstacles([o], 0.0, 5.0)[0]


def test_tidy_obstacle_ragged_rectangle_becomes_a_box():
    box = [[100, 100], [300, 100], [300, 200], [100, 200]]
    ragged = [[100, 100], [300, 104], [300, 200], [100, 197]]       # slanted sides, ~2 % off the box
    t = _tidy(ragged, box)
    assert t["tidy"] == "box" and len(t["polygon_px"]) == 4
    assert np.allclose(np.sort(t["polygon_px"], axis=0), np.sort(np.array(box, float), axis=0))
    assert np.allclose(t["polygon_raw"], np.array(ragged, float))


def test_tidy_obstacle_l_shape_with_notch_stays_l():
    """L-shape: 3 x 3 m with a 30 % notch in one corner keeps its 6 vertices (not the box)."""
    L_shape = [[0, 0], [300, 0], [300, 136], [136, 136], [136, 300], [0, 300]]
    t = _tidy(L_shape, [[0, 0], [300, 0], [300, 300], [0, 300]])
    assert t["tidy"] == "rectilinear" and len(t["polygon_px"]) == 6, t["polygon_px"]
    assert abs(t["area_px"] - (300 * 300 - 164 * 164)) / (300 * 300) < 0.05


def test_assert_clean_passes_on_a_clean_result_and_flags_a_tilted_outline():
    from camera2d.vectorize_map import assert_clean
    store = vectorize(scene(12), "synthetic")
    assert store["problems"] == [] and assert_clean(store) == []
    bad = {"outline": [[[0, 0], [10, 0], [10, 10], [0.0, 10.5]]], "obstacles": [], "walls": [],
           "floor_seen": [], "floor_free_inferred": [], "floor_unknown": []}
    assert any("off the Manhattan frame" in p for p in assert_clean(bad))


def test_render_draws_a_legend_panel_on_the_right():
    from camera2d.vectorize_map import LEGEND_W
    store = vectorize(scene(12), "synthetic")
    img = render(store)
    right = img[:, -LEGEND_W:]
    assert img.ndim == 3 and img.shape[0] > 100
    assert not np.all(right == 255)                                    # the panel has content
    assert np.any(np.all(right == (150, 215, 150), axis=-1))           # the seen-floor swatch is drawn
    assert render({"outline": [], "obstacles": [], "walls": [], "counts": {}}, px_per_m=10).shape[1] >= LEGEND_W


# --- regressions from Colab runs (Warehouse_008/009/027): frame reference, evidence, obstacle boxes, layers

def test_longest_edge_tilted_1_35_deg_other_edges_straight_ends_clean():
    """Frame regression: only the longest edge is tilted (1.35 deg). assert_clean must flag that edge alone, and
    straighten_edges (with the wall shadow below it) must leave every edge < 0.1 deg and the polygon simple."""
    from camera2d.vectorize_map import assert_clean, straighten_edges, _is_simple
    t = 2000 * np.tan(np.radians(1.35))
    P = np.array([[300, 300], [2300, 300 + t], [2300, 1100], [300, 1100]], float)  # bottom edge tilted
    store = {"outline": [P.tolist()], "obstacles": [], "walls": [], "floor_seen": [],
             "floor_free_inferred": [], "floor_unknown": []}
    assert [p.split(":")[0] for p in assert_clean(store)] == ["outline 0 edge 0"]
    n = 1600
    env = np.zeros((n, n), np.uint8)
    cv2.fillPoly(env, [P.round().astype(np.int32)], 1)
    shadow = np.zeros_like(env)
    shadow[1112:1160, 300:2300] = 1                       # wall base 12 px below the tilted line (6 cm/px grid? 1 cm)
    info = [[{"push_px": 0.0, "hit": 0.0} for _ in range(4)]]
    (out,), _ = straighten_edges([P], info, 0.0, env, shadow, 1.0)
    assert _max_tilt(out) < 0.1 and _is_simple(out)
    store["outline"] = [out.tolist()]
    assert assert_clean(store) == []


def test_straighten_keeps_evidence_on_every_edge_of_a_room_with_all_walls_confirmed():
    """Evidence regression: a 10-vertex room whose edges are all base-confirmed (one tilted, one short step). After
    straightening every output edge must still be base (jogs between base walls inherit it)."""
    from camera2d.vectorize_map import straighten_edges
    P = np.array([[356, 88], [227, 88], [227, 208], [226, 209], [208, 209], [208, 279], [269, 279], [269, 214],
                  [275.4, 213.4], [356, 213]], float)
    env = np.zeros((400, 400), np.uint8)
    cv2.fillPoly(env, [P.round().astype(np.int32)], 1)
    shadow = np.zeros_like(env)
    shadow[ys_max(P) + 6:ys_max(P) + 40, 208:356] = 1
    info = [[{"push_px": 0.0, "hit": 1.0, "evidence": "base", "support": 1.0} for _ in range(len(P))]]
    out, inf = straighten_edges([P], info, 0.0, env, shadow, 5.0)
    assert len(out[0]) == len(inf[0])
    assert all(e.get("evidence") == "base" for e in inf[0]), [e.get("evidence") for e in inf[0]]


def ys_max(P):
    return int(np.max(P[:, 1]))


def _carved(poly, corners, kind="obstacle"):
    return {"kind": kind, "source": "hole", "corners_px": np.asarray(corners, float), "size_px": np.zeros(2),
            "polygon_px": np.asarray(poly, float), "area_px": 0.0, "contact_clusters": 1}


def test_tidy_box_never_adds_more_than_10_percent_over_the_carved_polygon():
    """Inflation regression: the contact-aware box of an L-shaped carved piece (box 40 % bigger) is not used."""
    from camera2d.vectorize_map import tidy_obstacles
    L_shape = [[0, 0], [300, 0], [300, 100], [100, 100], [100, 300], [0, 300]]   # carved L, area 50 000 px
    o = _carved(L_shape, [[0, 0], [300, 0], [300, 300], [0, 300]])               # box area 90 000
    t = tidy_obstacles([o], 0.0, 5.0)[0]
    assert t["tidy"] != "box"
    assert abs(t["area_px"]) <= 1.10 * 50_000


def test_tidy_never_covers_seen_floor_by_more_than_2_percent():
    from camera2d.vectorize_map import tidy_obstacles
    shape = (400, 400)
    seen = np.zeros(shape, bool)
    seen[100:200, 150:220] = True                          # seen floor overlapping the carved piece's box
    raw = [[100, 100], [220, 100], [220, 200], [100, 200]]
    room = np.ones(shape, bool)
    o = _carved(raw, [[100, 100], [220, 100], [220, 200], [100, 200]])
    t = tidy_obstacles([o], 0.0, 5.0, room=room, origin=(0, 0), seen=seen)[0]
    P = np.asarray(t["polygon_px"], np.float32).reshape(-1, 1, 2)
    m = np.zeros(shape, np.uint8)
    cv2.fillPoly(m, [np.round(P).astype(np.int32)], 1)
    assert (m.astype(bool) & seen).sum() <= 0.02 * m.sum()


def test_separate_pieces_across_a_seen_gap_are_not_merged():
    """Two pieces of one rack, 40 cm apart with seen floor between (5 cm/px): their boxes overlap by more than half,
    but the merged box would cover seen floor, so both stay separate boxes."""
    from camera2d.vectorize_map import merge_boxes
    shape = (300, 300)
    room = np.ones(shape, bool)
    seen = np.zeros(shape, bool)
    seen[100:140, 120:200] = True                          # the gap (40 cm tall, 16 px)
    a_pts = [[100, 60], [200, 60], [200, 100], [100, 100]]
    b_pts = [[120, 140], [220, 140], [220, 180], [120, 180]]
    obs = [_carved(a_pts, a_pts), _carved(b_pts, b_pts)]
    for o, pts in zip(obs, (a_pts, b_pts)):
        o["area_px"] = float(abs(cv2.contourArea(np.asarray(pts, np.float32))))
    out = merge_boxes(obs, 0.0, room=room, origin=(0, 0), seen=seen)
    assert len(out) == 2
    uv_box = np.array([[120, 60], [200, 180]], float)     # the merged box would be this one: must be refused
    assert all(not np.allclose(o["polygon_px"].min(0), uv_box[0]) for o in out)


def test_merge_only_boxes_that_overlap_more_than_half_and_stay_inside_the_outline():
    from camera2d.vectorize_map import merge_boxes
    shape = (300, 300)
    room = np.zeros(shape, bool)
    room[20:280, 20:280] = True
    seen = np.zeros(shape, bool)
    b1 = [[100, 100], [200, 100], [200, 200], [100, 200]]
    b2 = [[200, 100], [300, 100], [300, 200], [200, 200]]   # touching only: no merge
    obs = [_carved(b1, b1), _carved(b2, b2)]
    for o, pts in zip(obs, (b1, b2)):
        o["area_px"] = float(abs(cv2.contourArea(np.asarray(pts, np.float32))))
    assert len(merge_boxes(obs, 0.0, room=room, origin=(0, 0), seen=seen)) == 2


def test_tidy_clips_obstacles_to_the_outline():
    from camera2d.vectorize_map import tidy_obstacles
    shape = (300, 300)
    room = np.zeros(shape, bool)
    room[0:200, 0:200] = True                              # outline ends at 200 px
    raw = [[150, 150], [260, 150], [260, 190], [150, 190]]  # sticks out of the room on the right
    t = tidy_obstacles([_carved(raw, raw)], 0.0, 5.0, room=room, origin=(0, 0), seen=np.zeros(shape, bool))[0]
    assert np.asarray(t["polygon_px"])[:, 0].max() <= 200 + 1.5 * 2                # within one 10 cm cell (2 px)


def test_straighten_guard_keeps_the_input_polygon_when_it_gets_worse(monkeypatch):
    import camera2d.vectorize_map as vm
    poly, env, shadow, info, cm = _straight_case(shadow_rows=(210, 270))
    calls = {"n": 0}

    def fake_count(P, a, tol_deg=0.1):
        calls["n"] += 1
        return 5 if calls["n"] == 1 else 0                # the straightened polygon (checked first) looks worse
    monkeypatch.setattr(vm, "_outline_problem_count", fake_count)
    (out,), (inf,) = vm.straighten_edges([poly], info, 0.0, env, shadow, cm)
    assert np.allclose(out, poly)
    assert any(e.get("straighten_rejected") == "guard" for e in inf)


def test_full_pipeline_store_is_clean_with_wall_shadow():
    """The whole vectorize() path (push, close, straighten, tidy, layers) must give no assert_clean problems."""
    bev = scene(0)
    floor = bev["floor_votes"].copy()
    size = floor.shape[0]
    cx, cy = size / 2, size / 2
    right, bottom = int(cx + 600 / CM), int(cy + 400 / CM)
    floor[:, right - int(100 / CM):] = 0
    floor[bottom - int(100 / CM):, :] = 0
    shadow = np.zeros_like(floor)
    shadow[int(cy - 400 / CM):bottom, right:right + int(250 / CM)] = 1
    shadow[bottom:bottom + int(250 / CM), int(cx - 600 / CM):right] = 1
    bev.update(floor_votes=floor, wall_shadow=shadow)
    store = vectorize(bev, "synthetic")
    assert store["problems"] == [], store["problems"]
    assert sum(w["kind"] == "wall" for w in store["walls"]) >= 2
    assert not [p for p in store["problems"] if p.startswith("outline")]


def test_outline_min_votes_drops_a_strip_seen_by_one_camera_only():
    bev = scene(0)
    bev["floor_votes"] = bev["floor_votes"] * 2          # the room is seen by two cameras
    bev["floor_votes"][300:500, 750:900] = 1             # 3 x 4 m strip seen by one camera, next to the room
    m1 = vectorize(bev, "synthetic")["floor_outline_m2"]
    m2 = vectorize(bev, "synthetic", outline_min_votes=2)["floor_outline_m2"]
    assert m1 > m2 + 8 and abs(m2 - 96) < 6              # the strip (12 m2) is in the default outline only


def test_default_params_are_recorded_and_unchanged():
    store = vectorize(scene(0), "synthetic")
    assert store["params"] == {"outline_min_votes": 1, "obstacle_source": "holes"}
    assert abs(store["floor_outline_m2"] - 96) < 6


def test_obstacle_source_hull_returns_the_hull_box():
    bev = scene(0)
    hull = np.zeros_like(bev["floor_votes"])
    hull[475:525, 375:525] = 1                           # the 3 x 1 m rack, as the multi-view hull sees it
    bev["hull"] = hull
    store = vectorize(bev, "synthetic", obstacle_source="hull")
    assert len(store["obstacles"]) == 1
    o = store["obstacles"][0]
    assert o["source"] == "hull" and o["kind"] == "obstacle"
    w, d = sorted(o["size_m"])
    assert abs(w - 1.0) < 0.15 and abs(d - 3.0) < 0.15
    assert store["params"]["obstacle_source"] == "hull"


def test_obstacle_source_hull_needs_the_hull_layer():
    import pytest
    with pytest.raises(ValueError, match="hull"):
        vectorize(scene(0), "synthetic", obstacle_source="hull")
    with pytest.raises(ValueError, match="obstacle_source"):
        vectorize(scene(0), "synthetic", obstacle_source="nope")


def test_outline_near_fixtures_drops_seen_floor_far_from_any_fixture():
    cm = 2.0
    n = 600                                         # 12 x 12 m
    votes = np.zeros((n, n), np.uint8)
    votes[0:200, 0:200] = 2                         # 4 x 4 m room next to the fixture
    votes[0:200, 450:550] = 2                       # 2 m strip 5 m beyond the fixture, seen by two cameras
    hull = np.zeros_like(votes)
    hull[150:175, 150:175] = 1                      # 1.25 m fixture at the room's far corner
    bev = {"floor_votes": votes, "hull": hull, "obstacle_contact": np.zeros_like(votes),
           "wall_contact": np.zeros_like(votes), "x0": np.float64(0), "y1": np.float64(n * cm / 100),
           "cm_per_px": np.float64(cm)}
    far = vectorize(bev, "synthetic")
    near = vectorize(bev, "synthetic", outline_near_fixtures_m=2.0)
    max_x = lambda st: max(x for poly in st["outline"] for x, _ in poly)
    assert max_x(far) > 10.5                        # the strip (x 9-11 m) is in the default outline
    assert max_x(near) < 8.0                        # and out with the 2 m limit


def _tri_bev(floor_fn=None):
    """Open 20 x 20 m map at 5 cm/px (x0 = 0, y1 = 20), floor seen everywhere except two unseen notches (surrounded
    by seen floor, so the envelope keeps them): shelf A's footprint (x 4.7-5.3, y 8-12) and the space in front of
    shelf B (x 12.5-13.1, y 8-12), where shelf B's far face would be if it was extruded."""
    cm, size = 5.0, 400
    floor = np.ones((size, size), np.uint8)
    floor[160:240, 94:106] = 0
    floor[160:240, 250:262] = 0
    return {"floor_votes": floor, "obstacle_contact": np.zeros((size, size), np.uint8),
            "wall_contact": np.zeros((size, size), np.uint8), "x0": np.float64(0), "y1": np.float64(20),
            "cm_per_px": np.float64(cm)}


def _face(x, y0, y1, n=400):
    return np.c_[np.full(n, x) + rng.normal(0, 0.003, n), rng.uniform(y0, y1, n), np.full(n, 1.0)]


def test_vectorize_tri_shelves_pairs_extrusion_and_noise():
    rng_t = np.random.default_rng(3)
    bev = _tri_bev()
    faces = np.r_[_face(4.7, 8, 12), _face(5.3, 8, 12), _face(12.5, 8, 12)]   # A west, A east, B west
    nx = rng_t.uniform(0, 10, 60)
    nx = np.where(nx > 4, nx + 2, nx)                          # keep noise off the face bands (X 4.6-5.4, 12.4-12.6)
    noise = np.c_[nx, rng_t.uniform(0, 20, 60), np.ones(60)]
    bev["tri_xyz"] = np.r_[faces, noise]
    store = vectorize(bev, "synthetic", obstacle_source="tri")
    tri = [o for o in store["obstacles"] if o["source"] == "tri" and o["kind"] == "obstacle"]
    assert len(tri) == 2, [(o["center"], o["size_m"]) for o in tri]
    assert store["tri"]["d_source"] == "pairs" and abs(store["tri"]["d_est_m"] - 0.6) < 0.1
    a = min(tri, key=lambda o: o["center"][0])
    w, d = sorted(a["size_m"])
    assert abs(a["center"][0] - 5.0) < 0.1 and abs(w - 0.6) < 0.1 and abs(d - 4.0) < 0.25
    assert a["faces"] == 2 and abs(a["thickness_m"] - 0.6) < 0.1
    b = max(tri, key=lambda o: o["center"][0])
    assert b["faces"] == 1 and b["extruded"] == "hi"                  # floor on the west side: extrude east
    w, d = sorted(b["size_m"])
    # extruded: 6 cm slab + d_est (0.66) = 0.72 m; length 0.25 m: the faces themselves are 4 m long
    assert abs(b["center"][0] - 12.8) < 0.1 and abs(w - 0.7) < 0.1 and abs(d - 4.0) < 0.25
    # the hole of shelf A is the same shelf: no occluded item left on top of it
    assert not any(o["kind"] == "occluded" and abs(o["center"][0] - 5.0) < 0.5 for o in store["obstacles"])


def test_vectorize_tri_noise_alone_gives_nothing():
    rng_t = np.random.default_rng(4)
    bev = _tri_bev()
    bev["tri_xyz"] = np.c_[rng_t.uniform(0, 12, 20), rng_t.uniform(0, 20, 20), np.ones(20)]
    store = vectorize(bev, "synthetic", obstacle_source="tri")
    assert not [o for o in store["obstacles"] if o["source"] == "tri"]
    assert store["tri"]["faces"] == 0 and store["tri"]["d_source"] == "default"


def test_vectorize_tri_needs_points():
    with pytest.raises(ValueError, match="tri_points"):
        vectorize(_tri_bev(), "synthetic", obstacle_source="tri")


def _ring_bev():
    """20 x 20 m at 5 cm/px. Floor seen everywhere except two unseen pockets, each surrounded by seen floor: the inside
    of an island (X 3.05-4.15, Y 2.05-7.95) and the space behind a single shelf face (X 7.2-8.5, Y 2.05-7.95)."""
    floor = np.ones((400, 400), np.uint8)
    floor[241:359, 61:83] = 0
    floor[241:359, 144:170] = 0
    return {"floor_votes": floor, "obstacle_contact": np.zeros((400, 400), np.uint8),
            "wall_contact": np.zeros((400, 400), np.uint8), "x0": np.float64(0), "y1": np.float64(20),
            "cm_per_px": np.float64(5.0)}


def _line(x_or_y, along, n=400, seed=0, vertical=True):
    """n points on a straight line: vertical=True -> X = x_or_y, Y spread over `along`; else the reverse."""
    r = np.random.default_rng(seed)
    p = r.uniform(along[0], along[1], n)
    q = np.full(n, float(x_or_y)) + r.normal(0, 0.003, n)
    return np.c_[q, p, np.ones(n)] if vertical else np.c_[p, q, np.ones(n)]


def _ring_faces(seed=5):
    """Island 1.2 x 6 m: long faces at X 3.0 and 4.2, end caps at Y 2 and 8 (closed ring of points)."""
    return np.r_[_line(3.0, (2, 8), seed=seed), _line(4.2, (2, 8), seed=seed + 1),
                 _line(2.0, (3.0, 4.2), seed=seed + 2, vertical=False), _line(8.0, (3.0, 4.2), seed=seed + 3, vertical=False)]


def test_tri_closed_ring_is_one_double_sided_shelf():
    bev = _ring_bev()
    bev["tri_xyz"] = _ring_faces()
    store = vectorize(bev, "synthetic", obstacle_source="tri")
    tri = [o for o in store["obstacles"] if o["source"] == "tri" and o["kind"] == "obstacle"]
    assert len(tri) == 1, [(o["center"], o["size_m"], o["faces"]) for o in tri]
    w, d = sorted(tri[0]["size_m"])
    assert abs(w - 1.2) < 0.15 and abs(d - 6.0) < 0.25
    assert tri[0]["faces"] == 2
    assert store["tri"]["d_source"] == "pairs" and abs(store["tri"]["d_est_m"] - 1.2) < 0.1


def test_tri_single_face_across_aisle_stays_extruded():
    """Island ring at X 3-4.2; a single shelf face at X 7.2 (3 m away) with sparse aisle noise (1 point per 10 000 cm^2)
    between them. The face is extruded east by d_est (away from the seen aisle floor): not merged into the island."""
    bev = _ring_bev()
    noise = np.c_[np.random.default_rng(9).uniform(4.3, 7.1, 300), np.random.default_rng(10).uniform(0.1, 9.9, 300),
                  np.ones(300)]
    bev["tri_xyz"] = np.r_[_ring_faces(), _line(7.2, (2, 8), seed=20), noise]
    store = vectorize(bev, "synthetic", obstacle_source="tri")
    tri = sorted([o for o in store["obstacles"] if o["source"] == "tri" and o["kind"] == "obstacle"],
                 key=lambda o: o["center"][0])
    assert len(tri) == 2, [(o["center"], o["size_m"]) for o in tri]
    island, shelf = tri
    assert island["faces"] == 2 and abs(sorted(island["size_m"])[1] - 6.0) < 0.25
    assert shelf["faces"] == 1 and shelf["extruded"] == "hi"
    assert abs(shelf["center"][0] - 7.8) < 0.15                    # X 7.17 .. 8.43: 1.26 m thick, away from the aisle
    assert abs(sorted(shelf["size_m"])[1] - 6.0) < 0.25


def test_tri_sparse_noise_gives_nothing():
    """Aisle-like noise only, at 1 point per 1 000 cm^2 over 3 x 10 m: no line peak, no face."""
    r = np.random.default_rng(11)
    n = 300
    bev = _ring_bev()
    bev["tri_xyz"] = np.c_[r.uniform(0, 20, n), r.uniform(0, 20, n), np.ones(n)]
    store = vectorize(bev, "synthetic", obstacle_source="tri")
    assert not [o for o in store["obstacles"] if o["source"] == "tri"]
    assert store["tri"]["faces"] == 0


def _axis_aligned(poly, tol_deg=1.0):
    P = np.asarray(poly, float).reshape(-1, 2)
    d = np.roll(P, -1, axis=0) - P
    for dx, dy in d:
        if np.hypot(dx, dy) < 1e-6:
            continue
        ang = np.degrees(np.arctan2(dy, dx)) % 90
        if min(ang, 90 - ang) > tol_deg:
            return False
    return True


def _box_o(c0, c1, r0, r1):
    """A tri-style obstacle dict for the map box of columns c0..c1, rows r0..r1 (5 cm px, a = 0)."""
    corners = np.array([[c0, r0], [c1, r0], [c1, r1], [c0, r1]], float)
    return {"kind": "obstacle", "corners_px": corners, "size_px": np.array([c1 - c0, r1 - r0], float),
            "polygon_px": corners, "area_px": float((c1 - c0) * (r1 - r0)), "source": "tri",
            "contact_clusters": 0}


def test_carve_axis_diagonal_wedge_gives_axis_rectangles_only():
    from camera2d.vectorize_map import _carve_axis
    votes = np.zeros((400, 400), np.uint8)
    rr, cc = np.mgrid[0:400, 0:400]
    box = (cc >= 40) & (cc < 80) & (rr >= 300) & (rr < 360)
    wedge = box & ((cc - 40) + (rr - 300) < 30)                # free corner wedge, top-left
    votes[wedge] = 2                                           # only the wedge is seen free (votes >= 2)
    pieces = _carve_axis(_box_o(40, 80, 300, 360), votes, 0.0, 5.0, 2)
    assert pieces, "the box still has a solid part"
    for p in pieces:
        assert _axis_aligned(p["polygon_px"], 1.0), p["polygon_px"]
        assert p["carved"] and p["source"] == "tri"


def test_carve_axis_free_gap_in_the_middle_gives_two_rectangles():
    from camera2d.vectorize_map import _carve_axis
    votes = np.zeros((400, 400), np.uint8)
    votes[320:400, 40:60] = 1                                  # 1 x 4 m shelf (rows = Y, 20 px/m)
    votes[352:368, 40:60] = 2                                  # 0.8 m free gap in the middle of its length
    pieces = _carve_axis(_box_o(40, 60, 320, 400), votes, 0.0, 5.0, 2)
    assert len(pieces) == 2, [p["size_px"] for p in pieces]
    for p in pieces:
        assert _axis_aligned(p["polygon_px"], 1.0)
        assert abs(max(p["size_px"]) * 5 / 100 - 1.6) < 0.15


def test_vectorize_tri_parallel_faces_across_free_band_are_not_a_pair():
    """Faces 1.2 m apart (X 4.7 and 5.9) with the band between seen as free floor: not a double-sided shelf; each
    face is extruded away from the band (lo / hi), two separate shelves."""
    size, cm = 400, 5.0
    floor = np.zeros((size, size), np.uint8)
    floor[:, 94:118] = 2                                       # band X 4.7-5.9, free
    bev = {"floor_votes": floor, "obstacle_contact": np.zeros((size, size), np.uint8),
           "wall_contact": np.zeros((size, size), np.uint8), "x0": np.float64(0), "y1": np.float64(20),
           "cm_per_px": np.float64(cm)}
    hull = np.zeros((size, size), np.uint8)
    hull[100:300, 40:140] = 1                                  # multi-view hull: the outline includes the extrusions
    bev["hull"] = hull
    bev["tri_xyz"] = np.r_[_face(4.7, 8, 12), _face(5.9, 8, 12)]
    store = vectorize(bev, "synthetic", obstacle_source="tri")
    tri = sorted([o for o in store["obstacles"] if o["source"] == "tri" and o["kind"] == "obstacle"],
                 key=lambda o: o["center"][0])
    assert len(tri) == 2, [(o["center"], o["size_m"]) for o in tri]
    assert [o["faces"] for o in tri] == [1, 1] and [o["extruded"] for o in tri] == ["lo", "hi"]
    assert all(min(o["size_m"]) < 1.0 for o in tri)
    assert store["tri"]["pairs"] == 0 and store["tri"]["d_source"] == "default"


def test_assert_clean_reports_tilted_tri_edges():
    from camera2d.vectorize_map import assert_clean
    square = [[0, 0], [4, 0], [4, 4], [0, 4]]
    tilted = [[0, 0], [2, 0.3], [2, 1.0], [0, 1.0]]            # a 1 x 2 m shelf with a 8.5 deg tilted edge
    store = {"outline": [square], "obstacles": [{"id": 0, "source": "tri", "kind": "obstacle", "polygon": tilted}]}
    problems = assert_clean(store)
    assert any("tri obstacle 0 edge" in p and "off the Manhattan frame" in p for p in problems), problems
    store["obstacles"][0]["polygon"] = [[0, 0], [2, 0], [2, 1.0], [0, 1.0]]
    assert not [p for p in assert_clean(store) if "tri obstacle" in p]


def _diag_cut_obstacle():
    """Tidied-style tri polygon, 4 m x 1.5 m at 5 cm/px (20 px/m), with a 30 deg diagonal cut off one corner (2 m)."""
    t = np.tan(np.radians(30))
    poly = np.array([[40, 320], [40 + 20 / t, 300], [80, 300], [80, 360], [40, 360]], float)
    return {"kind": "obstacle", "source": "tri", "polygon_px": poly, "corners_px": poly,
            "size_px": np.array([40.0, 60.0]), "area_px": float(cv2.contourArea(poly.astype(np.float32))),
            "contact_clusters": 0, "faces": 2}, poly


def test_axisify_tri_diagonal_cut_gives_axis_edges_and_similar_area():
    from camera2d.vectorize_map import _axisify_tri
    o, poly = _diag_cut_obstacle()
    (out,) = _axisify_tri([o], 0.0, 5.0)
    assert out["tidy"] == "rectilinear+axis" and out["source"] == "tri"
    P = np.asarray(out["polygon_px"], float)
    d = np.roll(P, -1, axis=0) - P
    for dx, dy in d:
        if np.hypot(dx, dy) > 1e-6:
            assert min(abs(np.degrees(np.arctan2(dy, dx))) % 90, 90 - abs(np.degrees(np.arctan2(dy, dx))) % 90) < 1.0
    tidy_area = float(cv2.contourArea(poly.astype(np.float32)))
    assert abs(out["area_px"] - tidy_area) < 0.15 * tidy_area, (out["area_px"], tidy_area)


def test_axisify_tri_diagonal_cut_is_a_staircase_of_steps_20cm_or_more():
    from camera2d.vectorize_map import _axisify_tri
    o, poly = _diag_cut_obstacle()
    (out,) = _axisify_tri([o], 0.0, 5.0)
    cut_len_m = float(np.hypot(20 / np.tan(np.radians(30)), 20)) / 20.0      # 2 m
    assert len(out["polygon_px"]) <= 2 + 2 * (cut_len_m / 0.2), len(out["polygon_px"])


# --- rectify_outline: last outline clean-up

def _area(P):
    P = np.asarray(P, float)
    x, y = P[:, 0], P[:, 1]
    return abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2


def _rect_tilted(tilt_deg=4.0):
    """300 x 200 px rectangle (Manhattan frame) whose bottom edge (edge 0) is tilted tilt_deg."""
    t = 300 * np.tan(np.radians(tilt_deg))
    return np.array([[0, 0], [300, t], [300, 200], [0, 200]], float)


def test_rectify_keeps_a_clean_polygon():
    from camera2d.vectorize_map import rectify_outline, rot
    R = np.array([[0, 0], [300, 0], [300, 200], [0, 200]], float)
    for a in (0.0, 0.3):
        poly = rot(R, -a)
        info = [[{"tag": i, "push_px": 0.0, "hit": 0.0} for i in range(4)]]
        out_polys, out_info = rectify_outline([poly], info, a, CM)
        assert out_polys[0] is poly
        assert out_info == info


def test_rectify_snaps_a_tilted_edge():
    from camera2d.vectorize_map import _outline_problem_count, rectify_outline, rot
    for a in (0.0, 0.3):
        P = _rect_tilted(4.0)
        poly = rot(P, -a)
        out, _ = rectify_outline([poly], None, a, CM)
        assert len(out) == 1 and len(out[0]) == 4, out
        assert _outline_problem_count(out[0], a) == 0
        assert abs(_area(out[0]) - _area(P)) <= 0.03 * _area(P)


def test_rectify_removes_a_self_intersection():
    from camera2d.vectorize_map import _is_simple, _outline_problem_count, fill_holes, rectify_outline
    # the edge (100,100)-(350,100) crosses the edge (300,0)-(300,200)
    P = np.array([[0, 0], [300, 0], [300, 200], [100, 200], [100, 100], [350, 100], [350, 300], [0, 300]], float)
    assert not _is_simple(P)
    canvas = np.zeros((400, 400), np.uint8)
    cv2.fillPoly(canvas, [P.round().astype(np.int32)], 1)
    raster_area = float(fill_holes(canvas > 0).sum())
    out, _ = rectify_outline([P], None, 0.0, CM)
    assert out
    for piece in out:
        assert _is_simple(piece) and _outline_problem_count(piece, 0.0) == 0
    assert sum(_area(p) for p in out) >= 0.97 * raster_area


def test_rectify_maps_edge_info():
    from camera2d.vectorize_map import rectify_outline
    P = _rect_tilted(3.0)
    info = [[{"tag": i, "push_px": 0.0, "hit": 0.0} for i in range(4)]]
    out, oi = rectify_outline([P], info, 0.0, CM)
    assert len(out) == 1 and len(oi[0]) == len(out[0])
    for j, edge in enumerate(oi[0]):
        assert edge["rectified"] is True
        p, q = out[0][j], out[0][(j + 1) % len(out[0])]
        mid = (p + q) / 2
        if abs(q[0] - p[0]) >= abs(q[1] - p[1]):          # horizontal: bottom (tag 0) or top (tag 2)
            expected = 0 if mid[1] < 100 else 2
        else:                                              # vertical: right (tag 1) or left (tag 3)
            expected = 1 if mid[0] > 150 else 3
        assert edge["tag"] == expected, (j, edge)


def test_rectify_guard_keeps_the_input_when_area_changes_too_much():
    from camera2d.vectorize_map import rectify_outline
    P = _rect_tilted(4.0)
    out, _ = rectify_outline([P], None, 0.0, CM, max_area_change=0.0)
    assert out[0] is P


def test_trace_grid_staircase_is_rectilinear():
    """Staircase (4 steps, 6 rows each, widths 36/30/24/18 cells) with a 6 x 6 cell notch in the top step. The
    contour must not give diagonal edges, so every outline is rectilinear, at a = 0 and a = 0.3. The area is the
    grid's within 5 % (the trace runs through pixel centres of a 4x grid, 1/8 cell inside the boundary)."""
    from camera2d.vectorize_map import _outline_problem_count, _shoelace, _trace_grid, rectilinear_outline, rot
    occ = np.zeros((40, 40), np.uint8)
    for b, width in enumerate((36, 30, 24, 18)):
        occ[6 * b:6 * b + 6, :width] = 1
    occ[0:6, 20:26] = 0                                    # concave notch cut into the top step
    for a in (0.0, 0.3):
        polys = _trace_grid(occ, np.array([0.0, 0.0]), 1.0, a, 1, 0.0)
        assert len(polys) == 1
        for poly in polys:
            assert _outline_problem_count(poly, a) == 0
            assert abs(_shoelace(rot(poly, a)) - occ.sum()) <= 0.05 * occ.sum()
    mask = np.kron(occ, np.ones((5, 5), np.uint8)).astype(bool)   # 5 x 5 px per cell
    outlines = rectilinear_outline(mask, 0.0, 5.0, min_cells=1, min_edge_cells=0.5)
    assert outlines
    for poly in outlines:
        assert _outline_problem_count(poly, 0.0) == 0


# --- shelves against a wall (shelf_back): one-sided shelf with unseen floor behind it backs onto a wall

def _row(y):
    """Map row of world Y for 5 cm/px with y1 = 8 m."""
    return int(round((8.0 - y) / 0.05))


def _shelf_wall_bev(seen_behind: bool):
    """10 x 8 m room at 5 cm/px (x0 = 0, y1 = 8). A shelf row (X 3-7) with one triangulated face, its north face at
    Y 2.4; an island (X 5.0-5.6, Y 4-7) gives a double-sided pair (d_est 0.6). Floor is seen everywhere except the
    shelf footprint and, unless seen_behind, the strip south of it down to the south wall (unseen floor behind the
    shelf). seen_behind: the floor behind the row is seen. A camera sees the base of the shelf face (contact). The hull
    covers the room, so the outline keeps the unseen strip (the envelope of seen floor alone would drop it)."""
    H, W = 160, 200
    floor = np.ones((H, W), np.uint8)
    if seen_behind:
        floor[_row(2.4):_row(1.8), :] = 0
    else:
        floor[_row(2.4):, :] = 0
    floor[_row(7.0):_row(4.0), 100:112] = 0                 # island body
    contact = np.zeros((H, W), np.uint8)
    contact[_row(2.45), 60:141] = 1                         # shelf base, X 3-7
    return {"floor_votes": floor, "obstacle_contact": contact, "wall_contact": np.zeros((H, W), np.uint8),
            "x0": np.float64(0), "y1": np.float64(8.0), "cm_per_px": np.float64(5.0),
            "hull": np.ones((H, W), np.uint8),
            "tri_xyz": np.r_[_line(2.4, (3.0, 7.0), seed=1, vertical=False), _line(5.0, (4.0, 7.0), seed=2),
                             _line(5.6, (4.0, 7.0), seed=3)]}


def test_shelf_back_cuts_unseen_floor_behind_a_one_sided_shelf(monkeypatch):
    import camera2d.vectorize_map as vm
    bev = _shelf_wall_bev(seen_behind=False)
    monkeypatch.setattr(vm, "shelf_back_walls", lambda polys, info, *args, **kw: (polys, info, []))
    before = vectorize(bev, "synthetic", obstacle_source="tri")
    monkeypatch.undo()
    store = vectorize(bev, "synthetic", obstacle_source="tri")
    tri = [o for o in store["obstacles"] if o["source"] == "tri" and o["kind"] == "obstacle"]
    backed = [o for o in tri if o.get("wall_backed")]
    assert len(backed) == 1, [(o["center"], o["size_m"], o.get("wall_backed")) for o in tri]
    shelf = backed[0]
    d_est = store["tri"]["d_est_m"]
    assert shelf["faces"] == 1 and shelf["extruded"] == "hi"
    assert abs(min(shelf["size_m"]) - d_est) < 0.05                     # full depth d_est, not the carved depth
    walls = [w for w in store["walls"] if w["evidence"] == "shelf_back"]
    assert walls and store["counts"]["assumed_walls"] == len(walls)
    assert abs(walls[0]["p1"][1] - (shelf["center"][1] - d_est / 2)) < 0.1   # the wall lies on the shelf's back
    # the 10 m x 2 m strip cut from the old outline lies outside the store rectangle now (about 18 m2 of it)
    assert 15.0 < before["floor_outside_m2"] - store["floor_outside_m2"] < 21.0
    assert store["floor_unknown_m2"] + store.get("floor_buffer_m2", 0) < \
        before["floor_unknown_m2"] + before.get("floor_buffer_m2", 0)
    assert store["problems"] == []


def test_shelf_back_keeps_shelf_with_seen_floor_behind(monkeypatch):
    import camera2d.vectorize_map as vm
    bev = _shelf_wall_bev(seen_behind=True)
    store = vectorize(bev, "synthetic", obstacle_source="tri")
    monkeypatch.setattr(vm, "shelf_back_walls", lambda polys, info, *args, **kw: (polys, info, []))
    before = vectorize(bev, "synthetic", obstacle_source="tri")
    assert [o for o in store["obstacles"] if o.get("extruded")]         # the one-sided shelf is a candidate
    assert not [o for o in store["obstacles"] if o.get("wall_backed")]
    assert not [w for w in store["walls"] if w["evidence"] == "shelf_back"]
    assert store["outline"] == before["outline"]
    assert store["problems"] == []


def test_shelf_back_ignores_paired_shelves():
    store = vectorize(_shelf_wall_bev(seen_behind=False), "synthetic", obstacle_source="tri")
    island = [o for o in store["obstacles"] if o["source"] == "tri" and o.get("faces") == 2]
    assert island and not any(o.get("wall_backed") or "extruded" in o for o in island)


def test_render_draws_assumed_wall_dashed():
    from camera2d.vectorize_map import LEGEND_W
    store = vectorize(_shelf_wall_bev(seen_behind=False), "synthetic", obstacle_source="tri")
    assert any(w["evidence"] == "shelf_back" for w in store["walls"])
    img = render(store)
    assert np.any(np.all(img[:, :-LEGEND_W] == (60, 60, 60), axis=-1))   # the assumed wall, dashed on the map
    assert np.any(np.all(img[:, -LEGEND_W:] == (60, 60, 60), axis=-1))   # and its legend row


def test_shelf_back_skips_a_cut_that_would_remove_too_much_outline(monkeypatch):
    import camera2d.vectorize_map as vm
    monkeypatch.setattr(vm, "SHELF_BACK_CUT_MAX_FRAC", 0.05)            # the cut takes about a quarter of the outline
    store = vectorize(_shelf_wall_bev(seen_behind=False), "synthetic", obstacle_source="tri")
    assert not [o for o in store["obstacles"] if o.get("wall_backed")]
    assert not [w for w in store["walls"] if w["evidence"] == "shelf_back"]


def _paired_wall_bev(walkway: bool = True):
    """As _shelf_wall_bev, but the shelf row (X 3-7) has triangulated points on BOTH faces: north at Y 2.4 and south
    at Y 2.1 (paired: 0.3 m apart, a 0.4 m box after the 10 cm grid). Floor south of the row is unseen down to the
    south wall. walkway=True: the floor north of the row is seen (the shelf faces a walkway); walkway=False: it is
    unseen as well."""
    bev = _shelf_wall_bev(seen_behind=False)
    bev["floor_votes"][_row(2.1):, :] = 0                              # the shelf body and the floor behind it
    if not walkway:
        bev["floor_votes"][:_row(2.4), :] = 0                          # no seen floor in front either
    bev["tri_xyz"] = np.r_[bev["tri_xyz"], _line(2.1, (3.0, 7.0), seed=4, vertical=False)]
    return bev


def test_shelf_back_selects_a_paired_shelf_with_unseen_floor_behind(monkeypatch):
    import camera2d.vectorize_map as vm
    bev = _paired_wall_bev(walkway=True)
    monkeypatch.setattr(vm, "shelf_back_walls", lambda polys, info, *args, **kw: (polys, info, []))
    before = vectorize(bev, "synthetic", obstacle_source="tri")
    monkeypatch.undo()
    store = vectorize(bev, "synthetic", obstacle_source="tri")
    backed = [o for o in store["obstacles"] if o.get("wall_backed")]
    assert len(backed) == 1, [(o["center"], o["size_m"], o.get("faces"), o.get("extruded")) for o in store["obstacles"]]
    shelf = backed[0]
    assert shelf["faces"] == 2 and "extruded" not in shelf
    assert abs(min(shelf["size_m"]) - 0.4) < 0.05                       # its own measured depth, not d_est
    assert [w for w in store["walls"] if w["evidence"] == "shelf_back"]
    assert before["floor_outside_m2"] - store["floor_outside_m2"] > 15.0  # the unseen strip behind the row is cut
    assert store["problems"] == []


def test_shelf_back_skips_a_shelf_without_walkway_in_front():
    store = vectorize(_paired_wall_bev(walkway=False), "synthetic", obstacle_source="tri")
    row = [o for o in store["obstacles"] if o["source"] == "tri" and o.get("faces") == 2 and min(o["size_m"]) < 0.6]
    assert row                                                          # the paired row is found ...
    assert not [o for o in store["obstacles"] if o.get("wall_backed")]  # ... but has no walkway in front: not backed
    assert not [w for w in store["walls"] if w["evidence"] == "shelf_back"]


# --- parallel shelf rows aligned at their ends (align_rows)

def _col(x):
    """Map column of world X for 5 cm/px (x0 = 0)."""
    return int(round(x / 0.05))


def _align_bev(island=(5.0, 9.0), row=(6.5, 9.5), strip_seen: bool = False, corner_unseen: bool = False,
               east_unseen: bool = False, west_unseen: bool = False, with_seen: bool = False):
    """10 x 8 m room at 5 cm/px (y1 = 8). An island (faces at Y 4.0 and 4.6, a double-sided shelf) and a parallel wall
    row (faces at Y 2.0 and 2.6) 1.4 m south of it. The row's depth between the island's west end (X 5.0) and the row's
    left end is unseen unless strip_seen. The hull covers the room (as in the shelf_back tests)."""
    H, W = 160, 200
    floor = np.ones((H, W), np.uint8)
    floor[_row(4.6):_row(4.0), _col(island[0]):_col(island[1])] = 0   # island footprint
    floor[_row(2.6):_row(2.0), _col(row[0]):_col(row[1])] = 0         # row footprint
    if not strip_seen:
        floor[_row(2.6):_row(2.0), _col(island[0]):_col(row[0])] = 0  # the stretch the row does not reach
    if east_unseen:                                                    # unseen full-height strip past the rows' east end
        floor[:, _col(9.5):] = 0
    if west_unseen:                                                    # unseen full-height strip along the west side
        floor[:, :_col(2.0)] = 0
    hull = np.ones((H, W), np.uint8)
    if corner_unseen:                                                  # no camera sees the south-west corner
        floor[_row(2.6):, :_col(row[0])] = 0
        hull[_row(2.6):, :_col(row[0])] = 0
    xyz = np.r_[_line(4.0, island, seed=11, vertical=False), _line(4.6, island, seed=12, vertical=False),
                _line(2.0, row, seed=13, vertical=False), _line(2.6, row, seed=14, vertical=False)]
    bev = {"floor_votes": floor, "obstacle_contact": np.zeros((H, W), np.uint8),
           "wall_contact": np.zeros((H, W), np.uint8), "x0": np.float64(0), "y1": np.float64(8.0),
           "cm_per_px": np.float64(5.0), "hull": hull, "tri_xyz": xyz}
    if with_seen:  # camera coverage layer: 1 everywhere, 0 in the corner no camera sees
        seen = np.ones((H, W), np.uint8)
        if corner_unseen:
            seen[_row(2.6):, :_col(row[0])] = 0
        bev["seen"] = seen
    return bev


def _shelf_at(store, x_center, y_center):
    found = [o for o in store["obstacles"] if o["source"] == "tri" and o["kind"] == "obstacle"
             and abs(o["center"][0] - x_center) < 0.8 and abs(o["center"][1] - y_center) < 0.5]
    assert len(found) == 1, [(o["center"], o["size_m"]) for o in store["obstacles"]]
    return found[0]


def _x_span(o):
    return min(c[0] for c in o["corners"]), max(c[0] for c in o["corners"])


def test_align_rows_extends_the_short_row_over_unseen_floor():
    store = vectorize(_align_bev(), "synthetic", obstacle_source="tri")
    row = _shelf_at(store, 8.0, 2.3)
    island = _shelf_at(store, 7.0, 4.3)
    lo, hi = _x_span(row)
    assert abs(lo - 5.0) < 0.05, row["corners"]                  # left end moved to the island's west end
    assert abs(hi - 9.5) < 0.1                                   # the right end is untouched
    assert row["aligned"] is True and "aligned" not in island
    assert [e for e in store["tri"]["align"] if e["id"] == row["id"] and e["end"] == "lo" and "from_m" in e]
    assert store["problems"] == []


def test_align_rows_reaches_into_an_unseen_corner_and_grows_the_outline():
    # the stretch the row misses lies outside the seen outline (unseen corner) but inside its hull
    store = vectorize(_align_bev(corner_unseen=True), "synthetic", obstacle_source="tri")
    row = _shelf_at(store, 8.0, 2.3)
    lo, _ = _x_span(row)
    assert abs(lo - 5.0) < 0.05, store["tri"]["align"]
    assert row["aligned"] is True
    assert store["problems"] == []                               # the outline holds the extended row


def test_align_rows_refuses_over_seen_floor():
    store = vectorize(_align_bev(strip_seen=True), "synthetic", obstacle_source="tri")
    row = _shelf_at(store, 8.0, 2.3)
    lo, _ = _x_span(row)
    assert abs(lo - 6.5) < 0.1                                   # row unchanged
    assert not row.get("aligned")
    refusals = [e for e in store["tri"]["align"] if e["id"] == row["id"] and e["end"] == "lo"]
    assert refusals and refusals[0]["refused"].startswith("seen floor"), store["tri"]["align"]
    assert store["problems"] == []


def test_align_rows_ignores_rows_with_little_overlap():
    # island X 2-6, row X 5.5-8.5: they overlap 0.5 m, under half of the 3 m row
    store = vectorize(_align_bev(island=(2.0, 6.0), row=(5.5, 8.5)), "synthetic", obstacle_source="tri")
    _shelf_at(store, 4.0, 4.3)                                   # both rows are found, and left alone
    _shelf_at(store, 7.0, 2.3)
    assert not [o for o in store["obstacles"] if o.get("aligned")]
    assert store["tri"]["align"] == []


def test_align_rows_refuses_a_reference_too_far_away():
    s, cm = 20.0, 5.0                                            # 5 cm/px: 20 px per metre
    H, W = 120, 240

    def shelf(x0, x1, y0, y1):
        corners = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], float) * s
        return {"kind": "obstacle", "source": "tri", "polygon_px": corners, "corners_px": corners,
                "size_px": np.array([x1 - x0, y1 - y0]) * s, "area_px": float((x1 - x0) * (y1 - y0) * s * s),
                "faces": 2}

    room = np.ones((H, W), bool)
    seen = np.zeros((H, W), bool)
    island = shelf(0.0, 9.0, 4.0, 4.6)                          # same east end as the row
    far = shelf(6.0, 9.0, 2.0, 2.6)                              # 6 m unseen stretch to the island's west end
    obs, log = align_rows([island, far], 0.0, cm, seen, (0, 0), room)
    assert _x_span_px(obs[1]) == (6.0, 9.0)
    assert log == [{"id": 1, "end": "lo", "refused": "too far"}]
    near = shelf(2.5, 9.0, 2.0, 2.6)                             # 2.5 m: within max_extend_m
    obs, log = align_rows([island, near], 0.0, cm, seen, (0, 0), room)
    assert _x_span_px(obs[1]) == (0.0, 9.0)
    assert log[0]["id"] == 1 and log[0]["end"] == "lo" and log[0]["ref"] == 0
    assert obs[1]["aligned"] is True and abs(obs[1]["area_px"] - 9.0 * 0.6 * s * s) < 1e-6


def _x_span_px(o):
    P = np.asarray(o["polygon_px"], float)
    return round(P[:, 0].min() / 20.0, 3), round(P[:, 0].max() / 20.0, 3)


# --- main map and buffer zones

def test_row_end_floor_continues_the_row_pair_band():
    store = vectorize(_align_bev(east_unseen=True), "synthetic", obstacle_source="tri")
    assert store["floor_row_end_m2"] > 0
    assert store["floor_row_end"] and all(item["inferred"] == "row_end" for item in store["floor_row_end"])
    for item in store["floor_row_end"]:
        for x, y in item["exterior"]:
            assert 2.0 - 0.05 <= y <= 4.6 + 0.05             # inside the band of the two rows
            assert x >= 9.0 - 0.05                             # past the shorter row's east end


def _in_zone(zone, x, y):
    """Point (x, y) inside a zone's exterior ring and outside its holes (ray casting)."""
    def inside(ring):
        P = np.asarray(ring, float)
        hit = False
        for (x1, y1), (x2, y2) in zip(P, np.roll(P, -1, axis=0)):
            if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                hit = not hit
        return hit
    return inside(zone["exterior"]) and not any(inside(h) for h in zone["holes"])


def test_main_map_and_buffer_partition_the_room():
    store = vectorize(_align_bev(west_unseen=True), "synthetic", obstacle_source="tri")
    assert store["problems"] == []
    total = store["floor_outline_m2"]
    assert abs(store["main_map_m2"] + store["floor_buffer_m2"] - total) <= 0.03 * total
    assert store["floor_outside_m2"] >= 12                              # the unseen west strip is outside the rectangle
    assert any(_in_zone(z, 1.0, 4.0) for z in store["outside_zones"])
    assert _in_zone(store["main_map"][0], 8.0, 3.0) or any(
        not _in_zone(z, 8.0, 3.0) for z in store["buffer_zones"])     # the seen area is not buffer


def test_buffer_walls_are_marked():
    # the unseen SW corner lies inside the store rectangle: its south edge is buffer, the seen east edge is main
    store = vectorize(_align_bev(corner_unseen=True), "synthetic", obstacle_source="tri")
    walls = store["walls"]
    ys = [y for poly in store["outline"] for _, y in poly]
    xs = [x for poly in store["outline"] for x, _ in poly]
    y_min, x_max = min(ys), max(xs)
    south = [w for w in walls if abs(w["p1"][1] - y_min) < 0.05 and abs(w["p2"][1] - y_min) < 0.05]
    east = [w for w in walls if abs(w["p1"][0] - x_max) < 0.05 and abs(w["p2"][0] - x_max) < 0.05]
    assert south and all(w["zone"] == "buffer" for w in south)   # along the unseen corner
    assert east and all(w["zone"] == "main" for w in east)     # along the seen area


def test_main_and_buffer_fills_holes_and_joins_small_buffer_pieces():
    cm = 10.0                                  # 0.01 m2 per px; closing radius 2.5 px
    H = W = 80
    room = np.ones((H, W), bool)
    seen = np.ones((H, W), bool)
    seen[0:20, 0:20] = False                   # unseen corner block touching the room edge: buffer
    seen[37:43, 37:43] = False                 # unseen hole fully inside seen floor: becomes main
    seen[40:44, 77:80] = False                 # 4 x 3 px notch on the east edge (0.12 m2): under 0.25 m2
    none = np.zeros((H, W), bool)
    main, buffer = main_and_buffer(room, seen, none, none, none, none, cm)
    assert not (main & buffer).any()
    assert ((main | buffer) == room).all()
    assert main[40, 40]                        # enclosed hole filled
    assert buffer[10, 10]                      # corner block is buffer
    assert main[41, 78]                        # small buffer piece joins main


def test_render_runs_with_and_without_main_map_keys():
    from camera2d.vectorize_map import LEGEND_W
    store = vectorize(_align_bev(west_unseen=True), "synthetic", obstacle_source="tri")
    img = render(store)
    assert np.any(np.all(img[:, -LEGEND_W:] == (215, 235, 245), axis=-1))   # row-end legend row
    old = {k: v for k, v in store.items() if k not in ("main_map", "main_map_m2", "buffer_zones",
                                                       "floor_buffer_m2", "floor_row_end", "floor_row_end_m2")}
    old["walls"] = [{k: v for k, v in w.items() if k != "zone"} for w in store["walls"]]
    img_old = render(old)
    assert img_old.shape[1] > LEGEND_W
    assert not np.any(np.all(img_old[:, -LEGEND_W:] == (215, 235, 245), axis=-1))


# --- store outline as the rectangle around the main map

def _notch_bev():
    """20 x 20 m room at 5 cm/px with a 2 m unseen margin (x0 = -2, y1 = 22, canvas 480 px): the room is world
    X 0-20, Y 0-20 (px 40-440). Floor seen everywhere except the unseen north-east notch X 15-20, Y 12-20.
    Noise points only, so there are no shelves."""
    rng_t = np.random.default_rng(6)
    floor = np.zeros((480, 480), np.uint8)
    floor[40:440, 40:440] = 1
    floor[40:200, 340:440] = 0
    return {"floor_votes": floor, "obstacle_contact": np.zeros((480, 480), np.uint8),
            "wall_contact": np.zeros((480, 480), np.uint8), "x0": np.float64(-2.0), "y1": np.float64(22.0),
            "cm_per_px": np.float64(5.0),
            "tri_xyz": np.c_[rng_t.uniform(0, 12, 20), rng_t.uniform(0, 20, 20), np.ones(20)]}


def test_rect_outline_is_one_rectangle():
    store = vectorize(_notch_bev(), "synthetic", obstacle_source="tri")
    assert store["outline_source"] == "rect"
    assert len(store["outline"]) == 1 and len(store["outline"][0]) == 4
    assert _axis_aligned(store["outline"][0])
    P = np.asarray([c for z in store["main_map"] for c in z["exterior"]], float)
    w, h = P[:, 0].max() - P[:, 0].min(), P[:, 1].max() - P[:, 1].min()
    assert abs(store["floor_outline_m2"] - w * h) <= 0.02 * w * h     # the bounding box of the main map
    assert any(_in_zone(z, 17.5, 16.0) for z in store["buffer_zones"])  # the notch is buffer, inside the rectangle
    assert not any(_in_zone(z, 17.5, 16.0) for z in store["main_map"])
    assert store["problems"] == []


def test_rect_outline_keeps_measured_walls(monkeypatch):
    import camera2d.vectorize_map as vm
    bev = _notch_bev()
    bev["floor_votes"][200:440, 240:440] = 0             # the south-east corner X 10-20, Y 0-12 unseen
    bev["wall_contact"][438, 40:240] = 1                 # measured wall along the south side, X 0-10
    given = []
    real = vm.rect_outline

    def spy(main, room, walls, *args, **kw):
        given.extend(walls)
        return real(main, room, walls, *args, **kw)

    monkeypatch.setattr(vm, "rect_outline", spy)
    store = vectorize(bev, "synthetic", obstacle_source="tri")
    y_old = min(y for poly in store["outline_traced"] for _, y in poly)   # the traced south side
    measured = [w for w in given if w["kind"] == "wall" and abs(w["p1"][1] - y_old) < 0.05
                and abs(w["p2"][1] - y_old) < 0.05]
    assert measured and measured[0]["length_m"] > 5.0
    ys = [y for poly in store["outline"] for _, y in poly]
    south = [w for w in store["walls"] if abs(w["p1"][1] - min(ys)) < 0.05 and abs(w["p2"][1] - min(ys)) < 0.05]
    kept = [w for w in south if w["kind"] == "wall"]
    assert len(kept) == 1
    assert kept[0]["evidence"] == measured[0]["evidence"] and kept[0]["support"] == measured[0]["support"]
    assert abs(min(kept[0]["p1"][0], kept[0]["p2"][0]) - 0.0) < 0.1
    assert abs(max(kept[0]["p1"][0], kept[0]["p2"][0]) - 10.0) < 0.1
    rest = [w for w in south if w["kind"] != "wall"]
    assert rest and all(w["evidence"] == "rect" and w["kind"] == "boundary" for w in rest)
    assert abs(sum(w["length_m"] for w in rest) - 5.0) < 0.2      # X 10-15: the rectangle ends where main ends
    assert store["problems"] == []


def test_rect_outline_notes_outside_parts():
    from camera2d.vectorize_map import LEGEND_W
    store = vectorize(_align_bev(west_unseen=True), "synthetic", obstacle_source="tri")
    assert store["floor_outside_m2"] > 0 and store["outside_zones"]
    assert store["outline_source"] == "rect" and store["outline_traced"]
    assert all("area_m2" in z for z in store["outside_zones"])
    assert store["problems"] == []
    img = render(store)
    plain = render(dict(store, outside_zones=[]))
    assert not np.array_equal(img, plain)                  # the outside zones and their legend row are drawn
    assert img.shape[0] >= 50 + 13 * 30                    # room for the 13 legend rows (main map, outside)


def test_non_tri_store_has_no_rect_keys():
    store = vectorize(scene(), "synthetic")                # obstacle_source "holes": the store is as before
    for key in ("outline_source", "outline_traced", "outside_zones", "floor_outside_m2", "main_map"):
        assert key not in store


# --- store rectangle filled: floor / assumed floor / object / wall

def test_fill_rect_classifies_objects_walls_and_assumed_floor():
    cm, H, W = 5.0, 100, 100                   # 0.0025 m2 per px; 0.25 m2 = 100 px
    room = np.ones((H, W), bool)
    seen = np.zeros((H, W), bool)
    seen[:, :50] = True                        # seen floor: left half
    obst = np.zeros((H, W), bool)
    obst[10:20, 60:70] = True                  # a shelf box
    occl = np.zeros((H, W), bool)
    free = np.zeros((H, W), bool)
    row_end = np.zeros((H, W), bool)
    hull = np.zeros((H, W), bool)
    shadow = np.zeros((H, W), bool)
    cover = np.ones((H, W), bool)
    cover[80:100, 75:100] = False              # no camera sees the bottom-right corner
    hull[10:30, 72:90] = True                  # blob next to the shelf box (2 px gap): explained by the shelf
    hull[50:70, 55:75] = True                  # 1 m2 blob in the middle-right: object
    hull[40:60, 90:100] = True                 # blob touching the east edge: wall
    hull[80:100, 75:100] = True                # uncovered corner: assumed floor, not an object
    out = fill_rect(room, seen, free, row_end, obst, occl, cover, hull, shadow, cm)
    objects, walls = out["objects"], out["walls"]
    assert objects[55:65, 60:70].all()        # middle blob
    assert not objects[10:30, 72:90].any() and not walls[10:30, 72:90].any()   # dropped by the shelf
    assert walls[45:55, 92:100].all() and not objects[45:55, 92:100].any()     # edge blob is a wall
    assert out["filled_assumed"][85:100, 80:100].all()
    assert not out["filled_cam"][85:100, 80:100].any()
    assert out["filled_cam"][5, 80] and not out["filled_assumed"][5, 80]   # the rest of the room is floor
    assert not out["filled_cam"][:, :50].any()   # seen floor is not filled
    # partition: every room cell is exactly one of the parts (obstacles and occluded may overlap)
    parts = [seen, free, row_end, out["objects"], out["walls"], out["filled_cam"], out["filled_assumed"]]
    total = sum(p.astype(int) for p in parts)
    assert (total[room & ~obst & ~occl] == 1).all() and (total[~room] == 0).all()
    assert (out["objects"] & out["walls"]).sum() == 0


def test_fill_rect_store_leaves_no_buffer_and_no_unknown_floor():
    store = vectorize(_align_bev(corner_unseen=True, with_seen=True), "synthetic", obstacle_source="tri",
                      fill_rect=True)
    assert store["floor_buffer_m2"] == 0 and store["buffer_zones"] == []
    assert store["floor_unknown_m2"] == 0 and store["floor_unknown"] == []
    assert store["floor_assumed_m2"] > 0                # the corner no camera sees
    assert store["counts"]["buffer_zones"] == 0
    assert store["floor_filled"] and all(z["inferred"] in ("fill_camera", "fill_assumed")
                                         for z in store["floor_filled"])
    assert all(o["kind"] in ("object", "wall") for o in store["fill_objects"])
    assert store["problems"] == []
    assert render(store).shape[2] == 3


def test_fill_rect_off_keeps_the_store_as_before():
    with_seen = vectorize(_align_bev(corner_unseen=True, with_seen=True), "synthetic", obstacle_source="tri")
    before = vectorize(_align_bev(corner_unseen=True), "synthetic", obstacle_source="tri")
    assert with_seen == before                          # the seen layer is only read with fill_rect
    assert before["floor_buffer_m2"] > 0
    assert "floor_filled" not in before and "fill_objects" not in before
