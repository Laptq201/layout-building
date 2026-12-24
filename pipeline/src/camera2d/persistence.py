"""Is a non-shelf obstacle really there, frame after frame? Multi-view evidence on real frames (no background image).

A background-difference test cannot tell a fixed object from empty floor (both match the background), so it is not used.
Instead, for each furniture-sourced obstacle and each sampled frame:
  - sample points on the obstacle's top face (footprint lifted to its height z_m) and on its footprint at the floor (z=0);
  - project them into every camera that sees them, skip points under a person box (ground-truth labels), read blurred grey values;
  - normalised cross-correlation (NCC) between camera pairs, averaged: s_top, s_floor.
If a real surface sits at z_m, the cameras see the same surface there: s_top is high. Empty floor gives s_floor high and s_top low (the
sampled air points land on different floor spots in each view). A cart that has left gives the same. The obstacle counts as present in
a frame when s_top >= TOP_MIN and s_top - s_floor >= MARGIN. stability = share of valid frames in which it is present.
Thresholds are first guesses and not tuned on ground truth: look at s_top / s_floor in the output before trusting a cut-off.

Output persistence.json: {"<obstacle id>": {"stability", "s_top", "s_floor", "frames_valid", "frames"}}.

Usage (Colab):
    python -m camera2d.persistence --zip MMPTracking_validation.zip --scene retail_0 --calib calibration.json \\
        --map store_map.json --out persistence.json [--n 60]
"""
from __future__ import annotations

import argparse
import json
import re
import tempfile
from pathlib import Path

import cv2
import numpy as np

from camera2d.calibration import load_calibration
from camera2d.mmp_clip import sample_frames
from camera2d.mmp_prep import _IMG_RE, _LAB_RE, _Source, _boxes, _box_mask, _index
from camera2d.verify_overlay import project

TOP_MIN = 0.5
MARGIN = 0.15
MIN_COMMON = 30        # points seen by both cameras of a pair
BLUR_SIGMA = 3.0       # pixels: calibration is good to a few centimetres, which is a few pixels here
MAX_POINTS = 200


def surface_points(polygon, step: float = 0.04, max_points: int = MAX_POINTS) -> np.ndarray:
    """Regular grid of (x, y) inside the polygon."""
    p = np.asarray(polygon, float).reshape(-1, 2)
    lo, hi = p.min(0), p.max(0)
    gx, gy = np.meshgrid(np.arange(lo[0] + step / 2, hi[0], step), np.arange(lo[1] + step / 2, hi[1], step))
    g = np.c_[gx.ravel(), gy.ravel()].astype(np.float32)
    inside = np.array([cv2.pointPolygonTest(p.astype(np.float32), (float(a), float(b)), False) >= 0 for a, b in g])
    g = g[inside]
    if len(g) > max_points:
        g = g[np.linspace(0, len(g) - 1, max_points).round().astype(int)]
    return g.astype(float)


def sample_views(grays: dict, masks: dict, cams: dict, xy: np.ndarray, z: float):
    """Per camera: (values, valid) at the points lifted to height z. grays are pre-blurred floats."""
    out = {}
    xyz = np.c_[xy, np.full(len(xy), z)]
    for cid, g in grays.items():
        uv, ok = project(cams[cid].P, xyz)
        h, w = g.shape
        u, v = uv[:, 0], uv[:, 1]
        ok &= (u >= 0) & (u < w - 1) & (v >= 0) & (v < h - 1)
        val = np.zeros(len(xy), np.float32)
        if ok.any():
            val[ok] = cv2.remap(g, u[ok].astype(np.float32).reshape(-1, 1), v[ok].astype(np.float32).reshape(-1, 1),
                                cv2.INTER_LINEAR).ravel()
            m = masks[cid]
            ok[ok] &= ~m[np.clip(np.round(v[ok]).astype(int), 0, h - 1), np.clip(np.round(u[ok]).astype(int), 0, w - 1)]
        out[cid] = (val, ok)
    return out


def ncc(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    d = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / d) if d > 1e-6 else 0.0


def pair_score(views: dict) -> float | None:
    """Mean NCC over camera pairs with enough common visible points; None if no pair qualifies."""
    ids = sorted(views)
    s = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            (va, oa), (vb, ob) = views[ids[i]], views[ids[j]]
            c = oa & ob
            if c.sum() >= MIN_COMMON:
                s.append(ncc(va[c], vb[c]))
    return float(np.mean(s)) if s else None


def frame_evidence(grays, masks, cams, polygon, z_top):
    xy = surface_points(polygon)
    if len(xy) < MIN_COMMON:
        return None
    st, sf = pair_score(sample_views(grays, masks, cams, xy, z_top)), pair_score(sample_views(grays, masks, cams, xy, 0.0))
    return None if st is None or sf is None else (st, sf)


def present(s_top: float, s_floor: float) -> bool:
    return s_top >= TOP_MIN and s_top - s_floor >= MARGIN


def run(zip_path: Path, scene: str, calib: Path, store_map: Path, out: Path, n: int = 60, session: str | None = None) -> dict:
    store = json.loads(store_map.read_text())
    cams = load_calibration(calib)
    targets = [o for o in store.get("obstacles", []) if o.get("kind") == "obstacle" and o.get("source") != "tri"]
    ses = re.escape(session) if session else "[^/]+"
    src = _Source(zip_path, Path(tempfile.gettempdir()))
    ev: dict[int, list] = {int(o["id"]): [] for o in targets}
    try:
        names = src.outer.namelist()

        def find(kind):
            hits = [m for nme in names if (m := re.fullmatch(rf"[^/]+/{kind}/{ses}/{re.escape(scene)}\.zip", nme))]
            if len(hits) != 1:
                raise FileNotFoundError(f"expected one {kind} zip for {scene}, found {len(hits)}")
            return src.inner(hits[0].group(0))

        z_img, z_lab = find("images"), find("labels")
        index, labels = _index(z_img, _IMG_RE), _index(z_lab, _LAB_RE)
        nums = {cid: int(re.search(r"(\d+)$", cid).group(1)) for cid in cams}
        frames = sample_frames(sorted(set.intersection(*[{f for (c, f) in index if c == k} for k in nums.values()])), n)
        for f in frames:
            grays, masks = {}, {}
            for cid, k in nums.items():
                img = cv2.imdecode(np.frombuffer(z_img.read(index[(k, f)]), np.uint8), cv2.IMREAD_GRAYSCALE)
                grays[cid] = cv2.GaussianBlur(img.astype(np.float32), (0, 0), BLUR_SIGMA)
                masks[cid] = _box_mask(_boxes(z_lab, labels, k, f).values(), img.shape, pad=20)
            for o in targets:
                ev[int(o["id"])].append(frame_evidence(grays, masks, cams, o.get("polygon") or o["corners"],
                                                       float(o.get("z_m") or 0.8)))
    finally:
        src.close()
    res = {}
    for oid, rows in ev.items():
        ok = [r for r in rows if r is not None]
        res[str(oid)] = {"stability": round(sum(present(*r) for r in ok) / len(ok), 3) if ok else None,
                         "s_top": round(float(np.median([r[0] for r in ok])), 3) if ok else None,
                         "s_floor": round(float(np.median([r[1] for r in ok])), 3) if ok else None,
                         "frames_valid": len(ok), "frames": len(rows)}
    out.write_text(json.dumps(res, indent=1))
    return res


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--zip", type=Path, required=True)
    p.add_argument("--scene", required=True)
    p.add_argument("--calib", type=Path, required=True)
    p.add_argument("--map", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--n", type=int, default=60)
    p.add_argument("--session")
    a = p.parse_args()
    for k, v in run(a.zip, a.scene, a.calib, a.map, a.out, a.n, a.session).items():
        print(f"obstacle {k}: stability {v['stability']}  s_top {v['s_top']}  s_floor {v['s_floor']}  valid {v['frames_valid']}/{v['frames']}")


if __name__ == "__main__":
    main()
