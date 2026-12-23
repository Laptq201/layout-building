"""Use person tracks as physical evidence about the map.

Two facts follow from where people really are:
  * a person cannot walk through a solid object: a furniture-sourced obstacle that several tracked persons walk through is not
    fixed (a cart, a ghost in the background image), so it should not be on the map. Only a crossing counts: the track enters the
    footprint and leaves it again at a point at least max(CROSS_MIN_M, CROSS_FRAC x the footprint's short side) away from where it
    entered, and reaching at least CROSS_DEPTH_FRAC of the footprint's inradius (deepest interior point) inside: walking through
    passes near the middle, while people cutting the corner of a table (whose top overhangs their tracked point) stay near the
    edge. Time spent inside does not count: people seated at a table stand inside its footprint (their tracked point is under the
    table edge) but come and go on the same side;
  * floor that people walked on is certainly free: it becomes confirmed walkable.
Shelves (3D evidence) are never dropped here; if tracks cross one, that is reported as a warning (calibration or footprint doubt).
A crossing must reach deeper than DEPTH_M inside the footprint, so people passing along an edge do not trigger it.
Thresholds (MIN_PERSONS, CROSS_MIN_M, CROSS_FRAC, CROSS_DEPTH_FRAC) chosen on 12 scene maps (retail_0..7, cafe_shop_0..3,
2026-12-21): crossings of carts reach 0.65-1.0 of the inradius, corner cuts of the cafe_shop_0 table at most 0.45.

Outputs: evidence.json ({obstacle id: {"stability", "reason", counts...}}, readable by retail_layout --persistence) and
walked.json (polygons of walked floor, retail_layout --walked).

Usage:
    python -m camera2d.track_refine --map store_map.json --gt ground_truth.json --out DIR
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

DEPTH_M = 0.10
MIN_PERSONS = 2         # distinct persons who walked through
CROSS_MIN_M = 0.3       # entry-to-exit distance of a crossing, at least ...
CROSS_FRAC = 0.5        # ... and at least this fraction of the footprint's short side
CROSS_DEPTH_FRAC = 0.6  # a crossing reaches this fraction of the footprint's inradius (and DEPTH_M)
PERSON_RADIUS_M = 0.25
CELL_M = 0.05


def inside_stats(tracks: dict, polygon, depth: float = DEPTH_M) -> tuple[int, int]:
    """(samples deeper than `depth` inside the polygon, distinct persons with such samples)."""
    ring = np.asarray(polygon, np.float32).reshape(-1, 1, 2)
    pts, persons = 0, 0
    for rows in tracks.values():
        n = sum(cv2.pointPolygonTest(ring, (float(x), float(y)), True) >= depth for _, x, y in rows)
        pts += n
        persons += n > 0
    return pts, persons


def min_chord(polygon) -> float:
    """Entry-to-exit distance a crossing needs: max(CROSS_MIN_M, CROSS_FRAC x short side of the min-area rectangle)."""
    (_, _), (w, h), _ = cv2.minAreaRect(np.asarray(polygon, np.float32).reshape(-1, 1, 2))
    return max(CROSS_MIN_M, CROSS_FRAC * min(w, h))


def inradius(polygon, cell: float = 0.01) -> float:
    """Distance from the polygon's deepest interior point to its edge (metres), on a `cell` raster."""
    p = np.asarray(polygon, float).reshape(-1, 2)
    lo = p.min(0) - 2 * cell
    size = np.ceil((p.max(0) - lo) / cell).astype(int) + 3
    m = np.zeros((size[1], size[0]), np.uint8)
    cv2.fillPoly(m, [np.round((p - lo) / cell).astype(np.int32)], 1)
    return float(cv2.distanceTransform(m, cv2.DIST_L2, 5).max() * cell)


def min_depth(polygon) -> float:
    """Depth a crossing needs: max(DEPTH_M, CROSS_DEPTH_FRAC x inradius)."""
    return max(DEPTH_M, CROSS_DEPTH_FRAC * inradius(polygon))


def crossings(rows, polygon, depth: float | None = None, chord: float | None = None) -> int:
    """Times one track walks through the polygon. A run of samples strictly inside, reaching at least `depth` (default
    min_depth), with an outside sample before and after it, is a crossing when those two samples are at least `chord` apart
    (default min_chord)."""
    chord = min_chord(polygon) if chord is None else chord
    depth = min_depth(polygon) if depth is None else depth
    ring = np.asarray(polygon, np.float32).reshape(-1, 1, 2)
    a = np.asarray(sorted(rows), float).reshape(-1, 3)
    d = np.array([cv2.pointPolygonTest(ring, (float(x), float(y)), True) for _, x, y in a])
    n, i = 0, 0
    while i < len(a):
        if d[i] <= 0:
            i += 1
            continue
        j = i
        while j + 1 < len(a) and d[j + 1] > 0:
            j += 1
        if i > 0 and j + 1 < len(a) and d[i:j + 1].max() >= depth and np.linalg.norm(a[j + 1, 1:] - a[i - 1, 1:]) >= chord:
            n += 1
        i = j + 1
    return n


def evaluate(store: dict, tracks: dict) -> dict:
    res = {}
    for o in store.get("obstacles", []):
        if o.get("kind") != "obstacle":
            continue
        poly = o.get("polygon") or o["corners"]
        pts, persons = inside_stats(tracks, poly)
        chord, depth = min_chord(poly), min_depth(poly)
        per = [crossings(rows, poly, depth=depth, chord=chord) for rows in tracks.values()]
        n_cross, p_cross = int(sum(per)), int(sum(c > 0 for c in per))
        fixed_by_3d = o.get("source") == "tri"
        violated = p_cross >= MIN_PERSONS
        e = {"source": o.get("source"), "samples_inside": pts, "persons_inside": persons, "crossings": n_cross,
             "persons_crossing": p_cross, "violated": bool(violated),
             "stability": 1.0 if (fixed_by_3d or not violated) else 0.0}
        if violated:
            e["reason"] = (f"{p_cross} tracked persons walked through it ({n_cross} crossings): not a fixed object" if not fixed_by_3d
                           else f"WARNING shelf crossed by {p_cross} persons ({n_cross} crossings): check calibration or footprint")
        res[str(int(o["id"]))] = e
    return res


def walked_polygons(tracks: dict, radius: float = PERSON_RADIUS_M, cell: float = CELL_M) -> list[dict]:
    pts = np.asarray([(x, y) for rows in tracks.values() for _, x, y in rows], float).reshape(-1, 2)
    if not len(pts):
        return []
    lo = pts.min(0) - radius - cell
    hi = pts.max(0) + radius + cell
    nx, ny = int(np.ceil((hi[0] - lo[0]) / cell)), int(np.ceil((hi[1] - lo[1]) / cell))
    m = np.zeros((ny, nx), np.uint8)
    ij = np.floor((pts - lo) / cell).astype(int)
    m[ij[:, 1], ij[:, 0]] = 1
    k = int(round(radius / cell))
    m = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1)))
    cs, hier = cv2.findContours(m, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    to_world = lambda c: [[round(float(lo[0] + (x + 0.5) * cell), 3), round(float(lo[1] + (y + 0.5) * cell), 3)] for x, y in c.reshape(-1, 2)]
    out = []
    for i, c in enumerate(cs):
        if hier[0][i][3] != -1 or len(c) < 3:
            continue
        holes = [to_world(h) for j, h in enumerate(cs) if hier[0][j][3] == i and len(h) >= 3]
        out.append({"exterior": to_world(c), "holes": holes})
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--map", type=Path, required=True)
    p.add_argument("--gt", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    from camera2d.entrances import load_tracks
    tracks = load_tracks(a.gt)
    ev = evaluate(json.loads(a.map.read_text()), tracks)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "evidence.json").write_text(json.dumps(ev, indent=1))
    (a.out / "walked.json").write_text(json.dumps(walked_polygons(tracks)))
    for k, e in ev.items():
        print(f"obstacle {k} ({e['source']}): {e['persons_inside']} persons, {e['samples_inside']} samples inside, "
              f"{e['persons_crossing']} persons / {e['crossings']} crossings -> "
              f"{'VIOLATED ' + e['reason'] if e['violated'] else 'ok'}")


if __name__ == "__main__":
    main()
