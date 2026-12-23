"""Tests for camera2d.interactions."""
from __future__ import annotations

import time

import numpy as np

from camera2d.interactions import RULES, detect, dist_to_polygon, in_polygon, noisy, score

DT = 0.2


def _rect(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def _still(x: float, y: float, dur_s: float) -> list[list[float]]:
    return [[x, y] for _ in range(int(round(dur_s / DT)))]


def _walk(x0: float, y0: float, x1: float, y1: float, dur_s: float) -> list[list[float]]:
    n = int(round(dur_s / DT))
    if n <= 1:
        return [[x0, y0]] * n
    return [[x0 + (x1 - x0) * i / (n - 1), y0 + (y1 - y0) * i / (n - 1)] for i in range(n)]


def _person(pid: str, role: str | None, xy: list, start: float = 0.0) -> dict:
    d = {"id": pid, "start": start, "xy": xy}
    if role is not None:
        d["role"] = role
    return d


def _kinds(events: list[dict]) -> list[str]:
    return [e["kind"] for e in events]


def test_geometry_helpers() -> None:
    poly = np.array(_rect(0, 0, 2, 2), dtype=float)
    pts = np.array([[1.0, 1.0], [3.0, 1.0], [np.nan, np.nan]])
    assert in_polygon(pts, poly).tolist() == [True, False, False]
    d = dist_to_polygon(pts, poly)
    assert np.isclose(d[0], 0.0)
    assert np.isclose(d[1], 1.0)
    assert np.isnan(d[2])


def test_greet_and_not_greeted() -> None:
    door = {"id": "d1", "kind": "door", "polygon": _rect(0, 0, 2, 2)}
    s1 = _person("s1", "staff", _still(1.0, 1.5, 6.0), start=2.0)
    c1 = _person("c1", "customer", _still(1.0, 1.0, 20.0))
    ev = detect({"track_dt": DT, "zones": [door], "people": [s1, c1]})
    greets = [e for e in ev if e["kind"] == "greet"]
    assert len(greets) == 1
    assert greets[0]["staff"] == "s1" and greets[0]["customers"] == ["c1"]
    assert greets[0]["where"] == "d1" and 1.0 <= greets[0]["info"]["after_s"] <= 3.0

    # No staff -> not_greeted (stays >= 15 s)
    ev2 = detect({"track_dt": DT, "zones": [door], "people": [c1]})
    ng = [e for e in ev2 if e["kind"] == "not_greeted"]
    assert len(ng) == 1 and ng[0]["staff"] is None and ng[0]["customers"] == ["c1"]
    assert ng[0]["a"] == 0.0 and ng[0]["b"] == 15.0


def test_consult_high_and_shelf() -> None:
    shelf = {"id": "sh1", "polygon": _rect(4.0, 4.0, 6.0, 5.0)}
    s1 = _person("s1", "staff", _still(5.0, 3.0, 10.0))
    c1 = _person("c1", "customer", _still(5.0, 3.6, 10.0))
    ev = detect({"track_dt": DT, "shelves": [shelf], "people": [s1, c1]})
    cs = [e for e in ev if e["kind"] == "consult"]
    assert len(cs) == 1
    assert cs[0]["confidence"] == "high" and cs[0]["info"]["initiator"] == "staff"
    assert cs[0]["where"] == "sh1"


def test_consult_low_when_staff_was_restocking() -> None:
    shelf = {"id": "sh1", "polygon": _rect(4.0, 5.0, 6.0, 6.0)}
    # Staff stands at shelf (5.0, 4.4) for 22 s (0..22 s); customer arrives at t=12 s for 10 s.
    s1 = _person("s1", "staff", _still(5.0, 4.4, 22.0))
    c1 = _person("c1", "customer", _still(5.0, 3.6, 10.0), start=12.0)
    ev = detect({"track_dt": DT, "shelves": [shelf], "people": [s1, c1]})
    cs = [e for e in ev if e["kind"] == "consult"]
    assert len(cs) == 1
    assert cs[0]["confidence"] == "low" and cs[0]["info"]["initiator"] == "customer"
    # Restock should NOT be suppressed by low-confidence consult
    assert "restock" in _kinds(ev)


def test_consult_family_merge_and_non_family_trim() -> None:
    # Family: two customers 0.5 m apart next to same staff -> merged into ONE event
    s1 = _person("s1", "staff", _still(5.0, 5.0, 10.0))
    c1 = _person("c1", "customer", _still(5.5, 5.0, 10.0))
    c2 = _person("c2", "customer", _still(5.5, 5.5, 10.0))
    cs = [e for e in detect({"track_dt": DT, "people": [s1, c1, c2]}) if e["kind"] == "consult"]
    assert len(cs) == 1 and cs[0]["customers"] == ["c1", "c2"]

    # Non-family: two customers 2.4 m apart (on opposite sides of staff) -> keep longest, drop shorter overlap
    c_far1 = _person("c1", "customer", _still(3.8, 5.0, 12.0))
    c_far2 = _person("c2", "customer", _still(6.2, 5.0, 8.0), start=2.0)
    cs2 = [e for e in detect({"track_dt": DT, "people": [s1, c_far1, c_far2]}) if e["kind"] == "consult"]
    assert len(cs2) == 1 and cs2[0]["customers"] == ["c1"]


def test_pass_by_and_two_customers_and_unknown_roles() -> None:
    # Staff walks past standing customer at ~1.0 m/s -> no consult
    s_walk = _person("s1", "staff", _walk(0.0, 5.0, 12.0, 5.0, 12.0))
    c_stand = _person("c1", "customer", _still(6.0, 5.5, 12.0))
    assert "consult" not in _kinds(detect({"track_dt": DT, "people": [s_walk, c_stand]}))

    # Two customers standing together -> no consult
    c1 = _person("c1", "customer", _still(5.0, 5.0, 10.0))
    c2 = _person("c2", "customer", _still(5.4, 5.0, 10.0))
    assert detect({"track_dt": DT, "people": [c1, c2]}) == []

    # Unknown role (explicit and missing) -> nothing
    u1 = _person("u1", "unknown", _still(5.0, 5.0, 10.0))
    u2 = _person("u2", None, _still(5.4, 5.0, 10.0))
    assert detect({"track_dt": DT, "people": [u1, u2]}) == []


def test_unserved() -> None:
    shelf = {"id": "sh1", "polygon": _rect(2.0, 2.0, 4.0, 3.0)}
    c1 = _person("c1", "customer", _still(3.0, 3.5, 26.0))
    s1 = _person("s1", "staff", _still(3.0, 4.2, 4.0), start=22.0)
    ev = detect({"track_dt": DT, "shelves": [shelf], "people": [c1, s1]})
    us = [e for e in ev if e["kind"] == "unserved"]
    assert len(us) == 1 and us[0]["staff"] is None and us[0]["where"] == "sh1"
    assert us[0]["info"]["served_after"] is True


def test_checkout_till_unattended_queue() -> None:
    zones = [
        {"id": "ts", "kind": "till_staff", "polygon": _rect(0, 0, 2, 2)},
        {"id": "tc", "kind": "till_customer", "polygon": _rect(0, 2, 2, 4)},
        {"id": "q1", "kind": "queue", "polygon": _rect(0, 4, 2, 8)},
    ]
    # Checkout: t=0..8 s
    s1 = _person("s1", "staff", _still(1.0, 1.0, 8.0))
    c1 = _person("c1", "customer", _still(1.0, 3.0, 20.0))
    ev = detect({"track_dt": DT, "zones": zones, "people": [s1, c1]})
    assert any(e["kind"] == "checkout" and e["staff"] == "s1" and e["customers"] == ["c1"] for e in ev)
    # Till unattended after s1 leaves at t=8 s (c1 still waiting 8..20 s)
    assert any(e["kind"] == "till_unattended" and e["staff"] is None and "c1" in e["customers"] for e in ev)

    # Queue: 3 customers in queue + till_customer for 8 s
    c2 = _person("c2", "customer", _still(1.0, 5.0, 8.0))
    c3 = _person("c3", "customer", _still(1.0, 6.5, 8.0))
    ev_q = detect({"track_dt": DT, "zones": zones, "people": [c1, c2, c3]})
    qs = [e for e in ev_q if e["kind"] == "queue"]
    assert len(qs) == 1 and qs[0]["info"]["max"] == 3
    assert qs[0]["customers"] == ["c1", "c2", "c3"]


def test_fetch_restock_escort_group() -> None:
    # Fetch: staff meets c1 (0..4 s), walks to stock (4..12 s), stays in stock (12..14 s), returns (14..22 s)
    stock = {"id": "st1", "kind": "stock", "polygon": _rect(10, 0, 13, 3)}
    c1 = _person("c1", "customer", _still(2.0, 1.5, 25.0))
    s_xy = (_still(2.6, 1.5, 4.0) + _walk(2.6, 1.5, 11.5, 1.5, 8.0) + _still(11.5, 1.5, 2.0)
            + _walk(11.5, 1.5, 2.6, 1.5, 8.0) + _still(2.6, 1.5, 3.0))
    s1 = _person("s1", "staff", s_xy)
    ev_f = detect({"track_dt": DT, "zones": [stock], "people": [s1, c1]})
    fs = [e for e in ev_f if e["kind"] == "fetch"]
    assert len(fs) == 1 and fs[0]["staff"] == "s1" and fs[0]["customers"] == ["c1"] and fs[0]["where"] == "st1"

    # Restock: staff still near shelf for 10 s
    shelf = {"id": "sh1", "polygon": _rect(0, 0, 2, 1)}
    rs = [e for e in detect({"track_dt": DT, "shelves": [shelf], "people": [_person("s1", "staff", _still(1.0, 1.5, 10.0))]})
          if e["kind"] == "restock"]
    assert len(rs) == 1 and rs[0]["staff"] == "s1" and rs[0]["customers"] == [] and rs[0]["where"] == "sh1"

    # Escort: staff and customer walking together at 1.0 m/s for 6 s
    es_xy_s = _walk(0.0, 0.0, 6.0, 0.0, 6.0)
    es_xy_c = _walk(0.0, 0.8, 6.0, 0.8, 6.0)
    ev_e = detect({"track_dt": DT, "people": [_person("s1", "staff", es_xy_s), _person("c1", "customer", es_xy_c)]})
    assert any(e["kind"] == "escort" and e["staff"] == "s1" and e["customers"] == ["c1"] for e in ev_e)

    # Group: two customers entering at door within 2 s and walking/staying close for 24 s
    door = {"id": "d1", "kind": "door", "polygon": _rect(0, 0, 2, 2)}
    g1 = _person("c1", "customer", _still(1.0, 1.0, 24.0))
    g2 = _person("c2", "customer", _still(1.8, 1.0, 22.0), start=2.0)
    gs = [e for e in detect({"track_dt": DT, "zones": [door], "people": [g1, g2]}) if e["kind"] == "group"]
    assert len(gs) == 1 and gs[0]["customers"] == ["c1", "c2"] and gs[0]["staff"] is None


def test_waiting_in_the_queue_is_not_shelf_dwell_and_one_restock_between_two_shelves() -> None:
    shelves = [{"id": "a", "polygon": _rect(0, 0, 2, 1)}, {"id": "b", "polygon": _rect(0, 2.2, 2, 3)}]
    queue = {"id": "q", "kind": "queue", "polygon": _rect(2.1, 0, 3, 3)}
    c1 = _person("c1", "customer", _still(2.4, 0.5, 30.0))
    assert "unserved" in _kinds(detect({"track_dt": DT, "shelves": shelves, "people": [c1]}))
    assert "unserved" not in _kinds(detect({"track_dt": DT, "shelves": shelves, "zones": [queue], "people": [c1]}))
    rs = [e for e in detect({"track_dt": DT, "shelves": shelves, "people": [_person("s1", "staff", _still(1.0, 1.5, 12.0))]})
          if e["kind"] == "restock"]
    assert len(rs) == 1 and rs[0]["where"] == "a"


def test_welcome_only_near_the_door_and_escort_must_arrive_together() -> None:
    door = {"id": "d1", "kind": "door", "polygon": _rect(0, 0, 2, 2)}
    c = _person("c1", "customer", _walk(1.0, 1.0, 9.0, 1.0, 8.0) + _still(9.0, 1.0, 10.0))
    ev = _kinds(detect({"track_dt": DT, "zones": [door], "people": [c, _person("s1", "staff", _still(9.0, 2.0, 18.0))]}))
    assert "not_greeted" in ev and "greet" not in ev
    a = _walk(0.0, 5.0, 6.0, 5.0, 6.0)
    b = _walk(0.0, 5.8, 6.0, 5.8, 6.0)
    for tail_a, conf in ((_still(6.0, 5.0, 5.0), "high"), (_walk(6.0, 5.0, 12.0, 0.0, 5.0), "low")):
        people = [_person("s1", "staff", a + tail_a), _person("c1", "customer", b + _still(6.0, 5.8, 5.0))]
        es = [e for e in detect({"track_dt": DT, "people": people}) if e["kind"] == "escort"]
        assert len(es) == 1 and es[0]["confidence"] == conf


def test_waiting_for_fetched_goods_is_being_served() -> None:
    zones = [{"id": "st", "kind": "stock", "polygon": _rect(10, 0, 13, 3)}]
    shelf = {"id": "sh", "polygon": _rect(1, 0, 3, 1)}
    s_xy = (_still(2.6, 1.7, 4.0) + _walk(2.6, 1.7, 11.5, 1.7, 9.0) + _still(11.5, 1.7, 8.0) + _walk(11.5, 1.7, 2.6, 1.7, 9.0)
            + _still(2.6, 1.7, 3.0))
    ev = _kinds(detect({"track_dt": DT, "zones": zones, "shelves": [shelf],
                        "people": [_person("s1", "staff", s_xy), _person("c1", "customer", _still(2.0, 1.5, 33.0))]}))
    assert "fetch" in ev and "unserved" not in ev


def test_no_zones_key_and_rules_override() -> None:
    scene = {"track_dt": DT, "people": [_person("s1", "staff", _still(1.0, 1.0, 4.0)),
                                        _person("c1", "customer", _still(1.5, 1.0, 4.0))]}
    assert "consult" not in _kinds(detect(scene))
    assert "consult" in _kinds(detect(scene, rules={"consult_s": 3.0}))
    assert RULES["consult_s"] == 5.0


def test_score_matching_and_undefined() -> None:
    truth = [
        {"kind": "consult", "staff": "s1", "customers": ["c1"], "a": 0.0, "b": 10.0},
        {"kind": "checkout", "staff": None, "customers": ["c2"], "a": 5.0, "b": 15.0},
        {"kind": "restock", "staff": "s1", "customers": [], "a": 0.0, "b": 8.0},
    ]
    detected = [
        {"kind": "consult", "staff": "s1", "customers": ["c1", "c3"], "a": 1.0, "b": 9.0},
        {"kind": "checkout", "staff": "s2", "customers": ["c2"], "a": 6.0, "b": 14.0},
        {"kind": "greet", "staff": "s1", "customers": ["c1"], "a": 0.0, "b": 3.0},
    ]
    sc = score(detected, truth, min_overlap=0.3)
    assert sc["per_kind"]["consult"]["tp"] == 1
    assert sc["per_kind"]["checkout"]["tp"] == 1
    assert sc["per_kind"]["restock"]["fn"] == 1
    assert sc["per_kind"]["greet"]["fp"] == 1
    assert np.isclose(sc["precision"], 2 / 3)
    assert np.isclose(sc["recall"], 2 / 3)
    assert np.isclose(sc["f1"], 2 / 3)
    assert len(sc["missed"]) == 1 and len(sc["extra"]) == 1
    assert score([], [])["precision"] is None and score([], [])["recall"] is None


def test_noisy_deterministic_and_robust() -> None:
    zones = [
        {"id": "ts", "kind": "till_staff", "polygon": _rect(10, 0, 12, 2)},
        {"id": "tc", "kind": "till_customer", "polygon": _rect(10, 2, 12, 4)},
    ]
    scene = {
        "track_dt": DT,
        "zones": zones,
        "people": [
            _person("s1", "staff", _still(3.0, 3.0, 12.0)),
            _person("c1", "customer", _still(3.6, 3.0, 12.0)),
            _person("s2", "staff", _still(11.0, 1.0, 12.0)),
            _person("c2", "customer", _still(11.0, 3.0, 12.0)),
        ],
    }
    n1 = noisy(scene, sigma=0.15, drop=0.03, seed=42)
    n2 = noisy(scene, sigma=0.15, drop=0.03, seed=42)
    assert n1 == n2
    assert n1 != scene
    ev = detect(n1)
    assert "consult" in _kinds(ev)
    assert "checkout" in _kinds(ev)


def test_speed_10_people_600s() -> None:
    rng = np.random.default_rng(0)
    n = int(round(600.0 / DT))
    people = []
    for i in range(10):
        role = "staff" if i < 3 else "customer"
        x0, y0 = float(rng.uniform(0, 15)), float(rng.uniform(0, 10))
        people.append(_person(f"p{i}", role, _walk(x0, y0, x0 + 2.0, y0 + 1.0, 600.0)))
    scene = {
        "track_dt": DT,
        "shelves": [{"id": "sh1", "polygon": _rect(2, 2, 4, 3)}],
        "zones": [{"id": "d1", "kind": "door", "polygon": _rect(0, 0, 2, 2)},
                  {"id": "ts", "kind": "till_staff", "polygon": _rect(12, 0, 14, 2)},
                  {"id": "tc", "kind": "till_customer", "polygon": _rect(12, 2, 14, 4)},
                  {"id": "q1", "kind": "queue", "polygon": _rect(12, 4, 14, 8)},
                  {"id": "st1", "kind": "stock", "polygon": _rect(0, 8, 2, 10)}],
        "people": people,
    }
    t0 = time.perf_counter()
    detect(scene)
    assert time.perf_counter() - t0 < 3.0


def test_tasting_bar_long_rest_and_child_playing_apart() -> None:
    zones = [{"id": "ts", "kind": "tasting_staff", "polygon": _rect(0, 0, 2, 1)}, {"id": "tc", "kind": "tasting_customer", "polygon": _rect(0, 1.6, 2, 3)},
             {"id": "se", "kind": "seats", "polygon": _rect(5, 0, 7, 2)}, {"id": "ki", "kind": "kids", "polygon": _rect(20, 0, 23, 3)},
             {"id": "d", "kind": "door", "polygon": _rect(10, 0, 12, 2)}]
    shelf = {"id": "S1", "polygon": _rect(5, 2.2, 7, 2.6)}
    bar = _kinds(detect({"track_dt": DT, "zones": zones, "people": [_person("s", "staff", _still(1, 0.5, 10)), _person("c", "customer", _still(1, 2.0, 10))]}))
    assert "tasting" in bar and "consult" not in bar
    seated = _kinds(detect({"track_dt": DT, "zones": zones, "shelves": [shelf], "people": [_person("c", "customer", _still(6, 1.5, 30))]}))
    assert "rest" in seated and "unserved" not in seated
    door, n = _still(11, 1, 12), int(40 / DT)
    child = _person("k", "customer", door + [[21.0, 1.0]] * n)
    parent = _person("p", "customer", door + [[14.0, 5.0]] * n)
    assert "group" in _kinds(detect({"track_dt": DT, "zones": zones, "people": [child, parent]}))
    assert "group" not in _kinds(detect({"track_dt": DT, "zones": zones[:3] + zones[4:], "people": [child, parent]}))
