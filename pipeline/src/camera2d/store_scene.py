"""Scene file for the store view (viewer/): layout + floor grid + person tracks, all in world metres.

Floor grid codes: '#' blocked or outside, '.' floor a camera sees, '?' floor no camera sees. The view hides '?' cells and
shows them only once a tracked person walks there. "Seen" must come from the cameras alone, so pass --seen-layout: a layout
built WITHOUT the walked floor added (the final layout's `confirmed` already contains it). Without it, --layout is used and
the page shows floor as seen that only people's tracks proved.

Tracks are {"tracks": {id: [[frame, x, y], ...]}}: MMPTrack labels today, a person detector + tracker later (same format).
Entry, stock and staff points are not detected by the pipeline: they are assumptions given on the command line.

Usage:
    python -m camera2d.store_scene --layout final_retail_layout.json --seen-layout retail_layout.json --tracks tracks.json \\
        --entry 1.9 4.7 --stock 6.4 4.2 --home 5.3 2.6 --out scene.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

CELL_M = 0.1
SUB = 5          # raster sub-cells per grid cell side; a cell is blocked when any sub-cell is


def _mask(polys: list, lo: np.ndarray, shape: tuple[int, int], res: float) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    for ext, holes in polys:
        one = np.zeros(shape, np.uint8)
        px = lambda p: np.round((np.asarray(p, float) - lo) / res - 0.5).astype(np.int32)  # noqa: E731
        cv2.fillPoly(one, [px(ext)], 1)
        for h in holes:
            cv2.fillPoly(one, [px(h)], 0)
        m |= one
    return m


def floor_grid(layout: dict, seen: dict, cell: float = CELL_M) -> dict:
    b = np.asarray(layout["boundary"]["polygon"], float)
    lo = np.floor(b.min(0) / cell) * cell
    nx, ny = (int(np.ceil(v)) for v in (b.max(0) - lo) / cell - 1e-9)
    shape, res = (ny * SUB, nx * SUB), cell / SUB
    block = lambda m: m.reshape(ny, SUB, nx, SUB)  # noqa: E731
    solid = [(s["polygon"], []) for k in ("shelves", "checkouts") for s in layout.get(k, [])]
    solid += [(f, []) for z in layout.get("zone_x", []) for f in z["footprints"]]
    inside = block(_mask([(b, [])], lo, shape, res)).mean((1, 3)) > 0.5
    blocked = block(_mask(solid, lo, shape, res)).any((1, 3)) if solid else np.zeros((ny, nx), bool)
    floor = [(p["exterior"], p.get("holes", [])) for p in seen["walkable"]["confirmed"]]
    vis = block(_mask(floor, lo, shape, res)).mean((1, 3)) > 0.5
    code = np.where(~inside | blocked, "#", np.where(vis, ".", "?"))
    return {"x0": round(float(lo[0]), 3), "y0": round(float(lo[1]), 3), "cell": cell, "nx": nx, "ny": ny,
            "rows": ["".join(r) for r in code]}


def resample(rows: list, fps: float, dt: float, t0_frame: int) -> dict:
    """Track on a regular time step: {"start": s, "xy": [[x, y] | None]}; gaps longer than 1 s stay None."""
    a = np.asarray(sorted(rows), float)
    t = (a[:, 0] - t0_frame) / fps
    start = float(np.ceil(t[0] / dt - 1e-9) * dt)
    ts = np.arange(start, t[-1] + 1e-9, dt)
    x, y = np.interp(ts, t, a[:, 1]), np.interp(ts, t, a[:, 2])
    nxt = np.clip(np.searchsorted(t, ts, side="left"), 0, len(t) - 1)
    prv = np.clip(np.searchsorted(t, ts, side="right") - 1, 0, len(t) - 1)
    ok = t[nxt] - t[prv] <= 1.0
    return {"start": round(start, 3), "xy": [[round(float(u), 2), round(float(v), 2)] if k else None for u, v, k in zip(x, y, ok)]}


def build(layout: dict, seen: dict, tracks: dict, *, entry, stock, home, fps: float = 15.0, dt: float = 0.2,
          source: str = "") -> dict:
    t0 = min((r[0] for rows in tracks.values() for r in rows), default=0)
    return {
        "schema": "store_scene/1", "scene": layout.get("scene", ""), "units": "m", "fps_assumed": fps, "track_dt": dt,
        "track_source": source, "boundary": layout["boundary"]["polygon"],
        "shelves": [{"id": s["id"], "polygon": s["polygon"]} for s in layout.get("shelves", [])],
        "zone_x": [{"id": z["id"], "polygon": f} for z in layout.get("zone_x", []) for f in z["footprints"]],
        "entry": list(entry), "stock": list(stock), "home": list(home), "assumed_points": ["entry", "stock", "home"],
        "grid": floor_grid(layout, seen),
        "people": [{"id": str(k), **resample(v, fps, dt, t0)} for k, v in sorted(tracks.items()) if len(v) > 1],
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--layout", type=Path, required=True)
    p.add_argument("--seen-layout", type=Path)
    p.add_argument("--tracks", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    for k in ("entry", "stock", "home"):
        p.add_argument(f"--{k}", type=float, nargs=2, required=True, metavar=("X", "Y"))
    p.add_argument("--fps", type=float, default=15.0, help="recording fps (assumption for MMPTrack)")
    p.add_argument("--source", default="ground truth MMPTrack")
    a = p.parse_args()
    L = json.loads(a.layout.read_text())
    seen = json.loads(a.seen_layout.read_text()) if a.seen_layout else L
    S = build(L, seen, json.loads(a.tracks.read_text())["tracks"], entry=a.entry, stock=a.stock, home=a.home, fps=a.fps, source=a.source)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(S, separators=(",", ":")))
    n = {c: sum(r.count(c) for r in S["grid"]["rows"]) * CELL_M ** 2 for c in ".?#"}
    print(f"{a.out}: seen {n['.']:.1f} m2, hidden {n['?']:.1f} m2, {len(S['people'])} people, {a.out.stat().st_size / 1e3:.0f} kB")


if __name__ == "__main__":
    main()
