"""Adapter: store_map.json -> retail_layout.json (retail-analytics layout).

Read-only view of what the pipeline already measured; nothing is reconstructed again and store_map.json keeps its schema.
Four object classes sit on two base layers (store boundary, walkable space):
  shelf     obstacle with triangulated faces (source "tri"); footprint, oriented rectangle and id kept as measured
  checkout  obstacle whose class says counter / cashier / checkout / register (none is invented)
  portal    entrance segment from `entrances` (inferred from tracks, no physical door required)
  zone_x    other obstacles with evidence (furniture), grouped when closer than `gap_m`; the drawing shape
            ("display") is separate from the true footprints and never covers confirmed floor
Occluded holes and unknown floor are listed under "unverified" / left out; they never become Zone X.

Usage:
    python -m camera2d.retail_layout --map store_map.json --out DIR [--gap 0.8]
Writes DIR/retail_layout.json. Units: metres, world XY.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import cv2
import numpy as np

SCHEMA = "retail_layout/1"
CHECKOUT_CLASSES = {"checkout", "counter", "cashier", "register"}


def _poly(p) -> np.ndarray:
    return np.asarray(p, float).reshape(-1, 2)


def _r(x, nd: int = 3):
    return np.round(np.asarray(x, float), nd).tolist()


def polygon_area(poly) -> float:
    p = _poly(poly)
    if len(p) < 3:
        return 0.0
    x, y = p[:, 0], p[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2.0)


def _seg_dist(a, b, c, d) -> float:
    """Minimum distance between segments ab and cd (0 when they cross)."""
    def cross(o, p, q):
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])
    if (cross(a, b, c) * cross(a, b, d) < 0) and (cross(c, d, a) * cross(c, d, b) < 0):
        return 0.0

    def pt_seg(p, s, e):
        v, w = e - s, p - s
        t = 0.0 if not v.any() else float(np.clip(np.dot(w, v) / np.dot(v, v), 0.0, 1.0))
        return float(np.linalg.norm(p - (s + t * v)))
    return min(pt_seg(a, c, d), pt_seg(b, c, d), pt_seg(c, a, b), pt_seg(d, a, b))


def _inside(pt, poly: np.ndarray) -> bool:
    return cv2.pointPolygonTest(poly.astype(np.float32).reshape(-1, 1, 2), (float(pt[0]), float(pt[1])), False) >= 0


def min_polygon_distance(a, b) -> float:
    """Minimum distance between two polygons (segment to segment); 0 when they touch, cross or one contains the other."""
    A, B = _poly(a), _poly(b)
    if len(A) < 3 or len(B) < 3:
        return float("inf")
    if _inside(A[0], B) or _inside(B[0], A):
        return 0.0
    best = float("inf")
    for i in range(len(A)):
        for j in range(len(B)):
            best = min(best, _seg_dist(A[i], A[(i + 1) % len(A)], B[j], B[(j + 1) % len(B)]))
            if best == 0.0:
                return 0.0
    return best


class Raster:
    """Boolean grid over the store boundary (cell_m per pixel); polygons <-> masks without shapely."""

    def __init__(self, boundary: np.ndarray, cell_m: float, margin_m: float = 0.5):
        self.cell = cell_m
        self.lo = boundary.min(0) - margin_m
        hi = boundary.max(0) + margin_m
        self.shape = (int(math.ceil((hi[1] - self.lo[1]) / cell_m)), int(math.ceil((hi[0] - self.lo[0]) / cell_m)))

    def px(self, p) -> np.ndarray:
        return np.round((_poly(p) - self.lo) / self.cell).astype(np.int32)

    def fill(self, items) -> np.ndarray:
        """items: polygons or {"exterior", "holes"} dicts."""
        m = np.zeros(self.shape, np.uint8)
        for it in items:
            ext, holes = (it["exterior"], it.get("holes", [])) if isinstance(it, dict) else (it, [])
            if len(_poly(ext)) < 3:
                continue
            cv2.fillPoly(m, [self.px(ext)], 1)
            for h in holes:
                if len(_poly(h)) >= 3:
                    cv2.fillPoly(m, [self.px(h)], 0)
        return m.astype(bool)

    def polygons(self, mask: np.ndarray, min_area_m2: float = 0.01) -> list[dict]:
        """Mask -> [{"exterior", "holes"}] in world metres, simplified to about one cell."""
        up = 4                         # trace on a grid 4x finer: the contour then follows the pixel edges, not the centres
        big = cv2.resize(mask.astype(np.uint8), None, fx=up, fy=up, interpolation=cv2.INTER_NEAREST)
        cs, hier = cv2.findContours(big, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
        if hier is None:
            return []

        def world(c):
            c = cv2.approxPolyDP(c, 1.0, True).reshape(-1, 2)
            return _r(self.lo + ((c + 0.5) / up - 0.5) * self.cell) if len(c) >= 3 else None
        out = []
        for i, c in enumerate(cs):
            if hier[0][i][3] != -1:
                continue
            ext = world(c)
            if ext is None or polygon_area(ext) < min_area_m2:
                continue
            holes = [h for j, hc in enumerate(cs) if hier[0][j][3] == i for h in [world(hc)]
                     if h is not None and polygon_area(h) >= min_area_m2]
            out.append({"exterior": ext, "holes": holes})
        out.sort(key=lambda p: (-polygon_area(p["exterior"]), p["exterior"][0]))
        return out

    def area(self, mask: np.ndarray) -> float:
        return round(float(mask.sum() * self.cell * self.cell), 3)


def oriented_rect(o: dict) -> dict:
    corners = _poly(o["corners"]) if o.get("corners") else cv2.boxPoints(cv2.minAreaRect(_poly(o["polygon"]).astype(np.float32)))
    e = [corners[(i + 1) % 4] - corners[i] for i in range(4)]
    long_e = e[0] if np.linalg.norm(e[0]) >= np.linalg.norm(e[1]) else e[1]
    a, b = sorted((float(np.linalg.norm(e[0])), float(np.linalg.norm(e[1]))), reverse=True)
    return {"center": _r(corners.mean(0)), "size_m": _r([a, b]),
            "angle_deg": round(float(math.degrees(math.atan2(long_e[1], long_e[0])) % 180.0), 2), "corners": _r(corners)}


def _object(o: dict, prefix: str) -> dict:
    ev = {k: o[k] for k in ("source", "points", "faces", "thickness_m", "wall_backed", "aligned", "class", "furn_class", "z_m")
          if k in o and o[k] is not None}
    poly = o.get("polygon") or o.get("corners")
    return {"id": f"{prefix}{int(o['id']):02d}", "source_id": int(o["id"]), "polygon": _r(poly),
            "oriented_rect": oriented_rect(o), "area_m2": round(polygon_area(poly), 3), "evidence": ev}


def _is_shelf_shape(o: dict, min_len: float, min_aspect: float) -> bool:
    a, b = oriented_rect(o)["size_m"]
    return a >= min_len and a / max(b, 1e-6) >= min_aspect


def _cls(o: dict) -> str:
    return str(o.get("class") or o.get("furn_class") or "").strip().lower()


def cluster(polys: list[np.ndarray], gap_m: float) -> list[list[int]]:
    """Single-linkage groups of polygons whose minimum distance is <= gap_m."""
    parent = list(range(len(polys)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(len(polys)):
        for j in range(i + 1, len(polys)):
            if find(i) != find(j) and min_polygon_distance(polys[i], polys[j]) <= gap_m:
                parent[find(j)] = find(i)
    groups: dict[int, list[int]] = {}
    for i in range(len(polys)):
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=lambda g: g[0])


SHELF_MIN_LENGTH_M = 2.0   # shelves with 3D evidence are long: 4.2-5.3 m in retail_0..7; every other 3D-evidence object in retail
SHELF_MIN_ASPECT = 3.0     # and cafe_shop_0..3 is at most 1.4 m long (no object between 1.4 and 4.2 m): thresholds sit in that gap


def build_layout(store: dict, gap_m: float = 0.8, cell_m: float = 0.05, persistence: dict | None = None,
                 min_stability: float = 0.6, walked: list | None = None,
                 shelf_min_length_m: float = SHELF_MIN_LENGTH_M, shelf_min_aspect: float = SHELF_MIN_ASPECT) -> dict:
    """persistence: optional {obstacle id: {"stability": share of frames matching the background}} (e.g. from camera2d.track_refine).
    Non-shelf obstacles below min_stability are movable (carts...): they leave the map, the floor under them is walkable."""
    warnings: list[str] = []
    outlines = [_poly(p) for p in store.get("outline", []) if len(_poly(p)) >= 3]
    obstacles = [o for o in store.get("obstacles", []) if (o.get("polygon") or o.get("corners"))]
    if not outlines:
        pts = [_poly(o.get("polygon") or o["corners"]) for o in obstacles]
        if not pts:
            return {"schema": SCHEMA, "scene": store.get("scene"), "units": "m", "error": "no outline and no obstacles",
                    "shelves": [], "checkouts": [], "portals": [], "zone_x": [], "unverified": [], "warnings": ["empty map"]}
        allp = np.vstack(pts)
        lo, hi = allp.min(0) - 1.0, allp.max(0) + 1.0
        outlines = [np.array([[lo[0], lo[1]], [hi[0], lo[1]], [hi[0], hi[1]], [lo[0], hi[1]]])]
        warnings.append("no store outline: boundary is the bounding box of the obstacles plus 1 m")
    boundary = max(outlines, key=polygon_area)
    R = Raster(boundary, cell_m)
    transient = []
    if persistence:
        keep = []
        for o in obstacles:
            st = (persistence.get(str(o["id"])) or {}).get("stability")
            if o.get("kind") == "obstacle" and o.get("source") != "tri" and _cls(o) not in CHECKOUT_CLASSES \
                    and st is not None and st < min_stability:
                transient.append({"source_id": int(o["id"]), "stability": st, "center": _r(_poly(o.get("polygon") or o["corners"]).mean(0)), "polygon": _r(_poly(o.get("polygon") or o["corners"])),
                                  "reason": persistence[str(o["id"])].get("reason") or f"stability {st:.0%} below {min_stability:.0%}: movable (cart?)"})
            else:
                keep.append(o)
        obstacles = keep

    solid = [o for o in obstacles if o.get("kind") == "obstacle"]
    occluded = [o for o in obstacles if o.get("kind") == "occluded"]
    shelves, checkouts, cand, small_tri = [], [], [], []
    for o in sorted(solid, key=lambda o: int(o["id"])):
        if o.get("source") == "tri" and _is_shelf_shape(o, shelf_min_length_m, shelf_min_aspect):
            shelves.append(_object(o, "S"))  # shape and 3D evidence win over a class tag from overlapping furniture
        elif _cls(o) in CHECKOUT_CLASSES:
            checkouts.append(_object(o, "C"))
        else:
            cand.append(o)
            if o.get("source") == "tri":
                small_tri.append(int(o["id"]))
    if small_tri:
        warnings.append(f"obstacles {small_tri} have 3D points but are too short or too square for a shelf "
                        f"(< {shelf_min_length_m:g} m long or aspect < {shelf_min_aspect:g}): treated as Zone X candidates")
    if not checkouts:
        warnings.append("no checkout found")

    m_bound = R.fill([boundary])
    m_solid = R.fill([o.get("polygon") or o["corners"] for o in solid])
    m_occ = R.fill([o.get("polygon") or o["corners"] for o in occluded])
    m_unknown = R.fill(store.get("floor_unknown", []))
    walk = m_bound & ~m_solid & ~m_occ & ~m_unknown
    m_seen = R.fill(store.get("floor_seen", []))
    m_walked = R.fill(walked) if walked else np.zeros_like(m_seen)      # tracked people walked here: floor is certainly free
    confirmed = walk & (m_seen | m_walked)
    inferred = walk & ~(m_seen | m_walked)

    zone_x = []
    footprints = [_poly(o.get("polygon") or o["corners"]) for o in cand]
    for k, grp in enumerate(cluster(footprints, gap_m)):
        pts = np.vstack([footprints[i] for i in grp]).astype(np.float32)
        hull = cv2.convexHull(pts).reshape(-1, 2) if len(pts) >= 3 else pts
        foot_mask = R.fill([footprints[i] for i in grp])
        disp = (R.fill([hull]) & ~confirmed) | foot_mask
        zone_x.append({"id": f"X{k + 1:02d}", "member_ids": sorted(int(cand[i]["id"]) for i in grp),
                       "footprints": [_r(footprints[i]) for i in grp], "display": R.polygons(disp),
                       "display_m2": R.area(disp), "footprint_m2": R.area(foot_mask)})
    zone_x.sort(key=lambda z: z["member_ids"][0])
    for k, z in enumerate(zone_x):
        z["id"] = f"X{k + 1:02d}"
    if cand and not zone_x:
        warnings.append("zone_x candidates were not grouped")

    portals = []
    for k, e in enumerate(store.get("entrances", []) or []):
        p1, p2 = _poly(e["p1"])[0], _poly(e["p2"])[0]
        portals.append({"id": f"P{k + 1:02d}", "p1": _r(p1), "p2": _r(p2), "center": _r((p1 + p2) / 2),
                        "width_m": round(float(np.linalg.norm(p2 - p1)), 3), "inferred": True,
                        "evidence": e.get("evidence", "tracks"), "events": e.get("events")})
    if not portals:
        warnings.append("no portal found")

    zx_mask = np.zeros(R.shape, bool)
    for z in zone_x:
        zx_mask |= R.fill(z["display"])
    layout = {
        "schema": SCHEMA, "scene": store.get("scene"), "units": "m", "orientation_deg": store.get("orientation_deg"),
        "boundary": {"polygon": _r(boundary), "area_m2": round(polygon_area(boundary), 3)},
        "walkable": {"confirmed": R.polygons(confirmed), "inferred": R.polygons(inferred),
                     "confirmed_m2": R.area(confirmed), "inferred_m2": R.area(inferred)},
        "shelves": shelves, "checkouts": checkouts, "portals": portals, "zone_x": zone_x,
        "unverified": [{"source_id": int(o["id"]), "kind": "occluded", "polygon": _r(o.get("polygon") or o["corners"]),
                        "area_m2": round(polygon_area(o.get("polygon") or o["corners"]), 3)} for o in occluded],
        "transient": transient,
        "analytics": {"zones": store.get("zones", [])},
        "checks": {"zone_x_overlap_confirmed_walkable_m2": R.area(zx_mask & confirmed),
                   "walkable_overlaps_obstacle_m2": R.area((confirmed | inferred) & m_solid)},
        "warnings": warnings,
        "counts": {"shelves": len(shelves), "checkouts": len(checkouts), "portals": len(portals), "zone_x": len(zone_x),
                   "unverified": len(occluded), "transient": len(transient)},
    }
    return layout


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--map", type=Path, required=True, help="store_map.json")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--gap", type=float, default=0.8, help="Zone X grouping distance in metres")
    p.add_argument("--persistence", type=Path, help="evidence.json from camera2d.track_refine")
    p.add_argument("--min-stability", type=float, default=0.6)
    p.add_argument("--shelf-min-length", type=float, default=SHELF_MIN_LENGTH_M)
    p.add_argument("--shelf-min-aspect", type=float, default=SHELF_MIN_ASPECT)
    p.add_argument("--walked", type=Path, help="walked.json from camera2d.track_refine")
    a = p.parse_args()
    pers = json.loads(a.persistence.read_text()) if a.persistence else None
    layout = build_layout(json.loads(a.map.read_text()), gap_m=a.gap, persistence=pers, min_stability=a.min_stability,
                          walked=json.loads(a.walked.read_text()) if a.walked else None,
                          shelf_min_length_m=a.shelf_min_length, shelf_min_aspect=a.shelf_min_aspect)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "retail_layout.json").write_text(json.dumps(layout, indent=1))
    print(f"{layout.get('scene')}: {layout['counts']} warnings={layout['warnings']} checks={layout['checks']}")


if __name__ == "__main__":
    main()
