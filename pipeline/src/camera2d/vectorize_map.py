"""Step 4: turn the step-3 bird's-eye rasters into a vector floor plan (store_map.json + a CAD-style drawing).

Input: <bev>/<scene>/bev.npz from homography.py (floor_votes, obstacle_contact, wall_contact, x0, y1, cm_per_px).

1. Clean floor: open away thin far-away streaks, keep pieces >= 1 m^2, close small gaps, fill holes -> envelope.
2. Manhattan orientation: dominant edge direction of the floor (mod 90 deg). Warehouses are rectilinear,
   so every wall and rack below is axis-aligned in that rotated frame.
3. Outline: rasterise the envelope on a 25 cm grid in the rotated frame -> rectilinear polygon(s).
   Each edge is a "wall" if wall-contact points lie along it, else a "boundary" (edge of what cameras see).
4. Obstacles: holes in the floor (floor hidden by a rack and its shadow) next to obstacle-contact points
   -> rectilinear polygons (`polygon`, the hole's shape) plus their Manhattan-aligned bounding box (`corners`).
   Contact clusters with no hole -> thin rectangles along
   the edge. Holes without any contact -> "occluded" (undetected rack, or just not seen).
   Contact points are clustered by linking points closer than `eps` (single-linkage, i.e. DBSCAN with
   min_samples=1, done with a dilation + connected components on the raster).
   Optional (multi-view hull, see homography.build_bev): `outline_min_votes` (outline from floor seen by >= k
   cameras, plus the hull) and `obstacle_source` "hull" / "both" (obstacles from the hull layer instead of, or
   in addition to, the holes).

5. obstacle_source "tri" (optional, shelf_points.py): shelf boxes from the triangulated FlexGlue points that lie on
   obstacle masks. Faces -> pairs (double-sided shelves, thickness d_est) -> single faces extruded away from the
   seen floor -> carved by free space. Holes are then used only as occluded items.

Usage:
    python -m camera2d.vectorize_map --bev data/output/bev            # every scene in the folder
    python -m camera2d.vectorize_map --bev data/output/bev --scene Warehouse_008
    python -m camera2d.vectorize_map --bev data/output/bev --scene Retail_0 --outline-min-votes 2 \
        --obstacle-source both
"""
from __future__ import annotations

import argparse
import json
import logging
from itertools import combinations
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- raster helpers (map pixels, y down)

def disk(r_px: float) -> np.ndarray:
    r = max(1, int(round(r_px)))
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def fill_holes(mask: np.ndarray) -> np.ndarray:
    m = np.pad(mask.astype(np.uint8), 1)
    ff = m.copy()
    cv2.floodFill(ff, None, (0, 0), 1)
    return (m | (1 - ff)).astype(bool)[1:-1, 1:-1]


def keep_big(mask: np.ndarray, min_px: int) -> np.ndarray:
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    keep = np.zeros(n, bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= min_px
    return keep[lab]


def clean_floor(votes: np.ndarray, cm: float, open_cm: float = 15, min_m2: float = 1.0,
                close_cm: float = 50) -> tuple[np.ndarray, np.ndarray]:
    """-> (floor, envelope). floor: seen walkable cells; envelope: floor with gaps/holes filled."""
    floor = cv2.morphologyEx((votes > 0).astype(np.uint8), cv2.MORPH_OPEN, disk(open_cm / cm)).astype(bool)
    floor = keep_big(floor, int(min_m2 * 1e4 / cm ** 2))
    env = cv2.morphologyEx(floor.astype(np.uint8), cv2.MORPH_CLOSE, disk(close_cm / cm)).astype(bool)
    return floor, fill_holes(env)


def manhattan_angle(mask: np.ndarray) -> float:
    """Dominant edge direction of a mask, in radians in [0, pi/2) (map pixel frame)."""
    f = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), 2)
    gx, gy = cv2.Sobel(f, cv2.CV_32F, 1, 0), cv2.Sobel(f, cv2.CV_32F, 0, 1)
    mag = np.hypot(gx, gy)
    sel = mag > 0.05 * mag.max() if mag.max() > 0 else mag > 0
    if not sel.any():
        return 0.0
    ang = np.mod(np.arctan2(gy[sel], gx[sel]), np.pi / 2)
    hist = np.bincount((np.degrees(ang) * 2).astype(int) % 180, weights=mag[sel], minlength=180)  # 0.5 deg bins
    hist = np.convolve(np.r_[hist[-4:], hist, hist[:4]], np.ones(9), "valid")  # circular +-2 deg smoothing
    peak = np.radians((np.argmax(hist) + 0.5) / 2.0)
    # refine: weighted circular mean (period 90 deg -> multiply angles by 4) of the edges within 3 deg of the peak
    d = np.mod(ang - peak + np.pi / 4, np.pi / 2) - np.pi / 4
    near = np.abs(d) < np.radians(3)
    if near.any():
        w = mag[sel][near]
        peak += np.arctan2((w * np.sin(4 * d[near])).sum(), (w * np.cos(4 * d[near])).sum()) / 4
    return float(np.mod(peak, np.pi / 2))


def rot(pts: np.ndarray, a: float) -> np.ndarray:
    """Rotate (N,2) points by -a: map frame -> Manhattan frame (and rot(p, -a) goes back)."""
    c, s = np.cos(a), np.sin(a)
    return np.asarray(pts, float) @ np.array([[c, -s], [s, c]])


# ---------------------------------------------------------------- outline (rectilinear polygons)

def _drop_collinear(p: np.ndarray, tol: float = 1e-6) -> np.ndarray:
    keep = []
    n = len(p)
    for i in range(n):
        a, b, c = p[i - 1], p[i], p[(i + 1) % n]
        if np.linalg.norm(b - a) < tol:
            continue  # duplicate
        if abs((b - a)[0] * (c - b)[1] - (b - a)[1] * (c - b)[0]) < tol:
            continue  # b lies on the line a-c
        keep.append(b)
    return np.array(keep)


def _drop_collinear_tracked(p: np.ndarray, infos: list, tol: float = 1e-6) -> tuple[np.ndarray, list]:
    """_drop_collinear that also tracks one info per edge (edge i runs p[i] -> p[i+1]). A removed vertex merges
    its edges into one: the merged edge keeps the info of the longest of the edges it replaces."""
    p = np.asarray(p, float)
    n = len(p)
    keep = []
    for i in range(n):
        a, b, c = p[i - 1], p[i], p[(i + 1) % n]
        if np.linalg.norm(b - a) < tol:
            continue  # duplicate
        if abs((b - a)[0] * (c - b)[1] - (b - a)[1] * (c - b)[0]) < tol:
            continue  # b lies on the line a-c
        keep.append(i)
    if not keep or len(keep) == n:
        return (p[keep] if keep else p), ([infos[i] for i in keep] if keep else list(infos))
    new_infos = []
    for t, j in enumerate(keep):
        k = keep[(t + 1) % len(keep)]
        best, best_len, idx = j, -1.0, j
        while True:  # original edges j .. k-1 are replaced by one edge j -> k
            length = np.linalg.norm(p[(idx + 1) % n] - p[idx])
            if length > best_len:
                best, best_len = idx, length
            idx = (idx + 1) % n
            if idx == k:
                break
        new_infos.append(infos[best])
    return p[keep], new_infos


def remove_steps_tracked(p: np.ndarray, infos: list, min_edge: float) -> tuple[np.ndarray, list]:
    """remove_steps that also returns the edge infos aligned with the new polygon (see _drop_collinear_tracked)."""
    p, infos = _drop_collinear_tracked(np.asarray(p, float), list(infos))
    for _ in range(4 * len(p)):
        n = len(p)
        if n <= 4:
            break
        lens = np.linalg.norm(np.roll(p, -1, axis=0) - p, axis=1)
        i = int(np.argmin(lens))
        if lens[i] >= min_edge:
            break
        j, k = (i + 1) % n, (i + 2) % n  # edge i: p[i] -> p[j]
        prev_len, next_len = lens[i - 1], lens[j]
        axis = 0 if abs(p[j, 0] - p[i, 0]) > abs(p[j, 1] - p[i, 1]) else 1  # coordinate that varies along edge i
        # neighbours are perpendicular to edge i, i.e. constant in `axis`: the previous one sits at p[i, axis],
        # the next one at p[j, axis]. Move the shorter neighbour onto the longer one's line.
        if prev_len >= next_len:
            p[j, axis] = p[k, axis] = p[i, axis]
        else:
            p[i - 1, axis] = p[i, axis] = p[j, axis]
        p, infos = _drop_collinear_tracked(p, infos)
    return p, infos


def remove_steps(p: np.ndarray, min_edge: float) -> np.ndarray:
    """Rectilinear polygon (axis-aligned edges) -> same polygon without edges shorter than min_edge.
    Consecutive edges alternate horizontal / vertical, so a short edge always sits between two parallel
    edges (a step): move the shorter neighbour onto the longer one's line, which removes the step."""
    return remove_steps_tracked(p, [None] * len(p), min_edge)[0]


def rectilinear_outline(env: np.ndarray, a: float, cell_px: float, min_cells: int = 32,
                        min_edge_cells: float = 2.0, opening: bool = True) -> list[np.ndarray]:
    """Envelope -> list of polygons (map px, float) whose edges are all parallel to the Manhattan axes."""
    r, c = np.nonzero(env)
    if not len(r):
        return []
    uv = rot(np.c_[c, r], a) / cell_px
    lo = np.floor(uv.min(0)) - 1
    ij = (uv - lo).astype(int)
    shape = (ij[:, 1].max() + 2, ij[:, 0].max() + 2)
    counts = np.zeros(shape, np.float32)
    np.add.at(counts, (ij[:, 1], ij[:, 0]), 1)
    occ = (counts >= 0.5 * cell_px ** 2).astype(np.uint8)
    k = np.ones((3, 3), np.uint8)
    occ = cv2.morphologyEx(occ, cv2.MORPH_CLOSE, k)
    if opening:
        occ = cv2.morphologyEx(occ, cv2.MORPH_OPEN, k)
    return _trace_grid(occ, lo, cell_px, a, min_cells, min_edge_cells)


def _trace_grid(occ: np.ndarray, lo: np.ndarray, cell_px: float, a: float, min_cells: int,
                min_edge_cells: float) -> list[np.ndarray]:
    """Occupancy grid (cells, rows = v, cols = u in the Manhattan frame, cell (0, 0) at lo) -> outer contours as
    polygons (map px) with axis-aligned edges, pieces under min_cells dropped, short steps removed.
    The contour runs through pixel centres, so at each concave corner it has a 1-pixel diagonal step; these are
    replaced by two axis-aligned steps (through the occupied corner pixel) because remove_steps assumes axis edges."""
    up = 4  # contour on a 4x upsampled grid -> vertices on cell borders within 1/8 cell
    big = cv2.resize(occ, None, fx=up, fy=up, interpolation=cv2.INTER_NEAREST)
    padded = np.pad(big, 1)
    cnts, _ = cv2.findContours(padded, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    polys = []
    for cnt in cnts:
        if cv2.contourArea(cnt) < min_cells * up * up:
            continue
        pts = cnt[:, 0, :].astype(int)
        steps = []
        for i in range(len(pts)):
            A, B = pts[i], pts[(i + 1) % len(pts)]
            steps.append(A)
            if abs(B[0] - A[0]) == 1 and abs(B[1] - A[1]) == 1:  # diagonal step A -> B: go through a corner
                occ_bx = padded[A[1], B[0]] != 0   # corner (B.x, A.y)
                occ_ay = padded[B[1], A[0]] != 0   # corner (A.x, B.y)
                corner = (B[0], A[1]) if (occ_bx or not occ_ay) else (A[0], B[1])
                steps.append(np.array(corner))
        p = (np.array(steps, float) - 1 + 0.5) / up  # cell units in the Manhattan frame
        p = _drop_collinear(p)
        p = remove_steps(p, min_edge_cells)
        if len(p) >= 4:
            polys.append(rot((p + lo) * cell_px, -a))
    return polys


def edge_support(p: np.ndarray, q: np.ndarray, pts_mask: np.ndarray, reach_px: float, step_px: float = 5) -> float:
    """Fraction of the edge p->q that has a mask pixel within reach_px."""
    near = cv2.dilate(pts_mask.astype(np.uint8), disk(reach_px)).astype(bool)
    n = max(2, int(np.linalg.norm(q - p) / step_px))
    s = np.linspace(p, q, n).round().astype(int)
    h, w = near.shape
    ok = (s[:, 0] >= 0) & (s[:, 0] < w) & (s[:, 1] >= 0) & (s[:, 1] < h)
    return float(near[s[ok, 1], s[ok, 0]].sum() / n)


def manhattanize(polys: list[np.ndarray], a: float, env: np.ndarray, max_tilt_deg: float = 10,
                 info: list[list[dict]] | None = None):
    """Chamfered outline corners -> right angles. Simplification can cut a room corner into one diagonal edge,
    but the walls on both sides of a room corner are axis-aligned. A diagonal (tilted more than `max_tilt_deg`
    from both axes) becomes two axis-aligned edges through the corner candidate that lies outside the floor
    envelope, which restores the corner the cameras did not see.
    With `info` (per polygon, per edge dicts) also returns the info re-indexed to the new edges: a split edge's
    two pieces are flagged {"split": True}, the others keep their dict, so the edge indexing stays aligned."""
    tan = np.tan(np.radians(max_tilt_deg))
    h, w = env.shape
    out, out_info = [], []
    for k, poly in enumerate(polys):
        P = rot(poly, a)  # Manhattan frame
        n = len(P)
        centre = P.mean(0)
        Q, I = [], []
        for i in range(n):
            p, q = P[i], P[(i + 1) % n]
            d = q - p
            L = np.linalg.norm(d)
            Q.append(p)
            if not (abs(d[1]) > tan * L and abs(d[0]) > tan * L):  # within the tilt limit of an axis: keep
                if info is not None:
                    I.append(info[k][i])
                continue
            cands = [np.array([q[0], p[1]]), np.array([p[0], q[1]])]
            outside = []
            for c in cands:
                col, row = rot(c[None], -a)[0].round().astype(int)
                outside.append(not (0 <= row < h and 0 <= col < w and env[row, col]))
            if outside[0] != outside[1]:
                pick = 0 if outside[0] else 1
            else:  # both or neither outside: the corner sticks out farther from the polygon's middle
                pick = int(np.argmax([np.linalg.norm(c - centre) for c in cands]))
            Q.append(cands[pick])
            I += [{"push_px": 0.0, "hit": 0.0, "split": True} for _ in range(2)]
        out.append(rot(np.array(Q), -a))
        out_info.append(I)
    return (out, out_info) if info is not None else out


def push_walls(polys: list[np.ndarray], a: float, env: np.ndarray, shadow: np.ndarray, cm: float,
               max_push_cm: float = 300, step_cm: float = 10, min_hit: float = 0.3, pct: float = 20,
               max_tilt_deg: float = 10,
               ) -> tuple[list[np.ndarray], list[list[dict]]]:
    """Move outline edges outward onto the wall base. The outline follows the floor that was seen, and goods
    along a wall hide its last 0.5-1.5 m, so outline edges sit inside the room. Behind the real wall the floor
    plane is covered by the wall's own pixels (`shadow`, see homography.build_bev): walk outward from each edge
    and stop where the shadow starts. Where goods hide the base the shadow starts later, so a low percentile
    over the edge is taken: some stretch of a long wall usually shows its base to some camera.
    Returns the moved polygons and, per polygon, per edge {"push_px", "hit"} (hit: share of the edge with a
    shadow within reach). Simplified outlines are not exactly Manhattan: edges within `max_tilt_deg` of an
    axis are pushed along that axis. A vertex shared by two edges pushed along the same axis takes their mean."""
    h, w = shadow.shape
    sh = shadow > 0
    out, info = [], []
    for poly in polys:
        P = rot(poly, a)  # Manhattan frame: axis-aligned edges
        n = len(P)
        moves, edges = [], []
        for i in range(n):
            p, q = P[i], P[(i + 1) % n]
            d = q - p
            L = np.linalg.norm(d)
            ax = 1 if abs(d[0]) >= abs(d[1]) else 0  # coordinate that is constant along the edge
            if L * cm < 50 or abs(d[ax]) > np.tan(np.radians(max_tilt_deg)) * L:
                edges.append({"push_px": 0.0, "hit": 0.0}); moves.append(None); continue
            nrm = np.zeros(2); nrm[ax] = 1.0
            mid = rot(((p + q) / 2 + nrm * (30 / cm))[None], -a)[0].round().astype(int)
            if 0 <= mid[1] < h and 0 <= mid[0] < w and env[mid[1], mid[0]]:
                nrm = -nrm  # +normal pointed into the floor
            ts = np.linspace(0.1, 0.9, max(2, int(L * cm / step_cm)))
            ds = np.arange(0, max_push_cm / cm, max(1.0, 2 / cm))
            pts = p + ts[:, None, None] * d + ds[None, :, None] * nrm   # (T, D, 2)
            m = rot(pts.reshape(-1, 2), -a).round().astype(int)
            ok = (m[:, 0] >= 0) & (m[:, 0] < w) & (m[:, 1] >= 0) & (m[:, 1] < h)
            hit = np.zeros(len(m), bool)
            hit[ok] = sh[m[ok, 1], m[ok, 0]]
            hit = hit.reshape(len(ts), len(ds))
            any_hit = hit.any(1)
            frac = float(any_hit.mean())
            push = float(np.percentile(ds[hit[any_hit].argmax(1)], pct)) if frac >= min_hit else 0.0
            edges.append({"push_px": push, "hit": round(frac, 2)})
            moves.append((i, ax, push * nrm[ax]))
        shift = np.zeros((n, 2))
        count = np.zeros((n, 2))
        for mv in moves:
            if mv:
                i, ax, delta = mv
                for j in (i, (i + 1) % n):
                    shift[j, ax] += delta
                    count[j, ax] += 1
        Q = P + shift / np.maximum(count, 1)
        out.append(rot(Q, -a))
        info.append(edges)
    return out, info


def outward_normals(P: np.ndarray) -> np.ndarray:
    """Unit outward normal of every edge P[i] -> P[i+1] of a simple polygon (same frame as P). For a positive
    shoelace area the interior lies left of each directed edge, so the outward normal is the right-hand
    perpendicular (dy, -dx); a negative area (clockwise order) flips it. Independent of the image's y-down look."""
    Q = np.roll(P, -1, axis=0)
    d = Q - P
    area2 = np.sum(P[:, 0] * Q[:, 1] - Q[:, 0] * P[:, 1])
    n = np.c_[d[:, 1], -d[:, 0]] * (1.0 if area2 > 0 else -1.0)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def _segments(pts: np.ndarray, infos: list[dict], tan: float) -> list[dict]:
    """Polygon (Manhattan frame) + one info dict per edge -> edge records for close_walls. A near-axis edge has a
    constant coordinate c along its axis ax; sgn is its outward side."""
    P = np.asarray(pts, float)
    n = len(P)
    N = outward_normals(P)
    segs = []
    for i in range(n):
        a_, b_ = P[i], P[(i + 1) % n]
        d = b_ - a_
        L = float(np.linalg.norm(d))
        ax = 1 if abs(d[0]) >= abs(d[1]) else 0
        segs.append({"a": a_, "b": b_, "d": d, "L": L, "ax": ax, "sgn": 1.0 if N[i, ax] > 0 else -1.0,
                     "c": 0.5 * (a_[ax] + b_[ax]), "near": bool(abs(d[ax]) <= tan * L),
                     "moved": False, "info": infos[i]})
    return segs


def _bridge_seg(a_: np.ndarray, b_: np.ndarray, ax: int, c: float, sgn: float) -> dict:
    """Edge created by an accepted run: a straight near-axis edge on the line (ax, c)."""
    d = b_ - a_
    return {"a": a_, "b": b_, "d": d, "L": float(np.linalg.norm(d)), "ax": ax, "sgn": sgn, "c": c, "near": True,
            "moved": True, "info": {"push_px": 0.0, "hit": 0.0, "evidence": "bridge", "bound_cm": None}}


def _jog_info(a: dict, b: dict) -> dict:
    """Info of a perpendicular jog between two parallel edges: it is a wall only where both sides are one
    (same evidence kept, the weaker support and shadow hit kept), so jogs between confirmed walls stay walls."""
    ev = a.get("evidence") if a.get("evidence") == b.get("evidence") else None
    return {"push_px": 0.0, "hit": min(a.get("hit", 0.0), b.get("hit", 0.0)), "jog": True, "evidence": ev,
            "support": min(a.get("support", 0.0), b.get("support", 0.0)), "bound_cm": None}


def _rebuild(segs: list[dict]) -> tuple[list[np.ndarray], list[dict]]:
    """Edge records (cyclic) -> polygon vertices + one info per edge (edge i runs from vertex i to i+1).
    A junction is rebuilt only where a neighbour moved, so moved edges stay on their lines: two axes -> the corner
    of the two lines; two parallel lines that differ -> a perpendicular jog (its own edge); one moved -> its line at
    the shared end. Zero-length edges are dropped together with their info."""
    pts, infos = [], []
    for m in range(len(segs)):
        p, q = segs[m - 1], segs[m]
        J = q["a"]
        if not p["moved"] and not q["moved"]:
            junction = [J]
        elif p["near"] and q["near"] and p["ax"] != q["ax"]:
            corner = np.zeros(2)
            corner[p["ax"]], corner[q["ax"]] = p["c"], q["c"]
            junction = [corner]
        elif p["near"] and q["near"]:
            ax = p["ax"]
            if abs(p["c"] - q["c"]) <= 1.0:
                v = J.copy()
                v[ax] = 0.5 * (p["c"] + q["c"])
                junction = [v]
            else:
                A, B = J.copy(), J.copy()
                A[ax], B[ax] = p["c"], q["c"]
                junction = [A, B]
        elif p["near"]:
            v = J.copy()
            v[p["ax"]] = p["c"]
            junction = [v]
        elif q["near"]:
            v = J.copy()
            v[q["ax"]] = q["c"]
            junction = [v]
        else:
            junction = [J]
        if len(junction) == 2:
            pts.append(junction[0])
            infos.append(_jog_info(p["info"], q["info"]))
            junction = junction[1:]
        pts.append(junction[0])
        infos.append(q["info"])
    t = 0
    while len(pts) > 3 and t < len(pts):  # drop zero-length edges (point t starts the edge t -> t+1)
        if np.linalg.norm(pts[(t + 1) % len(pts)] - pts[t]) < 1e-6:
            del pts[t], infos[t]
        else:
            t += 1
    return pts, infos


def close_walls(polys: list[np.ndarray], info: list[list[dict]], a: float, floor: np.ndarray, shadow: np.ndarray,
                cm: float, max_cm: float = 300, tol_cm: float = 30, min_support_cm: float = 200,
                max_tilt_deg: float = 10, line_tol_cm: float = 50) -> tuple[list[np.ndarray], list[list[dict]]]:
    """Close wall gaps only where the camera evidence allows it; one-sided snapping invents walls behind goods.
    1. "bracket": an unconfirmed edge whose shadow (>= 30% of its rows) lies behind a wall line confirmed
       elsewhere moves onto the nearest consistent line: the seen floor does not reach it, and the shadow does not
       start in front of it. The wall lies between seen floor and shadow.
    2. "bridge": a run of unconfirmed edges between confirmed edges (base or bracket) is replaced by one edge on
       the common line (same axis and side, lines within line_tol_cm), or by the two edges of the corner of two
       orthogonal confirmed walls. Literature (HorizonNet, Floor-SP) only hallucinates an occluded wall when the
       walls on both sides agree. It is accepted only if the new path cuts no seen floor, has no shadow in front
       of it, only adds area, and stays within max_cm of the old run.
    Input: polygons after manhattanize(info=...) following push_walls (same indexing)."""
    h, w = shadow.shape
    sh = shadow > 0
    fl = floor > 0
    tol, min_px, max_px, line_tol = tol_cm / cm, min_support_cm / cm, max_cm / cm, line_tol_cm / cm
    ds = np.arange(0, max_px, max(1.0, 2 / cm))  # walk outward, px
    tan = np.tan(np.radians(max_tilt_deg))

    def to_map(pts):  # Manhattan-frame points -> (col, row) ints and an in-bounds mask
        m = rot(pts.reshape(-1, 2), -a).round().astype(int)
        return m, (m[:, 0] >= 0) & (m[:, 0] < w) & (m[:, 1] >= 0) & (m[:, 1] < h)

    inner_k = disk(tol)  # structuring element, built once

    def crop_box(pts, pad: int) -> tuple[int, int, int, int]:
        """(r0, r1, c0, c1) map-pixel box around Manhattan-frame points, padded and clipped to the image."""
        M = rot(np.asarray(pts, float).reshape(-1, 2), -a)
        c0, r0 = (int(v) for v in np.floor(M.min(0)))
        c1, r1 = (int(v) for v in np.ceil(M.max(0)))
        return max(r0 - pad, 0), min(r1 + pad + 1, h), max(c0 - pad, 0), min(c1 + pad + 1, w)

    def mask_crop(pts, box) -> np.ndarray:
        r0, r1, c0, c1 = box
        m = np.zeros((r1 - r0, c1 - c0), np.uint8)
        P = np.round(rot(np.asarray(pts, float), -a)).astype(np.int32) - np.array([c0, r0], np.int32)
        cv2.fillPoly(m, [P], 1)
        return m.astype(bool)

    segs_all = [_segments(rot(poly, a), [dict(info[k][i], evidence="base" if info[k][i]["hit"] >= 0.5 else None)
                                         for i in range(len(poly))], tan) for k, poly in enumerate(polys)]

    # wall lines: confirmed (base) edges clustered per (axis, outward side) along their constant coordinate
    groups = {}
    for segs in segs_all:
        for e in segs:
            if e["near"] and e["info"]["hit"] >= 0.5:
                groups.setdefault((e["ax"], e["sgn"]), []).append(e)
    lines = []  # dicts: ax, sgn, coord (px), sup (px)
    for (ax, sgn), mem in groups.items():
        mem.sort(key=lambda e: e["c"])
        clusters = [[mem[0]]]
        for e in mem[1:]:
            if e["c"] - clusters[-1][-1]["c"] <= tol:
                clusters[-1].append(e)
            else:
                clusters.append([e])
        for cl in clusters:
            sup = sum(e["L"] for e in cl)
            lines.append({"ax": ax, "sgn": sgn, "coord": sum(e["c"] * e["L"] for e in cl) / sup, "sup": sup})

    def sample(e):
        """Rows along the edge (t in 0.1..0.9, ~10 cm apart): u = distance of the first shadow pixel outward
        (inf if none), l = distance of the last seen-floor pixel outward (0 if none), has_u = shadow found."""
        ts = np.linspace(0.1, 0.9, max(2, int(e["L"] * cm / 10)))
        nrm = np.zeros(2)
        nrm[e["ax"]] = e["sgn"]
        pts = e["a"] + ts[:, None, None] * e["d"] + ds[None, :, None] * nrm  # (T, D, 2)
        m, ok = to_map(pts)
        shd = np.zeros(len(m), bool)
        flr = np.zeros(len(m), bool)
        shd[ok] = sh[m[ok, 1], m[ok, 0]]
        flr[ok] = fl[m[ok, 1], m[ok, 0]]
        shd, flr = shd.reshape(len(ts), len(ds)), flr.reshape(len(ts), len(ds))
        has_u = shd.any(1)
        u = np.where(has_u, ds[shd.argmax(1)], np.inf)
        last = len(ds) - 1 - flr[:, ::-1].argmax(1)
        l = np.where(flr.any(1), ds[last], 0.0)
        return u, l, has_u

    # 1. bracket decisions (edges are updated in place: c = new line, info = bracket)
    for segs in segs_all:
        for e in segs:
            if not e["near"] or e["info"]["hit"] >= 0.5 or e["L"] * cm < 50:
                continue
            cands = []
            for ln in lines:
                if ln["ax"] != e["ax"] or ln["sgn"] != e["sgn"] or ln["sup"] < min_px:
                    continue
                dist = e["sgn"] * (ln["coord"] - e["c"])  # outward distance to the line
                if 0 < dist <= max_px:
                    cands.append((dist, ln))
            if not cands:
                continue
            u, l, has_u = sample(e)
            if has_u.mean() < 0.3:
                continue
            consistent = []
            for dist, ln in sorted(cands, key=lambda t: t[0]):
                if np.mean(l <= dist + tol) < 0.95:  # seen floor lies beyond the line
                    continue
                if np.mean(dist <= u[has_u] + tol) < 0.9:  # the line lies beyond the shadow
                    continue
                consistent.append((dist, ln))
            if not consistent:
                continue
            dist, ln = consistent[0]
            bound = [round(float(l.min()) * cm, 1), round(float(np.median(u[has_u])) * cm, 1)]
            old_c, old_moved, old_info = e["c"], e["moved"], e["info"]
            e["c"], e["moved"] = ln["coord"], True
            e["info"] = dict(e["info"], push_px=e["info"]["push_px"] + dist, evidence="bracket", bound_cm=bound)
            if not _is_simple(np.array(_rebuild(segs)[0])):  # the moved wall would cross the outline: keep it
                e["c"], e["moved"], e["info"] = old_c, old_moved, old_info

    def accept(segs, cand, pts) -> bool:
        """Camera evidence for the candidate path, compared with the current polygon over the region D between them.
        Only a crop around the run (`pts`: its vertices and the candidate's) is rasterised; the crop is padded by
        everything the checks look at (max_px dilation, tol erosion), so the result equals the full-image check."""
        box = crop_box(pts, int(np.ceil(max_px + tol)) + 2)
        r0, r1, c0, c1 = box
        old_m = mask_crop(_rebuild(segs)[0], box)
        new_m = mask_crop(_rebuild(cand)[0], box)
        D = old_m ^ new_m
        nD = int(D.sum())
        if nD == 0 or not (new_m & ~old_m).any():  # only closing outward
            return False
        if 2 * float(cv2.distanceTransform(D.astype(np.uint8), cv2.DIST_L2, 5).max()) * cm > max_cm:
            return False  # the region is deeper than max_cm
        band = cv2.distanceTransform((~D).astype(np.uint8), cv2.DIST_L2, 5) <= max_px  # within max_px of D
        if (fl[r0:r1, c0:c1] & band & ~new_m).sum() > 0.05 * nD:  # seen floor beyond the new path
            return False
        inner = cv2.erode(new_m.astype(np.uint8), inner_k).astype(bool)  # at least tol_cm inside the new path
        if (sh[r0:r1, c0:c1] & D & inner).sum() > 0.05 * nD:  # shadow in front of the new path: wall is nearer
            return False
        return True

    def try_run(segs, run):
        """Replace the unconfirmed run (edges run[0..]) between its confirmed neighbours if the candidate is accepted."""
        m = len(run)
        i0 = next(i for i, s in enumerate(segs) if s is run[0])
        r = segs[i0:] + segs[:i0]
        nxt, prv = r[m], r[-1]
        if prv is nxt or not (prv["near"] and nxt["near"]):
            return segs
        rest = r[m + 1:-1]
        S, T = run[0]["a"], run[-1]["b"]
        if prv["ax"] == nxt["ax"]:  # same line: one straight edge, both neighbours set to the line
            if prv["sgn"] != nxt["sgn"] or abs(prv["c"] - nxt["c"]) > line_tol:
                return segs
            Lw = (prv["c"] * prv["L"] + nxt["c"] * nxt["L"]) / max(prv["L"] + nxt["L"], 1e-9)
            mid = [_bridge_seg(S, T, prv["ax"], Lw, prv["sgn"])]
            prv2, nxt2 = dict(prv, c=Lw, moved=True), dict(nxt, c=Lw, moved=True)
        else:  # corner: the two edges meet at the intersection of the two confirmed lines
            K = np.zeros(2)
            K[prv["ax"]], K[nxt["ax"]] = prv["c"], nxt["c"]
            mid = [_bridge_seg(S, K, prv["ax"], prv["c"], prv["sgn"]),
                   _bridge_seg(K, T, nxt["ax"], nxt["c"], nxt["sgn"])]
            prv2, nxt2 = prv, nxt
        cand = [prv2] + mid + [nxt2] + rest
        run_pts = [v for seg in run for v in (seg["a"], seg["b"])]
        new_pts = [v for seg in mid for v in (seg["a"], seg["b"])]
        lo, hi = np.min(run_pts, axis=0), np.max(run_pts, axis=0)
        far = max(np.hypot(*np.maximum(np.maximum(lo - v, v - hi), 0)) for v in new_pts)
        if far > max_px:  # the new path lies farther than max_cm from the run: reject before rasterising
            return segs
        pts = run_pts + new_pts + [prv["a"], nxt["b"]]
        if not _is_simple(np.array(_rebuild(cand)[0])):  # a bridge must not make the outline self-intersect
            return segs
        return cand if accept(segs, cand, pts) else segs

    def bridge_runs(segs):
        conf = [s["info"]["evidence"] in ("base", "bracket") for s in segs]
        if not any(conf) or all(conf):
            return segs
        M = len(segs)
        s0 = conf.index(True)
        runs, cur = [], []
        for t in range(1, M + 1):
            j = (s0 + t) % M
            if conf[j]:
                if cur:
                    runs.append(cur)
                cur = []
            else:
                cur.append(segs[j])
        for run in runs:  # each run once; runs are disjoint, so the other runs' edges stay in place
            segs = try_run(segs, run)
        return segs

    out_polys, out_info = [], []
    for segs in segs_all:
        pts, infos = _rebuild(segs)
        segs = _segments(np.array(pts), infos, tan)
        pts, infos = _rebuild(bridge_runs(segs))
        out_polys.append(rot(np.array(pts), -a))
        out_info.append(infos)
    return out_polys, out_info


# ---------------------------------------------------------------- straight walls (clean outline)

def _is_simple(P: np.ndarray, eps: float = 1e-9) -> bool:
    """True if the closed polygon has no self-intersection, counting a vertex that touches a non-adjacent edge
    as one (a zero-width spike). Adjacent edges are skipped. Tolerances are relative, so the answer does not depend
    on the frame the polygon is given in."""
    P = np.asarray(P, float)
    n = len(P)
    scale = max(float(np.ptp(P, axis=0).max()), 1.0) ** 2

    def orient(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def on_segment(a, b, c):  # c lies on segment ab (collinear is assumed)
        return min(a[0], b[0]) - 1e-9 <= c[0] <= max(a[0], b[0]) + 1e-9 and \
            min(a[1], b[1]) - 1e-9 <= c[1] <= max(a[1], b[1]) + 1e-9

    for i in range(n):
        a, b = P[i], P[(i + 1) % n]
        for j in range(i + 2, n):
            if (j + 1) % n == i:
                continue
            c, d = P[j], P[(j + 1) % n]
            o1, o2 = orient(a, b, c), orient(a, b, d)
            o3, o4 = orient(c, d, a), orient(c, d, b)
            if o1 * o2 < 0 and o3 * o4 < 0:
                return False
            tol = eps * scale
            if abs(o1) <= tol and on_segment(a, b, c) or abs(o2) <= tol and on_segment(a, b, d) or \
                    abs(o3) <= tol and on_segment(c, d, a) or abs(o4) <= tol and on_segment(c, d, b):
                return False
    return True


def _ray_points(e: dict, ds: np.ndarray, cm: float, step_cm: float) -> tuple[np.ndarray, np.ndarray]:
    """Samples along edge e every step_cm, each with outward offsets ds (px). -> (line (T,), pts (T, D, 2)):
    line = the edge's constant coordinate at each sample, pts = Manhattan-frame points (outward = sgn)."""
    ax, sgn = e["ax"], e["sgn"]
    T = max(2, int(e["L"] * cm / step_cm))
    pos = e["a"] + np.linspace(0.05, 0.95, T)[:, None] * e["d"]
    pts = np.repeat(pos[:, None, :], len(ds), axis=1)
    pts[:, :, ax] += sgn * ds[None, :]
    return pos[:, ax], pts


def _sample_map(pts: np.ndarray, a: float, img: np.ndarray) -> np.ndarray:
    """Boolean map looked up at Manhattan-frame points (False outside the image). Shape: pts.shape[:-1]."""
    shp = pts.shape[:-1]
    m = rot(pts.reshape(-1, 2), -a).round().astype(int)
    h, w = img.shape
    ok = (m[:, 0] >= 0) & (m[:, 0] < w) & (m[:, 1] >= 0) & (m[:, 1] < h)
    out = np.zeros(len(m), bool)
    out[ok] = img[m[ok, 1], m[ok, 0]]
    return out.reshape(shp)


def _band_floor_frac(e: dict, a: float, fl: np.ndarray, c0: float, c1: float, cm: float) -> float:
    """Share of seen-floor pixels in the strip the edge sweeps when its constant coordinate moves c0 -> c1."""
    ax = e["ax"]
    lo, hi = sorted((c0, c1))
    T = max(2, int(e["L"]))
    pos = e["a"] + np.linspace(0.05, 0.95, T)[:, None] * e["d"]
    s = np.arange(lo, hi + 1e-9, 1.0)
    pts = np.repeat(pos[:, None, :], len(s), axis=1)
    pts[:, :, ax] = s[None, :]
    return float(_sample_map(pts, a, fl).mean())


def _revert_edge(e: dict, reason: str) -> None:
    e["c"], e["moved"], e["changed"] = e["c_orig"], False, False
    info = {k: v for k, v in e["info"].items() if k != "straightened_deg"}
    info["straighten_rejected"] = reason
    e["info"] = info


def straighten_edges(polys: list[np.ndarray], info: list[list[dict]], a: float, floor: np.ndarray,
                     shadow: np.ndarray, cm: float, max_tilt_deg: float = 10, step_cm: float = 10,
                     min_samples: int = 5, min_shadow_hit: float = 0.3, pct: float = 20.0,
                     conflict_cm: float = 50.0, cluster_cm: float = 30.0, check_cm: float = 50.0,
                     floor_cut: float = 0.005, min_len_cm: float = 10.0,
                     ) -> tuple[list[np.ndarray], list[list[dict]]]:
    """Make near-axis outline edges exactly axis-aligned, on the wall line the camera evidence supports.
    Per edge (tilt in (0.05, max_tilt_deg]): the lower bound is the 95th percentile of the outermost seen-floor
    coordinate over samples (window max(50 cm, |tilt offset| + 20 cm), >= 3 samples); the shadow line is the 20th
    percentile of the first run of >= 3 shadow samples from 50 cm inward to 3 m outward (needs >= 30 % of
    >= 5 samples). Shadow wins unless the floor lower bound lies more than 50 cm beyond it (conflict: edge kept).
    Without shadow the coordinate is the endpoint mean, pushed out to the lower bound.
    Parallel same-side edges within cluster_cm share one length-weighted coordinate. Then the polygon is rebuilt
    once (_rebuild), short edges removed (_drop_collinear, remove_steps). Checks per edge: a move above check_cm,
    or an inward move that cuts seen floor (> floor_cut of the swept strip), reverts that edge ("check")."""
    fl = np.asarray(floor) > 0
    sh = np.asarray(shadow) > 0
    h, w = sh.shape
    tan = np.tan(np.radians(max_tilt_deg))
    step_px = max(1.0, 2.0 / cm)
    segs_all = [_segments(rot(poly, a), [dict(x) for x in info[k]], tan) for k, poly in enumerate(polys)]
    cands = []
    for segs in segs_all:
        for e in segs:
            if not e["near"] or e["L"] * cm < min_len_cm:
                continue
            tilt = float(np.degrees(np.arctan2(abs(e["d"][e["ax"]]), abs(e["d"][1 - e["ax"]]))))
            if not 0.05 < tilt <= max_tilt_deg:
                continue
            ax, sgn = e["ax"], e["sgn"]
            win = max(50.0, abs(e["d"][ax]) * cm + 20.0) / cm
            ds_lb = np.arange(-win, win + 1e-9, step_px)
            line, pts = _ray_points(e, ds_lb, cm, step_cm)
            f = _sample_map(pts, a, fl)
            lb = None
            if f.any(1).sum() >= 3:
                last = f.shape[1] - 1 - f[:, ::-1].argmax(1)
                v_floor = sgn * line + ds_lb[last]  # outward coordinate of the outermost seen floor
                lb = float(np.percentile(v_floor[f.any(1)], 95))
            ds_sh = np.arange(-50.0 / cm, 300.0 / cm, step_px)
            line2, pts2 = _ray_points(e, ds_sh, cm, step_cm)
            s = _sample_map(pts2, a, sh)
            run3 = s[:, :-2] & s[:, 1:-1] & s[:, 2:]
            hit = run3.any(1)
            if len(hit) >= min_samples and hit.mean() >= min_shadow_hit:
                first = run3.argmax(1)
                v_sh = float(np.percentile(sgn * line2[hit] + ds_sh[first[hit]], pct))
                if lb is not None and lb - v_sh > conflict_cm / cm:
                    e["info"] = dict(e["info"], straighten_rejected="conflict")
                    continue
                v = max(v_sh, lb) if lb is not None else v_sh
            else:
                v_mean = sgn * e["c"]
                v = max(v_mean, lb) if lb is not None else v_mean
            cands.append((e, sgn * v, tilt))
    # cluster parallel same-side edges
    groups = {}
    for item in cands:
        groups.setdefault((item[0]["ax"], item[0]["sgn"]), []).append(item)
    tol = cluster_cm / cm
    for mem in groups.values():
        mem.sort(key=lambda t: t[1])
        clusters = [[mem[0]]]
        for t in mem[1:]:
            if t[1] - clusters[-1][-1][1] <= tol:
                clusters[-1].append(t)
            else:
                clusters.append([t])
        for cl in clusters:
            c_cl = sum(t[1] * t[0]["L"] for t in cl) / sum(t[0]["L"] for t in cl)
            for e, _, tilt in cl:
                e["c_orig"], e["c"], e["moved"], e["changed"] = e["c"], c_cl, True, True
                e["info"] = dict(e["info"], straightened_deg=round(tilt, 3))
    # per-edge checks
    for segs in segs_all:
        for e in segs:
            if not e.get("changed"):
                continue
            dc = e["c"] - e["c_orig"]
            if abs(dc) * cm > check_cm:
                _revert_edge(e, "check")
            elif abs(dc) >= 1 and e["sgn"] * dc < 0 and \
                    _band_floor_frac(e, a, fl, e["c_orig"], e["c"], cm) > floor_cut:
                _revert_edge(e, "check")
    out_polys, out_info = [], []
    for k, segs in enumerate(segs_all):
        pts, infos = _rebuild(segs)
        if not _is_simple(np.array(pts)):
            for e in segs:
                if e.get("changed"):
                    _revert_edge(e, "check")
            pts, infos = _rebuild(segs)
        if not any(e.get("changed") for e in segs):  # polygon kept; edge infos carry any rejection notes
            out_polys.append(polys[k])
            out_info.append([e["info"] for e in segs])
            continue
        P2, I2 = remove_steps_tracked(np.array(pts, float), infos, 30.0 / cm)
        new_poly = rot(P2, -a)
        if _outline_problem_count(new_poly, a) > _outline_problem_count(polys[k], a):
            log.warning("straighten_edges: polygon %d kept unchanged (more problems after straightening)", k)
            out_polys.append(polys[k])
            out_info.append([dict(e["info"], straighten_rejected="guard") if e.get("changed") else e["info"]
                             for e in segs])
            continue
        out_polys.append(new_poly)
        out_info.append(I2)
    return out_polys, out_info


def _shoelace(P: np.ndarray) -> float:
    """Area of a closed polygon (absolute shoelace)."""
    P = np.asarray(P, float)
    x, y = P[:, 0], P[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2)


def _snap_outline(P: np.ndarray, infos: list[dict], max_tilt_deg: float) -> tuple[np.ndarray | None, list[dict]]:
    """Manhattan-frame polygon -> (snapped vertices, one info per edge). Edges tilted <= max_tilt_deg from an axis
    get that axis and the mean of their endpoints' constant coordinate; consecutive snapped edges on the same axis
    merge (length-weighted coordinate, info of the longest). Each vertex between a horizontal and a vertical snapped
    edge is their intersection; a vertex on one snapped edge is projected onto its line. Returns (None, []) when
    the outline has fewer than 4 edges after merging."""
    n = len(P)
    d = np.roll(P, -1, axis=0) - P
    L = np.hypot(d[:, 0], d[:, 1])
    along = np.where(np.abs(d[:, 0]) >= np.abs(d[:, 1]), 0, 1)  # coordinate that varies along the edge
    lo_ = np.minimum(np.abs(d[:, 0]), np.abs(d[:, 1]))
    hi_ = np.maximum(np.abs(d[:, 0]), np.abs(d[:, 1]))
    tilt = np.degrees(np.arctan2(lo_, hi_))
    snap = (L >= 1e-6) & (tilt <= max_tilt_deg)
    const = 1 - along
    c = np.array([(P[i, const[i]] + P[(i + 1) % n, const[i]]) / 2 for i in range(n)])
    # first edge that does not merge into its predecessor: the cyclic run boundary
    starts = [i for i in range(n) if not (snap[i] and snap[i - 1] and along[i] == along[i - 1])]
    if not starts:
        return None, []
    order = [(starts[0] + j) % n for j in range(n)]
    groups = []  # each: dict(start, along, snap, c, L, info)
    for i in order:
        if groups and snap[i] and groups[-1]["snap"] and groups[-1]["along"] == along[i]:
            g = groups[-1]
            g["c"] = (g["c"] * g["L"] + c[i] * L[i]) / (g["L"] + L[i])
            g["L"] += L[i]
            if L[i] > g["best_L"]:
                g["info"], g["best_L"] = infos[i], L[i]
        else:
            groups.append({"start": i, "along": along[i], "snap": bool(snap[i]), "c": float(c[i]),
                           "L": float(L[i]), "info": infos[i], "best_L": float(L[i])})
    m = len(groups)
    if m < 4:
        return None, []
    Q = np.zeros((m, 2))
    for j, g in enumerate(groups):
        prev, cur = groups[j - 1], g
        V = P[g["start"]].astype(float).copy()
        if prev["snap"]:
            V[1 - prev["along"]] = prev["c"]
        if cur["snap"]:
            V[1 - cur["along"]] = cur["c"]
        Q[j] = V
    return Q, groups


def _raster_cells(Q: np.ndarray, cell_px: float, up: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """Manhattan-frame polygon -> (occupancy grid, lo): filled with cv2.fillPoly on a grid of cell_px cells (2 cells
    of padding around the polygon), a cell counts when half of it is filled, then holes filled and a 3x3 close.
    Filling is done on an up x up sub-grid so the cell threshold is not biased by rounding the vertices."""
    uv = np.asarray(Q, float) / cell_px
    lo = np.floor(uv.min(0)) - 2
    hi = np.ceil(uv.max(0)) + 2
    nu, nv = int(hi[0] - lo[0]), int(hi[1] - lo[1])
    canvas = np.zeros((nv * up, nu * up), np.uint8)
    pts = np.round((uv - lo) * up).astype(np.int32)
    cv2.fillPoly(canvas, [pts], 1)
    occ = canvas.reshape(nv, up, nu, up).mean(axis=(1, 3)) >= 0.5
    occ = fill_holes(occ).astype(np.uint8)
    occ = cv2.morphologyEx(occ, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    return occ, lo


def _pt_seg_dist(pts: np.ndarray, A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """Distance of points (N,2) to the segment A-B."""
    d = B - A
    den = float(d @ d)
    t = np.zeros(len(pts)) if den <= 0 else np.clip((pts - A) @ d / den, 0.0, 1.0)
    return np.linalg.norm(pts - (A + t[:, None] * d), axis=1)


def _rectify_info(Pc: np.ndarray, segs: list[dict], cm: float) -> list[dict]:
    """Info for each edge of a rectified piece (Manhattan frame): copy of the closest parallel snapped edge
    (mean distance of 5 sampled points <= 30 cm), else the neutral default."""
    out = []
    ts = np.linspace(0.1, 0.9, 5)[:, None]
    n = len(Pc)
    for j in range(n):
        A, B = Pc[j], Pc[(j + 1) % n]
        along = 0 if abs(B[0] - A[0]) >= abs(B[1] - A[1]) else 1
        pts = A + ts * (B - A)
        best, best_d = None, np.inf
        for s in segs:
            if not s["snap"] or s["along"] != along:
                continue
            dist = float(_pt_seg_dist(pts, s["A"], s["B"]).mean())
            if dist < best_d:
                best, best_d = s, dist
        if best is not None and best_d <= 30.0 / cm:
            out.append(dict(best["info"], rectified=True))
        else:
            out.append({"push_px": 0.0, "hit": 0.0, "rectified": True})
    return out


def rectify_outline(polys: list[np.ndarray], info: list[list[dict]] | None, a: float, cm: float,
                    cell_cm: float = 5.0, min_step_cm: float = 20.0, max_tilt_deg: float = 10.0,
                    max_area_change: float = 0.10,
                    ) -> tuple[list[np.ndarray], list[list[dict]] | None]:
    """Last outline clean-up: every polygon that has problems (self-intersecting or tilted edges, see
    _outline_problem_count) becomes exactly rectilinear and simple. Edges within max_tilt_deg of an axis are snapped
    onto it (_snap_outline); the result is rasterised on cell_cm cells around it and traced again like
    rectilinear_outline, which also unions self-intersection loops. Clean polygons pass through unchanged. Pieces of
    at least 1 m^2 are kept (largest first; the first replaces the polygon, the others are appended). A polygon whose
    result still has problems, or whose area moves by more than max_area_change, is kept as it was (warning)."""
    cell_px = cell_cm / cm
    min_cells = max(1, int(np.ceil(1e4 / cell_cm ** 2)))  # 1 m^2 in cells
    min_edge_cells = min_step_cm / cell_cm
    first, extra = [], []
    first_info, extra_info = [], []
    for k, poly in enumerate(polys):
        poly_info = info[k] if info is not None else None
        if _outline_problem_count(poly, a) == 0:
            pieces = [(poly, poly_info)]
        else:
            P = rot(np.asarray(poly, float), a)
            infos = [dict(x) for x in info[k]] if info is not None else [{} for _ in range(len(P))]
            pieces, reason = _rectify_polygon(P, infos, a, cm, cell_px, min_cells, min_edge_cells,
                                              max_tilt_deg, max_area_change)
            if pieces is None:
                log.warning("rectify_outline: polygon %d kept (%s)", k, reason)
                pieces = [(poly, poly_info)]
        first.append(pieces[0][0])
        first_info.append(pieces[0][1])
        extra += [p for p, _ in pieces[1:]]
        extra_info += [i for _, i in pieces[1:]]
    out_polys = first + extra
    if info is None:
        return out_polys, None
    return out_polys, first_info + extra_info


def _rectify_polygon(P: np.ndarray, infos: list[dict], a: float, cm: float, cell_px: float, min_cells: int,
                     min_edge_cells: float, max_tilt_deg: float, max_area_change: float):
    """-> (pieces [(map-px polygon, info list)] largest first, None) or (None, reason) when the guard rejects."""
    Q, segs = _snap_outline(P, infos, max_tilt_deg)
    if Q is None:
        return None, "no snappable outline"
    if _is_simple(P):
        area_in = _shoelace(P)
    else:  # self-intersecting: the area of the filled input (same raster as below)
        occ_in, _ = _raster_cells(P, cell_px)
        area_in = float(occ_in.sum()) * cell_px ** 2
    occ, lo = _raster_cells(Q, cell_px)
    pieces_map = _trace_grid(occ, lo, cell_px, a, min_cells, min_edge_cells)
    if not pieces_map:
        return None, "no piece of at least 1 m^2"
    pieces_map.sort(key=lambda p: -_shoelace(p))
    for idx, pm in enumerate(pieces_map):
        if _outline_problem_count(pm, a) > 0:
            return None, f"piece {idx} still has outline problems"
    area_out = sum(_shoelace(p) for p in pieces_map)
    if area_in <= 0 or abs(area_out - area_in) > max_area_change * area_in:
        return None, f"area changed from {area_in / 1e4 * cm * cm:.1f} to {area_out / 1e4 * cm * cm:.1f} m^2"
    # edge info of each piece: the closest parallel snapped edge of the snapped outline
    snapped_segs = []
    for j, s in enumerate(segs):
        A, B = Q[j], Q[(j + 1) % len(Q)]
        snapped_segs.append({"snap": s["snap"], "along": s["along"], "info": s["info"], "A": A, "B": B})
    result = []
    for pm in pieces_map:
        Pc = rot(pm, a)
        result.append((pm, _rectify_info(Pc, snapped_segs, cm)))
    return result, None


# ---------------------------------------------------------------- obstacles

def manhattan_box(pts: np.ndarray, a: float, min_side_px: float = 0) -> tuple[np.ndarray, np.ndarray]:
    """Points (map px) -> (4 corners in map px, (width, depth) in px) of the Manhattan-aligned bounding box."""
    uv = rot(pts, a)
    lo, hi = uv.min(0), uv.max(0)
    grow = np.maximum(0, min_side_px - (hi - lo)) / 2
    lo, hi = lo - grow, hi + grow
    corners = np.array([[lo[0], lo[1]], [hi[0], lo[1]], [hi[0], hi[1]], [lo[0], hi[1]]])
    return rot(corners, -a), hi - lo


def _carve(o: dict, free_votes: np.ndarray, a: float, cm: float, carve_votes: int, min_part_m2: float,
           cell_cm: float) -> list[dict]:
    """Free-space carving of one obstacle footprint: no camera sees the floor under an object, so a cell seen as
    floor is free. What is left is the part of the footprint that no camera saw as floor; each connected piece
    of it (>= min_part_m2) becomes its own obstacle. Works on a crop around the footprint."""
    poly = o["polygon_px"]
    h, w = free_votes.shape
    x0 = max(int(np.floor(poly[:, 0].min())) - 2, 0)
    y0 = max(int(np.floor(poly[:, 1].min())) - 2, 0)
    x1 = min(int(np.ceil(poly[:, 0].max())) + 3, w)
    y1 = min(int(np.ceil(poly[:, 1].max())) + 3, h)
    fp = np.zeros((y1 - y0, x1 - x0), np.uint8)
    cv2.fillPoly(fp, [np.round(poly - [x0, y0]).astype(np.int32)], 1)
    fp = fp.astype(bool)
    part = fp & ~(free_votes[y0:y1, x0:x1] >= carve_votes)
    removed = int(fp.sum() - part.sum())
    n, lab, stats, _ = cv2.connectedComponentsWithStats(part.astype(np.uint8), connectivity=8)
    m2 = (cm / 100) ** 2
    out = []
    for k in range(1, n):
        if stats[k, cv2.CC_STAT_AREA] * m2 < min_part_m2:
            continue
        comp = lab == k
        r, c = np.nonzero(comp)
        corners, size = manhattan_box(np.c_[c + x0, r + y0], a)
        polys = rectilinear_outline(comp, a, cell_cm / cm, min_cells=1, min_edge_cells=2.0)
        poly_k = max(polys, key=lambda q: abs(cv2.contourArea(q.astype(np.float32)))) + [x0, y0] if polys else corners
        out.append({"kind": o["kind"], "corners_px": corners, "size_px": size, "polygon_px": poly_k,
                    "area_px": float(comp.sum()), "source": o["source"],
                    "contact_clusters": o["contact_clusters"], "carved": True, "carved_px": removed})
    return out


def find_obstacles(floor: np.ndarray, env: np.ndarray, contact: np.ndarray, a: float, cm: float,
                   eps_cm: float = 30, link_cm: float = 15, min_hole_m2: float = 0.1,
                   max_hole_m2: float = 60, min_contact_cm: float = 20, thin_cm: float = 20,
                   cell_cm: float = 25, near_contact_cm: float = 100,
                   floor_votes: np.ndarray | None = None, carve_votes: int = 1,
                   min_part_m2: float = 0.1) -> list[dict]:
    """Obstacle footprints from holes and contact points. With `floor_votes`, each footprint is carved by free
    space: no camera sees the floor under an object, so a cell some camera saw as floor (votes >= carve_votes) is
    free and only the rest is kept (see _carve); carved pieces are flagged "carved" with the removed px count."""
    holes = env & ~floor
    n_h, hlab, hstats, _ = cv2.connectedComponentsWithStats(holes.astype(np.uint8), connectivity=8)
    con = contact > 0
    # cluster contact points: link points closer than eps
    n_c, clab = cv2.connectedComponents(cv2.dilate(con.astype(np.uint8), disk(eps_cm / cm / 2)), connectivity=8)
    clab = np.where(con, clab, 0)
    m2 = (cm / 100) ** 2
    obstacles, used = [], set()
    near_link = disk(link_cm / cm)
    for h in range(1, n_h):
        area = hstats[h, cv2.CC_STAT_AREA] * m2
        if area < min_hole_m2:
            continue
        x, y, w, hh = hstats[h, :4]
        pad = int(link_cm / cm) + 1
        y0, x0 = max(0, y - pad), max(0, x - pad)
        sub = hlab[y0:y + hh + pad, x0:x + w + pad] == h
        ring = cv2.dilate(sub.astype(np.uint8), near_link).astype(bool)
        touching = set(np.unique(clab[y0:y + hh + pad, x0:x + w + pad][ring])) - {0}
        r, c = np.nonzero(sub)
        pts = np.c_[c + x0, r + y0]
        kind = "obstacle" if touching else "occluded"
        if kind == "obstacle" and area > max_hole_m2:
            kind = "occluded"  # a huge hole is mostly shadow / unseen floor, not one rack
        hole_pts = pts
        if kind == "obstacle":
            used |= touching
            # contact points extend the box only near the hole: a contact cluster can be a closed loop around
            # a whole rack row (many cameras), and taking all of it turned a 0.2 m2 hole into a 66 m2 block
            fp = int(np.ceil(near_contact_cm / cm)) + 1
            wy0, wx0 = max(0, y - fp), max(0, x - fp)
            win = (slice(wy0, y + hh + fp), slice(wx0, x + w + fp))
            near = cv2.dilate((hlab[win] == h).astype(np.uint8), disk(near_contact_cm / cm)).astype(bool)
            cr, cc = np.nonzero(near & np.isin(clab[win], list(touching)))
            pts = np.r_[pts, np.c_[cc + wx0, cr + wy0]]
        corners, size = manhattan_box(pts, a)
        # the hole's own shape (racks + their shadow are often L-shaped): rectilinear polygon on a fine grid
        shape = np.zeros_like(holes)
        shape[hole_pts[:, 1], hole_pts[:, 0]] = True
        polys = rectilinear_outline(shape, a, cell_cm / cm, min_cells=1, min_edge_cells=2.0)
        poly = max(polys, key=lambda q: abs(cv2.contourArea(q.astype(np.float32)))) if polys else corners
        obstacles.append({"kind": kind, "corners_px": corners, "size_px": size, "polygon_px": poly,
                          "area_px": float(hstats[h, cv2.CC_STAT_AREA]), "source": "hole",
                          "contact_clusters": len(touching)})
    min_len = min_contact_cm / cm
    for k in range(1, n_c):
        if k in used:
            continue
        r, c = np.nonzero(clab == k)
        if not len(r):
            continue
        corners, size = manhattan_box(np.c_[c, r], a, min_side_px=thin_cm / cm)
        if size.max() < min_len:
            continue
        obstacles.append({"kind": "obstacle", "corners_px": corners, "size_px": size, "polygon_px": corners,
                          "area_px": float(size[0] * size[1]), "source": "contact", "contact_clusters": 1})
    if floor_votes is None:
        return obstacles
    return [piece for o in obstacles
            for piece in _carve(o, floor_votes, a, cm, carve_votes, min_part_m2, cell_cm)]


def keep_main_pieces(mask: np.ndarray, frac: float = 0.2) -> np.ndarray:
    """Keep the largest connected piece and every piece with at least `frac` of its area."""
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    keep = np.zeros(n, bool)
    if n > 1:
        areas = stats[1:, cv2.CC_STAT_AREA]
        keep[1:] = areas >= frac * areas.max()
    return keep[lab]


def hull_obstacles(hull: np.ndarray, contact: np.ndarray, a: float, cm: float, open_cm: float = 10,
                   min_m2: float = 0.2, eps_cm: float = 30, link_cm: float = 15, cell_cm: float = 25) -> list[dict]:
    """Obstacles from the hull layer: connected components of the hull after an open_cm opening with area >=
    min_m2. Same dicts as find_obstacles (kind "obstacle", source "hull"); contact_clusters counts the contact
    clusters within link_cm of the piece (clusters as in find_obstacles)."""
    m = cv2.morphologyEx((np.asarray(hull) > 0).astype(np.uint8), cv2.MORPH_OPEN, disk(open_cm / cm)).astype(bool)
    m2 = (cm / 100) ** 2
    keep = keep_big(m, int(np.ceil(min_m2 / m2)))
    n, lab, _, _ = cv2.connectedComponentsWithStats(keep.astype(np.uint8), connectivity=8)
    con = np.asarray(contact) > 0
    _, clab = cv2.connectedComponents(cv2.dilate(con.astype(np.uint8), disk(eps_cm / cm / 2)), connectivity=8)
    clab = np.where(con, clab, 0)
    out = []
    for k in range(1, n):
        comp = lab == k
        r, c = np.nonzero(comp)
        corners, size = manhattan_box(np.c_[c, r], a)
        polys = rectilinear_outline(comp, a, cell_cm / cm, min_cells=1, min_edge_cells=2.0)
        poly = max(polys, key=lambda q: abs(cv2.contourArea(q.astype(np.float32)))) if polys else corners
        ring = cv2.dilate(comp.astype(np.uint8), disk(link_cm / cm)).astype(bool)
        touching = set(np.unique(clab[ring])) - {0}
        out.append({"kind": "obstacle", "corners_px": corners, "size_px": size, "polygon_px": poly,
                    "area_px": float(comp.sum()), "source": "hull", "contact_clusters": len(touching)})
    return out


def _poly_frac(poly_px: np.ndarray, mask: np.ndarray) -> float:
    """Share of a polygon's area (map px) that lies inside a bool mask of the same canvas."""
    P = np.asarray(poly_px, float).reshape(-1, 2)
    h, w = mask.shape
    x0, y0 = max(int(np.floor(P[:, 0].min())) - 2, 0), max(int(np.floor(P[:, 1].min())) - 2, 0)
    x1, y1 = min(int(np.ceil(P[:, 0].max())) + 3, w), min(int(np.ceil(P[:, 1].max())) + 3, h)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    m = np.zeros((y1 - y0, x1 - x0), np.uint8)
    cv2.fillPoly(m, [np.round(P - [x0, y0]).astype(np.int32)], 1)
    n = max(int(m.sum()), 1)
    return float((m.astype(bool) & mask[y0:y1, x0:x1]).sum()) / n


# ---------------------------------------------------------------- obstacle tidy, floor layers, checks

def _crop_frac(poly_px: np.ndarray, origin: tuple[int, int], room: np.ndarray, seen: np.ndarray,
               ) -> tuple[float, float]:
    """(share of the polygon outside the outline, share of it on seen floor), rasterised on the canvas."""
    ox, oy = origin
    P = np.asarray(poly_px, float).reshape(-1, 2)
    x0, y0 = int(np.floor(P[:, 0].min())) - 2, int(np.floor(P[:, 1].min())) - 2
    x1, y1 = int(np.ceil(P[:, 0].max())) + 3, int(np.ceil(P[:, 1].max())) + 3
    m = np.zeros((y1 - y0, x1 - x0), np.uint8)
    cv2.fillPoly(m, [np.round(P - [x0, y0]).astype(np.int32)], 1)
    m = m.astype(bool)
    n = max(int(m.sum()), 1)
    rc = room[y0 + oy:y1 + oy, x0 + ox:x1 + ox]
    sc = seen[y0 + oy:y1 + oy, x0 + ox:x1 + ox]
    return float((m & ~rc).sum()) / n, float((m & sc).sum()) / n


def tidy_obstacles(obstacles: list[dict], a: float, cm: float, room: np.ndarray | None = None,
                   origin: tuple[int, int] = (0, 0), seen: np.ndarray | None = None, cell_cm: float = 10.0,
                   min_edge_cm: float = 30.0, box_fill: float = 0.75, max_extra: float = 0.10,
                   seen_frac: float = 0.02, out_frac: float = 0.01) -> list[dict]:
    """Rectilinear obstacle outlines in the Manhattan frame, always inside the carved footprint.
    The raster-traced polygon is rasterised and clipped to the outline (`room`) and to seen floor (`seen`, the
    floor_votes canvas); both masks use canvas coordinates with `origin` = canvas offset of map px. The clipped
    mask is traced on a cell_cm grid and cleaned with remove_steps(min_edge_cm).
    Box mode (the obstacle's own contact-aware box `corners_px`, else the Manhattan box of the rectilinear piece)
    is used only if the box (a) adds at most max_extra area over the carved polygon, (b) has at most out_frac
    outside the outline and (c) at most seen_frac on seen floor. Pieces with <= 4 vertices or fill >= box_fill
    of their box are candidates. Otherwise the rectilinear polygon stays. Thin pieces skip the 3x3 opening.
    Keeps `polygon_raw`, `tidy` = box | rectilinear | approx; area_px and corners_px are the new polygon's."""
    ox, oy = origin
    cell = cell_cm / cm
    out = []
    for o in obstacles:
        raw = np.asarray(o["polygon_px"], float).reshape(-1, 2)
        raw_area = float(abs(cv2.contourArea(raw.astype(np.float32))))
        x0, y0 = int(np.floor(raw[:, 0].min())) - 3, int(np.floor(raw[:, 1].min())) - 3
        x1, y1 = int(np.ceil(raw[:, 0].max())) + 4, int(np.ceil(raw[:, 1].max())) + 4
        mask = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.fillPoly(mask, [np.round(raw - [x0, y0]).astype(np.int32)], 1)
        if room is not None:
            mask &= room[y0 + oy:y1 + oy, x0 + ox:x1 + ox].astype(np.uint8)
        if seen is not None:
            mask &= (~seen[y0 + oy:y1 + oy, x0 + ox:x1 + ox]).astype(np.uint8)
        if not mask.any():
            continue  # outside the outline, or entirely on seen floor
        thin = float((raw.max(0) - raw.min(0)).min()) < 3 * cell  # under 30 cm across: skip the opening
        polys = rectilinear_outline(mask.astype(bool), a, cell, min_cells=1,
                                    min_edge_cells=min_edge_cm / cell_cm, opening=not thin)
        if polys:
            P = max(polys, key=lambda q: abs(cv2.contourArea(q.astype(np.float32)))) + [x0, y0]
            if room is not None and seen is not None:
                out_f, seen_f = _crop_frac(P, origin, room, seen)
                if out_f > out_frac or seen_f > seen_frac:  # a 10 cm cell can overshoot: retrace on pixels
                    fine = rectilinear_outline(mask.astype(bool), a, 1.0, min_cells=1,
                                               min_edge_cells=min_edge_cm / cm, opening=not thin)
                    if fine:
                        P = max(fine, key=lambda q: abs(cv2.contourArea(q.astype(np.float32)))) + [x0, y0]
            mode = "rectilinear"
            corners, size = manhattan_box(P, a)
            poly_area = float(abs(cv2.contourArea(P.astype(np.float32))))
            if len(P) <= 4 or (size[0] * size[1] > 0 and poly_area >= box_fill * size[0] * size[1]):
                for cand in (np.asarray(o["corners_px"], float), corners):
                    if cand.shape[0] != 4:
                        continue
                    cand_area = float(abs(cv2.contourArea(cand.astype(np.float32))))
                    if room is None or seen is None:
                        ok = cand_area <= (1 + max_extra) * raw_area
                    else:
                        out_f, seen_f = _crop_frac(cand, origin, room, seen)
                        ok = cand_area <= (1 + max_extra) * raw_area and out_f <= out_frac and seen_f <= seen_frac
                    if ok:
                        P, mode = cand, "box"
                        break
        else:  # thin piece: simplified outline of the clipped mask, not a box
            cnts, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            if not cnts:
                continue
            P = cv2.approxPolyDP(max(cnts, key=cv2.contourArea), cell, True)[:, 0, :].astype(float) + [x0, y0]
            mode = "approx"
        corners, size = manhattan_box(P, a)
        out.append(dict(o, polygon_raw=raw, polygon_px=P, corners_px=corners, size_px=size,
                        area_px=float(abs(cv2.contourArea(P.astype(np.float32)))), tidy=mode))
    return out


def merge_boxes(obstacles: list[dict], a: float, room: np.ndarray | None = None, origin: tuple[int, int] = (0, 0),
                seen: np.ndarray | None = None, frac: float = 0.5, max_extra: float = 0.10,
                seen_frac: float = 0.02, out_frac: float = 0.01) -> list[dict]:
    """Merge same-kind obstacles only when their Manhattan boxes overlap by more than `frac` of the smaller box
    (touching or adjacent boxes do not merge). A merge is accepted only if the merged box adds at most max_extra
    area over the members, lies inside the outline and covers at most seen_frac seen floor; otherwise the members
    stay separate (e.g. two pieces of one rack split by a seen-floor gap)."""
    n = len(obstacles)
    if n < 2:
        return obstacles
    boxes = [manhattan_box(np.asarray(o["polygon_px"], float), a)[0] for o in obstacles]
    uv = [rot(b, a) for b in boxes]
    lo = [u.min(0) for u in uv]
    hi = [u.max(0) for u in uv]
    parent = list(range(n))
    members = {i: [i] for i in range(n)}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def merged_ok(idx: list[int]) -> bool:
        pts = np.vstack([obstacles[k]["polygon_px"] for k in idx])
        box, _ = manhattan_box(pts, a)
        box_area = float(abs(cv2.contourArea(box.astype(np.float32))))
        members_area = sum(float(obstacles[k]["area_px"]) for k in idx)
        if box_area > (1 + max_extra) * members_area:
            return False
        if room is None or seen is None:
            return True
        out_f, seen_f = _crop_frac(box, origin, room, seen)
        return out_f <= out_frac and seen_f <= seen_frac

    for i in range(n):
        for j in range(i + 1, n):
            if obstacles[i]["kind"] != obstacles[j]["kind"]:
                continue
            ov = float(np.prod(np.clip(np.minimum(hi[i], hi[j]) - np.maximum(lo[i], lo[j]), 0, None)))
            area_i, area_j = float(np.prod(hi[i] - lo[i])), float(np.prod(hi[j] - lo[j]))
            small = min(area_i, area_j)
            if not (small > 0 and ov > frac * small):
                continue
            ri, rj = find(i), find(j)
            if ri == rj:
                continue
            idx = members[ri] + members[rj]
            if merged_ok(idx):
                parent[rj] = ri
                members[ri] = idx
                del members[rj]
    out = []
    for r, idx in members.items():
        first = obstacles[idx[0]]
        if len(idx) == 1:
            out.append(first)
            continue
        pts = np.vstack([obstacles[k]["polygon_px"] for k in idx])
        corners, size = manhattan_box(pts, a)
        out.append(dict(first, corners_px=corners, size_px=size, polygon_px=corners, polygon_raw=None,
                        area_px=float(np.prod(size)), tidy="box", merged=len(idx),
                        contact_clusters=sum(obstacles[k]["contact_clusters"] for k in idx)))
    return out


def _canvas(polys, obst_polys, shape: tuple[int, int], pad: int = 5) -> tuple[int, int, int, int]:
    """Canvas that holds the map (0..w, 0..h) and all given polygons: -> (ox, oy, H, W); canvas = map + (ox, oy)."""
    pts = [np.asarray(p, float).reshape(-1, 2) for p in list(polys) + list(obst_polys)]
    pts.append(np.array([[0.0, 0.0], [shape[1], shape[0]]]))
    allp = np.vstack(pts)
    ox = pad - int(np.floor(allp[:, 0].min()))
    oy = pad - int(np.floor(allp[:, 1].min()))
    H = int(np.ceil(allp[:, 1].max())) + oy + pad
    W = int(np.ceil(allp[:, 0].max())) + ox + pad
    return ox, oy, H, W


def _fill_canvas(polys, ox: int, oy: int, H: int, W: int) -> np.ndarray:
    m = np.zeros((H, W), np.uint8)
    for p in polys:
        q = np.round(np.asarray(p, float).reshape(-1, 2) + [ox, oy]).astype(np.int32)
        cv2.fillPoly(m, [q], 1)
    return m.astype(bool)


def floor_layers(room: np.ndarray, floor: np.ndarray, obst: np.ndarray, occl: np.ndarray, cm: float,
                 open_cm: float = 30.0, buffer_cm: float = 10.0, min_m2: float = 0.25,
                 min_touch: float = 0.5) -> dict:
    """Floor partition of the outline (all canvas-shaped bool masks):
    seen = floor in the room, minus obstacles and occluded areas;
    free = inferred free floor: room minus seen floor minus obstacles dilated by buffer_cm, opened by open_cm;
           a piece is kept if >= min_m2 and >= min_touch of its perimeter touches seen floor;
    unknown = the rest of the room (wall band, unseen floor). seen + free + unknown + (room & obstacles) = room.
    -> {"seen", "free", "unknown" (masks), "pieces": [(mask, adjacent_seen_frac)]}"""
    room = np.asarray(room, bool)
    fl = np.asarray(floor, bool)
    ob = np.asarray(obst, bool) | np.asarray(occl, bool)
    seen = fl & room & ~ob
    blocked = cv2.dilate(ob.astype(np.uint8), disk(buffer_cm / cm)).astype(bool)
    free0 = room & ~fl & ~blocked
    free0 = cv2.morphologyEx(free0.astype(np.uint8), cv2.MORPH_OPEN, disk(open_cm / 2 / cm)).astype(bool)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(free0.astype(np.uint8), connectivity=8)
    k3 = np.ones((3, 3), np.uint8)
    bd = free0 & ~cv2.erode(free0.astype(np.uint8), k3).astype(bool)
    near_seen = cv2.dilate(seen.astype(np.uint8), k3).astype(bool)
    per = np.bincount(lab[bd], minlength=n)
    touch = np.bincount(lab[bd & near_seen], minlength=n)
    frac = touch / np.maximum(per, 1)
    m2 = (cm / 100) ** 2
    keep = np.zeros(n, bool)
    pieces = []
    for k in range(1, n):
        if stats[k, cv2.CC_STAT_AREA] * m2 >= min_m2 and frac[k] >= min_touch:
            keep[k] = True
            pieces.append((lab == k, float(frac[k])))
    free = keep[lab] & free0
    unknown = room & ~seen & ~free & ~ob
    return {"seen": seen, "free": free, "unknown": unknown, "pieces": pieces}


def _export(mask: np.ndarray, to_world, cm: float, min_m2: float = 0.25, simplify_px: float = 0.5) -> list[dict]:
    """Mask -> [{"exterior", "holes", "area_m2"}] in world metres. RETR_CCOMP contours, simplified by at most
    simplify_px (half a raster pixel): adjacent layers exported from disjoint masks then share their boundaries to
    within a pixel, so the exported polygons never overlap in practice. (A 10 cm simplification let shared
    boundaries cross by up to 10 cm: 0.8 m2 'seen overlaps unknown' on Warehouse_008.)"""
    cnts, hier = cv2.findContours(mask.astype(np.uint8), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hier is None or not len(cnts):
        return []
    hier = hier[0]
    m2 = (cm / 100) ** 2
    eps = simplify_px
    out = []
    for i, c in enumerate(cnts):
        if hier[i][3] != -1:
            continue
        area = abs(cv2.contourArea(c))
        holes = []
        j = hier[i][2]
        while j != -1:
            area -= abs(cv2.contourArea(cnts[j]))
            holes.append(cnts[j])
            j = hier[j][0]
        if area * m2 < min_m2:
            continue
        out.append({"exterior": to_world(cv2.approxPolyDP(c, eps, True)[:, 0, :]),
                    "holes": [to_world(cv2.approxPolyDP(hc, eps, True)[:, 0, :]) for hc in holes],
                    "area_m2": round(area * m2, 2)})
    return out


def _raster_world(shapes: list[tuple], res: float, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """World shapes [(exterior, holes)] -> bool raster at res m/px over the box lo..hi (y up)."""
    W, H = int(np.ceil((hi[0] - lo[0]) / res)) + 1, int(np.ceil((hi[1] - lo[1]) / res)) + 1
    m = np.zeros((H, W), np.uint8)

    def px(p):
        p = np.asarray(p, float).reshape(-1, 2)
        return np.c_[(p[:, 0] - lo[0]) / res, (hi[1] - p[:, 1]) / res].round().astype(np.int32)

    for ext, holes in shapes:
        cv2.fillPoly(m, [px(ext)], 1)
        for hpoly in holes:
            cv2.fillPoly(m, [px(hpoly)], 0)
    return m.astype(bool)


def _manhattan_reference(d: np.ndarray, L: np.ndarray, win_deg: float = 0.5) -> float:
    """Reference edge direction (deg, mod 90): the direction with the most edge length within +-win_deg, averaged
    over those edges. Neither the longest edge nor a mean over all edges: one tilted long wall must not turn every
    other edge into a false error (it did, through the longest edge; a mean is pulled by it too)."""
    th = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 90
    best_score, best = -1.0, 0.0
    for c in th[L > 1e-6]:
        dist = np.minimum(np.abs(th - c), 90 - np.abs(th - c))
        score = float(L[dist <= win_deg].sum())
        if score > best_score:
            best_score, best = score, c
    near = np.minimum(np.abs(th - best), 90 - np.abs(th - best)) <= win_deg
    z = np.sum(L[near] * np.exp(4j * np.radians(th[near])))
    return float(np.degrees(np.angle(z) / 4) % 90) if abs(z) > 1e-12 else float(best)


def _outline_problem_count(P_map: np.ndarray, a: float, tol_deg: float = 0.1) -> int:
    """Problems of one outline in the Manhattan frame of `a`: 1 if self-intersecting, plus edges tilted > tol_deg."""
    P = rot(np.asarray(P_map, float), a)
    d = np.roll(P, -1, axis=0) - P
    L = np.hypot(d[:, 0], d[:, 1])
    n = int(not _is_simple(P))
    for i in range(len(P)):
        if L[i] < 1e-6:
            continue
        lo, hi = sorted((abs(d[i, 0]), abs(d[i, 1])))
        if np.degrees(np.arctan2(lo, hi)) > tol_deg:
            n += 1
    return n


def assert_clean(store: dict, tol_m: float = 0.15, res_m: float = 0.1) -> list[str]:
    """Checks on a store_map dict; returns a list of problems ([] = clean): outline simple and axis-aligned in the
    Manhattan frame, obstacle vertices inside the outline, floor layers and obstacles not overlapping."""
    problems = []
    for k, poly in enumerate(store.get("outline", [])):
        P = np.asarray(poly, float)
        if len(P) < 4:
            problems.append(f"outline {k}: fewer than 4 vertices")
            continue
        if not _is_simple(P):
            problems.append(f"outline {k}: self-intersecting")
        d = np.roll(P, -1, axis=0) - P
        L = np.hypot(d[:, 0], d[:, 1])
        ref = _manhattan_reference(d, L)
        for i in range(len(P)):
            if L[i] < 1e-6:
                continue
            ang = np.degrees(np.arctan2(d[i, 1], d[i, 0])) % 90
            off = min(abs(ang - ref), 90 - abs(ang - ref))
            tol = max(0.1, float(np.degrees(np.arctan(0.002 / L[i]))))  # world coords are rounded to 1 mm
            if off > tol:
                problems.append(f"outline {k} edge {i}: {off:.2f} deg off the Manhattan frame")
    ref = None
    if store.get("outline") and len(store["outline"][0]) >= 4:
        P0 = np.asarray(store["outline"][0], float)
        d0 = np.roll(P0, -1, axis=0) - P0
        ref = _manhattan_reference(d0, np.hypot(d0[:, 0], d0[:, 1]))
    for o in store.get("obstacles", []):
        if o.get("source") != "tri" or ref is None:
            continue
        P = np.asarray(o["polygon"], float).reshape(-1, 2)
        d = np.roll(P, -1, axis=0) - P
        for i in range(len(P)):
            L = float(np.hypot(*d[i]))
            if L < 1e-6:
                continue
            ang = np.degrees(np.arctan2(d[i, 1], d[i, 0])) % 90
            off = min(abs(ang - ref), 90 - abs(ang - ref))
            if off > max(2.0, float(np.degrees(np.arctan(0.002 / L)))):
                problems.append(f"tri obstacle {o['id']} edge {i}: {off:.2f} deg off the Manhattan frame")
    outline_c = [np.asarray(p, np.float32).reshape(-1, 1, 2) for p in store.get("outline", [])]
    for o in store.get("obstacles", []):
        for x, y in o["polygon"]:
            dist = max((cv2.pointPolygonTest(c, (float(x), float(y)), True) for c in outline_c), default=-1e9)
            if dist < -tol_m:
                problems.append(f"obstacle {o['id']}: vertex outside the outline")
                break
    layers = {
        "seen": [(p["exterior"], p["holes"]) for p in store.get("floor_seen", [])],
        "free": [(p["exterior"], p["holes"]) for p in store.get("floor_free_inferred", [])],
        "unknown": [(p["exterior"], p["holes"]) for p in store.get("floor_unknown", [])],
        "obstacle": [(o["polygon"], []) for o in store.get("obstacles", []) if o["kind"] == "obstacle"],
        "occluded": [(o["polygon"], []) for o in store.get("obstacles", []) if o["kind"] == "occluded"],
    }
    shapes = [s for v in layers.values() for s in v]
    if shapes:
        allp = np.vstack([np.asarray(e, float).reshape(-1, 2) for e, _ in shapes])
        lo, hi = allp.min(0) - 0.5, allp.max(0) + 0.5
        # layers are simplified to 10 cm, so shared edges can differ by a few cm: compare the layers eroded by 15 cm
        k = disk(0.15 / res_m)
        raster = {name: cv2.erode(_raster_world(v, res_m, lo, hi).astype(np.uint8), k).astype(bool)
                  if v else None for name, v in layers.items()}
        names = [n for n in raster if raster[n] is not None]
        for i, x in enumerate(names):
            for y in names[i + 1:]:
                inter = float((raster[x] & raster[y]).sum()) * res_m ** 2
                smaller = min(float(raster[x].sum()), float(raster[y].sum())) * res_m ** 2
                if inter > 0.5 and inter > 0.01 * smaller:
                    problems.append(f"{x} overlaps {y}: {inter:.1f} m2")
    return problems


# ---------------------------------------------------------------- top level
# ---------------------------------------------------------------- top level

# ---------------------------------------------------------------- triangulated shelf points (obstacle_source "tri")

TRI_CELL_M = 0.05        # raster of the triangulated points, Manhattan frame
TRI_LINE_BIN_M = 0.05     # perpendicular histogram of the Manhattan lines
TRI_LINE_HALF_M = 0.075   # points this close to a line position belong to it (+-7.5 cm, 3 bins)
TRI_LINE_SUPPRESS_M = 0.20  # after a line is taken, its +-20 cm neighbourhood is suppressed
TRI_LINE_MIN_PTS = 40     # points within +-7.5 cm needed for a line peak
TRI_LINE_THICK_M = 0.06   # a line face is a 6 cm slab
TRI_RUN_GAP_M = 0.4       # gap along a line that splits it into runs
TRI_RUN_MIN_M = 0.5       # shortest run that is a face
TRI_CLUSTER_LINK_M = 0.10  # leftover points: clusters linked within this
TRI_CLOSE_M = 0.10       # closing of the face raster
TRI_MIN_PTS = 30         # smaller face components are noise
TRI_ELONG = 3.0          # aspect >= this: a shelf face, long side along the shelf
TRI_GAP_M = (0.2, 1.6)   # facing sides of a double-sided shelf
TRI_PAIR_FREE = 0.3      # gap band with free space (free_votes >= carve_votes) above this share: not one shelf
TRI_CELL_AXIS_M = 0.10   # axis carving raster
TRI_STRIP_FREE = 0.3    # a strip at least this free is carved away / splits the box
TRI_AXIS_CELL_M = 0.10  # axisify raster of the tidied tri outline
TRI_STEP_MIN_M = 0.20    # shortest edge of an axisified tri outline (steps are merged below this)
TRI_SPLIT_M = 0.5       # a free run along the long axis this long splits the box
TRI_PIECE_MIN_M2 = 0.1  # smaller carved rectangles are dropped
TRI_PIECE_MIN_SIDE_M = 0.15
TRI_OVERLAP = 0.3        # boxes overlapping more than this share of the smaller one merge
TRI_D_DEFAULT_M = 0.6    # shelf thickness when no double-sided pair exists
TRI_THIN_M = 0.2         # unpaired face that seen floor touches on both sides
TRI_MIN_SIDE_M = 0.3     # compact boxes: every side at least this
TRI_CARVE_VOTES = 2      # a cell two cameras see as floor is free
SHELF_BACK_MAX_BEHIND_M = 5.0   # shelf_back: how far behind the back line the unseen floor is checked
SHELF_BACK_MAX_SEEN_FRAC = 0.05  # shelf_back: seen floor share of the region behind a wall-backed shelf
SHELF_BACK_OBST_FRAC = 0.10      # shelf_back: another obstacle may overlap the region by at most this share of its area
SHELF_BACK_STEP_M = 0.25         # shelf_back: growth step of the cut along the shelf (each end)
SHELF_BACK_CUT_MAX_FRAC = 0.60   # shelf_back: a cut removing more of the outline than this is skipped
SHELF_BACK_LINE_TOL_M = 0.10     # shelf_back: outline edges this close to a back line take its evidence
SHELF_BACK_MIN_FRONT_SEEN = 0.3  # shelf_back: seen floor share of the walkway in front of the shelf (it faces a walkway)
ALIGN_MIN_GAP_M = 0.10          # align_rows: a row end this much inside its partner's end is short
ALIGN_MAX_PASSES = 3             # align_rows: passes until nothing changes
TRI_KEYS = ("faces", "thickness_m", "points", "extruded", "wall_backed", "aligned")
FURN_KEYS = ("shape", "z_m", "radius_m", "class")  # furniture.py items: exported with the obstacle
FURN_NEAR_M = 1.0  # furniture whose centre is this close outside the traced outline is kept (boxes against a wall)
FURN_TRI_OVERLAP = 0.2  # furniture overlapping a tri shelf box (union, or one box) by more than this share is skipped
FURN_REPLACE_FRAC = 0.8  # a small tri box with this share inside a furniture footprint is a table leg or base: furniture wins
FURN_REPLACE_AREA = 1.5  # ... when the footprint is at least this many times its area
FURN_REPLACE_SHELF_M = 2.0  # ... and the box is not shelf-like (length >= this and aspect >= FURN_REPLACE_ASPECT)
FURN_REPLACE_ASPECT = 3.0
FURN_TAG_KEYS = ("furn_class", "furn_z")  # a skipped furniture item tags the tri box it overlaps most (zones kind)


def _furniture_obstacles(items: list[dict], existing: list[dict], polys: list[np.ndarray], cm: float,
                         bev: dict, shape: tuple[int, int]) -> list[dict]:
    """furniture.py items (world m) -> obstacle dicts, source "furniture" (map px). Kept when the centre lies inside
    the traced outline `polys` (map px) or within FURN_NEAR_M of it; skipped when more than half the footprint is
    already covered (earlier furniture counts), or when it overlaps a tri shelf box (source "tri" in `existing`)
    by more than FURN_TRI_OVERLAP of its area (union of the boxes) or of any single box's area. A skipped item with a
    class tags the tri box it shares most pixels with (furn_class, furn_z; the larger overlap wins). No tidy / merge /
    align: round tables stay round.

    Exception: tri boxes that lie (>= FURN_REPLACE_FRAC) inside the footprint, are much smaller than it and are not
    shelf-like (short or square: points on a table's legs or base) do not block it; the footprint is kept, the boxes get
    "replaced_by_furniture": True and the caller drops them."""
    px_m = 100.0 / cm
    maps = [_world_px(np.c_[np.asarray(it["polygon"], float).reshape(-1, 2), np.zeros(len(it["polygon"]))], bev)
            for it in items]
    ox, oy, H, W = _canvas(polys, [o["polygon_px"] for o in existing] + maps, shape)
    covered = _fill_canvas([o["polygon_px"] for o in existing], ox, oy, H, W)
    tri_obs = [o for o in existing if o.get("source") == "tri"]
    tri = [o["polygon_px"] for o in tri_obs]
    tri_union = _fill_canvas(tri, ox, oy, H, W)
    tag_px: dict[int, int] = {}  # tri box index -> overlap px of the item that tagged it
    outline = [np.asarray(p, np.float32).reshape(-1, 1, 2) for p in polys]
    out = []

    def shelf_like(t: np.ndarray) -> bool:
        (_, _), (a, b), _ = cv2.minAreaRect(np.asarray(t, np.float32).reshape(-1, 2))
        long_m, short_m = max(a, b) / px_m, min(a, b) / px_m
        return long_m >= FURN_REPLACE_SHELF_M and long_m / max(short_m, 1e-6) >= FURN_REPLACE_ASPECT

    for it, poly in zip(items, maps):
        cen = poly.mean(axis=0)
        # signed distance (px, > 0 inside) to the outline: the best over its polygons
        if max(cv2.pointPolygonTest(p, (float(cen[0]), float(cen[1])), True) for p in outline) < -FURN_NEAR_M * px_m:
            continue
        if tri:  # shelf boxes: share of the item inside their union, and share of each box inside the item
            item_m = _fill_canvas([poly], ox, oy, H, W)
            item_area = float(cv2.contourArea(poly.astype(np.float32)))
            rep = [k for k, t in enumerate(tri)
                   if _poly_frac(t + [ox, oy], item_m) >= FURN_REPLACE_FRAC and not shelf_like(t)
                   and item_area >= FURN_REPLACE_AREA * float(cv2.contourArea(np.asarray(t, np.float32).reshape(-1, 2)))]
            rest = [t for k, t in enumerate(tri) if k not in rep]
            rest_union = _fill_canvas(rest, ox, oy, H, W) if rep else tri_union
            if _poly_frac(poly + [ox, oy], rest_union) > FURN_TRI_OVERLAP or \
                    any(_poly_frac(t + [ox, oy], item_m) > FURN_TRI_OVERLAP for t in rest):
                if "class" in it:  # tag the box with the most shared pixels (first item wins a tie)
                    shared = [int((_fill_canvas([t], ox, oy, H, W) & item_m).sum()) for t in tri]
                    k = int(np.argmax(shared))
                    if shared[k] > tag_px.get(k, 0):
                        tag_px[k] = shared[k]
                        tri_obs[k].update(furn_class=it["class"], furn_z=it["z_m"])
                continue
            if rep:  # the footprint replaces the small boxes: what they cover no longer counts as covered
                for k in rep:
                    tri_obs[k]["replaced_by_furniture"] = True
                covered = _fill_canvas([o["polygon_px"] for o in existing if not o.get("replaced_by_furniture")],
                                       ox, oy, H, W) | _fill_canvas([o["polygon_px"] for o in out], ox, oy, H, W)
                tri_union = rest_union
        if _poly_frac(poly + [ox, oy], covered) > 0.5:
            continue
        rect = cv2.minAreaRect(poly.astype(np.float32))
        o = {"kind": "obstacle", "source": "furniture", "corners_px": cv2.boxPoints(rect),
             "size_px": np.array(rect[1], float), "polygon_px": poly,
             "area_px": float(cv2.contourArea(poly.astype(np.float32))), "contact_clusters": 0,
             "shape": it["shape"], "z_m": it["z_m"]}
        if it["shape"] == "circle":
            o["radius_m"] = it["radius_m"]
        if "class" in it:  # furniture.classify_items: mask class under the footprint
            o["class"] = it["class"]
        out.append(o)
        cv2.fillPoly(covered.view(np.uint8), [np.round(poly + [ox, oy]).astype(np.int32)], 1)
    return out


def _world_px(xyz: np.ndarray, bev: dict) -> np.ndarray:
    """World metres (N,3) -> map px (N,2): inverse of the Grid mapping in homography.py."""
    s = 100.0 / float(bev["cm_per_px"])
    return np.c_[(xyz[:, 0] - float(bev["x0"])) * s, (float(bev["y1"]) - xyz[:, 1]) * s]


def _points_mask(px: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    m = np.zeros(shape, bool)
    p = np.round(px).astype(int)
    ok = (p[:, 0] >= 0) & (p[:, 0] < shape[1]) & (p[:, 1] >= 0) & (p[:, 1] < shape[0])
    m[p[ok, 1], p[ok, 0]] = True
    return m


def _rect_floor_frac(lo: np.ndarray, hi: np.ndarray, a: float, seen: np.ndarray, s: float) -> float:
    """Share of seen-floor cells in the Manhattan-frame rectangle [lo, hi] (metres), sampled every TRI_CELL_M."""
    if np.any(hi <= lo):
        return 0.0
    axes = []
    for k in (0, 1):
        n = max(1, int(np.ceil((hi[k] - lo[k]) / TRI_CELL_M)))
        axes.append(lo[k] + (np.arange(n) + 0.5) * (hi[k] - lo[k]) / n)
    g = np.stack(np.meshgrid(*axes), -1).reshape(-1, 2) * s   # frame px, as _sample_map expects
    return float(_sample_map(g, a, seen).mean())


def _shelf_contacts(contact: np.ndarray, a: float, cm: float, shelves: list[dict],
                    eps_cm: float = 30, link_cm: float = 15) -> list[int]:
    """Contact clusters (clustered as in find_obstacles) within link_cm of each shelf box."""
    s = 100.0 / cm
    con = np.asarray(contact) > 0
    _, clab = cv2.connectedComponents(cv2.dilate(con.astype(np.uint8), disk(eps_cm / cm / 2)), connectivity=8)
    r, c = np.nonzero(con)
    lab = clab[r, c]
    P = rot(np.c_[c, r].astype(float), a) / s
    link = link_cm / 100.0
    out = []
    for b in shelves:
        m = np.all((P >= b["lo"] - link) & (P <= b["hi"] + link), axis=1)
        out.append(len(set(lab[m].tolist()) - {0}))
    return out


def _runs(F: np.ndarray, sel: np.ndarray, ax: int) -> list[np.ndarray]:
    """Indices sel split along axis ax wherever the gap between consecutive points exceeds TRI_RUN_GAP_M."""
    if not len(sel):
        return []
    o = sel[np.argsort(F[sel, ax])]
    return np.split(o, np.flatnonzero(np.diff(F[o, ax]) > TRI_RUN_GAP_M) + 1)


def _manhattan_lines(F: np.ndarray) -> tuple[list[dict], np.ndarray]:
    """Step 1-2 (Manhattan lines): for each axis, a 5 cm histogram of the perpendicular coordinate, smoothed by a
    3-bin box (= +-7.5 cm); a peak needs >= TRI_LINE_MIN_PTS points. Greedy, strongest peak first (over both axes):
    the peak's points within +-7.5 cm are split into runs (gaps > TRI_RUN_GAP_M), runs with >= TRI_MIN_PTS points and
    >= TRI_RUN_MIN_M long are faces (6 cm slabs), their points are used up. Either way the +-20 cm around the peak is
    suppressed on that axis. -> (faces, mask of points not used by a face)."""
    avail = np.ones(len(F), bool)
    state = []
    for ax in (0, 1):
        perp = 1 - ax
        origin = F[:, perp].min() - TRI_LINE_BIN_M
        nb = int(np.ceil((F[:, perp].max() - origin) / TRI_LINE_BIN_M)) + 2
        state.append({"ax": ax, "perp": perp, "origin": origin, "nb": nb,
                      "bin": np.floor((F[:, perp] - origin) / TRI_LINE_BIN_M).astype(int),
                      "banned": np.zeros(nb, bool)})
    sup = int(round(TRI_LINE_SUPPRESS_M / TRI_LINE_BIN_M))
    faces = []
    while True:
        best = None
        for st in state:
            h = np.bincount(st["bin"][avail], minlength=st["nb"]).astype(float)
            hs = np.convolve(h, np.ones(3), mode="same")          # +-7.5 cm counts
            left, right = np.r_[0.0, hs[:-1]], np.r_[hs[1:], 0.0]
            cand = (hs >= TRI_LINE_MIN_PTS) & (hs >= left) & (hs >= right) & ~st["banned"]
            if cand.any():
                j = int(np.argmax(np.where(cand, hs, -1.0)))
                if best is None or hs[j] > best[0]:
                    best = (hs[j], st, j)
        if best is None:
            break
        _, st, j = best
        ax, perp = st["ax"], st["perp"]
        centre = st["origin"] + (j + 0.5) * TRI_LINE_BIN_M
        sel = np.flatnonzero(avail & (np.abs(F[:, perp] - centre) <= TRI_LINE_HALF_M))
        good = [r for r in _runs(F, sel, ax) if len(r) >= TRI_MIN_PTS and np.ptp(F[r, ax]) >= TRI_RUN_MIN_M]
        st["banned"][max(0, j - sup): j + sup + 1] = True
        for r in good:
            avail[r] = False
            lo, hi = np.zeros(2), np.zeros(2)
            lo[ax], hi[ax] = F[r, ax].min(), F[r, ax].max()
            c = float(np.median(F[r, perp]))
            lo[perp], hi[perp] = c - TRI_LINE_THICK_M / 2, c + TRI_LINE_THICK_M / 2
            faces.append({"lo": lo, "hi": hi, "axis": ax, "aspect": float((hi - lo)[ax] / TRI_LINE_THICK_M),
                          "pts": len(r)})
    return faces, avail


def _compact_clusters(F: np.ndarray, mask: np.ndarray) -> list[dict]:
    """Leftover points (mask): face cells (>= 2 points per 5 cm cell), closed, clusters linked within
    TRI_CLUSTER_LINK_M, clusters with >= TRI_MIN_PTS points -> boxes of their points. Marked compact (aspect 0)."""
    idx = np.flatnonzero(mask)
    if not len(idx):
        return []
    P = F[idx]
    ij = np.floor((P - (P.min(0) - TRI_CLUSTER_LINK_M)) / TRI_CELL_M).astype(int)
    cnt = np.zeros(ij.max(0)[::-1] + 1, int)
    np.add.at(cnt, (ij[:, 1], ij[:, 0]), 1)
    k_close = 2 * int(round(TRI_CLOSE_M / TRI_CELL_M / 2)) + 1   # odd, centred (see tri_obstacles)
    closed = cv2.morphologyEx((cnt >= 2).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((k_close, k_close), np.uint8))
    _, lab = cv2.connectedComponents(cv2.dilate(closed, disk(TRI_CLUSTER_LINK_M / TRI_CELL_M / 2)), connectivity=8)
    comp_of = np.where(closed[ij[:, 1], ij[:, 0]] > 0, lab[ij[:, 1], ij[:, 0]], 0)
    counts = np.bincount(comp_of)
    out = []
    for k in np.flatnonzero(counts >= TRI_MIN_PTS):
        if k == 0:
            continue
        Q = P[comp_of == k]
        out.append({"lo": Q.min(0), "hi": Q.max(0), "axis": 0, "aspect": 0.0, "pts": int(counts[k])})
    return out


def _carve_axis(o: dict, free_votes: np.ndarray, a: float, cm: float, carve_votes: int) -> list[dict]:
    """Free-space carving of a shelf box, giving axis rectangles only (no diagonal edges). The box is rasterised in
    the Manhattan frame at TRI_CELL_AXIS_M; a cell is free if free_votes >= carve_votes. Then, per piece: (a) outer
    strips (row / column) at least TRI_STRIP_FREE free are peeled off; (b) an interior run of free strips along the
    long axis at least TRI_SPLIT_M long splits the piece; (c) each piece is its axis rectangle, dropped if smaller
    than TRI_PIECE_MIN_M2 or with a side under TRI_PIECE_MIN_SIDE_M."""
    s = 100.0 / cm
    free = np.asarray(free_votes) >= carve_votes
    fr = rot(np.asarray(o["corners_px"], float), a) / s          # frame metres
    lo, hi = fr.min(0), fr.max(0)
    n = np.maximum(1, np.ceil((hi - lo) / TRI_CELL_AXIS_M).astype(int))
    cell = (hi - lo) / n
    gx = lo[0] + (np.arange(n[0]) + 0.5) * cell[0]
    gy = lo[1] + (np.arange(n[1]) + 0.5) * cell[1]
    G = _sample_map(np.stack(np.meshgrid(gx, gy, indexing="ij"), -1).reshape(-1, 2) * s, a, free)
    G = G.reshape(n[0], n[1])

    def peel(r):
        i0, i1, j0, j1 = r
        while i1 > i0 and j1 > j0:
            sides = {"i0": G[i0, j0:j1].mean(), "i1": G[i1 - 1, j0:j1].mean(),
                     "j0": G[i0:i1, j0].mean(), "j1": G[i0:i1, j1 - 1].mean()}
            k = max(sides, key=sides.get)
            if sides[k] < TRI_STRIP_FREE:
                break
            i0, i1, j0, j1 = ((i0 + 1, i1, j0, j1) if k == "i0" else (i0, i1 - 1, j0, j1) if k == "i1"
                              else (i0, i1, j0 + 1, j1) if k == "j0" else (i0, i1, j0, j1 - 1))
        return (i0, i1, j0, j1)

    def split(r):
        i0, i1, j0, j1 = r = peel(r)
        if i1 <= i0 or j1 <= j0:
            return []
        ax = 0 if (i1 - i0) * cell[0] >= (j1 - j0) * cell[1] else 1
        strips = G[i0:i1, j0:j1].mean(axis=1 - ax) >= TRI_STRIP_FREE   # long-axis strips, free or not
        L = len(strips)
        k = 0
        while k < L:
            if not strips[k]:
                k += 1
                continue
            e = k
            while e < L and strips[e]:
                e += 1
            if k > 0 and e < L and (e - k) * cell[ax] >= TRI_SPLIT_M:
                if ax == 0:
                    return split((i0, i0 + k, j0, j1)) + split((i0 + e, i1, j0, j1))
                return split((i0, i1, j0, j0 + k)) + split((i0, i1, j0 + e, j1))
            k = e
        return [r]

    box_px = float(np.prod((hi - lo) * s))
    out = []
    for i0, i1, j0, j1 in split((0, n[0], 0, n[1])):
        x0, x1 = lo[0] + i0 * cell[0], lo[0] + i1 * cell[0]
        y0, y1 = lo[1] + j0 * cell[1], lo[1] + j1 * cell[1]
        w, d = x1 - x0, y1 - y0
        if w * d < TRI_PIECE_MIN_M2 or min(w, d) < TRI_PIECE_MIN_SIDE_M:
            continue
        corners = rot(np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]]) * s, -a)
        size_px = np.array([w, d]) * s
        out.append({"kind": o["kind"], "corners_px": corners, "size_px": size_px, "polygon_px": corners,
                    "area_px": float(np.prod(size_px)), "source": o["source"],
                    "contact_clusters": o["contact_clusters"], "carved": True,
                    "carved_px": box_px - float(np.prod(size_px))})
    return out


def _axisify_tri(obs: list[dict], a: float, cm: float) -> list[dict]:
    """After tidy, tri obstacles only: the tidied polygon is rasterised in the Manhattan frame at TRI_AXIS_CELL_M
    (a cell is on if its centre is inside), closed then opened with a 3x3 kernel (no 1-cell staircase steps), and
    each connected piece becomes its own obstacle. Its polygon is the outer contour on the grid (axis edges only),
    corners / size its axis bounding box, area its cell count. Pieces under TRI_PIECE_MIN_M2 are dropped.
    Other sources pass through unchanged."""
    s = 100.0 / cm
    cell = TRI_AXIS_CELL_M * s                                   # cell size, map px
    out = []
    for o in obs:
        if o.get("source") != "tri":
            out.append(o)
            continue
        F = rot(np.asarray(o["polygon_px"], float).reshape(-1, 2), a)
        org = F.min(0) - 2 * cell
        n = np.ceil((F.max(0) - org) / cell).astype(int) + 4
        m = np.zeros((n[1], n[0]), np.uint8)
        shift = 4
        # pixel i has its centre at cell coordinate i + 0.5 in the polygon's own units: test against i + 0.5 - 0.5
        cc = (F - org) / cell - 0.5
        cv2.fillPoly(m, [np.round(cc * (1 << shift)).astype(np.int32)], 1, shift=shift)
        k = np.ones((3, 3), np.uint8)
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, k)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, k)
        nlab, lab, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
        for c in range(1, nlab):
            cnt = int(stats[c, cv2.CC_STAT_AREA])
            if cnt * TRI_AXIS_CELL_M ** 2 < TRI_PIECE_MIN_M2:
                continue
            contours, _ = cv2.findContours((lab == c).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if not contours:
                continue
            big = max(contours, key=cv2.contourArea).reshape(-1, 2).astype(float)
            # cells touching only at a corner give diagonal steps: go round them (one axis move, then the other)
            steps = []
            for q, r in zip(big, np.roll(big, -1, axis=0)):
                steps.append(q)
                if q[0] != r[0] and q[1] != r[1]:
                    steps.append(np.array([r[0], q[1]]))
            big = np.array(steps)
            poly_f = remove_steps(org + (big + 0.5) * cell, TRI_STEP_MIN_M * s)   # no steps under 20 cm
            x0, y0 = stats[c, cv2.CC_STAT_LEFT], stats[c, cv2.CC_STAT_TOP]
            w, h = stats[c, cv2.CC_STAT_WIDTH], stats[c, cv2.CC_STAT_HEIGHT]
            box = org + np.array([[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]], float) * cell
            out.append(dict(o, polygon_px=rot(poly_f, -a), corners_px=rot(box, -a),
                            size_px=np.array([w, h], float) * cell, area_px=cnt * cell ** 2,
                            tidy="rectilinear+axis"))
    return out


def tri_obstacles(xyz: np.ndarray, bev: dict, a: float, cm: float) -> tuple[list[dict], dict]:
    """Triangulated shelf points (world m, see shelf_points.py) -> shelf obstacles in the Manhattan frame:
    face cells, components, pairing of double-sided shelves, extrusion of single faces away from the seen floor,
    compact boxes, merge of overlapping boxes, then free-space carving with floor_votes. -> (obstacles, tri info)."""
    s = 100.0 / cm
    votes = np.asarray(bev["floor_votes"])
    seen = votes >= 1
    free = votes >= TRI_CARVE_VOTES
    contact = np.asarray(bev["obstacle_contact"])
    info = {"d_est_m": TRI_D_DEFAULT_M, "d_source": "default", "pairs": 0, "faces": 0}
    xyz = np.asarray(xyz, float).reshape(-1, 3)
    if len(xyz) == 0:
        return [], info
    F = rot(_world_px(xyz, bev), a) / s                      # Manhattan frame, metres
    # 1-2. faces: Manhattan lines (runs of points on one perpendicular position), then compact clusters of the rest
    faces, unused = _manhattan_lines(F)
    comps = faces + _compact_clusters(F, unused)
    info["faces"] = len(comps)
    elong = [i for i, c in enumerate(comps) if c["aspect"] >= TRI_ELONG]
    # 3. pairs: same long axis, >= 50 % overlap of the shorter, facing gap 0.2-1.6 m, gap band not seen as floor
    cands = []
    for i, j in combinations(elong, 2):
        A, B = comps[i], comps[j]
        if A["axis"] != B["axis"]:
            continue
        ax, sx = A["axis"], 1 - A["axis"]
        p, q = (A, B) if A["lo"][sx] <= B["lo"][sx] else (B, A)
        gap = float(q["lo"][sx] - p["hi"][sx])
        if not TRI_GAP_M[0] <= gap <= TRI_GAP_M[1]:
            continue
        ov_lo, ov_hi = max(A["lo"][ax], B["lo"][ax]), min(A["hi"][ax], B["hi"][ax])
        shorter = min(A["hi"][ax] - A["lo"][ax], B["hi"][ax] - B["lo"][ax])
        if ov_hi - ov_lo < 0.5 * shorter:
            continue
        band_lo, band_hi = np.zeros(2), np.zeros(2)
        band_lo[ax], band_hi[ax] = ov_lo, ov_hi
        band_lo[sx], band_hi[sx] = p["hi"][sx], q["lo"][sx]
        if _rect_floor_frac(band_lo, band_hi, a, free, s) >= TRI_PAIR_FREE:
            continue
        cands.append((gap, i, j))
    used, pairs = set(), []
    for gap, i, j in sorted(cands):
        if i not in used and j not in used:
            used |= {i, j}
            pairs.append((i, j))
    shelves = []
    thick = []
    for i, j in pairs:
        lo = np.minimum(comps[i]["lo"], comps[j]["lo"])
        hi = np.maximum(comps[i]["hi"], comps[j]["hi"])
        thick.append(float(hi[1 - comps[i]["axis"]] - lo[1 - comps[i]["axis"]]))
        shelves.append({"lo": lo, "hi": hi, "faces": 2, "pts": comps[i]["pts"] + comps[j]["pts"]})
    # 4. shelf thickness from the pairs
    if thick:
        d = float(np.median(thick))
        info.update(d_est_m=round(d, 3), d_source="pairs")
    else:
        d = TRI_D_DEFAULT_M
    info["pairs"] = len(pairs)
    # 5. unpaired elongated faces: extrude by d towards the side with less seen floor; both sides floor: thin
    for i in elong:
        if i in used:
            continue
        c = comps[i]
        ax, sx = c["axis"], 1 - c["axis"]
        lo, hi = c["lo"].copy(), c["hi"].copy()

        def band(x0_: float, x1_: float) -> float:
            b_lo, b_hi = np.zeros(2), np.zeros(2)
            b_lo[ax], b_hi[ax] = lo[ax], hi[ax]
            b_lo[sx], b_hi[sx] = x0_, x1_
            return _rect_floor_frac(b_lo, b_hi, a, seen, s)

        f_low, f_high = band(lo[sx] - d, lo[sx]), band(hi[sx], hi[sx] + d)
        if f_low > 0.5 and f_high > 0.5:
            mid = (lo[sx] + hi[sx]) / 2
            lo[sx], hi[sx] = mid - TRI_THIN_M / 2, mid + TRI_THIN_M / 2
            side = "none"
        elif f_low <= f_high:
            lo[sx], side = lo[sx] - d, "lo"
        else:
            hi[sx], side = hi[sx] + d, "hi"
        shelves.append({"lo": lo, "hi": hi, "faces": 1, "pts": c["pts"], "extruded": side})
    # 6. compact components: each side at least TRI_MIN_SIDE_M
    for c in comps:
        if c["aspect"] >= TRI_ELONG:
            continue
        lo, hi = c["lo"].copy(), c["hi"].copy()
        for k in (0, 1):
            if hi[k] - lo[k] < TRI_MIN_SIDE_M:
                mid = (lo[k] + hi[k]) / 2
                lo[k], hi[k] = mid - TRI_MIN_SIDE_M / 2, mid + TRI_MIN_SIDE_M / 2
        shelves.append({"lo": lo, "hi": hi, "faces": 1, "pts": c["pts"]})
    # 7. boxes overlapping more than TRI_OVERLAP of the smaller one become their union
    area = lambda b: float(np.prod(b["hi"] - b["lo"]))  # noqa: E731
    merged = True
    while merged:
        merged = False
        for x in range(len(shelves)):
            for y in range(x + 1, len(shelves)):
                A, B = shelves[x], shelves[y]
                inter = float(np.prod(np.clip(np.minimum(A["hi"], B["hi"]) - np.maximum(A["lo"], B["lo"]), 0, None)))
                if inter > 0 and inter > TRI_OVERLAP * min(area(A), area(B)):
                    shelves[x] = {"lo": np.minimum(A["lo"], B["lo"]), "hi": np.maximum(A["hi"], B["hi"]),
                                  "faces": min(2, A["faces"] + B["faces"]), "pts": A["pts"] + B["pts"]}
                    del shelves[y]
                    merged = True
                    break
            if merged:
                break
    # 8. obstacle dicts (same keys as find_obstacles), carved by free space
    contacts = _shelf_contacts(contact, a, cm, shelves)
    obs = []
    for b, nc in zip(shelves, contacts):
        lo, hi = b["lo"], b["hi"]
        corners = rot(np.array([[lo[0], lo[1]], [hi[0], lo[1]], [hi[0], hi[1]], [lo[0], hi[1]]]) * s, -a)
        size_px = (hi - lo) * s
        o = {"kind": "obstacle", "corners_px": corners, "size_px": size_px, "polygon_px": corners,
             "area_px": float(np.prod(size_px)), "source": "tri", "contact_clusters": nc,
             "faces": b["faces"], "thickness_m": round(float(np.min(hi - lo)), 2), "points": b["pts"]}
        if "extruded" in b:
            o["extruded"] = b["extruded"]
        for piece in _carve_axis(o, votes, a, cm, TRI_CARVE_VOTES):
            piece.update({k: o[k] for k in TRI_KEYS if k in o})
            obs.append(piece)
    return obs, info


# ---------------------------------------------------------------- shelves against a wall (obstacle_source "tri")

def _walls_list(polys: list[np.ndarray], info: list[list[dict]] | None, world, cm: float, wall_mask: np.ndarray,
                wall_reach_cm: float, wall_support: float, wall_hit: float) -> list[dict]:
    """Outline edges -> wall entries (world metres). Without info, the edge support is measured on wall_mask."""
    s = 100.0 / cm
    walls = []
    for pi, poly in enumerate(polys):
        for ei, (p, q) in enumerate(zip(poly, np.roll(poly, -1, axis=0))):
            length = np.linalg.norm(q - p) / s
            if length < 0.05:
                continue
            if info is not None:
                e = info[pi][ei]
                sup = e.get("support", 0.0)
            else:
                e = {"push_px": 0.0, "hit": 0.0}
                sup = edge_support(p, q, wall_mask, wall_reach_cm / cm)
            evidence = e.get("evidence")
            snapped = evidence in ("bracket", "bridge")
            is_wall = sup >= wall_support or e["hit"] >= wall_hit or evidence is not None
            walls.append({"polygon": pi, "p1": world(p)[0], "p2": world(q)[0], "length_m": round(length, 2),
                          "kind": "wall" if is_wall else "boundary", "support": round(sup, 2),
                          "shadow_hit": e["hit"], "pushed_m": round(e["push_px"] * cm / 100, 2),
                          "evidence": evidence, "snapped": snapped, "bound_cm": e.get("bound_cm"),
                          "straightened_deg": e.get("straightened_deg"),
                          "straighten_rejected": e.get("straighten_rejected")})
    return walls


def _frame_rect_px(lo: np.ndarray, hi: np.ndarray, a: float, s: float) -> np.ndarray:
    """Axis rectangle in the Manhattan frame (metres) -> 4 corners in map px."""
    c = np.array([[lo[0], lo[1]], [hi[0], lo[1]], [hi[0], hi[1]], [lo[0], hi[1]]], float) * s
    return rot(c, -a)


def _strip_px(ax: int, a_lo: float, a_hi: float, sx: int, s_lo: float, s_hi: float, a: float, s: float) -> np.ndarray:
    """Rectangle [a_lo, a_hi] along axis ax and [s_lo, s_hi] along sx (frame metres) -> map px corners."""
    lo, hi = np.zeros(2), np.zeros(2)
    lo[ax], hi[ax] = a_lo, a_hi
    lo[sx], hi[sx] = s_lo, s_hi
    return _frame_rect_px(lo, hi, a, s)


def _local_poly(poly_px: np.ndarray, ox: int, oy: int, H: int, W: int) -> tuple[int, int, np.ndarray]:
    """Polygon (map px) -> (row, col, mask) of its raster inside the canvas window (canvas = map + (ox, oy))."""
    P = np.asarray(poly_px, float).reshape(-1, 2) + [ox, oy]
    x0, y0 = max(int(np.floor(P[:, 0].min())) - 1, 0), max(int(np.floor(P[:, 1].min())) - 1, 0)
    x1, y1 = min(int(np.ceil(P[:, 0].max())) + 2, W), min(int(np.ceil(P[:, 1].max())) + 2, H)
    if x1 <= x0 or y1 <= y0:
        return 0, 0, np.zeros((0, 0), bool)
    m = np.zeros((y1 - y0, x1 - x0), np.uint8)
    cv2.fillPoly(m, [np.round(P - [x0, y0]).astype(np.int32)], 1)
    return y0, x0, m.astype(bool)


def _shelf_region(poly_px: np.ndarray, origin: tuple[int, int], room: np.ndarray, seen: np.ndarray,
                  others: list) -> tuple[int, int, float, float]:
    """Polygon (map px) on the outline canvas -> (cells of the polygon, cells inside the outline, seen-floor share of
    those, worst share of another obstacle's area that lies inside the outline part). others: _local_poly windows."""
    ox, oy = origin
    H, W = room.shape
    full = _fill_canvas([poly_px], ox, oy, H, W)
    ins = full & room
    n_full, n_in = int(full.sum()), int(ins.sum())
    if n_in == 0:
        return n_full, 0, 0.0, 0.0
    seen_frac = float((ins & seen).sum()) / n_in
    worst = 0.0
    for r, c, m in others:
        area = int(m.sum())
        if area:
            worst = max(worst, float((ins[r:r + m.shape[0], c:c + m.shape[1]] & m).sum()) / area)
    return n_full, n_in, seen_frac, worst


def _outline_grid(polys: list[np.ndarray], a: float, cell_px: float, up: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """Outline polygons (map px) -> (bool occupancy grid in the Manhattan frame, lo in cells). A cell is on when half
    of it is inside a polygon (same sub-sampling as _raster_cells, for all polygons at once)."""
    fr = [rot(np.asarray(p, float), a) / cell_px for p in polys]
    allp = np.vstack(fr)
    lo = np.floor(allp.min(0)) - 2
    hi = np.ceil(allp.max(0)) + 2
    nu, nv = int(hi[0] - lo[0]), int(hi[1] - lo[1])
    canvas = np.zeros((nv * up, nu * up), np.uint8)
    for f in fr:
        cv2.fillPoly(canvas, [np.round((f - lo) * up).astype(np.int32)], 1)
    return canvas.reshape(nv, up, nu, up).mean(axis=(1, 3)) >= 0.5, lo


def _grid_rect_mask(shape: tuple[int, int], lo: np.ndarray, cell_px: float, r_lo: np.ndarray,
                    r_hi: np.ndarray) -> np.ndarray:
    """Cells of the grid whose centre lies in the frame rectangle [r_lo, r_hi] (frame px)."""
    nv, nu = shape
    cu = (np.arange(nu) + lo[0] + 0.5) * cell_px
    cv = (np.arange(nv) + lo[1] + 0.5) * cell_px
    cols = (cu >= r_lo[0]) & (cu <= r_hi[0])
    rows = (cv >= r_lo[1]) & (cv <= r_hi[1])
    return rows[:, None] & cols[None, :]


def _cut_info(new_polys: list[np.ndarray], old_polys: list[np.ndarray], old_info: list[list[dict]], a: float,
              cm: float, cuts: list[tuple[int, float, float, float]]) -> list[list[dict]]:
    """Info for the re-traced outline: an edge on a cut's back line (parallel, within SHELF_BACK_LINE_TOL_M, overlapping
    the cut range) gets the shelf_back evidence; the others copy the closest parallel old edge (_rectify_info)."""
    s = 100.0 / cm
    segs = []
    for k, poly in enumerate(old_polys):
        P = rot(np.asarray(poly, float), a)
        n = len(P)
        for j in range(n):
            A, B = P[j], P[(j + 1) % n]
            along = 0 if abs(B[0] - A[0]) >= abs(B[1] - A[1]) else 1
            segs.append({"snap": True, "along": along, "info": old_info[k][j], "A": A, "B": B})
    out = []
    for pm in new_polys:
        Pc = rot(np.asarray(pm, float), a)
        n = len(Pc)
        infos = _rectify_info(Pc, segs, cm)
        for j in range(n):
            A, B = Pc[j], Pc[(j + 1) % n]
            along = 0 if abs(B[0] - A[0]) >= abs(B[1] - A[1]) else 1
            const = (A[1 - along] + B[1 - along]) / 2 / s
            a_lo, a_hi = sorted((A[along] / s, B[along] / s))
            for ax_c, back_c, c_lo, c_hi in cuts:
                if along == ax_c and abs(const - back_c) <= SHELF_BACK_LINE_TOL_M and min(a_hi, c_hi) - max(a_lo, c_lo) > 0:
                    infos[j] = {"push_px": 0.0, "hit": 0.0, "evidence": "shelf_back"}
                    break
        out.append(infos)
    return out


def shelf_back_walls(polys: list[np.ndarray], info: list[list[dict]] | None, obstacles: list[dict], bev: dict,
                     a: float, cm: float, d_est: float, room: np.ndarray, origin: tuple[int, int],
                     max_behind_m: float = SHELF_BACK_MAX_BEHIND_M,
                     max_seen_frac: float = SHELF_BACK_MAX_SEEN_FRAC) -> tuple[list[np.ndarray], list, list[int]]:
    """shelf_back: a tri shelf that is elongated (aspect >= TRI_ELONG) with unseen floor behind it backs onto a wall.
    Behind = within max_behind_m, clipped to the outline, < max_seen_frac seen, no other obstacle in it. The back side
    of an extruded shelf (extruded "lo"/"hi") is its extrusion side, with the full depth d_est. A paired shelf (no
    extrusion) backs onto the side of its box with the lower seen floor share, at its own measured depth. A back side
    is accepted only if the walkway in front of the shelf (the opposite side, within max_behind_m) has seen floor share
    >= SHELF_BACK_MIN_FRONT_SEEN. The outline is cut back to the shelf's back line (grown along the shelf in
    SHELF_BACK_STEP_M steps while the same test holds), the cut is re-traced, and the shelf gets wall_backed=True and
    its box [face, back] (its dict is updated in place).
    room / origin: the outline canvas and the offset of map px on it. -> (polys, info, backed): backed = indices
    into obstacles. A cut that removes more than SHELF_BACK_CUT_MAX_FRAC of the outline, or leaves outline problems,
    is skipped with a warning. A shelf whose behind region is already outside the outline is backed without a cut."""
    cands = [i for i, o in enumerate(obstacles) if o.get("source") == "tri" and o.get("kind") == "obstacle"]
    if not cands or not polys:
        return polys, info, []
    s = 100.0 / cm
    cell_px = TRI_CELL_M * s
    ox, oy = origin
    room = np.asarray(room, bool)
    H, W = room.shape
    votes = np.asarray(bev["floor_votes"])
    seen = np.zeros((H, W), bool)
    seen[oy:oy + votes.shape[0], ox:ox + votes.shape[1]] = votes >= 1
    if info is None:
        info = [[{"push_px": 0.0, "hit": 0.0} for _ in poly] for poly in polys]
    windows = {i: _local_poly(o["polygon_px"], ox, oy, H, W) for i, o in enumerate(obstacles)
               if o.get("kind") == "obstacle"}

    def region(poly_px, others):
        return _shelf_region(poly_px, origin, room, seen, others)

    def strip_ok(st):
        n_full, n_in, seen_f, worst = st
        return n_in > 0 and n_in >= 0.5 * n_full and seen_f < max_seen_frac and worst <= SHELF_BACK_OBST_FRAC

    plans = []
    for i in cands:
        o = obstacles[i]
        F = rot(np.asarray(o["polygon_px"], float).reshape(-1, 2), a) / s
        lo, hi = F.min(0), F.max(0)
        ext = hi - lo
        if ext.min() <= 0 or ext.max() < TRI_ELONG * ext.min():
            continue
        ax = 0 if ext[0] >= ext[1] else 1
        sx = 1 - ax
        others = [w for k, w in windows.items() if k != i]
        if o.get("extruded") in ("lo", "hi"):                # (out, face, back): the extrusion side is the back
            out = -1.0 if o["extruded"] == "lo" else 1.0
            face = hi[sx] if out < 0 else lo[sx]
            sides = [(out, face, face + out * float(d_est))]
        else:                                                # paired: the box's own sides, measured depth
            sides = [(-1.0, hi[sx], lo[sx]), (1.0, lo[sx], hi[sx])]
        scored = []
        for out, face, back in sides:
            s_near, s_far = sorted((back, back + out * max_behind_m))
            st = region(_strip_px(ax, lo[ax], hi[ax], sx, s_near, s_far, a, s), others)
            scored.append((st[2], out, face, back, s_near, s_far, st))
        _, out, face, back, s_near, s_far, st = min(scored, key=lambda t: t[0])   # lower seen floor = the back
        f_near, f_far = sorted((face, face - out * max_behind_m))
        front = region(_strip_px(ax, lo[ax], hi[ax], sx, f_near, f_far, a, s), others)
        if front[2] < SHELF_BACK_MIN_FRONT_SEEN:               # no walkway in front: not a shelf against a wall
            continue
        plan = {"i": i, "lo": lo, "hi": hi, "ax": ax, "sx": sx, "face": face, "back": back, "cut": None}
        if st[1] == 0:                        # behind region already outside the outline: backed, no cut
            plans.append(plan)
            continue
        if st[2] >= max_seen_frac or st[3] > SHELF_BACK_OBST_FRAC:
            continue
        cur_lo, cur_hi = lo[ax], hi[ax]
        for _ in range(10000):                # grow the cut along the shelf, one 25 cm strip per end at a time
            if not strip_ok(region(_strip_px(ax, cur_lo - SHELF_BACK_STEP_M, cur_lo, sx, s_near, s_far, a, s), others)):
                break
            cur_lo -= SHELF_BACK_STEP_M
        for _ in range(10000):
            if not strip_ok(region(_strip_px(ax, cur_hi, cur_hi + SHELF_BACK_STEP_M, sx, s_near, s_far, a, s), others)):
                break
            cur_hi += SHELF_BACK_STEP_M
        plan["cut"] = (cur_lo, cur_hi, s_near, s_far)
        plans.append(plan)

    backed, cuts, grid = [], [], None
    for plan in plans:
        i = plan["i"]
        if plan["cut"] is not None:
            cur_lo, cur_hi, s_near, s_far = plan["cut"]
            ax, sx = plan["ax"], plan["sx"]
            if grid is None:
                grid = _outline_grid(polys, a, cell_px)
            occ, glo = grid
            c_lo, c_hi = np.zeros(2), np.zeros(2)
            c_lo[ax], c_hi[ax], c_lo[sx], c_hi[sx] = cur_lo, cur_hi, s_near, s_far
            trial = occ.copy()
            trial[_grid_rect_mask(occ.shape, glo, cell_px, c_lo * s, c_hi * s)] = False
            removed, total = int((occ & ~trial).sum()), int(occ.sum())
            if total == 0 or removed > SHELF_BACK_CUT_MAX_FRAC * total:
                log.warning("shelf_back: cut behind obstacle %d skipped (removes %.0f %% of the outline)", i,
                            100.0 * removed / max(total, 1))
                continue
            new_polys = _trace_grid(trial.astype(np.uint8), glo, cell_px, a, int(np.ceil(1.0 / TRI_CELL_M ** 2)),
                                    TRI_STEP_MIN_M / TRI_CELL_M)
            if not new_polys or any(_outline_problem_count(p, a) > 0 for p in new_polys):
                log.warning("shelf_back: cut behind obstacle %d skipped (outline problems after re-trace)", i)
                continue
            cuts.append((ax, plan["back"], cur_lo, cur_hi))
            info = _cut_info(new_polys, polys, info, a, cm, cuts)
            polys = new_polys
            grid = (trial, glo)
        backed.append(i)
    for i in backed:                          # full-depth box: face .. back line
        plan = next(p for p in plans if p["i"] == i)
        lo, hi, sx = plan["lo"].copy(), plan["hi"].copy(), plan["sx"]
        lo[sx], hi[sx] = min(plan["face"], plan["back"]), max(plan["face"], plan["back"])
        corners = _frame_rect_px(lo, hi, a, s)
        size = (hi - lo) * s
        obstacles[i].update(polygon_px=corners, corners_px=corners, size_px=size, area_px=float(np.prod(size)),
                            thickness_m=round(float(np.min(hi - lo)), 2), wall_backed=True)
    return polys, info, backed


# ---------------------------------------------------------------- align parallel shelf rows (obstacle_source "tri")

def _frame_box(o: dict, a: float, s: float) -> tuple[np.ndarray, np.ndarray]:
    """Axis-aligned box of an obstacle's polygon in the Manhattan frame (metres): (lo, hi)."""
    F = rot(np.asarray(o["polygon_px"], float).reshape(-1, 2), a) / s
    return F.min(0), F.max(0)


def _aligned(o: dict, lo: np.ndarray, hi: np.ndarray, a: float, s: float) -> dict:
    """Obstacle with its frame box [lo, hi] (metres) as the new 4-corner polygon; other keys are kept."""
    corners = _frame_rect_px(lo, hi, a, s)
    size = (hi - lo) * s
    return dict(o, polygon_px=corners, corners_px=corners, size_px=size, area_px=float(np.prod(size)), aligned=True)


def _row_rows(obstacles: list[dict], a: float, s: float) -> dict[int, tuple[int, np.ndarray, np.ndarray]]:
    """Elongated tri shelves (kind obstacle): index -> (long axis, lo, hi) in the Manhattan frame, metres."""
    out = {}
    for i, o in enumerate(obstacles):
        if o.get("source") != "tri" or o.get("kind") != "obstacle":
            continue
        lo, hi = _frame_box(o, a, s)
        ext = hi - lo
        if ext.min() <= 0 or ext.max() < TRI_ELONG * ext.min():
            continue
        out[i] = (0 if ext[0] >= ext[1] else 1, lo, hi)
    return out


def _is_row_pair(ax: int, lo_i: np.ndarray, hi_i: np.ndarray, lo_j: np.ndarray, hi_j: np.ndarray,
                 min_overlap: float) -> bool:
    """Two rows (same long axis ax) are a pair when their overlap along ax is >= min_overlap x the shorter one's
    length and their boxes do not overlap across the short axis."""
    sx = 1 - ax
    ov = min(hi_i[ax], hi_j[ax]) - max(lo_i[ax], lo_j[ax])
    shorter = min(hi_i[ax] - lo_i[ax], hi_j[ax] - lo_j[ax])
    if ov <= 0 or ov < min_overlap * shorter:
        return False
    return min(hi_i[sx], hi_j[sx]) - max(lo_i[sx], lo_j[sx]) <= 0


def _row_pairs(obstacles: list[dict], a: float, s: float, min_overlap: float) -> list[tuple]:
    """Pairs of parallel shelf rows (see _row_rows, _is_row_pair): [(i, j, ax, lo_i, hi_i, lo_j, hi_j)], i < j."""
    rows = _row_rows(obstacles, a, s)
    out = []
    for i in sorted(rows):
        for j in sorted(rows):
            if j <= i:
                continue
            axi, loi, hii = rows[i]
            axj, loj, hij = rows[j]
            if axi == axj and _is_row_pair(axi, loi, hii, loj, hij, min_overlap):
                out.append((i, j, axi, loi, hii, loj, hij))
    return out


def align_rows(obstacles: list[dict], a: float, cm: float, seen: np.ndarray, origin: tuple[int, int],
               room: np.ndarray, min_overlap: float = 0.5, max_seen_frac: float = 0.10,
               max_extend_m: float = 3.0) -> tuple[list[dict], list[dict]]:
    """Parallel shelf rows (tri obstacles, elongated, same long axis) are aligned at their ends. Two rows are a pair when
    their overlap along the long axis is >= min_overlap x the shorter one's length and they do not overlap across it.
    A row that ends ALIGN_MIN_GAP_M or more inside its partner's end is extended to that end (longest reference first)
    when the strip between them (the row's own depth) is <= max_extend_m, covers < max_seen_frac seen floor, lies >= 90 %
    inside the outline `room` and overlaps no other obstacle by more than 10 % of its area. Rows are never shortened.
    Up to ALIGN_MAX_PASSES passes. Extended rows become their 4-corner frame box with aligned=True.
    seen / room: canvas bool masks, origin = (ox, oy) canvas offset of map px. -> (obstacles, log); log entries are
    {"id", "end", "from_m", "to_m", "ref"} for a change and {"id", "end", "refused"} for an end left short."""
    s = 100.0 / cm
    ox, oy = origin
    room = np.asarray(room, bool)
    seen = np.asarray(seen, bool)
    H, W = room.shape
    hull = np.zeros((H, W), np.uint8)   # the extension may leave the seen outline (unseen corner) but not its hull
    cnts, _ = cv2.findContours(room.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if cnts:
        cv2.fillPoly(hull, [cv2.convexHull(np.vstack(cnts))], 1)
    hull = hull.astype(bool)
    obs = list(obstacles)
    log: list[dict] = []

    def rows() -> dict[int, tuple[int, np.ndarray, np.ndarray]]:
        """Elongated tri shelves: index -> (long axis, lo, hi) in the Manhattan frame, metres."""
        return _row_rows(obs, a, s)

    def refs(i: int, cand: dict, end: str) -> list[tuple[float, int]]:
        """Partner rows that reach further than row i at this end: [(target along the axis, j)], longest reach first."""
        ax, lo, hi = cand[i]
        found = []
        for j, (axj, loj, hij) in cand.items():
            if j == i or axj != ax:
                continue
            if not _is_row_pair(ax, lo, hi, loj, hij, min_overlap):  # not a pair of separate parallel rows
                continue
            if end == "lo" and loj[ax] < lo[ax] - ALIGN_MIN_GAP_M:
                found.append((float(loj[ax]), j))
            if end == "hi" and hij[ax] > hi[ax] + ALIGN_MIN_GAP_M:
                found.append((float(hij[ax]), j))
        found.sort(key=lambda t: t[0], reverse=(end == "hi"))
        return found

    def check(i: int, cand: dict, end: str, target: float) -> tuple[tuple[float, float] | None, str | None]:
        """-> ((strip start, end) along the axis, None) if the extension is allowed, else (None, reason)."""
        ax, lo, hi = cand[i]
        sx = 1 - ax
        base = lo[ax] if end == "lo" else hi[ax]
        a_lo, a_hi = sorted((target, base))
        if a_hi - a_lo > max_extend_m:
            return None, "too far"
        m_px = _local_poly(_strip_px(ax, a_lo, a_hi, sx, lo[sx], hi[sx], a, s), ox, oy, H, W)
        r, c, m = m_px
        h, w = m.shape
        n = int(m.sum())
        if n == 0:
            return None, "outside outline"
        seen_frac = float((m & seen[r:r + h, c:c + w]).sum()) / n
        if seen_frac >= max_seen_frac:
            return None, f"seen floor {seen_frac:.2f}"
        if float((m & hull[r:r + h, c:c + w]).sum()) / n < 0.9:
            return None, "outside outline"
        for k, o in enumerate(obs):
            if k == i or o.get("kind") not in ("obstacle", "occluded"):
                continue
            r2, c2, m2 = _local_poly(o["polygon_px"], ox, oy, H, W)
            y0, y1 = max(r, r2), min(r + h, r2 + m2.shape[0])
            x0, x1 = max(c, c2), min(c + w, c2 + m2.shape[1])
            if y1 <= y0 or x1 <= x0:
                continue
            inter = float((m[y0 - r:y1 - r, x0 - c:x1 - c] & m2[y0 - r2:y1 - r2, x0 - c2:x1 - c2]).sum()) / n
            if inter > 0.10:
                return None, f"overlaps obstacle {k} {inter:.2f}"
        return (a_lo, a_hi), None

    for _ in range(ALIGN_MAX_PASSES):
        cand = rows()
        changed = False
        for i in sorted(cand):
            for end in ("lo", "hi"):
                for target, j in refs(i, cand, end):
                    rng, _reason = check(i, cand, end, target)
                    if rng is None:
                        continue
                    ax, lo, hi = cand[i]
                    lo, hi = lo.copy(), hi.copy()
                    from_m = float(lo[ax] if end == "lo" else hi[ax])
                    if end == "lo":
                        lo[ax] = target
                    else:
                        hi[ax] = target
                    cand[i] = (ax, lo, hi)
                    obs[i] = _aligned(obs[i], lo, hi, a, s)
                    log.append({"id": i, "end": end, "from_m": round(from_m, 3), "to_m": round(target, 3), "ref": j})
                    changed = True
                    break
        if not changed:
            break
    cand = rows()
    for i in sorted(cand):
        for end in ("lo", "hi"):
            found = refs(i, cand, end)
            if not found:
                continue
            _rng, reason = check(i, cand, end, found[0][0])
            if reason is not None:
                log.append({"id": i, "end": end, "refused": reason})
    return obs, log


def grow_outline_to_rows(polys: list[np.ndarray], info: list[list[dict]] | None, obstacles: list[dict], a: float,
                         cm: float) -> tuple[list[np.ndarray], list[list[dict]] | None, bool]:
    """Aligned rows (align_rows) may reach into an unseen corner outside the outline: the outline grows to hold their
    frame boxes (5 cm grid, re-traced). Skipped when nothing sticks out or the re-trace has outline problems.
    -> (polys, info, changed)."""
    s = 100.0 / cm
    cell_px = TRI_CELL_M * s
    rows = [o for o in obstacles if o.get("aligned") and o.get("kind") == "obstacle"]
    if not rows or not polys:
        return polys, info, False
    occ, glo = _outline_grid(polys, a, cell_px)
    trial = occ.copy()
    for o in rows:
        lo, hi = _frame_box(o, a, s)
        trial |= _grid_rect_mask(occ.shape, glo, cell_px, lo * s, hi * s)
    if int((trial & ~occ).sum()) == 0:
        return polys, info, False
    new_polys = _trace_grid(trial.astype(np.uint8), glo, cell_px, a, int(np.ceil(1.0 / TRI_CELL_M ** 2)),
                            TRI_STEP_MIN_M / TRI_CELL_M)
    if not new_polys or any(_outline_problem_count(p, a) > 0 for p in new_polys):
        log.warning("align_rows: outline not grown to the aligned rows (outline problems after re-trace)")
        return polys, info, False
    new_info = _cut_info(new_polys, polys, info, a, cm, []) if info is not None else None
    return new_polys, new_info, True


def row_end_floor(obstacles: list[dict], a: float, cm: float, room: np.ndarray, known: np.ndarray,
                  origin: tuple[int, int], max_m: float = 3.0, *, seen: np.ndarray | None = None) -> np.ndarray:
    """Inferred floor past the ends of parallel shelf rows (canvas bool mask). For each pair of rows (_row_pairs) the
    band across both rows (and the aisle between them) continues outward from where the SHORTER row ends, up to
    max_m at each end. The band minus `known` (seen floor | free | obstacles | occluded) and outside `room` is kept in
    8-connected pieces that touch seen floor (`seen`, optional) or one of the pair's rows (1 px dilation); pieces
    under 0.25 m2 are dropped. known / room / seen: canvas masks, origin = (ox, oy) canvas offset of map px."""
    s = 100.0 / cm
    m2 = (cm / 100) ** 2
    ox, oy = origin
    room = np.asarray(room, bool)
    known = np.asarray(known, bool)
    H, W = room.shape
    band = np.zeros((H, W), bool)
    rows_m = np.zeros((H, W), bool)
    for i, j, ax, lo_i, hi_i, lo_j, hi_j in _row_pairs(obstacles, a, s, 0.5):
        sx = 1 - ax
        b_lo, b_hi = min(lo_i[sx], lo_j[sx]), max(hi_i[sx], hi_j[sx])
        short_hi = min(hi_i[ax], hi_j[ax])
        short_lo = max(lo_i[ax], lo_j[ax])
        for a_lo, a_hi in ((short_hi, short_hi + max_m), (short_lo - max_m, short_lo)):
            band |= _fill_canvas([_strip_px(ax, a_lo, a_hi, sx, b_lo, b_hi, a, s)], ox, oy, H, W)
        for k in (i, j):
            rows_m |= _fill_canvas([obstacles[k]["polygon_px"]], ox, oy, H, W)
    cand = band & room & ~known
    if not cand.any():
        return cand
    n, lab, stats, _ = cv2.connectedComponentsWithStats(cand.astype(np.uint8), connectivity=8)
    k3 = np.ones((3, 3), np.uint8)
    anchor = cv2.dilate(rows_m.astype(np.uint8), k3).astype(bool)
    if seen is not None:
        anchor |= np.asarray(seen, bool)
    near = cv2.dilate(anchor.astype(np.uint8), k3).astype(bool) & cand  # cand pixels within 1 px of an anchor
    touch = np.zeros(n, bool)
    touch[np.unique(lab[near])] = True
    keep = touch & (stats[:, cv2.CC_STAT_AREA] * m2 >= 0.25)
    keep[0] = False
    return keep[lab] & cand


def main_and_buffer(room: np.ndarray, seen: np.ndarray, free: np.ndarray, row_end: np.ndarray, obst: np.ndarray,
                    occl: np.ndarray, cm: float, close_m: float = 0.5, min_m2: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """Main map and buffer zones (canvas bool masks, main | buffer == room, main & buffer == 0).
    core = seen | free | row_end | obst | occl inside the room. main = core closed by a disk of diameter close_m,
    holes filled (a hole fully enclosed by main becomes main), inside the room; components of main that contain no
    seen floor or are under min_m2 are not main. buffer = room minus main; buffer pieces under 0.25 m2 join main."""
    room = np.asarray(room, bool)
    m2 = (cm / 100) ** 2
    core = (np.asarray(seen, bool) | np.asarray(free, bool) | np.asarray(row_end, bool) | np.asarray(obst, bool)
            | np.asarray(occl, bool)) & room
    closed = cv2.morphologyEx(core.astype(np.uint8), cv2.MORPH_CLOSE, disk(close_m * 100 / 2 / cm)).astype(bool)
    main = fill_holes(closed) & room
    n, lab, stats, _ = cv2.connectedComponentsWithStats(main.astype(np.uint8), connectivity=8)
    has_seen = np.bincount(lab[np.asarray(seen, bool) & main], minlength=n) > 0
    keep = has_seen & (stats[:, cv2.CC_STAT_AREA] * m2 >= min_m2)
    keep[0] = False
    main = keep[lab] & main
    buffer = room & ~main
    join = _small_join(buffer, cm)
    return main | join, buffer & ~join


def _small_join(buffer: np.ndarray, cm: float, min_m2: float = 0.25) -> np.ndarray:
    """The pieces of buffer (canvas bool mask) under min_m2 m2: they join main."""
    m2 = (cm / 100) ** 2
    n, lab, stats, _ = cv2.connectedComponentsWithStats(buffer.astype(np.uint8), connectivity=8)
    small = stats[:, cv2.CC_STAT_AREA] * m2 < min_m2
    small[0] = False
    return small[lab] & buffer


def _wall_zones(walls: list[dict], main: np.ndarray, origin: tuple[int, int], cm: float, x0: float,
                y1: float) -> list[str]:
    """Zone of each wall (world p1, p2): "main" if its midpoint lies within 0.3 m of the main mask, else "buffer"."""
    s = 100.0 / cm
    ox, oy = origin
    H, W = main.shape
    dist = cv2.distanceTransform((~main).astype(np.uint8), cv2.DIST_L2, 3)  # px to the nearest main px
    zones = []
    for w in walls:
        mx, my = (np.asarray(w["p1"], float) + np.asarray(w["p2"], float)) / 2
        c = int(round((mx - x0) * s + ox))
        r = int(round((y1 - my) * s + oy))
        if not (0 <= r < H and 0 <= c < W):
            zones.append("buffer")
            continue
        zones.append("main" if dist[r, c] <= 0.3 * s else "buffer")
    return zones


RECT_PARALLEL_DEG = 5.0  # rect_outline: an old wall this close to parallel to a rectangle edge lies on it


def _rect_mask(shape: tuple[int, int], origin: tuple[int, int], a: float, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """Canvas bool mask of the Manhattan-frame rectangle [lo, hi] (frame coordinates of map px): the pixels whose
    centres lie inside it. Only the canvas box around the rectangle is visited."""
    H, W = shape
    ox, oy = origin
    corners = rot(np.array([[lo[0], lo[1]], [hi[0], lo[1]], [hi[0], hi[1]], [lo[0], hi[1]]], float), -a)
    corners = corners + [ox, oy]
    c0, c1 = max(0, int(np.floor(corners[:, 0].min()))), min(W, int(np.ceil(corners[:, 0].max())) + 1)
    r0, r1 = max(0, int(np.floor(corners[:, 1].min()))), min(H, int(np.ceil(corners[:, 1].max())) + 1)
    out = np.zeros((H, W), bool)
    if c1 <= c0 or r1 <= r0:
        return out
    cc, rr = np.meshgrid(np.arange(c0, c1) + 0.5, np.arange(r0, r1) + 0.5)
    uv = rot(np.c_[cc.ravel() - ox, rr.ravel() - oy], a)
    inside = np.all((uv >= lo - 1e-9) & (uv <= hi + 1e-9), axis=1)
    out[r0:r1, c0:c1] = inside.reshape(cc.shape)
    return out


def _merge_same_src(pieces: list[list]) -> list[list]:
    """Adjacent [s0, s1, src] pieces with the same src become one piece."""
    out: list[list] = []
    for p in pieces:
        if out and out[-1][2] == p[2]:
            out[-1][1] = p[1]
        else:
            out.append(list(p))
    return out


def rect_outline(main: np.ndarray, room: np.ndarray, walls: list[dict], a: float, cm: float, origin: tuple[int, int],
                 world, min_seg_m: float = 0.3, tol_m: float = 0.3) -> dict:
    """Store outline as the smallest Manhattan rectangle around the main map.
    main, room: canvas bool masks; origin: canvas px of map px (0, 0); world: map px -> world metres.
    The rectangle (axis-aligned in the frame of angle a) spans the pixel corners of all main pixels; if main is
    empty, the room is used instead. Each edge is split by the old measured walls (kind "wall") that are parallel
    to it (within RECT_PARALLEL_DEG), within tol_m of its line and overlapping it: an overlapped interval becomes a
    copy of that old wall (kind, evidence, support, ...); the uncovered intervals become
    {"kind": "boundary", "evidence": "rect"}. Intervals shorter than min_seg_m are absorbed by a neighbour.
    -> {"poly": (4, 2) map px, "room": canvas mask of the rectangle, "outside": room & ~rectangle, "walls": [...]}"""
    main = np.asarray(main, bool)
    room = np.asarray(room, bool)
    src = main if main.any() else room
    if not src.any():
        raise ValueError("rect_outline: neither main nor room has pixels")
    ox, oy = origin
    rows, cols = np.nonzero(src)
    lo = np.full(2, np.inf)
    hi = np.full(2, -np.inf)
    for dx in (0, 1):  # the corners of every pixel: the pixel extents, not their centres
        for dy in (0, 1):
            uv = rot(np.c_[cols + dx - ox, rows + dy - oy].astype(float), a)
            lo = np.minimum(lo, uv.min(0))
            hi = np.maximum(hi, uv.max(0))
    corners = rot(np.array([[lo[0], lo[1]], [hi[0], lo[1]], [hi[0], hi[1]], [lo[0], hi[1]]]), -a)
    rect = _rect_mask(main.shape, origin, a, lo, hi)
    old = [w for w in walls if w.get("kind") == "wall"]
    corners_w = np.asarray(world(corners), float)
    out_walls = []
    for i in range(4):
        A, B = corners_w[i], corners_w[(i + 1) % 4]
        d = B - A
        L = float(np.hypot(*d))
        if L < 1e-9:
            continue
        e = d / L
        nrm = np.array([-e[1], e[0]])
        cands = []  # (s_lo, s_hi, distance to the edge line, index into old)
        for k, w in enumerate(old):
            P1, P2 = np.asarray(w["p1"], float), np.asarray(w["p2"], float)
            dw = P2 - P1
            if np.hypot(*dw) < 1e-9:
                continue
            ang = np.degrees(np.arctan2(abs(e[0] * dw[1] - e[1] * dw[0]), e[0] * dw[0] + e[1] * dw[1]))
            if min(ang, 180.0 - ang) > RECT_PARALLEL_DEG:
                continue
            M = (P1 + P2) / 2
            dist = abs(float((M - A) @ nrm))
            if dist > tol_m:
                continue
            s1, s2 = float((P1 - A) @ e), float((P2 - A) @ e)
            s_lo, s_hi = max(min(s1, s2), 0.0), min(max(s1, s2), L)
            if s_hi - s_lo <= 1e-9:
                continue
            cands.append((s_lo, s_hi, dist, k))
        cuts = sorted({0.0, L, *[c[0] for c in cands], *[c[1] for c in cands]})
        pieces: list[list] = []  # [s0, s1, src]: src is an index into old, None = uncovered
        for s0, s1 in zip(cuts[:-1], cuts[1:]):
            if s1 - s0 <= 1e-9:
                continue
            mid = (s0 + s1) / 2
            cover = [c for c in cands if c[0] <= mid <= c[1]]
            pieces.append([s0, s1, min(cover, key=lambda c: c[2])[3] if cover else None])
        pieces = _merge_same_src(pieces)
        while len(pieces) > 1:
            short = [j for j, p in enumerate(pieces) if p[1] - p[0] < min_seg_m]
            if not short:
                break
            j = short[0]
            prev_len = pieces[j - 1][1] - pieces[j - 1][0] if j > 0 else -1.0
            next_len = pieces[j + 1][1] - pieces[j + 1][0] if j < len(pieces) - 1 else -1.0
            if prev_len >= next_len:
                pieces[j - 1][1] = pieces[j][1]
            else:
                pieces[j + 1][0] = pieces[j][0]
            del pieces[j]
            pieces = _merge_same_src(pieces)
        A_px, B_px = corners[i], corners[(i + 1) % 4]
        for s0, s1, k in pieces:
            pa, pb = world(np.array([A_px + (s0 / L) * (B_px - A_px), A_px + (s1 / L) * (B_px - A_px)]))
            if k is None:
                entry = {"kind": "boundary", "evidence": "rect", "support": None, "shadow_hit": None,
                         "pushed_m": None, "snapped": False, "bound_cm": None, "straightened_deg": None,
                         "straighten_rejected": None}
            else:
                entry = dict(old[k])
            entry.update({"polygon": 0, "p1": pa, "p2": pb, "length_m": round(s1 - s0, 2), "zone": "main"})
            out_walls.append(entry)
    return {"poly": corners.astype(float), "room": rect, "outside": room & ~rect, "walls": out_walls}


def fill_rect(room: np.ndarray, seen: np.ndarray, free: np.ndarray, row_end: np.ndarray, obst: np.ndarray,
              occl: np.ndarray, cover: np.ndarray, hull: np.ndarray, shadow: np.ndarray, cm: float,
              edge_m: float = 0.3, open_cm: float = 10, min_m2: float = 0.25, shelf_gap_m: float = 0.3) -> dict:
    """Fill the store rectangle. All inputs are canvas bool masks.
    Floor known = seen | free | row_end inside the room. Multi-view hull / wall-shadow cells that the floor does
    not cover, that some camera sees (cover) and that do not lie beside a shelf are objects (opened by open_cm,
    under min_m2 dropped); an object piece that touches the room's edge band is a wall. Everything else in the room
    that is not known floor, obstacle or occluded is floor: filled_cam where a camera covers it, filled_assumed
    where no camera does. -> {"objects", "walls", "filled_cam", "filled_assumed"} (canvas bool masks)."""
    room, seen, free, row_end, obst, occl, cover, hull, shadow = (
        np.asarray(x, bool) for x in (room, seen, free, row_end, obst, occl, cover, hull, shadow))
    m2 = (cm / 100) ** 2
    px_per_m = 100.0 / cm
    floor_known = (seen | free | row_end) & room
    blocked = (hull | shadow) & room & ~floor_known & ~obst & ~occl & cover
    blocked = cv2.morphologyEx(blocked.astype(np.uint8), cv2.MORPH_OPEN, disk(open_cm / cm)).astype(bool)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(blocked.astype(np.uint8), connectivity=8)
    shelf_near = cv2.dilate(obst.astype(np.uint8), disk(shelf_gap_m * px_per_m)).astype(bool)
    by_shelf = np.bincount(lab[shelf_near & blocked], minlength=n) > 0
    keep = (stats[:, cv2.CC_STAT_AREA] * m2 >= min_m2) & ~by_shelf
    keep[0] = False
    objects = keep[lab] & blocked
    # the canvas border counts as outside the room (erosion border 0), so a room that reaches the canvas edge still has an edge band
    inner = cv2.erode(room.astype(np.uint8), disk(edge_m * px_per_m),
                      borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)
    edge_band = room & ~inner
    n2, lab2, _, _ = cv2.connectedComponentsWithStats(objects.astype(np.uint8), connectivity=8)
    on_edge = np.bincount(lab2[edge_band & objects], minlength=n2) > 0
    on_edge[0] = False
    walls = on_edge[lab2] & objects
    objects_fill = objects & ~walls
    filled = room & ~floor_known & ~obst & ~occl & ~objects
    return {"objects": objects_fill, "walls": walls, "filled_cam": filled & cover,
            "filled_assumed": filled & ~cover}


_fill_rect_fn = fill_rect  # vectorize has a keyword argument named fill_rect that shadows the function


def vectorize(bev: dict, scene: str = "", cell_cm: float = 25, wall_reach_cm: float = 30,
              wall_support: float = 0.3, push: bool = True, wall_hit: float = 0.5, close: bool = True,
              outline_min_votes: int = 1, obstacle_source: str = "holes",
              outline_near_fixtures_m: float | None = None, fill_rect: bool = False,
              furniture: list[dict] | None = None) -> dict:
    """bev: step-3 arrays (see homography.py). outline_min_votes: the outline envelope is built from floor seen by
    at least this many cameras, united with the hull layer when present. obstacle_source: "holes" (floor holes next
    to contact points, the default), "hull" (components of the hull layer) or "both" (union; a hole-obstacle that
    overlaps a hull obstacle by more than half its area is dropped). Occluded holes without hull stay as before.
    outline_near_fixtures_m: if set, the envelope votes are intersected with a dilation of (hull | obstacle_contact)
    by that many metres, so floor seen far from any fixture (e.g. the lab around an open store) is left out.
    obstacle_source "tri": shelves from the triangulated FlexGlue points in bev["tri_xyz"] (shelf_points.py); holes
    keep only the occluded ones that do not overlap a shelf; the outline fixtures are the points, not the hull.
    fill_rect (tri only): the store rectangle's floor is filled, objects / walls are the unexplained hull cells
    (fill_rect() above); no buffer zones or unknown floor are kept in that store.
    furniture (tri only): items of furniture.py become obstacles (source "furniture")
    after the shelves are final; other obstacle sources ignore them. None = as before."""
    if obstacle_source not in ("holes", "hull", "both", "tri"):
        raise ValueError(f"obstacle_source must be holes, hull, both or tri, not {obstacle_source!r}")
    hull = bev.get("hull")
    if obstacle_source in ("hull", "both") and hull is None:
        raise ValueError(f"obstacle_source={obstacle_source!r} needs the hull layer: rebuild the bev with the "
                         "obstacle masks (homography step 2 output with 'obstacle')")
    tri_xyz = bev.get("tri_xyz")
    if obstacle_source == "tri" and tri_xyz is None:
        raise ValueError("obstacle_source='tri' needs tri_points.npz in the scene folder: run "
                         "python -m camera2d.shelf_points first")
    cm = float(bev["cm_per_px"])
    x0, y1 = float(bev["x0"]), float(bev["y1"])
    s = 100.0 / cm
    m2 = (cm / 100) ** 2

    def world(px):  # map px -> world metres
        px = np.asarray(px, float).reshape(-1, 2)
        return np.c_[px[:, 0] / s + x0, y1 - px[:, 1] / s].round(3).tolist()

    # seen floor (floor_votes >= 1) is unchanged; only the envelope uses outline_min_votes and the hull.
    # Piece pruning is part of the non-default envelope only, so the defaults stay exactly as before.
    prune = outline_min_votes > 1 or hull is not None

    near = None
    if outline_near_fixtures_m is not None:
        fix = np.asarray(bev["obstacle_contact"]) > 0
        if hull is not None and obstacle_source != "tri":
            fix = fix | (np.asarray(hull) > 0)
        if obstacle_source == "tri":   # the shelf boxes need the angle, which needs this envelope: use the points
            fix = fix | _points_mask(_world_px(tri_xyz, bev), fix.shape)
        near = cv2.dilate(fix.astype(np.uint8), disk(outline_near_fixtures_m * 100 / cm)).astype(bool)

    def envelope(votes: np.ndarray) -> np.ndarray:
        if near is not None:
            votes = votes & near
        _, e = clean_floor(votes.astype(np.uint8), cm)
        return keep_main_pieces(e) if prune else e

    floor, _ = clean_floor(bev["floor_votes"], cm)
    seen_votes = np.asarray(bev["floor_votes"]) >= outline_min_votes
    env_seen = envelope(seen_votes)  # outline without the hull: the holes are taken from this one
    env = envelope(seen_votes | (np.asarray(hull) > 0)) if hull is not None else env_seen
    floor = floor & env
    a = manhattan_angle(env)
    polys = rectilinear_outline(env, a, cell_cm / cm)
    wall_mask = bev["wall_contact"] > 0
    shadow = bev.get("wall_shadow")
    info = None
    if push and shadow is not None and shadow.any():
        polys = manhattanize(polys, a, env)
        # wall contacts were found at the seen floor's edge, i.e. on the edge before the push: keep its support
        polys_pre = polys
        polys, info = push_walls(polys, a, env, shadow, cm)
        for pi, poly in enumerate(polys_pre):
            for ei, (p, q) in enumerate(zip(poly, np.roll(poly, -1, axis=0))):
                info[pi][ei]["support"] = edge_support(p, q, wall_mask, wall_reach_cm / cm)
        polys, info = manhattanize(polys, a, env, info=info)  # the push can leave a diagonal at a corner
        if close:
            polys, info = close_walls(polys, info, a, floor, shadow, cm)
        polys, info = straighten_edges(polys, info, a, floor, shadow, cm)
    polys, info = rectify_outline(polys, info, a, cm)
    if obstacle_source == "tri" and info is None:  # per-edge support, as the default below measures it
        info = [[{"push_px": 0.0, "hit": 0.0, "support": edge_support(p, q, wall_mask, wall_reach_cm / cm)}
                 for p, q in zip(poly, np.roll(poly, -1, axis=0))] for poly in polys]
    walls = _walls_list(polys, info, world, cm, wall_mask, wall_reach_cm, wall_support, wall_hit)
    holes_obs = find_obstacles(floor, env_seen, bev["obstacle_contact"], a, cm, floor_votes=bev["floor_votes"])
    tri_info = None
    if obstacle_source == "holes":
        obstacles = holes_obs
    elif obstacle_source == "tri":
        tri_obs, tri_info = tri_obstacles(tri_xyz, bev, a, cm)
        cover = np.zeros(env.shape, bool)
        for o in tri_obs:
            cv2.fillPoly(cover.view(np.uint8), [np.round(o["polygon_px"]).astype(np.int32)], 1)
        occl = [o for o in holes_obs if o["kind"] == "occluded" and _poly_frac(o["polygon_px"], cover) <= 0.5]
        obstacles = tri_obs + occl
    else:
        hull_obs = hull_obstacles(hull, bev["obstacle_contact"], a, cm)
        cover = np.zeros(env.shape, bool)
        for o in hull_obs:
            cv2.fillPoly(cover.view(np.uint8), [np.round(o["polygon_px"]).astype(np.int32)], 1)
        rest = [o for o in holes_obs if _poly_frac(o["polygon_px"], cover) <= 0.5]
        if obstacle_source == "hull":  # the hull replaces the hole-based obstacles; occluded holes stay
            rest = [o for o in rest if o["kind"] == "occluded"]
        obstacles = rest + hull_obs
    ox, oy, H, W = _canvas(polys, [o["polygon_px"] for o in obstacles], env.shape)
    room = _fill_canvas(polys, ox, oy, H, W)
    seen_c = np.zeros((H, W), bool)
    seen_c[oy:oy + floor.shape[0], ox:ox + floor.shape[1]] = np.asarray(bev["floor_votes"]) > 0
    obstacles = tidy_obstacles(obstacles, a, cm, room=room, origin=(ox, oy), seen=seen_c)
    obstacles = _axisify_tri(obstacles, a, cm)
    obstacles = merge_boxes(obstacles, a, room=room, origin=(ox, oy), seen=seen_c)
    align_log: list[dict] = []
    furn_mask: np.ndarray | None = None  # furniture obstacles on the canvas (tri, when any were added)
    if obstacle_source == "tri":
        obstacles, align_log = align_rows(obstacles, a, cm, seen_c, (ox, oy), room)
        polys, info, grown = grow_outline_to_rows(polys, info, obstacles, a, cm)
        if grown:
            ox, oy, H, W = _canvas(polys, [o["polygon_px"] for o in obstacles], env.shape)
            room = _fill_canvas(polys, ox, oy, H, W)
            seen_c = np.zeros((H, W), bool)
            seen_c[oy:oy + floor.shape[0], ox:ox + floor.shape[1]] = np.asarray(bev["floor_votes"]) > 0
        polys, info, backed = shelf_back_walls(polys, info, obstacles, bev, a, cm, tri_info["d_est_m"], room, (ox, oy))
        if backed or grown:  # the outline changed: rebuild what depends on it
            ox, oy, H, W = _canvas(polys, [o["polygon_px"] for o in obstacles], env.shape)
            room = _fill_canvas(polys, ox, oy, H, W)
            seen_c = np.zeros((H, W), bool)
            seen_c[oy:oy + floor.shape[0], ox:ox + floor.shape[1]] = np.asarray(bev["floor_votes"]) > 0
            # an occluded hole that now lies outside the outline (behind a wall-backed shelf) is dropped
            obstacles = [o for o in obstacles if o["kind"] != "occluded"
                         or _crop_frac(o["polygon_px"], (ox, oy), room, seen_c)[0] <= 0.01]
            walls = _walls_list(polys, info, world, cm, wall_mask, wall_reach_cm, wall_support, wall_hit)
        if furniture is not None:
            furn = _furniture_obstacles(furniture, obstacles, polys, cm, bev, env.shape)
            obstacles = [o for o in obstacles if not o.get("replaced_by_furniture")]
            if furn:  # the canvas grows to hold furniture just outside the outline: rebuild what depends on it
                obstacles = obstacles + furn
                ox, oy, H, W = _canvas(polys, [o["polygon_px"] for o in obstacles], env.shape)
                room = _fill_canvas(polys, ox, oy, H, W)
                seen_c = np.zeros((H, W), bool)
                seen_c[oy:oy + floor.shape[0], ox:ox + floor.shape[1]] = np.asarray(bev["floor_votes"]) > 0
                furn_mask = _fill_canvas([o["polygon_px"] for o in furn], ox, oy, H, W)
    obst_m = _fill_canvas([o["polygon_px"] for o in obstacles if o["kind"] == "obstacle"], ox, oy, H, W)
    occl_m = _fill_canvas([o["polygon_px"] for o in obstacles if o["kind"] == "occluded"], ox, oy, H, W)
    floor_c = np.zeros((H, W), bool)
    floor_c[oy:oy + floor.shape[0], ox:ox + floor.shape[1]] = floor > 0
    L = floor_layers(room, floor_c, obst_m, occl_m, cm)
    zoned = obstacle_source == "tri"  # main map / buffer zones: tri only (other sources keep their store as before)
    if zoned:
        row_end = row_end_floor(obstacles, a, cm, room, L["seen"] | L["free"] | obst_m | occl_m, (ox, oy),
                                seen=L["seen"])
        main, buffer = main_and_buffer(room, L["seen"], L["free"], row_end, obst_m, occl_m, cm)
        row_end = row_end & main
        L["unknown"] = L["unknown"] & main & ~row_end  # unknown inside the main map only; buffer is not unknown floor
        # the store outline is the rectangle around the main map; the traced outline is kept for reference
        outline_traced = [world(p) for p in polys]
        R = rect_outline(main if furn_mask is None else main | furn_mask, room, walls, a, cm, (ox, oy), world)
        polys, walls, room = [R["poly"]], R["walls"], R["room"]
        buffer = room & ~main
        join = _small_join(buffer, cm)
        main, buffer = main | join, buffer & ~join
        rect_outside = R["outside"]
        fr = None
        if fill_rect:
            def on_canvas(arr):  # bev layer -> canvas bool mask, shifted like floor_c; a missing layer is zeros
                out = np.zeros((H, W), bool)
                if arr is not None:
                    a_ = np.asarray(arr) > 0
                    out[oy:oy + a_.shape[0], ox:ox + a_.shape[1]] = a_
                return out

            fr = _fill_rect_fn(room, L["seen"], L["free"], row_end, obst_m, occl_m, on_canvas(bev.get("seen")),
                               on_canvas(bev.get("hull")), on_canvas(bev.get("wall_shadow")), cm)

    def to_w(c):  # canvas px -> world metres
        return world(np.asarray(c, float) - [ox, oy])

    out_obs = []
    for i, o in enumerate(obstacles):
        c = world(o["corners_px"])
        out_obs.append({"id": i, "kind": o["kind"], "source": o["source"], "corners": c,
                        "polygon": world(o["polygon_px"]),
                        "polygon_raw": world(o["polygon_raw"]) if o.get("polygon_raw") is not None else None,
                        "tidy": o.get("tidy"), "area_m2": round(o["area_px"] * m2, 2),
                        "center": np.mean(c, axis=0).round(3).tolist(),
                        "size_m": (o["size_px"] / s).round(2).tolist(), "contact_clusters": o["contact_clusters"],
                        **({"carved_m2": round(o["carved_px"] * m2, 2)} if "carved_px" in o else {}),
                        **{k: o[k] for k in TRI_KEYS + FURN_KEYS + FURN_TAG_KEYS if k in o}})
    free_items = []
    for piece, frac in L["pieces"]:
        for item in _export(piece, to_w, cm):
            free_items.append(dict(item, adjacent_seen_frac=round(frac, 2), inferred=True))
    # world y points up while map rows point down: the Manhattan angle flips sign
    store = {
        "scene": scene, "units": "m", "orientation_deg": round(float(np.degrees(-a)) % 90, 2),
        "params": {"outline_min_votes": outline_min_votes, "obstacle_source": obstacle_source},
        "floor_seen_m2": round(float(L["seen"].sum() * m2), 1),
        "floor_free_inferred_m2": round(float(L["free"].sum() * m2), 1),
        "floor_unknown_m2": round(float(L["unknown"].sum() * m2), 1),
        "floor_outline_m2": round(float(sum(abs(cv2.contourArea(p.astype(np.float32))) for p in polys) * m2), 1),
        "outline": [world(p) for p in polys],
        "walls": walls,
        "obstacles": out_obs,
        "floor_seen": _export(L["seen"], to_w, cm),
        "floor_free_inferred": free_items,
        "floor_unknown": _export(L["unknown"], to_w, cm),
        "counts": {"walls": sum(w["kind"] == "wall" for w in walls),
                   "boundary_edges": sum(w["kind"] == "boundary" for w in walls),
                   "obstacles": sum(o["kind"] == "obstacle" for o in out_obs),
                   "occluded": sum(o["kind"] == "occluded" for o in out_obs)},
    }
    if zoned:
        store.update({
            "floor_row_end": [dict(item, inferred="row_end") for item in _export(row_end, to_w, cm)],
            "floor_row_end_m2": round(float(row_end.sum() * m2), 1),
            "main_map": _export(main, to_w, cm),
            "main_map_m2": round(float(main.sum() * m2), 1),
            "buffer_zones": _export(buffer, to_w, cm),
            "floor_buffer_m2": round(float(buffer.sum() * m2), 1),
            "outline_traced": outline_traced,
            "outline_source": "rect",
            "outside_zones": _export(rect_outside, to_w, cm),
            "floor_outside_m2": round(float(rect_outside.sum() * m2), 1),
        })
        for w, z in zip(walls, _wall_zones(walls, main, (ox, oy), cm, float(bev["x0"]), float(bev["y1"]))):
            w["zone"] = z
        store["counts"]["buffer_zones"] = len(store["buffer_zones"])
        if fr is not None:  # the rectangle is all floor, object or wall
            objs = _export(fr["objects"], to_w, cm)
            wls = _export(fr["walls"], to_w, cm)
            cam = _export(fr["filled_cam"], to_w, cm)
            assumed = _export(fr["filled_assumed"], to_w, cm)
            store.update({
                "floor_filled": [dict(i, inferred="fill_camera") for i in cam]
                                + [dict(i, inferred="fill_assumed") for i in assumed],
                "floor_filled_m2": round(float((fr["filled_cam"] | fr["filled_assumed"]).sum() * m2), 1),
                "floor_assumed_m2": round(float(fr["filled_assumed"].sum() * m2), 1),
                "fill_objects": [dict(i, kind="object") for i in objs] + [dict(i, kind="wall") for i in wls],
                "buffer_zones": [], "floor_buffer_m2": 0,
                "floor_unknown": [], "floor_unknown_m2": 0,
            })
            store["counts"].update({"fill_objects": len(objs), "fill_walls": len(wls), "buffer_zones": 0})
    if obstacle_source == "tri":
        store["counts"]["assumed_walls"] = sum(w["evidence"] == "shelf_back" for w in walls)
    if furniture is not None:
        store["counts"]["furniture"] = sum(o["source"] == "furniture" for o in out_obs)
    if tri_info is not None:
        store["tri"] = {"d_est_m": tri_info["d_est_m"], "d_source": tri_info["d_source"],
                        "pairs": tri_info["pairs"], "faces": tri_info["faces"], "align": align_log}
    store["problems"] = assert_clean(store)
    return store


LEGEND_W = 340  # px, side panel right of the map


def _dashed(img, a, b, colour, thick: int, dash_px: float = 12) -> None:
    a, b = np.asarray(a, float), np.asarray(b, float)
    n = max(1, int(np.linalg.norm(b - a) // dash_px))
    pts = a + np.linspace(0, 1, 2 * n + 1)[:, None] * (b - a)
    for i in range(0, 2 * n, 2):
        cv2.line(img, tuple(int(round(v)) for v in pts[i]), tuple(int(round(v)) for v in pts[i + 1]),
                 colour, thick, cv2.LINE_AA)


def _draw_shapes(img, shapes, colour, bg, mask_hatch=None):
    """Fill exterior rings with colour and holes with bg. With mask_hatch, only the hatched pixels get colour."""
    if mask_hatch is None:
        for ext, holes in shapes:
            cv2.fillPoly(img, [ext], colour)
            for hh in holes:
                cv2.fillPoly(img, [hh], bg)
        return
    m = np.zeros(img.shape[:2], np.uint8)
    for ext, holes in shapes:
        cv2.fillPoly(m, [ext], 1)
        for hh in holes:
            cv2.fillPoly(m, [hh], 0)
    img[m.astype(bool) & mask_hatch] = colour


def render(store: dict, px_per_m: float = 40, margin_m: float = 1.0) -> np.ndarray:
    """CAD-style drawing with a legend panel on the right (LEGEND_W px). Paper white, 1 m grid; outline grey;
    inferred free floor pale green + hatch, seen floor green, unknown floor light hatch; occluded grey hatch;
    obstacles blue with ids. Walls: camera-saw-base solid black, bracket/bridge dashed black, contact-only
    solid grey; assumed wall behind a shelf (shelf_back) dashed dark grey; boundary of view thin dashed grey.
    Missing layers in an old store_map.json are skipped."""
    outline = store.get("outline", [])
    obst = store.get("obstacles", [])
    walls = store.get("walls", [])
    layer_items = {k: store.get(k, []) for k in ("floor_seen", "floor_free_inferred", "floor_unknown")}
    pts = [p for poly in outline for p in poly] + [c for o in obst for c in o["polygon"]]
    pts += [c for w in walls for c in (w["p1"], w["p2"])]
    ents = store.get("entrances") or []
    pts += [c for e in ents for c in (e["p1"], e["p2"])]
    outside = store.get("outside_zones") or []  # the part of the traced outline outside the store rectangle
    zones = store.get("zones") or []  # zones.py: functional zones
    zone_kinds = [k for k in ZONE_STYLE if any(z.get("kind") == k for z in zones)]
    pts += [c for z in outside for c in z["exterior"]]
    if not pts:
        return np.full((200, LEGEND_W, 3), 255, np.uint8)
    pts = np.array(pts, float)
    lo, hi = pts.min(0) - margin_m, pts.max(0) + margin_m
    Wm, H = (np.ceil((hi - lo) * px_per_m) + 1).astype(int)
    if "main_map" in store:  # the legend with the main-map rows needs 12 rows of 30 px below its title
        H = max(int(H), 50 + 12 * 30)
    if ents:  # 10 base rows + 1 entrance row (+ 2 main-map rows)
        H = max(int(H), 50 + (11 + 2 * ("main_map" in store)) * 30)
    if outside:  # the same rows plus the outside row
        H = max(int(H), 50 + (10 + 2 * ("main_map" in store) + bool(ents) + 1) * 30)
    fill_floor, fill_objs = "floor_filled" in store, "fill_objects" in store  # fill_rect stores only
    if fill_floor or fill_objs:
        n_rows = 10 + 2 * ("main_map" in store) + bool(ents) + bool(outside) + 2 * fill_floor + 2 * fill_objs
        H = max(int(H), 50 + n_rows * 30)
    if zone_kinds:  # one legend row per zone kind present
        n_rows = (10 + 2 * ("main_map" in store) + bool(ents) + bool(outside) + 2 * fill_floor + 2 * fill_objs
                  + len(zone_kinds))
        H = max(int(H), 50 + n_rows * 30)
    W = Wm + LEGEND_W
    img = np.full((H, W, 3), 255, np.uint8)
    BG = (235, 235, 235)

    def P(xy):
        xy = np.asarray(xy, float).reshape(-1, 2)
        return np.c_[(xy[:, 0] - lo[0]) * px_per_m, (hi[1] - xy[:, 1]) * px_per_m].round().astype(np.int32)

    def shapes_px(items):
        return [(P(p["exterior"]), [P(h) for h in p["holes"]]) for p in items]

    for gx in np.arange(np.ceil(lo[0]), hi[0]):
        cv2.line(img, tuple(P([gx, lo[1]])[0]), tuple(P([gx, hi[1]])[0]), (225, 225, 225), 1)
    for gy in np.arange(np.ceil(lo[1]), hi[1]):
        cv2.line(img, tuple(P([lo[0], gy])[0]), tuple(P([hi[0], gy])[0]), (225, 225, 225), 1)
    has_main = "main_map" in store  # tri stores: main map grey, buffer zones paper white
    if has_main:
        _draw_shapes(img, shapes_px(store["main_map"]), BG, (255, 255, 255))
    else:
        for poly in outline:
            cv2.fillPoly(img, [P(poly)], BG)
    yy, xx = np.mgrid[0:H, 0:W]
    hatch = ((xx + yy) % 14) < 2  # diagonal hatch, built once
    free_sh = shapes_px(layer_items["floor_free_inferred"])
    _draw_shapes(img, free_sh, (210, 240, 210), BG)
    _draw_shapes(img, free_sh, (140, 190, 140), BG, mask_hatch=hatch)
    if has_main:
        re_sh = shapes_px(store.get("floor_row_end", []))
        _draw_shapes(img, re_sh, (215, 235, 245), BG)
        _draw_shapes(img, re_sh, (150, 190, 210), BG, mask_hatch=hatch)
    _draw_shapes(img, shapes_px(layer_items["floor_seen"]), (150, 215, 150), BG)
    _draw_shapes(img, shapes_px(layer_items["floor_unknown"]), (200, 200, 200), BG, mask_hatch=hatch)
    if fill_floor:  # fill_rect: camera-covered filled floor pale green; no camera: beige with sparse hatch
        ff = store["floor_filled"]
        _draw_shapes(img, shapes_px([z for z in ff if z.get("inferred") == "fill_camera"]), (200, 235, 200), BG)
        assumed = shapes_px([z for z in ff if z.get("inferred") == "fill_assumed"])
        _draw_shapes(img, assumed, (225, 240, 245), BG)
        _draw_shapes(img, assumed, (200, 215, 225), BG, mask_hatch=((xx + yy) % 24) < 2)
    for z in zones:  # zones.py: filled per kind, under the obstacles; darker border; kind at the centroid
        q = P(z["polygon"])
        col = ZONE_STYLE.get(z["kind"], (240, 240, 240))
        cv2.fillPoly(img, [q], col)
        cv2.polylines(img, [q], True, tuple(int(0.7 * c) for c in col), 1, cv2.LINE_AA)
        M = cv2.moments(q.reshape(-1, 1, 2).astype(np.float32))
        cx, cy = ((M["m10"] / M["m00"], M["m01"] / M["m00"]) if M["m00"] > 0 else q.mean(0))
        cv2.putText(img, z["kind"], (int(cx) - 20, int(cy) + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (60, 60, 60), 1,
                    cv2.LINE_AA)
    for o in obst:
        if o["kind"] == "occluded":
            q = P(o["polygon"])
            _draw_shapes(img, [(q, [])], (150, 150, 150), BG, mask_hatch=hatch)
            cv2.polylines(img, [q], True, (150, 150, 150), 1)
    for o in obst:
        if o["kind"] != "obstacle":
            continue
        q = P(o["polygon"])
        cv2.fillPoly(img, [q], (230, 190, 140))
        cv2.polylines(img, [q], True, (140, 80, 20), 2)
        c = P(o["center"])[0]
        cv2.putText(img, str(o["id"]), (int(c[0]) - 8, int(c[1]) + 6), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    (90, 40, 0), 1, cv2.LINE_AA)
    if fill_objs:  # fill_rect: object pieces (light, thin outline) and wall pieces at the edge (dark grey)
        fo = store["fill_objects"]
        obj_sh = shapes_px([z for z in fo if z.get("kind") == "object"])
        _draw_shapes(img, obj_sh, (225, 200, 170), BG)
        for ext, _ in obj_sh:
            cv2.polylines(img, [ext], True, (140, 110, 80), 1, cv2.LINE_AA)
        _draw_shapes(img, shapes_px([z for z in fo if z.get("kind") == "wall"]), (90, 90, 90), BG)
    if has_main:
        for z in store.get("buffer_zones", []):
            rings = [P(z["exterior"])] + [P(h) for h in z["holes"]]
            for q in rings:
                ring = np.vstack([q, q[:1]])
                for k in range(len(q)):
                    _dashed(img, ring[k], ring[k + 1], (150, 150, 150), 1)
            if z["area_m2"] >= 1.0:
                M = cv2.moments(rings[0].reshape(-1, 1, 2).astype(np.float32))
                cx, cy = ((M["m10"] / M["m00"], M["m01"] / M["m00"]) if M["m00"] > 0 else rings[0].mean(0))
                cv2.putText(img, "buffer", (int(cx) - 14, int(cy) + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                            (150, 150, 150), 1, cv2.LINE_AA)
    for z in outside:  # outside the store rectangle: thin dashed light grey outline, not filled
        rings = [P(z["exterior"])] + [P(h) for h in z["holes"]]
        for q in rings:
            ring = np.vstack([q, q[:1]])
            for k in range(len(q)):
                _dashed(img, ring[k], ring[k + 1], (190, 190, 190), 1)
        if z["area_m2"] >= 1.0:
            M = cv2.moments(rings[0].reshape(-1, 1, 2).astype(np.float32))
            cx, cy = ((M["m10"] / M["m00"], M["m01"] / M["m00"]) if M["m00"] > 0 else rings[0].mean(0))
            cv2.putText(img, "outside (seen edge)", (int(cx) - 60, int(cy) + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                        (170, 170, 170), 1, cv2.LINE_AA)
    for w in walls:
        a_, b_ = P([w["p1"], w["p2"]])
        if w["kind"] != "wall" or w.get("zone") == "buffer" or w.get("evidence") == "rect":
            _dashed(img, a_, b_, (120, 120, 120), 1)
            continue
        ev = w.get("evidence")
        if ev in ("bracket", "bridge"):
            _dashed(img, a_, b_, (0, 0, 0), 4)
        elif ev == "shelf_back":
            _dashed(img, a_, b_, (60, 60, 60), 3, dash_px=12)
        elif ev == "base" or w.get("shadow_hit", 0) >= 0.5:
            cv2.line(img, tuple(a_), tuple(b_), (0, 0, 0), 4, cv2.LINE_AA)
        else:
            cv2.line(img, tuple(a_), tuple(b_), (80, 80, 80), 3, cv2.LINE_AA)
    ENTRANCE_BGR, ENTRANCE_TEXT = (0, 140, 255), (0, 90, 200)  # orange, from people tracks (entrances.py)
    for e in ents:  # entrances: thick segment, short end ticks, label at the centre
        a_, b_ = P([e["p1"], e["p2"]])
        cv2.line(img, tuple(a_), tuple(b_), ENTRANCE_BGR, 6, cv2.LINE_AA)
        d = (b_ - a_).astype(float)
        n = np.array([-d[1], d[0]]) / max(np.linalg.norm(d), 1e-9) * 8
        for q in (a_, b_):
            q = q.astype(float)
            cv2.line(img, tuple((q - n).round().astype(int)), tuple((q + n).round().astype(int)),
                     ENTRANCE_BGR, 3, cv2.LINE_AA)
        c = P(e["center"])[0]
        cv2.putText(img, "entrance", (int(c[0]) + 10, int(c[1]) - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
                    ENTRANCE_TEXT, 1, cv2.LINE_AA)
    y = H - 15
    cv2.line(img, (15, y), (15 + int(5 * px_per_m), y), (0, 0, 0), 3)
    cv2.putText(img, "5 m", (15, y - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1, cv2.LINE_AA)
    k = store.get("counts", {})
    title = (f"{store.get('scene', '')}  walls {k.get('walls', 0)}  obstacles {k.get('obstacles', 0)}"
             f"  occluded {k.get('occluded', 0)}  orientation {store.get('orientation_deg', 0)} deg")
    areas = (f"seen {store.get('floor_seen_m2', 0)} m2 / inferred {store.get('floor_free_inferred_m2', 0)} m2"
             f" / unknown {store.get('floor_unknown_m2', 0)} m2")
    if has_main:
        areas += f" / buffer {store.get('floor_buffer_m2', 0)} m2"
    cv2.putText(img, title, (15, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1, cv2.LINE_AA)
    cv2.putText(img, areas, (15, 44), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1, cv2.LINE_AA)
    _legend(img, Wm, main_map=has_main, entrances=bool(ents), outside=bool(outside), fill_floor=fill_floor,
            fill_objs=fill_objs, zone_kinds=zone_kinds)
    return img


ZONE_STYLE = {  # zones.py kind -> fill colour (BGR)
    "seating": (170, 215, 255), "shelving": (245, 220, 190), "counter": (240, 200, 225),
    "storage": (215, 215, 215), "interaction": (180, 250, 255), "object": (240, 240, 240)}


def _legend(img: np.ndarray, x0: int, main_map: bool = False, entrances: bool = False, outside: bool = False,
            fill_floor: bool = False, fill_objs: bool = False, zone_kinds: tuple = ()) -> None:
    """Legend panel in the side strip img[:, x0:]: one swatch + label per layer, swatches drawn in a sub-image.
    main_map: add the rows for the inferred floor past shelf-row ends and the buffer zones.
    entrances: add the entrance row (people tracks). outside: add the row for the outline outside the store.
    fill_floor / fill_objs: the rows of the fill_rect layers (filled floor, objects, walls) when the store has them.
    zone_kinds: one row per functional zone kind present (zones.py)."""
    cv2.rectangle(img, (x0, 0), (img.shape[1] - 1, img.shape[0] - 1), (255, 255, 255), -1)
    cv2.line(img, (x0, 0), (x0, img.shape[0] - 1), (0, 0, 0), 1)
    cv2.putText(img, "legend", (x0 + 12, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 1, cv2.LINE_AA)
    rows = [
        ("seen floor (camera)", "fill", (150, 215, 150)),
        ("inferred free floor", "hatch", ((210, 240, 210), (140, 190, 140))),
        ("unknown floor", "hatch", ((235, 235, 235), (200, 200, 200))),
        ("obstacle", "fill", (230, 190, 140)),
        ("occluded / unseen object", "hatch", ((235, 235, 235), (150, 150, 150))),
        ("wall (camera saw base)", "line", ((0, 0, 0), 4, False)),
        ("wall (inferred: bracket/bridge)", "line", ((0, 0, 0), 4, True)),
        ("wall (assumed: shelf against wall)", "line", ((60, 60, 60), 3, True)),
        ("wall (contact only)", "line", ((80, 80, 80), 3, False)),
        ("boundary of view", "line", ((120, 120, 120), 1, True)),
    ]
    if main_map:
        rows += [
            ("inferred floor (shelf row end)", "hatch", ((215, 235, 245), (150, 190, 210))),
            ("buffer zone (not mapped)", "line", ((150, 150, 150), 1, True)),
        ]
    if entrances:
        rows += [("entrance (people tracks)", "line", ((0, 140, 255), 6, False))]
    if outside:
        rows += [("outside the store rectangle", "line", ((190, 190, 190), 1, True))]
    if fill_floor:
        rows += [("floor filled (camera covers)", "fill", (200, 235, 200)),
                 ("assumed floor (no camera)", "hatch", ((225, 240, 245), (200, 215, 225)))]
    if fill_objs:
        rows += [("object (multi-view, no shelf points)", "fill", (225, 200, 170)),
                 ("wall (multi-view at edge)", "fill", (90, 90, 90))]
    rows += [(f"zone: {k}", "fill", ZONE_STYLE[k]) for k in zone_kinds]
    sw_w, sw_h = 36, 20
    for i, (label, kind, style) in enumerate(rows):
        y = 50 + i * 30
        sw = np.full((sw_h, sw_w, 3), 255, np.uint8)
        if kind == "fill":
            sw[:] = style
        elif kind == "hatch":
            bg, hc = style
            sw[:] = bg
            for d in range(-sw_h, sw_w, 6):
                cv2.line(sw, (d, sw_h - 1), (d + sw_h, 0), hc, 1)
        else:
            colour, thick, dashed = style
            if dashed:
                _dashed(sw, (2, sw_h // 2), (sw_w - 2, sw_h // 2), colour, thick, dash_px=6)
            else:
                cv2.line(sw, (2, sw_h // 2), (sw_w - 2, sw_h // 2), colour, thick, cv2.LINE_AA)
        img[y - sw_h // 2:y - sw_h // 2 + sw_h, x0 + 12:x0 + 12 + sw_w] = sw
        cv2.putText(img, label, (x0 + 12 + sw_w + 10, y + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1,
                    cv2.LINE_AA)


def run_scene(scene_dir: Path, outline_min_votes: int = 1, obstacle_source: str = "holes",
              outline_near_fixtures_m: float | None = None, fill_rect: bool = False, furniture: bool = False) -> dict:
    z = np.load(scene_dir / "bev.npz")
    bev = {k: z[k] for k in z.files}
    tri = scene_dir / "tri_points.npz"
    if tri.exists():
        with np.load(tri) as t:
            bev["tri_xyz"] = t["xyz"]
    elif obstacle_source == "tri":
        raise FileNotFoundError(f"{tri} missing: run python -m camera2d.shelf_points for {scene_dir.name} first")
    furn = None
    if furniture:
        f = scene_dir / "furniture.json"
        if not f.exists():
            raise FileNotFoundError(f"{f} missing: run python -m camera2d.furniture for {scene_dir.name} first")
        furn = json.loads(f.read_text())["items"]
    store = vectorize(bev, scene_dir.name, outline_min_votes=outline_min_votes,
                      obstacle_source=obstacle_source, outline_near_fixtures_m=outline_near_fixtures_m,
                      fill_rect=fill_rect, furniture=furn)
    (scene_dir / "store_map.json").write_text(json.dumps(store, indent=1))
    cv2.imwrite(str(scene_dir / "store_map.png"), render(store))
    k = store["counts"]
    print(f"{scene_dir.name}: orientation {store['orientation_deg']} deg, floor seen {store['floor_seen_m2']} m2, "
          f"inferred free {store['floor_free_inferred_m2']} m2, outline {store['floor_outline_m2']} m2, "
          f"walls {k['walls']} (+{k['boundary_edges']} boundary edges), obstacles {k['obstacles']}, "
          f"occluded {k['occluded']}")
    if store["problems"]:
        print("  problems: " + "; ".join(store["problems"][:10]))
    return store


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--bev", type=Path, default=Path("data/output/bev"), help="step-3 output folder")
    p.add_argument("--scene", help="one scene (default: every folder with a bev.npz)")
    p.add_argument("--outline-min-votes", type=int, default=1,
                   help="outline from floor seen by >= this many cameras (plus the hull, if any); 1 = as before")
    p.add_argument("--obstacle-source", choices=("holes", "hull", "both", "tri"), default="holes",
                   help="obstacles from floor holes (default), the multi-view hull, both, or the triangulated "
                        "shelf points (needs <scene>/tri_points.npz from camera2d.shelf_points)")
    p.add_argument("--outline-near-fixtures", type=float, default=None, metavar="M",
                   help="outline only within M metres of hull / obstacle contact (default: no limit)")
    p.add_argument("--fill-rect", action="store_true",
                   help="tri only: fill the store rectangle (floor / assumed floor / object / wall, "
                        "fill_rect) instead of buffer zones")
    p.add_argument("--furniture", action="store_true",
                   help="tri only: add the furniture footprints of <scene>/furniture.json (camera2d.furniture)")
    a = p.parse_args()
    dirs = [a.bev / a.scene] if a.scene else sorted(d.parent for d in a.bev.glob("*/bev.npz"))
    if not dirs:
        raise SystemExit(f"no bev.npz under {a.bev}")
    for d in dirs:
        run_scene(d, a.outline_min_votes, a.obstacle_source, a.outline_near_fixtures, fill_rect=a.fill_rect,
                  furniture=a.furniture)


if __name__ == "__main__":
    main()
