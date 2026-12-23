"""Step 3c: 3D points on obstacles, by triangulating the floor-refinement matches (FlexGlue).

refine_homography writes the FlexGlue matches of every camera pair (matches.npz, pixels). Matches whose two ends
both lie on an obstacle mask (dilated by 2 px) are triangulated with the ORIGINAL scene calibration: the refined
calibration only rewrites the floor columns of P, so it is not a consistent 3D camera. A point is kept if it is in
front of both cameras, its reprojection error is <= 2 px in both images, its height is 0.05-2.6 m and the two rays
are at least 5 deg apart. The points trace shelf faces; vectorize_map.py turns them into boxes (obstacle_source "tri").

Usage:
    python -m camera2d.shelf_points --calib data/hf/.../Retail_0/calibration.json --refine data/output/refine \
        --seg data/output/seg_gsam2_v4 --scene Retail_0 --out data/output/bev
Writes <out>/<scene>/tri_points.npz (xyz (M,3) float32, pair (M,) int16 into pairs) and tri_report.json.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from camera2d.calibration import Camera, load_calibration
from camera2d.refine_homography import on_mask

MASK_DILATE_PX = 2
MAX_REPROJ_PX = 2.0
Z_RANGE = (0.05, 2.6)
MIN_ANGLE_DEG = 5.0


def dilate_mask(mask: np.ndarray, px: int = MASK_DILATE_PX) -> np.ndarray:
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * px + 1, 2 * px + 1))
    return cv2.dilate(np.asarray(mask, np.uint8), k).astype(bool)


def triangulate_pair(cam_a: Camera, cam_b: Camera, pa: np.ndarray, pb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Matched pixels (N,2) in a and b -> (X (N,3) world metres, keep (N,) bool)."""
    pa, pb = np.asarray(pa, float).reshape(-1, 2), np.asarray(pb, float).reshape(-1, 2)
    if len(pa) == 0:
        return np.zeros((0, 3)), np.zeros(0, bool)
    with np.errstate(divide="ignore", invalid="ignore"):   # degenerate points become NaN and fail the tests
        X = cv2.triangulatePoints(cam_a.P, cam_b.P, pa.T, pb.T)
        X = (X[:3] / X[3]).T
        keep = (X[:, 2] >= Z_RANGE[0]) & (X[:, 2] <= Z_RANGE[1])
        for cam, uv in ((cam_a, pa), (cam_b, pb)):
            h = np.c_[X, np.ones(len(X))] @ cam.P.T
            proj = h[:, :2] / h[:, 2:3]
            keep &= (h[:, 2] > 0) & np.all(np.abs(proj - uv) <= MAX_REPROJ_PX, axis=1)
        ra, rb = X - cam_a.centre, X - cam_b.centre
        cos = np.sum(ra * rb, axis=1) / (np.linalg.norm(ra, axis=1) * np.linalg.norm(rb, axis=1))
        keep &= np.degrees(np.arccos(np.clip(cos, -1, 1))) >= MIN_ANGLE_DEG
    return X, keep


def pair_points(cam_a: Camera, cam_b: Camera, m: np.ndarray, obs_a: np.ndarray, obs_b: np.ndarray
                ) -> tuple[np.ndarray, int]:
    """Matches m (N,4) = uA vA uB vB, obstacle masks (dilated, bool) -> (kept world points (K,3), matches on obstacles)."""
    on = on_mask(obs_a, m[:, :2]) & on_mask(obs_b, m[:, 2:])
    X, ok = triangulate_pair(cam_a, cam_b, m[on, :2], m[on, 2:])
    return X[ok], int(on.sum())


def load_obstacle(seg_dir: Path, scene: str, cid: str) -> np.ndarray | None:
    f = seg_dir / f"{scene}_{cid}_bg_seg.npz"
    if not f.exists():
        return None
    with np.load(f) as z:
        if "obstacle" not in z.files:
            return None
        return dilate_mask(z["obstacle"])


def run(calib: Path, refine_dir: Path, seg_dir: Path, scene: str, out_dir: Path) -> dict:
    cams = load_calibration(calib)
    names, xyz_all, pair_all, rep_pairs = [], [], [], []
    obstacles: dict[str, np.ndarray | None] = {}
    with np.load(refine_dir / scene / "matches.npz") as matches:
        for key in matches.files:
            ca, cb = key.split("&")
            idx = len(names)
            names.append(key)
            rep = {"pair": key, "matches": int(len(matches[key])), "on_obstacle": 0, "kept": 0}
            for cid in (ca, cb):
                if cid not in obstacles:
                    obstacles[cid] = load_obstacle(seg_dir, scene, cid)
            if ca not in cams or cb not in cams:
                rep["skipped"] = "not in calibration"
            elif obstacles[ca] is None or obstacles[cb] is None:
                rep["skipped"] = "no obstacle mask"
            else:
                X, n_on = pair_points(cams[ca], cams[cb], matches[key].astype(float), obstacles[ca], obstacles[cb])
                rep.update(on_obstacle=n_on, kept=int(len(X)))
                if len(X):
                    xyz_all.append(X.astype(np.float32))
                    pair_all.append(np.full(len(X), idx, np.int16))
            rep_pairs.append(rep)
    xyz = np.concatenate(xyz_all) if xyz_all else np.zeros((0, 3), np.float32)
    pair = np.concatenate(pair_all) if pair_all else np.zeros(0, np.int16)
    z_pct = ({f"p{q}": round(float(np.percentile(xyz[:, 2], q)), 3) for q in (5, 50, 95)} if len(xyz) else None)
    report = {"scene": scene, "total": int(len(xyz)), "z_m": z_pct, "pairs": rep_pairs}
    out = out_dir / scene
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out / "tri_points.npz", xyz=xyz, pair=pair, pairs=np.array(names, dtype=str))
    (out / "tri_report.json").write_text(json.dumps(report, indent=1))
    print(f"{scene}: {len(xyz)} points on obstacles from {len(names)} pairs, z (m) {z_pct}")
    print(f"wrote {out / 'tri_points.npz'}")
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--calib", type=Path, required=True, help="original scene calibration.json")
    p.add_argument("--refine", type=Path, required=True, help="refine output dir (<scene>/matches.npz)")
    p.add_argument("--seg", type=Path, required=True, help="step-2 output dir (<scene>_<cam>_bg_seg.npz)")
    p.add_argument("--scene", required=True)
    p.add_argument("--out", type=Path, required=True, help="bev output dir (writes <out>/<scene>/tri_points.npz)")
    a = p.parse_args()
    run(a.calib, a.refine, a.seg, a.scene, a.out)


if __name__ == "__main__":
    main()
