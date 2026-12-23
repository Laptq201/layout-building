"""Behaviour layers on top of a retail layout: presence density, slow-presence (dwell) and shelf engagement from person tracks.

Tracks are {id: [(frame, x, y), ...]} in world metres (camera2d.entrances.load_tracks reads MMPTrack-style ground_truth.json).
Time conversion needs the frame rate: pass fps (MMPTrack is believed to be 15 fps, an assumption, not read from the data).
  density  : person-seconds per m2 (all presence).
  dwell    : person-seconds per m2 while moving slower than SLOW_MPS (standing, queueing, browsing).
  engagement per shelf/checkout: slow person-seconds and distinct visitors within a reach distance of the object's edge.
Speed is the displacement over +-SPEED_HALF_WIN frames. Positions of tracked persons are ground truth here, so these layers
show what the layout is for; they are not a measurement of the layout's accuracy.

Usage:
    python -m camera2d.heatmap --layout retail_layout.json --gt ground_truth.json --out DIR [--fps 15]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from camera2d.layout_svg import build_primitives, line, poly, text, to_png, to_svg, world_to_svg

SLOW_MPS = 0.3
SPEED_HALF_WIN = 7
SHELF_REACH_M = 0.8
CHECKOUT_REACH_M = 1.5
MIN_VISIT_S = 2.0
RAMP = ["#ffffcc", "#ffeda0", "#fed976", "#feb24c", "#fd8d3c", "#f03b20", "#bd0026"]


def speeds(tracks: dict, fps: float, half: int = SPEED_HALF_WIN) -> dict:
    """{id: (frames, xy, speed m/s)} sorted by frame; speed from the displacement over +-half samples."""
    out = {}
    for tid, rows in tracks.items():
        a = np.asarray(sorted(rows), float)
        if len(a) < 2:
            continue
        f, xy = a[:, 0].astype(int), a[:, 1:3]
        v = np.zeros(len(a))
        for i in range(len(a)):
            lo, hi = max(0, i - half), min(len(a) - 1, i + half)
            dt = (f[hi] - f[lo]) / fps
            v[i] = np.linalg.norm(xy[hi] - xy[lo]) / dt if dt > 0 else 0.0
        out[tid] = (f, xy, v)
    return out


def grid_for(L: dict, cell: float = 0.2):
    b = np.asarray(L["boundary"]["polygon"], float)
    lo = np.floor(b.min(0) / cell) * cell
    hi = np.ceil(b.max(0) / cell) * cell
    return lo, int(round((hi[0] - lo[0]) / cell)), int(round((hi[1] - lo[1]) / cell)), cell


def accumulate(sp: dict, L: dict, fps: float, cell: float = 0.2, slow_only: bool = False, sigma_cells: float = 1.0) -> tuple:
    """Person-seconds per m2 on the grid: returns (array [ny, nx], origin, cell)."""
    lo, nx, ny, cell = grid_for(L, cell)
    acc = np.zeros((ny, nx), np.float64)
    for f, xy, v in sp.values():
        sel = (v < SLOW_MPS) if slow_only else np.ones(len(v), bool)
        ij = np.floor((xy[sel] - lo) / cell).astype(int)
        ok = (ij[:, 0] >= 0) & (ij[:, 0] < nx) & (ij[:, 1] >= 0) & (ij[:, 1] < ny)
        np.add.at(acc, (ij[ok, 1], ij[ok, 0]), 1.0)
    if sigma_cells > 0:
        acc = cv2.GaussianBlur(acc, (0, 0), sigma_cells)
    return acc / fps / (cell * cell), lo, cell


def engagement(sp: dict, L: dict, fps: float) -> list[dict]:
    """Per shelf / checkout: slow person-seconds and distinct visitors within reach of the object's edge."""
    rows = []
    for key, reach in (("shelves", SHELF_REACH_M), ("checkouts", CHECKOUT_REACH_M)):
        for o in L.get(key, []):
            ring = np.asarray(o["polygon"], np.float32).reshape(-1, 1, 2)
            secs, visitors = 0.0, 0
            for f, xy, v in sp.values():
                d = np.array([cv2.pointPolygonTest(ring, (float(x), float(y)), True) for x, y in xy])
                near = (d <= 0) & (d >= -reach) & (v < SLOW_MPS)        # outside the object, within reach, slow
                s = near.sum() / fps
                secs += s
                visitors += int(s >= MIN_VISIT_S)
            rows.append({"id": o["id"], "kind": key[:-1], "reach_m": reach, "slow_person_seconds": round(secs, 1),
                         "visitors": visitors})
    return rows


def _lerp(a: str, b: str, t: float) -> str:
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def colour(t: float) -> str:
    t = min(max(t, 0.0), 1.0) * (len(RAMP) - 1)
    i = min(int(t), len(RAMP) - 2)
    return _lerp(RAMP[i], RAMP[i + 1], t - i)


def heat_prims(field, lo, cell, fr, vmax: float, min_frac: float = 0.03, group: str = "heatmap") -> list[dict]:
    P = []
    ny, nx = field.shape
    for j in range(ny):
        for i in range(nx):
            val = field[j, i]
            if val < min_frac * vmax:
                continue
            x0, y0 = lo[0] + i * cell, lo[1] + j * cell
            c = colour(val / vmax)
            P.append(poly([fr.pts([(x0, y0), (x0 + cell, y0), (x0 + cell, y0 + cell), (x0, y0 + cell)])], c, c, 0.3, op=0.8,
                          cls="heat", group=group, data={"value": round(float(val), 3)}))
    return P


def colorbar(fr, vmax: float, unit: str, group: str = "legend") -> list[dict]:
    bar = []
    x1, y1 = fr.w - fr.m, 20
    for k in range(40):
        c = colour(k / 39)
        bar.append(poly([[(x1 - 200 + k * 5, y1), (x1 - 195 + k * 5, y1), (x1 - 195 + k * 5, y1 + 14), (x1 - 200 + k * 5, y1 + 14)]],
                        c, c, 0.2, group=group))
    bar.append(text((x1 - 200, y1 + 30), "0", 11, "#222", "start", group, halo=False))
    bar.append(text((x1, y1 + 30), f"{vmax:.1f} {unit} (98th pct)", 11, "#222", "end", group, halo=False))
    return bar


def render(L: dict, field, lo, cell, title: str, unit: str, out_stem: Path, px_per_m: float = 100.0) -> dict:
    fr, meta = world_to_svg(L, px_per_m)
    pos = field[field > 0]
    vmax = float(np.percentile(pos, 98)) if len(pos) else 1.0
    prims = [p for p in build_primitives(L, "analytics", fr) if p["group"] != "analytics_zones"]
    base = [p for p in prims if p["group"] in ("boundary", "walkable", "grid")]
    rest = [p for p in prims if p["group"] not in ("boundary", "walkable", "grid")]
    bar = colorbar(fr, vmax, unit)
    allp = base + heat_prims(field, lo, cell, fr, vmax) + rest + bar
    for p in allp:
        if p["t"] == "text" and p.get("weight") == "bold" and p["size"] == 16:
            p["s"] = title
    out_stem.parent.mkdir(parents=True, exist_ok=True)
    out_stem.with_suffix(".svg").write_text(to_svg(allp, fr, meta))
    to_png(allp, fr, out_stem.with_suffix(".png"))
    return {"vmax": round(vmax, 3), "unit": unit}


def run(L: dict, tracks: dict, out: Path, fps: float, label: str = "", cell: float = 0.2) -> dict:
    sp = speeds(tracks, fps)
    d, lo, c = accumulate(sp, L, fps, cell)
    w, _, _ = accumulate(sp, L, fps, cell, slow_only=True)
    scene = L.get("scene") or "layout"
    tag = f" - {label}" if label else ""
    a = render(L, d, lo, c, f"{scene}{tag}: presence density", "person-s/m2", out / "heatmap_density")
    b = render(L, w, lo, c, f"{scene}{tag}: dwell (slow presence)", "person-s/m2", out / "heatmap_dwell")
    eng = engagement(sp, L, fps)
    res = {"fps_assumed": fps, "persons": len(sp), "samples": int(sum(len(v[0]) for v in sp.values())),
           "density": a, "dwell": b, "engagement": eng}
    (out / "engagement.json").write_text(json.dumps(res, indent=1))
    return res


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--layout", type=Path, required=True)
    p.add_argument("--gt", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--fps", type=float, default=15.0)
    p.add_argument("--label", default="")
    a = p.parse_args()
    from camera2d.entrances import load_tracks
    r = run(json.loads(a.layout.read_text()), load_tracks(a.gt), a.out, a.fps, a.label)
    print(f"{r['persons']} persons, {r['samples']} samples (fps {r['fps_assumed']} assumed)")
    for e in r["engagement"]:
        print(f"  {e['id']}: {e['slow_person_seconds']} slow person-s, {e['visitors']} visitors within {e['reach_m']} m")


if __name__ == "__main__":
    main()
