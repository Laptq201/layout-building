"""Simulated retail store with all four classes and simulated customers: a product demo, NOT a reconstruction result.

The store is described as a store_map-like dict (8 shelves with 3D evidence, 2 counters, 3 furniture pieces, 2 entrances) and goes
through the same adapter (retail_layout.build_layout), renderer (layout_svg) and behaviour layers (heatmap) as real scenes, so the
demo shows exactly what a reconstructed store would be turned into. Customers are simulated: they enter, visit a few weighted shelves
(walking around obstacles on a grid path, standing at the shelf front), queue at a checkout and leave. Every output is labelled
"simulated". Fixed seed, deterministic.

Usage:
    python -m camera2d.retail_demo --out DIR [--customers 60] [--seed 7]
"""
from __future__ import annotations

import argparse
import heapq
import json
from pathlib import Path

import cv2
import numpy as np

from camera2d import heatmap, layout_svg
from camera2d.retail_layout import build_layout

FPS = 15.0
W, H = 12.0, 8.0


def rect(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def simulated_store() -> dict:
    obs, k = [], 0

    def add(poly, **kw):
        nonlocal k
        obs.append({"id": k, "kind": "obstacle", "polygon": poly, "corners": poly, **kw})
        k += 1
    for y0 in (6.4, 4.4):                                          # two rows of 3 gondola shelves
        for x0 in (1.5, 5.0, 8.5):
            add(rect(x0, y0, x0 + 3.0, y0 + 0.6), source="tri", **{"class": "cabinet"}, points=1500, faces=2)
    add(rect(11.2, 0.8, 11.8, 4.0), source="tri", **{"class": "cabinet"}, points=900, faces=1)   # wall shelf
    add(rect(4.3, 1.2, 5.7, 1.8), source="furniture", **{"class": "counter"}, z_m=0.9)           # checkouts
    add(rect(4.3, 2.4, 5.7, 3.0), source="furniture", **{"class": "counter"}, z_m=0.9)
    add(rect(1.5, 2.8, 2.7, 3.6), source="furniture", **{"class": "furniture"}, z_m=0.75)        # Zone X pieces
    add(rect(8.9, 2.4, 9.7, 3.2), source="furniture", **{"class": "furniture"}, z_m=0.75)
    add(rect(9.9, 2.4, 10.5, 3.2), source="furniture", **{"class": "furniture"}, z_m=0.75)
    b = rect(0, 0, W, H)
    return {"scene": "SIMULATED retail store", "units": "m", "outline": [b], "floor_seen": [{"exterior": b, "holes": []}],
            "floor_unknown": [], "obstacles": obs, "zones": [],
            "entrances": [{"p1": [1.0, 0.0], "p2": [2.6, 0.0], "center": [1.8, 0.0], "width_m": 1.6, "events": 0, "evidence": "simulated"},
                          {"p1": [8.5, 0.0], "p2": [10.1, 0.0], "center": [9.3, 0.0], "width_m": 1.6, "events": 0, "evidence": "simulated"}]}


def astar(blocked: np.ndarray, start, goal):
    """8-connected A* on a boolean grid (True = blocked); cells are (row, col). Returns a list of cells or None."""
    ny, nx = blocked.shape
    h = lambda a: np.hypot(a[0] - goal[0], a[1] - goal[1])
    openq, g, prev = [(h(start), start)], {start: 0.0}, {}
    while openq:
        _, cur = heapq.heappop(openq)
        if cur == goal:
            path = [cur]
            while cur in prev:
                cur = prev[cur]
                path.append(cur)
            return path[::-1]
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if dr == dc == 0:
                    continue
                n = (cur[0] + dr, cur[1] + dc)
                if not (0 <= n[0] < ny and 0 <= n[1] < nx) or blocked[n]:
                    continue
                ng = g[cur] + np.hypot(dr, dc)
                if ng < g.get(n, 1e18):
                    g[n], prev[n] = ng, cur
                    heapq.heappush(openq, (ng + h(n), n))
    return None


def simulate(L: dict, customers: int = 60, seed: int = 7, cell: float = 0.1, inflate: float = 0.3) -> dict:
    """Simulated customers -> {frame: [{"object id", "3d location"}]} (same format as MMPTrack ground truth)."""
    rng = np.random.default_rng(seed)
    blocked = np.zeros((int(H / cell), int(W / cell)), np.uint8)
    for o in L["shelves"] + L["checkouts"]:
        cv2.fillPoly(blocked, [np.round(np.asarray(o["polygon"]) / cell).astype(np.int32)], 1)
    for z in L["zone_x"]:
        for f in z["footprints"]:
            cv2.fillPoly(blocked, [np.round(np.asarray(f) / cell).astype(np.int32)], 1)
    k = int(round(inflate / cell))
    blocked = cv2.dilate(blocked, np.ones((2 * k + 1, 2 * k + 1), np.uint8)).astype(bool)
    blocked[0, :] = blocked[-1, :] = blocked[:, 0] = blocked[:, -1] = True
    free = lambda p: (min(max(int(p[1] / cell), 1), blocked.shape[0] - 2), min(max(int(p[0] / cell), 1), blocked.shape[1] - 2))

    def route(a, b):
        ca, cb = free(a), free(b)
        for c in (ca, cb):
            blocked[c] = False
        p = astar(blocked, ca, cb)
        return [(c[1] * cell + cell / 2, c[0] * cell + cell / 2) for c in p] if p else [a, b]

    front = []                                                      # (shelf id, standing point, popularity weight)
    for s in L["shelves"]:
        c = np.asarray(s["oriented_rect"]["center"])
        y = 6.0 if c[1] > 6 else (5.4 if c[1] > 4.5 else None)
        pt = (c[0], y) if y else (10.8, c[1])
        front.append((s["id"], pt))
    weights = rng.dirichlet(np.ones(len(front)) * 1.2)
    queues = [(6.4, 1.5), (6.4, 2.7)]
    exits = [np.asarray(p["center"]) for p in L["portals"]]
    frames: dict = {}
    step = 1.2 / FPS
    for cid in range(customers):
        t = int(rng.uniform(0, 14 * 60 * FPS))
        pos = np.asarray(L["portals"][0]["center"]) + [0, 0.3]
        stops = [(front[i][1], rng.uniform(5, 25)) for i in rng.choice(len(front), rng.integers(2, 5), replace=False, p=weights)]
        stops.append((queues[rng.integers(2)], rng.uniform(15, 50)))
        stops.append((tuple(exits[1] + [0, 0.3]), 0.0))
        way = []
        cur = tuple(pos)
        for pt, dwell in stops:
            way += [(q, 0.0) for q in route(cur, pt)] + [(pt, dwell)]
            cur = pt
        p = np.asarray(way[0][0], float)
        for (q, dwell) in way:
            q = np.asarray(q, float)
            while np.linalg.norm(q - p) > step:
                p = p + (q - p) / np.linalg.norm(q - p) * step * rng.uniform(0.8, 1.1)
                frames.setdefault(t, []).append({"object id": cid, "3d location": [float(p[0] + rng.normal(0, 0.02)), float(p[1] + rng.normal(0, 0.02)), 0.0]})
                t += 1
            for _ in range(int(dwell * FPS)):
                frames.setdefault(t, []).append({"object id": cid, "3d location": [float(p[0] + rng.normal(0, 0.04)), float(p[1] + rng.normal(0, 0.04)), 0.0]})
                t += 1
    return {str(f): v for f, v in sorted(frames.items())}


def run(out: Path, customers: int = 60, seed: int = 7) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    store = simulated_store()
    L0 = build_layout(store, gap_m=0.8)
    gt = simulate(L0, customers, seed)
    (out / "simulated_tracks.json").write_text(json.dumps(gt))
    from camera2d import demo_html, track_refine
    from camera2d.entrances import load_tracks
    tracks = load_tracks(out / "simulated_tracks.json")
    ev = track_refine.evaluate(store, tracks)                       # same track evidence step as for a real scene
    L = build_layout(store, gap_m=0.8, persistence=ev, walked=track_refine.walked_polygons(tracks))
    L["scene"] = "SIMULATED retail store (illustrative)"
    (out / "retail_layout.json").write_text(json.dumps(L, indent=1))
    layout_svg.write_all(L, out)
    h = heatmap.run(L, tracks, out, FPS, "simulated customers")
    (out / "demo.html").write_text(demo_html.build(
        L, tracks, FPS, "SIMULATED: illustrative store and customers, not a reconstruction result",
        ["Layout, customers and every number are simulated; they show what the product would display.",
         "Walkable floor is confirmed where simulated customers walked."], ev))
    return {"counts": L["counts"], "warnings": L["warnings"], "persons": h["persons"], "engagement": h["engagement"]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--customers", type=int, default=60)
    p.add_argument("--seed", type=int, default=7)
    a = p.parse_args()
    r = run(a.out, a.customers, a.seed)
    print(r["counts"], r["warnings"], f"{r['persons']} simulated customers")
    for e in r["engagement"]:
        print(f"  {e['id']}: {e['slow_person_seconds']} slow person-s, {e['visitors']} visitors")


if __name__ == "__main__":
    main()
