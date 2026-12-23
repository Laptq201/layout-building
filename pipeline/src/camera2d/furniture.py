"""Furniture footprints (tables, boxes, carts) from the per-camera segmentation masks by a plane sweep.

A horizontal top at height z projects from every camera onto the same footprint on the plane Z = z; at other
heights the projections spread apart. So for each sweep height, a cell is furniture when several cameras see a
furniture mask at its projection (homography.height_homography, as in hull_support). The footprint is taken at the
height where the candidate is most consistent. An item is dropped as a ghost when a camera sees floor through its top
(see_through, FURN_SEE_THROUGH; listed under "ghosts" in furniture.json).

Usage:
    python -m camera2d.furniture --seg data/output/seg_gsam2_v4 --calib data/hf/.../calibration.json \
        --bev data/output/bev --scene Warehouse_027
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import cv2
import numpy as np

from camera2d.calibration import Camera, load_calibration
from camera2d.homography import Grid, _ahead, _warp_h, diverse_support, height_homography

FURN_CLASSES = ("furniture", "goods", "cabinet", "chair")  # npz keys used when present (not "shelf": tri)
FURN_Z = (0.3, 0.45, 0.6, 0.75, 0.9, 1.05)                  # sweep heights (m)
FURN_DILATE_PX = 3      # mask tolerance (image px)
FURN_MIN_VOTES = 2      # supporting cameras per cell
FURN_MIN_RATIO = 0.6    # supporting / cameras whose image holds the point
FURN_MIN_DEG = 30.0     # two supporting cameras with bearings this far apart (diverse_support), 0 = off
FURN_FREE_VOTES = 2     # cells seen as floor by >= this many cameras are free (bev floor_votes)
FURN_OPEN_CM = 5
FURN_MIN_M2 = 0.15
FURN_Z_TOL = 0.05       # z choice: highest z whose mean ratio is within this of the best
FURN_CIRCLE_FILL = 0.75  # area / enclosing-circle area >= this and rect aspect <= 1.3 -> circle
FURN_CM = 2.0           # sweep grid resolution (cm/px), never finer than the bev's
FURN_SEE_THROUGH = 0.7  # an item is a ghost when one camera sees >= this share of floor through its top (see_through)
FURN_SEE_MIN_PX = 200   # ... counting only cameras whose image holds >= this many px and >= half of the projected top


def _disk(r: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _rnd(a) -> list:
    return np.round(np.asarray(a, float), 3).tolist()


def _near(grid: Grid, centre: np.ndarray, max_range: float) -> np.ndarray:
    """Map cells whose floor point lies within max_range metres of the camera centre (2D)."""
    x = np.arange(grid.w) / grid.s + grid.x0 - centre[0]
    y = grid.y1 - np.arange(grid.h) / grid.s - centre[1]
    return (x[None, :] ** 2 + y[:, None] ** 2) <= max_range ** 2


def sweep(cams: dict[str, Camera], masks: dict[str, np.ndarray], grid: Grid, max_range: float,
          z_levels: tuple[float, ...] = FURN_Z, dilate_px: int = FURN_DILATE_PX, min_votes: int = FURN_MIN_VOTES,
          min_ratio: float = FURN_MIN_RATIO, min_deg: float = FURN_MIN_DEG) -> tuple[np.ndarray, np.ndarray]:
    """masks: cam id -> bool furniture mask (image frame). Per sweep height: occ (Z, h, w) bool, the cells with
    enough supporting cameras; ratio (Z, h, w) float32 = supporting / cameras whose image holds the point."""
    ids = list(masks)
    kern = _disk(dilate_px)
    Ainv = np.linalg.inv(grid.A)
    near = {c: _near(grid, cams[c].centre, max_range) for c in ids}
    occ = np.zeros((len(z_levels), grid.h, grid.w), bool)
    ratio = np.zeros((len(z_levels), grid.h, grid.w), np.float32)
    for zi, z in enumerate(z_levels):
        on, inside = [], []
        for c in ids:
            H = height_homography(cams[c], z)
            ins = (_warp_h(np.ones(masks[c].shape, np.uint8), H, grid) > 0) & _ahead(H[2] @ Ainv, grid) & near[c]
            grown = cv2.dilate(masks[c].astype(np.uint8), kern)
            on.append(ins & (_warp_h(grown, H, grid) > 0))
            inside.append(ins)
        votes, n_in = np.sum(on, axis=0), np.sum(inside, axis=0)
        ok = (votes >= min_votes) & (votes >= np.ceil(min_ratio * n_in))
        if min_deg > 0:
            ok &= diverse_support(on, [cams[c] for c in ids], grid, min_deg)
        occ[zi] = ok
        ratio[zi] = votes / np.maximum(n_in, 1)
    return occ, ratio


def _shape_item(foot: np.ndarray, grid: Grid, z: float, mean_ratio: float, idx: int) -> dict:
    """Circle (centred on the hull centroid) or rotated rectangle for one footprint (bool map mask). The fit uses the
    convex hull of the footprint, so ragged edges (chairs, people) do not fail the circle test; area_m2 is the pixels."""
    s, m2 = grid.s, (grid.cm_per_px / 100) ** 2
    rows, cols = np.nonzero(foot)
    pts = np.c_[cols, rows].astype(np.float32)
    area = len(pts) * m2
    hull = cv2.convexHull(pts)
    hull_m2 = float(cv2.contourArea(hull)) * m2
    rect = cv2.minAreaRect(hull)
    rw, rh = rect[1]
    aspect = max(rw, rh) / max(min(rw, rh), 1e-9)
    _, r_px = cv2.minEnclosingCircle(hull)
    base = {"id": idx, "z_m": round(float(z), 3), "area_m2": round(area, 3), "mean_ratio": round(mean_ratio, 3)}
    if hull_m2 / (np.pi * (r_px / s) ** 2) >= FURN_CIRCLE_FILL and aspect <= 1.3:
        r = np.sqrt(hull_m2 / np.pi)
        mom = cv2.moments(hull)
        c = grid.to_world([[mom["m10"] / mom["m00"], mom["m01"] / mom["m00"]]])[0]
        ang = np.linspace(0, 2 * np.pi, 24, endpoint=False)
        poly = c + r * np.c_[np.cos(ang), np.sin(ang)]
        return {**base, "shape": "circle", "center": _rnd(c), "radius_m": round(float(r), 3), "polygon": _rnd(poly)}
    box = grid.to_world(cv2.boxPoints(rect))
    e1, e2 = box[1] - box[0], box[2] - box[1]
    l1, l2 = float(np.linalg.norm(e1)), float(np.linalg.norm(e2))
    long = e1 if l1 >= l2 else e2
    return {**base, "shape": "rect", "center": _rnd(box.mean(0)), "size_m": _rnd([max(l1, l2), min(l1, l2)]),
            "angle_deg": round(float(np.degrees(np.arctan2(long[1], long[0])) % 180), 2), "polygon": _rnd(box)}


def footprints(occ: np.ndarray, ratio: np.ndarray, free: np.ndarray, grid: Grid, z_levels: tuple[float, ...] = FURN_Z,
               open_cm: float = FURN_OPEN_CM, min_m2: float = FURN_MIN_M2, z_tol: float = FURN_Z_TOL) -> list[dict]:
    """occ, ratio: from sweep(); free: (h, w) bool cells known to be floor. One item per furniture footprint
    (world metres, see spec): {"id", "shape", "center", "radius_m" | "size_m" + "angle_deg", "polygon", "z_m",
    "area_m2", "mean_ratio"}."""
    cm = grid.cm_per_px
    m2 = (cm / 100) ** 2
    kern = _disk(max(1, round(open_cm / cm)))

    def opened(m: np.ndarray) -> np.ndarray:
        return cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, kern).astype(bool)

    union = opened(occ.any(axis=0) & ~free)
    n, lab, st, _ = cv2.connectedComponentsWithStats(union.astype(np.uint8), connectivity=8)
    items = []
    for k in range(1, n):
        if st[k, cv2.CC_STAT_AREA] * m2 < min_m2:
            continue
        comp = lab == k
        mean = ratio[:, comp].mean(axis=1)
        zi = int(np.nonzero(mean >= mean.max() - z_tol)[0].max())  # highest z within z_tol of the best
        piece_lab = cv2.connectedComponentsWithStats(opened(occ[zi] & comp & ~free).astype(np.uint8), connectivity=8)
        n2, lab2, st2, _ = piece_lab
        if n2 < 2:
            continue
        foot = lab2 == 1 + np.argmax(st2[1:, cv2.CC_STAT_AREA])
        if foot.sum() * m2 < min_m2:
            continue
        items.append(_shape_item(foot, grid, z_levels[zi], float(ratio[zi][foot].mean()), len(items)))
    return items


def classify_items(items: list[dict], cams: dict[str, Camera],
                   class_masks: dict[str, dict[str, np.ndarray]]) -> None:
    """Sets item["class"] and item["class_share"] ({class: share}, 2 dp) in place. The item polygon at its height
    z_m is projected into every camera; the pixels of each class mask inside it are summed over cameras. The class
    with the most pixels wins. No mask pixels: "unknown" with no shares. class_masks: cam id -> {class: bool mask}."""
    for it in items:
        P1 = np.c_[np.asarray(it["polygon"], float).reshape(-1, 2), np.ones(len(it["polygon"]))]
        tot: dict[str, int] = {}
        for cid, cm in class_masks.items():
            if not cm:
                continue
            pts = P1 @ height_homography(cams[cid], it["z_m"]).T
            if (pts[:, 2] <= 0).any():  # the item is not wholly in front of this camera
                continue
            uv = np.clip(pts[:, :2] / pts[:, 2:3], -1e6, 1e6)
            region = np.zeros(cams[cid].size[::-1], np.uint8)
            cv2.fillPoly(region, [np.round(uv).astype(np.int32)], 1)
            inside = region.astype(bool)
            for k, m in cm.items():
                tot[k] = tot.get(k, 0) + int(np.count_nonzero(m & inside))
        total = sum(tot.values())
        if total == 0:
            it["class"], it["class_share"] = "unknown", {}
        else:
            it["class"] = max(tot, key=lambda k: tot[k])
            it["class_share"] = {k: round(v / total, 2) for k, v in tot.items() if v}


def see_through(items: list[dict], cams: dict[str, Camera], floor_masks: dict[str, np.ndarray],
                min_px: int = FURN_SEE_MIN_PX) -> None:
    """Sets item["floor_through"] = {cam id: share of the projected top (polygon at z_m) that the camera's mask calls floor}
    and item["floor_through_max"]. A real top hides the floor behind it in every camera that sees it; a ghost of the sweep
    (masks of different things in different cameras that happen to meet at one height) leaves some camera looking at floor.
    Cameras that hold fewer than min_px or less than half of the projected top are skipped."""
    for it in items:
        P1 = np.c_[np.asarray(it["polygon"], float).reshape(-1, 2), np.ones(len(it["polygon"]))]
        shares = {}
        for cid, fl in floor_masks.items():
            if cid not in cams or fl is None:
                continue
            pts = P1 @ height_homography(cams[cid], it["z_m"]).T
            if (pts[:, 2] <= 0).any():
                continue
            uv = np.clip(pts[:, :2] / pts[:, 2:3], -1e5, 1e5)
            region = np.zeros(fl.shape, np.uint8)
            cv2.fillPoly(region, [np.round(uv).astype(np.int32)], 1)
            n = int(region.sum())
            if n < min_px or n < 0.5 * cv2.contourArea(uv.astype(np.float32)):
                continue
            shares[cid] = round(float(np.count_nonzero(fl & region.astype(bool)) / n), 2)
        it["floor_through"] = shares
        it["floor_through_max"] = max(shares.values(), default=0.0)


def _draw(occ: np.ndarray, items: list[dict], grid: Grid) -> np.ndarray:
    palette = [(0, 140, 255), (255, 120, 0), (0, 200, 0), (200, 0, 200)]  # BGR
    img = np.full((grid.h, grid.w, 3), 25, np.uint8)
    img[occ.any(axis=0)] = (110, 110, 110)
    for it in items:
        cv2.fillPoly(img, [np.round(grid.to_px(it["polygon"])).astype(np.int32)], palette[it["id"] % len(palette)])
        cx, cy = grid.to_px([it["center"]])[0]
        cv2.putText(img, str(it["id"]), (int(cx), int(cy)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
    return img


def run(seg_dir: Path, calib: Path, bev_dir: Path, scene: str | None, max_range: float = 12.0,
        cm: float = FURN_CM) -> dict:
    scene = scene or calib.parent.name
    cams = load_calibration(calib)
    masks, class_masks, floor_masks = {}, {}, {}
    for f in sorted(seg_dir.glob(f"{scene}_Camera_*_seg.npz")):
        cid = re.search(r"(Camera_\d+)", f.name).group(1)
        if cid not in cams:
            print(f"no calibration for {cid}: skipped")
            continue
        w, h = cams[cid].size
        cmask = {}
        with np.load(f) as z:
            for k in FURN_CLASSES:
                if k in z.files:
                    if z[k].shape != (h, w):
                        raise SystemExit(f"{cid}: mask {k} size {z[k].shape[::-1]} != calibrated frame size {(w, h)}")
                    cmask[k] = z[k].astype(bool)
            if "floor" in z.files and z["floor"].shape == (h, w):
                floor_masks[cid] = z["floor"].astype(bool)
        class_masks[cid] = cmask
        m = np.zeros((h, w), bool)
        for v in cmask.values():
            m |= v
        masks[cid] = m
    if not masks:
        raise SystemExit(f"no step-2 masks for {scene} in {seg_dir}")
    with np.load(bev_dir / scene / "bev.npz") as z:
        free_src = z["floor_votes"] >= FURN_FREE_VOTES
        x0, y1, bcm = float(z["x0"]), float(z["y1"]), float(z["cm_per_px"])
    hb, wb = free_src.shape
    cm = max(cm, bcm)
    grid = Grid(x0, x0 + wb * bcm / 100, y1 - hb * bcm / 100, y1, cm)
    free = cv2.resize(free_src.astype(np.uint8), (grid.w, grid.h), interpolation=cv2.INTER_NEAREST) > 0
    occ, ratio = sweep(cams, masks, grid, max_range)
    items = footprints(occ, ratio, free, grid)
    classify_items(items, cams, class_masks)
    see_through(items, cams, floor_masks)
    ghosts = [it for it in items if it["floor_through_max"] >= FURN_SEE_THROUGH]
    items = [it for it in items if it["floor_through_max"] < FURN_SEE_THROUGH]
    for k, it in enumerate(items):
        it["id"] = k
    params = {"cameras": list(masks), "max_range": max_range, "cm_per_px": cm, "z_levels": list(FURN_Z),
              "dilate_px": FURN_DILATE_PX, "min_votes": FURN_MIN_VOTES, "min_ratio": FURN_MIN_RATIO,
              "min_deg": FURN_MIN_DEG, "free_votes": FURN_FREE_VOTES, "open_cm": FURN_OPEN_CM,
              "min_m2": FURN_MIN_M2, "see_through": FURN_SEE_THROUGH}
    out = {"scene": scene, "params": params, "items": items, "ghosts": ghosts}
    out_dir = bev_dir / scene
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "furniture.json").write_text(json.dumps(out, indent=1))
    cv2.imwrite(str(out_dir / "furniture.png"), _draw(occ, items, grid))
    print(f"{scene}: {len(masks)} cameras, {len(items)} furniture items at {cm:.1f} cm/px")
    for it in items:
        size = f"radius {it['radius_m']} m" if it["shape"] == "circle" else f"size {it['size_m']} m"
        print(f"  #{it['id']} {it['shape']} at {it['center']} z {it['z_m']} m, {size}, "
              f"area {it['area_m2']} m2, ratio {it['mean_ratio']}, class {it['class']}, floor through {it['floor_through_max']}")
    for it in ghosts:
        print(f"  ghost at {it['center']} z {it['z_m']} m: a camera sees floor through it {it['floor_through']}")
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seg", type=Path, required=True, help="step-2 output dir (*_seg.npz)")
    p.add_argument("--calib", type=Path, required=True, help="the scene's calibration.json")
    p.add_argument("--bev", type=Path, default=Path("data/output/bev"), help="step-3 output dir (<scene>/bev.npz)")
    p.add_argument("--scene", help="scene name prefix of the npz files (default: calib's folder name)")
    p.add_argument("--max-range", type=float, default=12.0, help="ignore floor farther than this from a camera (m)")
    p.add_argument("--cm", type=float, default=FURN_CM, help="sweep grid cm/px (raised to the bev's if finer)")
    a = p.parse_args()
    run(a.seg, a.calib, a.bev, a.scene, a.max_range, a.cm)


if __name__ == "__main__":
    main()
