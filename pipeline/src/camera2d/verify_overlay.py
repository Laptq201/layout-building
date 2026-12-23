"""Evidence for checking a retail map by eye: project it back into every camera, and put the real tracks on it.

For each camera the background image gets, from the ORIGINAL calibration (the one shelf_points triangulates with):
  - the store boundary on the floor (green),
  - every shelf and Zone X footprint on the floor (solid) and the same shape raised to a height (thin) with vertical edges,
  - the triangulated 3D points (yellow dots, a sample): they should lie on the shelf surfaces in the image.
tracks_on_map.png shows the ground-truth person positions over the layout: people should walk where the map says "walkable"
and not through shelves. Heights: shelves use --shelf-top (default 1.5 m, about the triangulated median of 1.3 m), Zone X
members use their own z_m when known. The raised outline is indicative; the floor outline is the exact footprint.

Usage:
    python -m camera2d.verify_overlay --calib calibration.json --raw data/raw/retail_0 --layout retail_layout.json \\
        --tri tri_points.npz --gt ground_truth.json --out DIR
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from camera2d.calibration import load_calibration

SHELF, ZONE, BOUND, PTS = (200, 110, 30), (150, 150, 150), (60, 180, 60), (0, 220, 255)     # BGR


def project(P: np.ndarray, xyz: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(N,3) world metres -> (N,2) pixels and a mask of points in front of the camera."""
    xyz = np.asarray(xyz, float).reshape(-1, 3)
    h = np.c_[xyz, np.ones(len(xyz))] @ P.T
    return h[:, :2] / h[:, 2:3], h[:, 2] > 0


def _poly3(poly, z):
    p = np.asarray(poly, float).reshape(-1, 2)
    return np.c_[p, np.full(len(p), z)]


def draw_poly(img, P, poly, z, colour, thick, fill=0.0):
    uv, ok = project(P, _poly3(poly, z))
    if not ok.all():
        return
    pts = np.round(uv).astype(np.int32).reshape(-1, 1, 2)
    if fill > 0:
        over = img.copy()
        cv2.fillPoly(over, [pts], colour)
        cv2.addWeighted(over, fill, img, 1 - fill, 0, img)
    cv2.polylines(img, [pts], True, colour, thick, cv2.LINE_AA)


def draw_camera(img: np.ndarray, cam, L: dict, tri_xyz: np.ndarray | None, shelf_top: float = 1.5,
                max_points: int = 1500) -> np.ndarray:
    out = img.copy()
    P = cam.P
    draw_poly(out, P, L["boundary"]["polygon"], 0.0, BOUND, 3)
    objs = [(o["polygon"], shelf_top, SHELF, o["id"]) for o in L.get("shelves", []) + L.get("checkouts", [])]
    for z in L.get("zone_x", []):
        for f in z["footprints"]:
            objs.append((f, 1.0, ZONE, z["id"]))
    for poly, top, col, name in objs:
        draw_poly(out, P, poly, 0.0, col, 3, fill=0.25)
        draw_poly(out, P, poly, top, col, 1)
        a, ok0 = project(P, _poly3(poly, 0.0))
        b, ok1 = project(P, _poly3(poly, top))
        if ok0.all() and ok1.all():
            for p, q in zip(a, b):
                cv2.line(out, tuple(np.round(p).astype(int)), tuple(np.round(q).astype(int)), col, 1, cv2.LINE_AA)
            c = tuple(np.round(a.mean(0)).astype(int))
            cv2.putText(out, str(name), c, cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 4, cv2.LINE_AA)
            cv2.putText(out, str(name), c, cv2.FONT_HERSHEY_SIMPLEX, 1.0, col, 2, cv2.LINE_AA)
    if tri_xyz is not None and len(tri_xyz):
        idx = np.linspace(0, len(tri_xyz) - 1, min(len(tri_xyz), max_points)).astype(int)
        uv, ok = project(P, tri_xyz[idx])
        h, w = out.shape[:2]
        for (u, v), good in zip(np.round(uv).astype(int), ok):
            if good and 0 <= u < w and 0 <= v < h:
                cv2.circle(out, (int(u), int(v)), 3, PTS, -1, cv2.LINE_AA)
    return out


def tracks_on_map(L: dict, gt_path: Path, out: Path, max_points: int = 40000) -> int:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    pts = []
    for frame, objs in json.loads(gt_path.read_text()).items():
        for o in objs:
            pts.append(o["3d location"][:2])
    pts = np.asarray(pts, float).reshape(-1, 2)
    if len(pts) > max_points:
        pts = pts[np.linspace(0, len(pts) - 1, max_points).astype(int)]
    fig, ax = plt.subplots(figsize=(9, 7))
    b = np.asarray(L["boundary"]["polygon"])
    ax.fill(b[:, 0], b[:, 1], fc="#fbfbfb", ec="k", lw=1.5)
    for p in L["walkable"]["confirmed"]:
        e = np.asarray(p["exterior"]); ax.fill(e[:, 0], e[:, 1], fc="#e3f1e3", ec="none")
    for p in L["walkable"]["inferred"]:
        e = np.asarray(p["exterior"]); ax.fill(e[:, 0], e[:, 1], fc="#f1efd9", ec="none")
    ax.scatter(pts[:, 0], pts[:, 1], s=2, c="#d62728", alpha=0.25, lw=0, label=f"person positions ({len(pts)})")
    for o in L.get("shelves", []) + L.get("checkouts", []):
        q = np.asarray(o["polygon"]); ax.fill(q[:, 0], q[:, 1], fc="#3b6ea5", ec="#1d3b5c", alpha=0.85)
        ax.text(*q.mean(0), o["id"], color="w", ha="center", va="center", fontsize=9)
    for z in L.get("zone_x", []):
        for f in z["footprints"]:
            q = np.asarray(f); ax.fill(q[:, 0], q[:, 1], fc="#c9c9c9", ec="#555", alpha=0.9)
        ax.text(*np.vstack(z["footprints"]).mean(0), z["id"], ha="center", fontsize=9)
    ax.set_aspect("equal"); ax.legend(loc="upper right"); ax.set_xlabel("x (m)"); ax.set_ylabel("y (m)")
    ax.set_title("ground-truth person positions over the layout (green = seen floor, beige = inferred)")
    fig.tight_layout(); fig.savefig(out, dpi=110); plt.close(fig)
    return int(len(pts))


def run(calib: Path, raw: Path, layout: Path, tri: Path | None, gt: Path | None, out: Path, shelf_top: float,
        width: int = 1280) -> dict:
    L = json.loads(layout.read_text())
    cams = load_calibration(calib)
    xyz = None
    if tri and tri.exists():
        with np.load(tri) as z:
            xyz = z["xyz"].astype(float)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for cid, cam in sorted(cams.items()):
        f = raw / f"{cid}_bg.png"
        if not f.exists():
            continue
        img = draw_camera(cv2.imread(str(f)), cam, L, xyz, shelf_top)
        s = width / img.shape[1]
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        cv2.imwrite(str(out / f"{cid}_overlay.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 82])
        written.append(f"{cid}_overlay.jpg")
    n = tracks_on_map(L, gt, out / "tracks_on_map.png") if gt and gt.exists() else 0
    return {"cameras": written, "track_points": n, "tri_points": 0 if xyz is None else int(len(xyz))}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--calib", type=Path, required=True)
    p.add_argument("--raw", type=Path, required=True, help="folder with Camera_XXXX_bg.png")
    p.add_argument("--layout", type=Path, required=True)
    p.add_argument("--tri", type=Path)
    p.add_argument("--gt", type=Path, help="ground_truth.json (MMPTrack)")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--shelf-top", type=float, default=1.5)
    a = p.parse_args()
    print(json.dumps(run(a.calib, a.raw, a.layout, a.tri, a.gt, a.out, a.shelf_top)))


if __name__ == "__main__":
    main()
