"""Entrances from people tracks: where tracks are born or die on the store outline, drawn on the layout.

A track that appears (or vanishes) away from the clip edges starts (ends) at a door. Clusters of such births and
deaths lying on an outline edge mark an entrance. The core takes a plain track list ({track_id: [(frame, x, y)]},
world metres), so MMPTrack ground truth and later our own detector + tracker feed the same code.

1. track_events: split tracks at gaps, keep pieces >= min_len points, births/deaths away from the clip edges.
2. cluster_points: greedy mean-shift over the events.
3. find_entrances: keep clusters with >= min_events events. Two modes:
   - store["main_map"] present: anchor the cluster on the nearest point of the main map boundary (within snap_m),
     take the direction from the outline edge that people walk across there (walking direction of the cluster's
     tracks right after birth / before death; nearest outline edge if they never move), span the events projected
     on it (widened to min_width, not clipped to the edge). Items carry "anchor": "main".
   - no main_map: snap the cluster to the nearest outline edge within snap_m, project its events onto that edge,
     widen to min_width and clip to the edge. Items carry "anchor": "outline".
   Overlapping spans on the same outline edge are merged in both modes.

Usage:
    python -m camera2d.entrances --scene-dir data/mmp/<scene> --map data/output/bev/<scene>/store_map.json
    python -m camera2d.entrances --scene-dir data/mmp/<scene> --map <store_map.json> --png out.png
Reads <scene-dir>/ground_truth.json ({frame: [{"object id", "3d location": [x, y, z]}, ...]}), adds "entrances"
and counts["entrances"] to the store json, rewrites it and re-renders the drawing (vectorize_map.render).
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import cv2
import numpy as np

from camera2d.vectorize_map import render

log = logging.getLogger(__name__)

MEAN_SHIFT_ITERS = 5


def track_events(tracks: dict, edge_frames: int = 30, gap_frames: int = 30, min_len: int = 5,
                 motions: list | None = None) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """tracks {id: [(frame, x, y), ...]} -> (births, deaths), each a list of xy arrays (2,).

    A track is split where it is missing for more than gap_frames consecutive frames. A piece with >= min_len
    points gives a birth at its first point if that frame is > first clip frame + edge_frames, and a death at its
    last point if that frame is < last clip frame - edge_frames (clip frames = min / max over all tracks).
    With a motions list, it receives one unit vector per event, births first then deaths (the order of
    births + deaths): the walking direction into the room, from the event to the first point of the piece 0.5 m away
    (or its farthest point); a zero vector when the piece never moves."""
    frames = [f for pts in tracks.values() for f, _, _ in pts]
    if not frames:
        return [], []
    first, last = min(frames), max(frames)
    births, deaths, b_mov, d_mov = [], [], [], []
    for pts in tracks.values():
        if not pts:
            continue
        pts = sorted(pts, key=lambda p: p[0])
        pieces, cur = [], [pts[0]]
        for prev, nxt in zip(pts, pts[1:]):
            if nxt[0] - prev[0] - 1 > gap_frames:  # frames missing between the two points
                pieces.append(cur)
                cur = []
            cur.append(nxt)
        pieces.append(cur)
        for piece in pieces:
            if len(piece) < min_len:
                continue
            f0, x0, y0 = piece[0]
            f1, x1, y1 = piece[-1]
            P = np.array([(x, y) for _, x, y in piece], float)
            if f0 > first + edge_frames:
                births.append(P[0])
                b_mov.append(_walk_dir(P))
            if f1 < last - edge_frames:
                deaths.append(P[-1])
                d_mov.append(_walk_dir(P[::-1]))
    if motions is not None:
        motions.extend(b_mov + d_mov)
    return births, deaths


def _walk_dir(P: np.ndarray, motion_m: float = 0.5) -> np.ndarray:
    """Unit vector from P[0] to the first point of P at least motion_m away (else to the farthest point)."""
    D = np.linalg.norm(P - P[0], axis=1)
    far = np.nonzero(D >= motion_m)[0]
    j = int(far[0]) if len(far) else int(np.argmax(D))
    return (P[j] - P[0]) / D[j] if D[j] > 0 else np.zeros(2)


def _sq_dist(Q: np.ndarray, c: np.ndarray) -> np.ndarray:
    return ((Q - c) ** 2).sum(1)


def _neighbour_counts(Q: np.ndarray, r2: float, chunk: int = 256) -> np.ndarray:
    """Number of points (itself included) within sqrt(r2) of each point, computed in row blocks."""
    counts = np.empty(len(Q), int)
    for s in range(0, len(Q), chunk):
        d2 = ((Q[s:s + chunk, None, :] - Q[None, :, :]) ** 2).sum(-1)
        counts[s:s + chunk] = (d2 <= r2).sum(1)
    return counts


def cluster_points(P: np.ndarray, radius: float = 0.6) -> list[tuple[np.ndarray, np.ndarray]]:
    """Greedy mean-shift. Repeatedly take the remaining point with most remaining neighbours within radius, shift
    its centre to the mean of the remaining points within radius (5 iterations), assign those points.
    Returns [(centre, member_index_array into P)], most members first."""
    P = np.asarray(P, float).reshape(-1, 2)
    r2 = radius * radius
    remaining = np.ones(len(P), bool)
    out = []
    while remaining.any():
        idx = np.flatnonzero(remaining)
        seed = idx[int(np.argmax(_neighbour_counts(P[idx], r2)))]
        c = P[seed].copy()
        for _ in range(MEAN_SHIFT_ITERS):
            near = _sq_dist(P[idx], c) <= r2
            if near.any():
                c = P[idx[near]].mean(0)
        members = np.union1d(idx[_sq_dist(P[idx], c) <= r2], [seed]).astype(int)
        remaining[members] = False
        out.append((c, members))
    out.sort(key=lambda t: -len(t[1]))
    return out


def _closest_on_segment(c: np.ndarray, A: np.ndarray, B: np.ndarray) -> tuple[np.ndarray, float]:
    """(point on segment AB nearest to c, its distance to c)."""
    AB = B - A
    L2 = float(AB @ AB)
    t = 0.0 if L2 == 0 else float(np.clip((c - A) @ AB / L2, 0.0, 1.0))
    q = A + t * AB
    return q, float(np.linalg.norm(c - q))


def _nearest_edge(c: np.ndarray, outline: list) -> tuple | None:
    """(distance, poly_index, edge_index, A, B) of the outline edge nearest to c, or None without edges."""
    best = None
    for pi, poly in enumerate(outline):
        V = np.asarray(poly, float).reshape(-1, 2)
        for ei in range(len(V)):
            A, B = V[ei], V[(ei + 1) % len(V)]
            d = _closest_on_segment(c, A, B)[1]
            if best is None or d < best[0]:
                best = (d, pi, ei, A, B)
    return best


def _nearest_on_rings(c: np.ndarray, rings: list) -> tuple[float, np.ndarray] | None:
    """(distance, point) of the point on the closed rings nearest to c, or None without edges."""
    best = None
    for ring in rings:
        V = np.asarray(ring, float).reshape(-1, 2)
        for ei in range(len(V)):
            q, d = _closest_on_segment(c, V[ei], V[(ei + 1) % len(V)])
            if best is None or d < best[0]:
                best = (d, q)
    return best


def _edge_across_motion(q: np.ndarray, M: np.ndarray, outline: list) -> tuple | None:
    """Outline edge (as _nearest_edge) that people walk across at q: every outline edge is scored by how
    perpendicular the walking directions M (unit vectors, n x 2) are to it, sum |M @ normal|; among the edges with
    the top score (parallel ones tie) the one nearest to q wins. None without motion or without outline edges."""
    if not len(M) or not np.abs(M).sum():
        return None
    scored = []
    for pi, poly in enumerate(outline):
        V = np.asarray(poly, float).reshape(-1, 2)
        for ei in range(len(V)):
            A, B = V[ei], V[(ei + 1) % len(V)]
            L = float(np.linalg.norm(B - A))
            if L == 0:
                continue
            normal = np.array([-(B - A)[1], (B - A)[0]]) / L
            scored.append((float(np.abs(M @ normal).sum()), _closest_on_segment(q, A, B)[1], pi, ei, A, B))
    if not scored:
        return None
    top = max(t[0] for t in scored)
    return min((t[1:] for t in scored if t[0] >= 0.95 * top), key=lambda t: t[0])


def _widen(t0: float, t1: float, min_width: float) -> tuple[float, float]:
    """Widen [t0, t1] symmetrically to at least min_width."""
    if t1 - t0 >= min_width:
        return t0, t1
    mid = (t0 + t1) / 2
    return mid - min_width / 2, mid + min_width / 2


def _clip_to_edge(t0: float, t1: float, L: float) -> tuple[float, float]:
    """Shift [t0, t1] inside [0, L] keeping its width, then clip to it."""
    if t0 < 0:
        t1, t0 = t1 - t0, 0.0
    if t1 > L:
        t0, t1 = max(0.0, t0 - (t1 - L)), L
    return max(t0, 0.0), min(t1, L)


def find_entrances(tracks: dict, store: dict, radius: float = 0.6, min_events: int = 3,
                   snap_m: float = 1.0, min_width: float = 0.9) -> list[dict]:
    """Entrance segments from the births/deaths of tracks (see module docstring). With store["main_map"] the
    segments are anchored on the main map boundary, otherwise on the store outline."""
    motions: list = []
    births, deaths = track_events(tracks, motions=motions)
    n_b = len(births)
    mov = np.array(motions, float).reshape(-1, 2)
    ev = np.array(births + deaths, float).reshape(-1, 2)
    outline = store.get("outline", [])
    rings = [m["exterior"] for m in store.get("main_map") or []]
    anchor = "main" if rings else "outline"
    items = []
    for c, members in cluster_points(ev, radius):
        if len(members) < min_events:
            continue
        near = _nearest_edge(c, outline)
        if rings:
            hit = _nearest_on_rings(c, rings)
            if hit is None or hit[0] > snap_m or near is None:
                log.info("entrance cluster at (%.2f, %.2f) with %d events skipped: no main map or outline edge "
                         "within %.2f m", c[0], c[1], len(members), snap_m)
                continue
            dist, origin = hit
            near = _edge_across_motion(origin, mov[members], outline) or near
        elif near is None or near[0] > snap_m:
            log.info("entrance cluster at (%.2f, %.2f) with %d events skipped: no outline edge within %.2f m",
                     c[0], c[1], len(members), snap_m)
            continue
        else:
            dist, origin = near[0], near[3]
        _, pi, ei, A, B = near
        L = float(np.linalg.norm(B - A))
        if L == 0:
            continue
        u = (B - A) / L
        along = float((origin - A) @ u)          # distance of the anchor along the edge from A
        n = (origin - A) - along * u             # offset of the anchor line from the edge line
        t = (ev[members] - origin) @ u
        t0, t1 = _widen(float(t.min()), float(t.max()), min_width)
        if not rings:  # outline mode: origin is A, so along = 0 and the span is clipped to the edge
            t0, t1 = _clip_to_edge(t0, t1, L)
        nb = int((members < n_b).sum())
        items.append({"A": A, "u": u, "n": n, "s0": along + t0, "s1": along + t1, "edge": [pi, ei],
                      "events": len(members), "births": nb, "deaths": len(members) - nb,
                      "dist": dist, "anchor": anchor})

    # merge overlapping spans on the same edge (s = distance along u from A); the anchor line of the item with
    # more events is kept
    by_edge: dict[tuple, list[dict]] = {}
    for it in items:
        by_edge.setdefault(tuple(it["edge"]), []).append(it)
    merged = []
    for group in by_edge.values():
        group.sort(key=lambda it: it["s0"])
        cur = None
        for it in group:
            if cur is not None and it["s0"] < cur["s1"]:
                if it["events"] > cur["events"]:
                    cur["dist"], cur["n"] = it["dist"], it["n"]
                cur["s1"] = max(cur["s1"], it["s1"])
                for k in ("events", "births", "deaths"):
                    cur[k] += it[k]
            else:
                cur = dict(it)
                merged.append(cur)

    out = []
    for m in sorted(merged, key=lambda it: -it["events"]):
        p1 = m["A"] + m["s0"] * m["u"] + m["n"]
        p2 = m["A"] + m["s1"] * m["u"] + m["n"]
        out.append({"p1": np.round(p1, 3).tolist(), "p2": np.round(p2, 3).tolist(),
                    "center": np.round((p1 + p2) / 2, 3).tolist(),
                    "width_m": round(m["s1"] - m["s0"], 3), "events": m["events"], "births": m["births"],
                    "deaths": m["deaths"], "edge": m["edge"], "dist_m": round(m["dist"], 3),
                    "evidence": "tracks", "anchor": m["anchor"]})
    return out


def load_tracks(gt_path: Path) -> dict:
    """MMPTrack-style ground_truth.json -> {object id: [(frame, x, y), ...]} (world metres)."""
    gt = json.loads(gt_path.read_text())
    tracks: dict = {}
    for frame, objs in gt.items():
        for o in objs:
            x, y, _ = o["3d location"]
            tracks.setdefault(o["object id"], []).append((int(frame), float(x), float(y)))
    return tracks


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scene-dir", type=Path, required=True, help="folder with MMPTrack-style ground_truth.json")
    p.add_argument("--map", type=Path, required=True, help="store_map.json to update")
    p.add_argument("--png", type=Path, default=None, help="drawing to write (default: store_map.png next to --map)")
    a = p.parse_args()
    store = json.loads(a.map.read_text())
    entrances = find_entrances(load_tracks(a.scene_dir / "ground_truth.json"), store)
    store["entrances"] = entrances
    store.setdefault("counts", {})["entrances"] = len(entrances)
    a.map.write_text(json.dumps(store, indent=1))
    cv2.imwrite(str(a.png or a.map.with_name("store_map.png")), render(store))
    print(f"ENTRANCES {store.get('scene', a.scene_dir.name)} {json.dumps(entrances)}")


if __name__ == "__main__":
    main()
