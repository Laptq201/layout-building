"""Functional zones of a store map: clusters of objects with the floor people use around them.

Objects say where something stands; people tracks say what kind of place it is. Each cluster of nearby obstacles
(members) gets a zone: its members grown by ZONE_REACH_M. Dwell = stopped track points per m2 (a point where the
person stays put for ZONE_STOP_K frames each side), compared with the walkway. The kind follows from the members and
the dwell (see _kind).

Usage:
    python -m camera2d.zones --scene-dir data/mmp/<scene> --map <store_map.json> [--png out.png]
Reads <scene-dir>/ground_truth.json, adds "zones", "walkway_m2", "zones_info" and counts["zones"] /
counts["zones_by_kind"] to the store json, rewrites it and re-renders the drawing (vectorize_map.render).
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from camera2d.entrances import load_tracks
from camera2d.homography import Grid
from camera2d.vectorize_map import render

ZONE_CELL_M = 0.05       # raster
ZONE_LINK_M = 0.6        # members closer than this form one cluster
ZONE_REACH_M = 0.6       # zone = members grown by this (where people stand / pull a chair)
ZONE_WALL_M = 0.5        # cluster within this of the outline boundary is "against a wall"
ZONE_DWELL_RATIO = 1.5   # ring dwell / walkway dwell at or above this: people interact here
ZONE_TABLE_Z = (0.55, 0.95)  # furniture of class "furniture" with z_m in this range is a table
ZONE_TABLE_MAX_M2 = 2.5  # a tri box tagged as a table (furn_class / furn_z) is at most this large ...
ZONE_TABLE_MAX_LEN_M = 1.6  # ... and its long side at most this (shelf rows are longer)
ZONE_CLOSE_M = 0.2       # morphological close of the zone mask
ZONE_STOP_K = 5          # a track point is stopped when the points ZONE_STOP_K frames before and after stay near it
ZONE_STOP_M = 0.2        # ... within this distance (m)


def _disk(r: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _raster(polys: list, grid: Grid) -> np.ndarray:
    """Filled world polygons -> bool raster on the grid (union)."""
    m = np.zeros((grid.h, grid.w), np.uint8)
    for p in polys:
        cv2.fillPoly(m, [np.round(grid.to_px(np.asarray(p, float))).astype(np.int32)], 1)
    return m.astype(bool)


def _rnd(a) -> list:
    return np.round(np.asarray(a, float), 3).tolist()


def _table_z(z: float | None) -> bool:
    return z is not None and ZONE_TABLE_Z[0] <= z <= ZONE_TABLE_Z[1]


def _is_table(m: dict, area_m2: float, long_m: float | None) -> bool:
    """A furniture item at table height, or a compact tri box tagged with one (furn_class / furn_z)."""
    if m.get("class") == "furniture" and _table_z(m.get("z_m")):
        return True
    return (m.get("source") == "tri" and m.get("furn_class") == "furniture" and _table_z(m.get("furn_z"))
            and area_m2 <= ZONE_TABLE_MAX_M2 and long_m is not None and long_m <= ZONE_TABLE_MAX_LEN_M)


def _kind(ratio: float, against_wall: bool, members: list[tuple[dict, float, float | None]]) -> str:
    """Kind from the main member (largest raster area) when people dwell: seating, shelving, counter, interaction;
    without dwell: storage against a wall, else object. members: (obstacle, raster area m2, long side m)."""
    main, area, long_m = max(members, key=lambda t: t[1])
    if ratio < ZONE_DWELL_RATIO:
        return "storage" if against_wall else "object"
    if _is_table(main, area, long_m):
        return "seating"
    if main.get("source") == "tri":
        return "shelving"
    if main.get("class") == "cabinet":
        return "counter"
    return "interaction"


def _long_side_m(mask: np.ndarray) -> float:
    """Long side (m) of the minimum-area rectangle of a raster."""
    (_, _), (w, h), _ = cv2.minAreaRect(np.argwhere(mask)[:, ::-1].astype(np.float32))
    return max(w, h) * ZONE_CELL_M


def _link_groups(n: int, links: list[tuple[int, int]]) -> list[list[int]]:
    """Connected components of an undirected graph on 0..n-1 (union-find); groups ordered by their first member."""
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i, j in links:
        parent[find(i)] = find(j)
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def _stop_points(tracks: dict) -> np.ndarray:
    """(N, 2) world m: track points that stay within ZONE_STOP_M of the points ZONE_STOP_K frames before and after.
    Each track is cut into pieces where the frame numbers jump by more than 2 * ZONE_STOP_K."""
    k, m = ZONE_STOP_K, ZONE_STOP_M
    out: list[np.ndarray] = []
    for pts in tracks.values():
        if len(pts) < 2 * k + 1:
            continue
        a = np.asarray(sorted(pts), float).reshape(-1, 3)
        xy = a[:, 1:3]
        for seg in np.split(np.arange(len(a)), np.flatnonzero(np.diff(a[:, 0]) > 2 * k) + 1):
            if len(seg) < 2 * k + 1:
                continue
            p = xy[seg]
            c = p[k:len(p) - k]
            ok = (np.hypot(*(c - p[:-2 * k]).T) <= m) & (np.hypot(*(c - p[2 * k:]).T) <= m)
            out.append(c[ok])
    return np.vstack(out) if out else np.zeros((0, 2))


def build_zones(store: dict, tracks: dict) -> tuple[list[dict], float, dict]:
    """store: vectorize_map json ("outline", "obstacles"); tracks {id: [(frame, x, y), ...]} (world m).
    Returns (zones, walkway_m2, info): zones are disjoint; walkway = room minus all zones."""
    n_points = sum(len(pts) for pts in tracks.values())
    info = {"walk_ref": 0.0, "track_points": int(n_points), "stop_points": 0, "walk_stop_density": 0.0}
    outline = [np.asarray(p, float).reshape(-1, 2) for p in store.get("outline", [])]
    if not outline:
        return [], 0.0, info
    lo = np.vstack(outline).min(0) - 1.0
    hi = np.vstack(outline).max(0) + 1.0
    grid = Grid(lo[0], hi[0], lo[1], hi[1], ZONE_CELL_M * 100)
    cell_m2 = ZONE_CELL_M ** 2
    room = _raster(outline, grid)
    room8 = room.astype(np.uint8)

    members = [o for o in store.get("obstacles", []) if o.get("kind") == "obstacle"]
    mm = [_raster([o["polygon"]], grid) for o in members]
    keep = [i for i, m in enumerate(mm) if m.any()]
    members = [members[i] for i in keep]
    mm = [mm[i] for i in keep]
    areas = [float(m.sum()) * cell_m2 for m in mm]  # raster area per member (m2)
    longs = [_long_side_m(m) if o.get("source") == "tri" else None for o, m in zip(members, mm)]

    # clusters: members linked pairwise when their rasters, each dilated by ZONE_LINK_M / 2, overlap (two tri
    # boxes are never linked directly); clusters = connected components of that graph
    half = _disk(round(ZONE_LINK_M / 2 / ZONE_CELL_M))
    dil = [cv2.dilate(m.astype(np.uint8), half).astype(bool) for m in mm]
    boxes = [cv2.boundingRect(d.astype(np.uint8)) for d in dil]  # (x, y, w, h) of each dilated raster
    is_tri = [o.get("source") == "tri" for o in members]
    links = []
    for i in range(len(mm)):
        xi, yi, wi, hi = boxes[i]
        for j in range(i + 1, len(mm)):
            if is_tri[i] and is_tri[j]:
                continue
            xj, yj, wj, hj = boxes[j]
            x0, x1 = max(xi, xj), min(xi + wi, xj + wj)
            y0, y1 = max(yi, yj), min(yi + hi, yj + hj)
            if x1 <= x0 or y1 <= y0:
                continue
            if (dil[i][y0:y1, x0:x1] & dil[j][y0:y1, x0:x1]).any():
                links.append((i, j))
    clusters = _link_groups(len(mm), links)

    # zone masks: members grown by the reach, inside the room, closed; overlaps go to the nearest member's cluster
    reach = _disk(round(ZONE_REACH_M / ZONE_CELL_M))
    close = _disk(round(ZONE_CLOSE_M / ZONE_CELL_M / 2))
    cores, zmask = [], []
    for idx in clusters:
        core = np.zeros_like(room)
        for i in idx:
            core |= mm[i]
        z = cv2.morphologyEx(cv2.dilate(core.astype(np.uint8), reach) & room8, cv2.MORPH_CLOSE, close) & room8
        cores.append(core)
        zmask.append(z.astype(bool))
    best = np.full(room.shape, np.inf, np.float32)
    owner = np.full(room.shape, -1, np.int32)
    for k, core in enumerate(cores):
        d = cv2.distanceTransform((~core).astype(np.uint8), cv2.DIST_L2, 5)
        d[~zmask[k]] = np.inf
        upd = d < best
        best[upd] = d[upd]
        owner[upd] = k
    zmask = [owner == k for k in range(len(cores))]

    # dwell: stopped points per m2 (count image), walkway = room minus all zones
    S = _stop_points(tracks)
    stop = np.zeros(room.shape, np.int32)
    if len(S):
        px = np.floor(grid.to_px(S)).astype(int)
        ok = (px[:, 0] >= 0) & (px[:, 0] < grid.w) & (px[:, 1] >= 0) & (px[:, 1] < grid.h)
        np.add.at(stop, (px[ok, 1], px[ok, 0]), 1)
    any_zone = np.zeros_like(room)
    for z in zmask:
        any_zone |= z
    walkway = room & ~any_zone
    walk_stops = int(stop[walkway].sum())
    if walk_stops:
        walk_ref = walk_stops / (float(walkway.sum()) * cell_m2)
    else:  # no stops on the walkway: compare with the whole room
        walk_ref = float(stop[room].sum()) / (float(room.sum()) * cell_m2) if room.any() else 0.0
    info.update({"walk_ref": round(walk_ref, 3), "walk_stop_density": round(walk_ref, 3),
                 "stop_points": int(len(S))})

    # against a wall: a member within ZONE_WALL_M of the outline boundary (or outside the room)
    dist_in = cv2.distanceTransform(room8, cv2.DIST_L2, 5)
    near_wall = dist_in <= ZONE_WALL_M / ZONE_CELL_M

    zones = []
    for k, idx in enumerate(clusters):
        zone = zmask[k]
        if not zone.any():
            continue
        ring = zone & ~cores[k]
        ring_density = float(stop[ring].sum()) / (float(ring.sum()) * cell_m2) if ring.any() else 0.0
        ratio = ring_density / walk_ref if walk_ref > 0 else 0.0
        against = bool((cores[k] & near_wall).any())
        cnts, _ = cv2.findContours(zone.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        big = max(cnts, key=cv2.contourArea)
        approx = cv2.approxPolyDP(big, 1.0, True)  # 1 px = ZONE_CELL_M
        if len(approx) < 3:
            approx = big
        zones.append({
            "id": len(zones), "kind": _kind(ratio, against, [(members[i], areas[i], longs[i]) for i in idx]),
            "polygon": _rnd(grid.to_world(approx.reshape(-1, 2))),
            "area_m2": round(float(zone.sum()) * cell_m2, 2),
            "members": [int(members[i]["id"]) for i in idx],
            "dwell_ratio": round(ratio, 2), "against_wall": against})
    walkway_m2 = round(float(walkway.sum()) * cell_m2, 2)
    return zones, walkway_m2, info


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scene-dir", type=Path, required=True, help="folder with MMPTrack-style ground_truth.json")
    p.add_argument("--map", type=Path, required=True, help="store_map.json to update")
    p.add_argument("--png", type=Path, default=None, help="drawing to write (default: store_map.png next to --map)")
    a = p.parse_args()
    store = json.loads(a.map.read_text())
    zones, walkway_m2, info = build_zones(store, load_tracks(a.scene_dir / "ground_truth.json"))
    store["zones"] = zones
    store["walkway_m2"] = walkway_m2
    store["zones_info"] = info
    counts = store.setdefault("counts", {})
    counts["zones"] = len(zones)
    counts["zones_by_kind"] = dict(Counter(z["kind"] for z in zones))
    a.map.write_text(json.dumps(store, indent=1))
    cv2.imwrite(str(a.png or a.map.with_name("store_map.png")), render(store))
    rows = [(z["kind"], z["area_m2"], z["dwell_ratio"], z["members"]) for z in zones]
    print(f"ZONES {store.get('scene', a.scene_dir.name)} {json.dumps(rows)}")


if __name__ == "__main__":
    main()
