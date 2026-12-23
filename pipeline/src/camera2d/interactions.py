"""Detect staff-customer service events from 2D floor tracks (metres) and score them against ground truth.

Usage:
    python -m camera2d.interactions --scene scene.json [--truth truth.json] --out events.json [--noise 0.15]
"""
from __future__ import annotations

import argparse
import copy
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

RULES: dict[str, Any] = {
    "bridge_s": 1.0, "smooth_s": 1.0, "speed_half_s": 0.5, "slow_mps": 0.35, "gap_s": 1.5, "hyst_m": 0.25, "door_m": 0.6,
    "greet_m": 2.5, "greet_for_s": 1.5, "greet_within_s": 15.0, "greet_door_m": 3.0,
    "pair_m": 1.5, "consult_s": 5.0, "consult_prior_s": 8.0, "consult_prior_m": 0.8, "consult_shelf_m": 1.2,
    "consult_merge_m": 1.5, "shelf_m": 1.0, "unserved_s": 20.0,
    "checkout_s": 5.0, "unattended_s": 6.0, "queue_n": 3, "queue_s": 5.0,
    "fetch_prior_s": 2.0, "fetch_s": 120.0, "restock_s": 8.0,
    "escort_m": 1.8, "escort_mps": 0.45, "escort_deg": 50.0, "escort_s": 2.5, "escort_then_s": 2.0,
    "group_entry_s": 6.0, "group_m": 2.0, "group_frac": 0.6, "group_min_s": 20.0,
    "tasting_s": 5.0, "rest_s": 20.0, "rest_gap_s": 3.0,
}


def in_polygon(pts: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Vectorised point-in-polygon (ray casting) over pts[..., 2]."""
    x, y, inside, n = pts[..., 0], pts[..., 1], np.zeros(pts.shape[:-1], dtype=bool), len(poly)
    for i in range(n):
        (xi, yi), (xj, yj) = poly[i], poly[(i - 1) % n]
        if yj != yi:
            inside ^= ((yi > y) != (yj > y)) & (x < (xj - xi) * (y - yi) / (yj - yi) + xi)
    return inside


def dist_to_polygon(pts: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Vectorised distance from pts[..., 2] to polygon (0 inside, NaN for NaN points)."""
    x, y, best, n = pts[..., 0], pts[..., 1], np.full(pts.shape[:-1], np.inf, dtype=float), len(poly)
    for i in range(n):
        (ax, ay), (bx, by) = poly[i], poly[(i + 1) % n]
        abx, aby = bx - ax, by - ay
        denom = abx * abx + aby * aby
        t = 0.0 if denom == 0 else np.clip(((x - ax) * abx + (y - ay) * aby) / denom, 0.0, 1.0)
        d2 = (ax + t * abx - x) ** 2 + (ay + t * aby - y) ** 2
        best = np.where(d2 < best, d2, best)
    return np.where(np.isnan(x) | np.isnan(y), np.nan, np.where(in_polygon(pts, poly), 0.0, np.sqrt(best)))


def _hysteresis(dist: np.ndarray, enter: float, leave: float) -> np.ndarray:
    out, on = np.zeros(len(dist), dtype=bool), False
    for t in range(len(dist)):
        d = dist[t]
        on = True if d <= enter else (False if not (d <= leave) else on)
        out[t] = on
    return out


def _runs(mask: np.ndarray, dt: float, min_s: float, gap_s: float) -> list[tuple[int, int]]:
    idx = np.flatnonzero(mask)
    if len(idx) == 0:
        return []
    splits = np.flatnonzero(np.diff(idx) - 1 > int(math.floor(gap_s / dt + 1e-9))) + 1
    return [(int(g[0]), int(g[-1]) + 1) for g in np.split(idx, splits) if (int(g[-1]) + 1 - int(g[0])) * dt >= min_s - 1e-9]


def _smooth_tracks(raw: np.ndarray, dt: float, r: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Bridge short gaps, smooth positions with centred MA, compute velocity and speed."""
    n_p, n_t, _ = raw.shape
    max_gap = int(math.floor(r["bridge_s"] / dt + 1e-9))
    pos = raw.copy()
    for p in range(n_p):
        for ax in (0, 1):
            a = pos[p, :, ax]
            v = np.flatnonzero(~np.isnan(a))
            for i in range(len(v) - 1):
                l, ri = int(v[i]), int(v[i + 1])
                if 0 < ri - l - 1 <= max_gap:
                    a[l + 1:ri] = np.linspace(a[l], a[ri], ri - l + 1)[1:-1]
    pres = ~np.isnan(pos[..., 0]) & ~np.isnan(pos[..., 1])
    k = np.ones(max(1, int(round(r["smooth_s"] / dt))), dtype=float)
    sm = np.full_like(pos, np.nan)
    for p in range(n_p):
        cnt = np.convolve(pres[p].astype(float), k, mode="same")
        for ax in (0, 1):
            s = np.convolve(np.where(pres[p], pos[p, :, ax], 0.0), k, mode="same")
            sm[p, :, ax] = np.where(pres[p] & (cnt > 0), s / np.maximum(cnt, 1.0), np.nan)
    h, vel = max(1, int(round(r["speed_half_s"] / dt))), np.full_like(sm, np.nan)
    if n_t > 2 * h:
        c = ~np.isnan(sm[:, :-2 * h, 0]) & ~np.isnan(sm[:, 2 * h:, 0])
        vel[:, h:-h] = np.where(c[..., None], (sm[:, 2 * h:] - sm[:, :-2 * h]) / (2 * h * dt), vel[:, h:-h])
    if n_t > h:
        f_ok = np.isnan(vel[:, :-h, 0]) & ~np.isnan(sm[:, :-h, 0]) & ~np.isnan(sm[:, h:, 0])
        vel[:, :-h] = np.where(f_ok[..., None], (sm[:, h:] - sm[:, :-h]) / (h * dt), vel[:, :-h])
        b_ok = np.isnan(vel[:, h:, 0]) & ~np.isnan(sm[:, h:, 0]) & ~np.isnan(sm[:, :-h, 0])
        vel[:, h:] = np.where(b_ok[..., None], (sm[:, h:] - sm[:, :-h]) / (h * dt), vel[:, h:])
    return sm, vel, np.hypot(vel[..., 0], vel[..., 1])


def _evt(kind: str, staff: str | None, customers: list[str], a: float, b: float,
         confidence: str = "high", where: str | None = None, info: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"kind": kind, "staff": staff, "customers": sorted(customers), "a": round(float(a), 2),
            "b": round(float(b), 2), "confidence": confidence, "where": where, "info": info or {}}


def _nearest_shelf(pts: np.ndarray, shelves: list[tuple[str, np.ndarray]], max_m: float) -> str | None:
    valid = pts[~np.isnan(pts[:, 0]) & ~np.isnan(pts[:, 1])]
    if not shelves or len(valid) == 0:
        return None
    med, best_id, best_d = np.median(valid, axis=0), None, max_m + 1e-9
    for sid, poly in shelves:
        d = float(dist_to_polygon(med, poly))
        if d <= best_d:
            best_id, best_d = sid, d
    return best_id


def _resolve_consults(raw_list: list[dict[str, Any]], ids: list[str], pos: np.ndarray,
                      dt: float, r: dict[str, Any]) -> list[dict[str, Any]]:
    """Merge family consults within consult_merge_m; otherwise keep longest and trim overlaps."""
    by_staff: dict[str, list[dict[str, Any]]] = {}
    for ev in raw_list:
        by_staff.setdefault(ev["staff"], []).append(ev)
    id_idx, out = {pid: i for i, pid in enumerate(ids)}, []
    for evs in by_staff.values():
        evs.sort(key=lambda e: (-(e["b"] - e["a"]), e["a"]))
        kept: list[dict[str, Any]] = []
        for ev in evs:
            pieces, merged = [(ev["a"], ev["b"])], False
            for ke in kept:
                ov_a, ov_b = max(ev["a"], ke["a"]), min(ev["b"], ke["b"])
                if ov_a >= ov_b:
                    continue
                i0, i1 = int(round(ov_a / dt)), max(int(round(ov_a / dt)) + 1, int(round(ov_b / dt)))
                cn = id_idx[ev["customers"][0]]
                ds = [float(np.median(np.hypot(p[0], p[1]))) for cid in ke["customers"]
                      for ci in (id_idx[cid],)
                      for ok in (~np.isnan(pos[cn, i0:i1, 0]) & ~np.isnan(pos[ci, i0:i1, 0]),)
                      for p in ((pos[cn, i0:i1, 0][ok] - pos[ci, i0:i1, 0][ok],
                                 pos[cn, i0:i1, 1][ok] - pos[ci, i0:i1, 1][ok]),) if ok.any()]
                if ds and min(ds) <= r["consult_merge_m"]:
                    ke["customers"] = sorted(set(ke["customers"]) | set(ev["customers"]))
                    ke["a"], ke["b"] = round(min(ke["a"], ev["a"]), 2), round(max(ke["b"], ev["b"]), 2)
                    if ev["confidence"] == "high":
                        ke["confidence"], ke["info"]["initiator"] = "high", "staff"
                    merged = True
                    break
                pieces = [seg for pa, pb in pieces for seg in (
                    [(pa, pb)] if (pb <= ke["a"] or pa >= ke["b"]) else
                    ([(pa, ke["a"])] if pa < ke["a"] else []) + ([(ke["b"], pb)] if pb > ke["b"] else []))]
            if not merged:
                kept.extend({**ev, "a": round(pa, 2), "b": round(pb, 2), "info": dict(ev["info"])}
                            for pa, pb in pieces if pb - pa >= r["consult_s"] - 1e-9)
        out.extend(kept)
    return out


def detect(scene: dict[str, Any], rules: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Detect all service events in scene using rules merged over RULES."""
    r = {**RULES, **(rules or {})}
    dt, people = float(scene.get("track_dt", 0.2)), scene.get("people", [])
    n_t = max((int(round(float(p.get("start", 0.0)) / dt)) + len(p.get("xy", [])) for p in people), default=0)
    if not people or n_t == 0:
        return []
    n_p, ids, roles = len(people), [str(p["id"]) for p in people], [p.get("role", "unknown") for p in people]
    raw = np.full((n_p, n_t, 2), np.nan, dtype=float)
    for k, p in enumerate(people):
        i0 = int(round(float(p.get("start", 0.0)) / dt))
        for j, pt in enumerate(p.get("xy", [])):
            if pt is not None and 0 <= i0 + j < n_t:
                raw[k, i0 + j] = (float(pt[0]), float(pt[1]))
    pos, vel, spd = _smooth_tracks(raw, dt, r)
    present, still = ~np.isnan(pos[..., 0]), ~np.isnan(pos[..., 0]) & (spd < r["slow_mps"])
    staff_i = [i for i, rl in enumerate(roles) if rl == "staff"]
    cust_i = [i for i, rl in enumerate(roles) if rl == "customer"]
    shelves = [(str(s["id"]), np.asarray(s["polygon"], dtype=float)) for s in scene.get("shelves", [])]
    zones_by: dict[str, list[tuple[str, np.ndarray]]] = {}
    for z in scene.get("zones", []):
        zones_by.setdefault(str(z["kind"]), []).append((str(z["id"]), np.asarray(z["polygon"], dtype=float)))

    def _zm(kind: str) -> tuple[np.ndarray, list[tuple[str, np.ndarray]]]:
        m, per = np.zeros((n_p, n_t), dtype=bool), []
        for zid, poly in zones_by.get(kind, []):
            zmask = in_polygon(pos, poly) & present
            m |= zmask
            per.append((zid, zmask))
        return m, per

    till_s_m, _ = _zm("till_staff")
    till_c_m, till_c_z = _zm("till_customer")
    queue_m, queue_z = _zm("queue")
    stock_m, stock_z = _zm("stock")
    taste_s_m, _ = _zm("tasting_staff")
    taste_c_m, taste_c_z = _zm("tasting_customer")
    seats_m, seats_z = _zm("seats")
    kids_m, kids_z = _zm("kids")
    doors = [(zid, dist_to_polygon(pos, poly)) for zid, poly in zones_by.get("door", [])]
    shelf_dist = [(sid, dist_to_polygon(pos, poly)) for sid, poly in shelves]
    in_till_zone, gap_s, hyst = till_s_m | till_c_m | queue_m | taste_s_m | taste_c_m, r["gap_s"], r["hyst_m"]
    pair_d = {(s, c): np.hypot(pos[s, :, 0] - pos[c, :, 0], pos[s, :, 1] - pos[c, :, 1])
              for s in staff_i for c in cust_i}
    events: list[dict[str, Any]] = []

    # 1. greet / not_greeted (+ door entries for group)
    door_entries: list[tuple[int, int, int, str]] = []
    for c in cust_i:
        vi = np.flatnonzero(present[c])
        if len(vi) == 0 or not doors:
            continue
        i0, i_last = int(vi[0]), int(vi[-1])
        d_c = [(float(dm[c, i0]), zid) for zid, dm in doors]
        best_dd, best_door = min(d_c)
        if best_dd > r["door_m"] + 1e-9:
            continue
        door_entries.append((c, i0, i_last, best_door))
        win_end = min(n_t, i0 + int(round(r["greet_within_s"] / dt)))
        at_door = np.min([dm[c, i0:win_end] for _, dm in doors], axis=0) <= r["greet_door_m"]   # later nearness is not a welcome
        best_g = min(((i0 + ra, i0 + rb, s) for s in staff_i
                      for ra, rb in _runs(_hysteresis(pair_d[(s, c)][i0:win_end], r["greet_m"], r["greet_m"] + hyst) & at_door,
                                          dt, r["greet_for_s"], gap_s)), default=None)
        if best_g is not None:
            a, b = best_g[0] * dt, min(best_g[1], win_end) * dt
            events.append(_evt("greet", ids[best_g[2]], [ids[c]], a, b, where=best_door,
                               info={"after_s": round(a - i0 * dt, 2)}))
        elif (i_last + 1 - i0) * dt >= r["greet_within_s"] - 1e-9:
            events.append(_evt("not_greeted", None, [ids[c]], i0 * dt, i0 * dt + r["greet_within_s"], where=best_door))

    # 2. consult
    raw_consults, prior_n = [], int(round(r["consult_prior_s"] / dt))
    for s in staff_i:
        for c in cust_i:
            near = _hysteresis(pair_d[(s, c)], r["pair_m"], r["pair_m"] + hyst)
            for ra, rb in _runs(near & still[s] & still[c] & ~in_till_zone[s] & ~in_till_zone[c], dt, r["consult_s"], gap_s):
                dp = np.hypot(pos[s, ra - prior_n:ra, 0] - pos[s, ra, 0], pos[s, ra - prior_n:ra, 1] - pos[s, ra, 1]) \
                    if ra >= prior_n and present[s, ra] else np.array([])
                is_low = bool(len(dp) and np.sum(still[s, ra - prior_n:ra] & (dp <= r["consult_prior_m"])) >= 0.85 * prior_n)
                raw_consults.append(_evt("consult", ids[s], [ids[c]], ra * dt, rb * dt,
                                         confidence="low" if is_low else "high",
                                         where=_nearest_shelf(pos[c, ra:rb], shelves, r["consult_shelf_m"]),
                                         info={"initiator": "customer" if is_low else "staff"}))
    consults = _resolve_consults(raw_consults, ids, pos, dt, r)
    events.extend(consults)

    # 3. unserved
    if shelves and cust_i:
        for c in cust_i:
            any_s = np.zeros(n_t, dtype=bool)
            for s in staff_i:
                any_s |= _hysteresis(pair_d[(s, c)], r["pair_m"], r["pair_m"] + hyst)
            at_sh = np.zeros(n_t, dtype=bool)
            for _, sd in shelf_dist:
                at_sh |= _hysteresis(sd[c], r["shelf_m"], r["shelf_m"] + hyst)
            for ra, rb in _runs(still[c] & at_sh & ~any_s & ~in_till_zone[c] & ~seats_m[c] & ~kids_m[c], dt, r["unserved_s"], gap_s):
                served_after = bool(any_s[rb:min(n_t, rb + int(round(gap_s / dt)) + 2)].any())
                events.append(_evt("unserved", None, [ids[c]], ra * dt, rb * dt,
                                   where=_nearest_shelf(pos[c, ra:rb], shelves, r["shelf_m"] + hyst),
                                   info={"served_after": served_after}))

    # 4. checkout & 5. till_unattended & 6. queue
    if till_c_z and zones_by.get("till_staff"):
        for s in staff_i:
            for c in cust_i:
                for ra, rb in _runs(still[c] & till_c_m[c] & till_s_m[s], dt, r["checkout_s"], gap_s):
                    wz = next((zid for zid, zm in till_c_z if zm[c, ra:rb].any()), None)
                    events.append(_evt("checkout", ids[s], [ids[c]], ra * dt, rb * dt, where=wz))
    if zones_by.get("till_staff") and (till_c_z or queue_z) and cust_i:
        staff_at = till_s_m[staff_i].any(axis=0) if staff_i else np.zeros(n_t, dtype=bool)
        c_wait = still[cust_i] & (till_c_m[cust_i] | queue_m[cust_i])
        for ra, rb in _runs(c_wait.any(axis=0) & ~staff_at, dt, r["unattended_s"], gap_s):
            who = [ids[cust_i[ci]] for ci in range(len(cust_i)) if c_wait[ci, ra:rb].any()]
            wz = next((zid for zid, zm in till_c_z + queue_z if zm[cust_i, ra:rb].any()), None)
            events.append(_evt("till_unattended", None, who, ra * dt, rb * dt, where=wz))
    if (queue_z or till_c_z) and cust_i:
        in_q = queue_m[cust_i] | till_c_m[cust_i]
        cnt = in_q.sum(axis=0)
        for ra, rb in _runs(cnt >= r["queue_n"], dt, r["queue_s"], gap_s):
            who = [ids[cust_i[ci]] for ci in range(len(cust_i)) if in_q[ci, ra:rb].any()]
            wz = next((zid for zid, zm in queue_z + till_c_z if zm[cust_i, ra:rb].any()), None)
            events.append(_evt("queue", None, who, ra * dt, rb * dt, where=wz, info={"max": int(cnt[ra:rb].max())}))

    # tasting: like the till, a bar with staff behind it; rest: a long stay at the tables or in the children's corner is not waiting
    for s in staff_i:
        for c in cust_i:
            for ra, rb in _runs(still[c] & taste_c_m[c] & taste_s_m[s], dt, r["tasting_s"], gap_s):
                wz = next((zid for zid, zm in taste_c_z if zm[c, ra:rb].any()), None)
                events.append(_evt("tasting", ids[s], [ids[c]], ra * dt, rb * dt, where=wz))
    for c in cust_i:
        for zid, zm in seats_z + kids_z:
            events.extend(_evt("rest", None, [ids[c]], ra * dt, rb * dt, where=zid)
                          for ra, rb in _runs(zm[c], dt, r["rest_s"], r["rest_gap_s"]))

    # 7. fetch & 8. restock & 9. escort
    if stock_z:
        max_fetch = int(round(r["fetch_s"] / dt))
        for s in staff_i:
            for c in cust_i:
                near, last_end = _hysteresis(pair_d[(s, c)], r["pair_m"], r["pair_m"] + hyst), -1
                for _, rb in _runs(near & still[s] & still[c], dt, r["fetch_prior_s"], gap_s):
                    lim = min(n_t, rb + max_fetch + 1)
                    st_idx = np.flatnonzero(stock_m[s, rb:lim]) if rb > last_end else np.array([], dtype=int)
                    if len(st_idx) == 0:
                        continue
                    t_stock = rb + int(st_idx[0])
                    bk_idx = np.flatnonzero(near[t_stock:lim])
                    if len(bk_idx) == 0:
                        continue
                    last_end = t_stock + int(bk_idx[0])
                    wz = next((zid for zid, zm in stock_z if zm[s, t_stock]), None)
                    events.append(_evt("fetch", ids[s], [ids[c]], rb * dt, last_end * dt, where=wz))
    if shelves:
        hi_mask = {s: np.zeros(n_t, dtype=bool) for s in staff_i}
        id_idx = {pid: i for i, pid in enumerate(ids)}
        for ev in consults:
            if ev["confidence"] == "high" and ev["staff"] in id_idx:
                hi_mask[id_idx[ev["staff"]]][int(round(ev["a"] / dt)):min(n_t, int(round(ev["b"] / dt)))] = True
        for s in staff_i:
            at_s = _hysteresis(np.min([sd[s] for _, sd in shelf_dist], axis=0), r["shelf_m"], r["shelf_m"] + hyst)
            for ra, rb in _runs(still[s] & at_s & ~hi_mask[s] & ~in_till_zone[s], dt, r["restock_s"], gap_s):
                events.append(_evt("restock", ids[s], [], ra * dt, rb * dt,
                                   where=_nearest_shelf(pos[s, ra:rb], shelves, r["shelf_m"] + hyst)))
    cos_lim = math.cos(math.radians(r["escort_deg"]))
    for s in staff_i:
        for c in cust_i:
            near = _hysteresis(pair_d[(s, c)], r["escort_m"], r["escort_m"] + hyst)
            mov = (spd[s] >= r["escort_mps"]) & (spd[c] >= r["escort_mps"])
            dot = vel[s, :, 0] * vel[c, :, 0] + vel[s, :, 1] * vel[c, :, 1]
            cos_a = np.where(mov, dot / np.where(mov, spd[s] * spd[c], 1.0), -2.0)
            for ra, rb in _runs(near & mov & (cos_a >= cos_lim), dt, r["escort_s"], gap_s):
                # led somewhere: both stop there together; otherwise they may just happen to walk the same way
                after = slice(rb, min(n_t, rb + int(round(2 * r["escort_then_s"] / dt))))
                stop = near[after] & still[s, after] & still[c, after] & ~in_till_zone[c, after]
                sure = stop.sum() * dt >= r["escort_then_s"] - 1e-9
                events.append(_evt("escort", ids[s], [ids[c]], ra * dt, rb * dt, confidence="high" if sure else "low"))

    # a customer whose goods are being fetched is being served
    fetches = [e for e in events if e["kind"] == "fetch"]
    events = [e for e in events if e["kind"] != "unserved" or not any(
        f["customers"] == e["customers"] and min(e["b"], f["b"]) - max(e["a"], f["a"]) > 0.5 * (e["b"] - e["a"]) for f in fetches)]

    # 10. group
    if len(door_entries) >= 2:
        par = {i: i for i in range(len(door_entries))}

        def _find(x: int) -> int:
            while par[x] != x:
                par[x], x = par[par[x]], par[x]
            return x

        for i, (ci, i0, _, _) in enumerate(door_entries):
            for j in range(i + 1, len(door_entries)):
                cj, j0, _, _ = door_entries[j]
                both = present[ci] & present[cj]
                n_both = int(both.sum())
                if abs(i0 - j0) * dt > r["group_entry_s"] + 1e-9 or n_both * dt < r["group_min_s"] - 1e-9:
                    continue
                both &= ~kids_m[ci] & ~kids_m[cj]      # a child playing apart is still with its parent
                n_both = int(both.sum())
                d_ij = np.hypot(pos[ci, both, 0] - pos[cj, both, 0], pos[ci, both, 1] - pos[cj, both, 1])
                if float((d_ij <= r["group_m"]).sum()) >= r["group_frac"] * max(n_both, 1):
                    par[_find(i)] = _find(j)
        comps: dict[int, list[tuple[int, int, int, str]]] = {}
        for i, entry in enumerate(door_entries):
            comps.setdefault(_find(i), []).append(entry)
        for members in comps.values():
            if len(members) >= 2:
                events.append(_evt("group", None, [ids[m[0]] for m in members],
                                   min(m[1] for m in members) * dt, max(m[2] + 1 for m in members) * dt))
    events.sort(key=lambda e: (e["a"], e["b"], e["kind"]))
    return events


def noisy(scene: dict[str, Any], sigma: float = 0.15, drop: float = 0.03, seed: int = 0) -> dict[str, Any]:
    """Deep-copy scene with AR(1) smooth noise (tau~1 s, std sigma/axis) and random 0.4-1.0 s null gaps."""
    out, rng = copy.deepcopy(scene), np.random.default_rng(seed)
    dt = float(out.get("track_dt", 0.2))
    phi = math.exp(-dt / 1.0)
    innov = sigma * math.sqrt(max(0.0, 1.0 - phi * phi))
    g_lo, g_hi = max(1, int(round(0.4 / dt))), max(1, int(round(1.0 / dt)))
    for p in out.get("people", []):
        xy = p.get("xy", [])
        n = len(xy)
        if sigma > 0 and n:
            e, z = np.zeros((n, 2), dtype=float), rng.normal(0.0, innov, (n, 2))
            e[0] = rng.normal(0.0, sigma, 2)
            for t in range(1, n):
                e[t] = phi * e[t - 1] + z[t]
            for t in range(n):
                if xy[t] is not None:
                    xy[t] = [float(xy[t][0]) + float(e[t, 0]), float(xy[t][1]) + float(e[t, 1])]
        target, dropped, tries = int(round(drop * n)) if drop > 0 else 0, 0, 0
        while dropped < target and tries < n:
            tries, gl = tries + 1, int(rng.integers(g_lo, g_hi + 1))
            st = int(rng.integers(0, max(1, n - gl + 1)))
            for t in range(st, min(n, st + gl)):
                if xy[t] is not None:
                    xy[t], dropped = None, dropped + 1
    return out


def _prf(tp: int, fp: int, fn: int) -> tuple[float | None, float | None]:
    return (tp / (tp + fp) if tp + fp else None), (tp / (tp + fn) if tp + fn else None)


def score(events: list[dict[str, Any]], truth: list[dict[str, Any]], min_overlap: float = 0.3) -> dict[str, Any]:
    """Greedy 1-to-1 matching by largest overlap; report per-kind and overall precision/recall/f1."""
    cands: list[tuple[float, int, int]] = []
    for i, ev in enumerate(events):
        ec = set(ev.get("customers", []))
        for j, tr in enumerate(truth):
            if ev["kind"] != tr["kind"] or (tr.get("staff") is not None and ev.get("staff") != tr.get("staff")):
                continue
            tc = set(tr.get("customers", []))
            if (ec or tc) and not (ec & tc):
                continue
            shorter = min(ev["b"] - ev["a"], tr["b"] - tr["a"])
            ov = max(0.0, min(ev["b"], tr["b"]) - max(ev["a"], tr["a"])) / shorter if shorter > 0 else 0.0
            if ov >= min_overlap:
                cands.append((ov, i, j))
    used_e, used_t = set(), set()
    for _, i, j in sorted(cands, key=lambda x: -x[0]):
        if i not in used_e and j not in used_t:
            used_e.add(i)
            used_t.add(j)
    per_kind: dict[str, dict[str, Any]] = {}
    for k in sorted({e["kind"] for e in events} | {t["kind"] for t in truth}):
        tp = sum(1 for i in used_e if events[i]["kind"] == k)
        fp = sum(1 for i, e in enumerate(events) if i not in used_e and e["kind"] == k)
        fn = sum(1 for j, t in enumerate(truth) if j not in used_t and t["kind"] == k)
        p, rec = _prf(tp, fp, fn)
        per_kind[k] = {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": rec}
    p, rec = _prf(len(used_e), len(events) - len(used_e), len(truth) - len(used_t))
    f1 = (2 * p * rec / (p + rec)) if (p is not None and rec is not None and p + rec > 0) else None
    return {"per_kind": per_kind, "precision": p, "recall": rec, "f1": f1,
            "missed": [t for j, t in enumerate(truth) if j not in used_t],
            "extra": [e for i, e in enumerate(events) if i not in used_e]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--truth", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--noise", type=float, default=0.0)
    a = p.parse_args()
    scene = noisy(json.loads(a.scene.read_text()), sigma=a.noise) if a.noise > 0 else json.loads(a.scene.read_text())
    events = detect(scene)
    sc = score(events, json.loads(a.truth.read_text())["events"]) if a.truth else None
    a.out.write_text(json.dumps({"schema": "interactions/1", "scene": scene.get("scene", ""), "noise_m": a.noise, "rules": RULES,
                                 "events": events, "score": sc}, indent=1))


if __name__ == "__main__":
    main()
