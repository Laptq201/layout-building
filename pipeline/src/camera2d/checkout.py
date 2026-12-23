"""Checkout counters: a furniture footprint with a cash register on its top, seen by several cameras.

Step 1 (GPU, SAM 3): segment the cash registers on the clean background images of a scene with REGISTER_PROMPTS and save
one mask per camera ({scene}_{camera}_register.npz, key "register", plus the instance scores).
Step 2 (CPU): locate the registers on the map with the same plane sweep as the furniture (furniture.sweep): the register
masks are warped to the planes Z in REG_Z, a cell holds a register when >= MIN_CAMS cameras see it there, and the height
with the largest such area is kept (locate_registers). Each group of register cells goes to the one furniture item
(furniture.json, world metres) whose footprint grown by REG_NEAR_M holds most of it; that item is a checkout when it holds
>= REG_MIN_M2. Counting register pixels inside each camera's view of the top instead (register_support,
kept as a diagnostic) labels every item on the line of sight to the register. The item's class becomes "checkout"
(retail_layout's CHECKOUT_CLASSES); "register_m2" and "register_px" are written for checking.
Step 3 (desks: GPU, counter: CPU): the footprint itself. The furniture sweep merges the desk with carts and shelves, so the
counter is fitted on its own: the desk mask under the register in every camera (pick_desks), then the rectangle and top
height that explain those masks best (fit_counter). A bag, cart or person on the desk spoils a recording; such fits cost
more, and room_counter takes the median of the good ones for all recordings of the room. put_counter writes it into the map.
Thresholds are first guesses checked on retail_0..7 and four recordings of a second room.

Usage:
    python -m camera2d.checkout segment data/raw/retail_2/Camera_*_bg.png --out data/output/reg   (GPU)
    python -m camera2d.checkout label --furniture BEV/retail_2/furniture.json --calib calibration_refined.json \\
        --reg data/output/reg --scene retail_2    (rewrites furniture.json in place; run vectorize_map after)
    python -m camera2d.checkout desks data/raw/retail_*/Camera_*_bg.png --out data/output/desk [--backend gsam2]   (GPU)
    python -m camera2d.checkout counter --scenes retail_0 retail_1 ... --calib calibration.json --reg data/output/reg \\
        --desks data/output/desk --maps BEV --out data/output/counter    (run retail_layout on the new maps after)
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import cv2
import numpy as np

from camera2d.calibration import Camera, load_calibration
from camera2d.homography import Grid, height_homography

REGISTER_PROMPTS = ["cash register", "POS terminal"]
DESK_PROMPTS = ["desk", "table", "checkout counter"]
DESK_SCORE = 0.25  # detector score of a desk instance
DESK_HOLD = 0.6   # share of the register's cells a desk mask must hold to be the desk under it
MAX_COST = 0.35   # fit_counter: a worse fit is no counter
GOOD_COST = 0.15  # room_counter: only fits this good count (chosen on the 8 retail recordings: 0.06-0.12 right, 0.20-0.29 wrong)
MIN_CAMS = 2      # cameras that see the register at the same map cell
GROW_PX = 25      # register_support: the projected top is grown by this (image px)
MIN_SCORE = 0.4   # SAM 3 instance score
REG_Z = tuple(np.round(np.arange(0.6, 1.36, 0.05), 2))  # register heights swept (m)
REG_NEAR_M = 0.15  # the footprint is grown by this when collecting register cells
REG_MIN_M2 = 0.005  # register area on the footprint for a checkout
REG_CM = 2.0      # sweep grid (cm/px)


def segment(images: list[Path], out_dir: Path, threshold: float = MIN_SCORE, fp16: bool = False) -> dict:
    from camera2d.segmentation import Sam3Segmenter
    seg = Sam3Segmenter(fp16=fp16)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {}
    for path in images:
        img = cv2.imread(str(path))
        if img is None:
            continue
        raw = seg.segment(img, REGISTER_PROMPTS, threshold=threshold)
        mask = np.zeros(img.shape[:2], bool)
        scores = []
        for r in raw.values():
            for m, s in zip(r["masks"], r["scores"]):
                if s >= threshold and m.mean() < 0.05:  # a register is small: a big mask is the detector grabbing the scene
                    mask |= m
                    scores.append(float(s))
        name = f"{path.parent.name}_{path.stem.replace('_bg', '')}"
        np.savez_compressed(out_dir / f"{name}_register.npz", register=mask, scores=np.array(scores))
        vis = img.copy()
        vis[mask] = (0.4 * vis[mask] + 0.6 * np.array([0, 0, 255])).astype(np.uint8)
        cv2.imwrite(str(out_dir / f"{name}_register.jpg"), vis, [cv2.IMWRITE_JPEG_QUALITY, 80])
        summary[name] = {"instances": len(scores), "px": int(mask.sum()), "scores": [round(s, 2) for s in scores]}
        print(name, summary[name], flush=True)
    (out_dir / "register_summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def segment_desks(images: list[Path], out_dir: Path, backend: str = "sam3", threshold: float = DESK_SCORE) -> dict:
    """All desk / table / counter instances per camera image -> {scene}_{camera}_desk.npz: "masks" (n, h, w), "scores"."""
    from camera2d.segmentation import BACKENDS
    seg = BACKENDS[backend]()
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {}
    for path in images:
        img = cv2.imread(str(path))
        if img is None:
            continue
        raw = seg.segment(img, DESK_PROMPTS, threshold=threshold)
        got = [(m, float(s), p) for p, r in raw.items() for m, s in zip(r["masks"], r["scores"]) if 0 < m.mean() < 0.5]
        name = f"{path.parent.name}_{path.stem.replace('_bg', '')}"
        np.savez_compressed(out_dir / f"{name}_desk.npz", masks=np.array([g[0] for g in got], bool).reshape(-1, *img.shape[:2]),
                            scores=np.array([g[1] for g in got]), prompts=np.array([g[2] for g in got]))
        summary[name] = [(p, round(s, 2), int(m.sum())) for m, s, p in got]
        print(name, summary[name], flush=True)
    return summary


def register_support(item: dict, cams: dict[str, Camera], reg: dict[str, np.ndarray], grow_px: int = GROW_PX) -> dict:
    """{cam id: register px inside the item's projected top (grown by grow_px)} for cameras with the top wholly in front."""
    P1 = np.c_[np.asarray(item["polygon"], float).reshape(-1, 2), np.ones(len(item["polygon"]))]
    out = {}
    for cid, m in reg.items():
        if cid not in cams:
            continue
        pts = P1 @ height_homography(cams[cid], item["z_m"]).T
        if (pts[:, 2] <= 0).any():
            continue
        uv = np.clip(pts[:, :2] / pts[:, 2:3], -1e5, 1e5)
        region = np.zeros(m.shape, np.uint8)
        cv2.fillPoly(region, [np.round(uv).astype(np.int32)], 1)
        if grow_px > 0:
            region = cv2.dilate(region, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow_px + 1, 2 * grow_px + 1)))
        n = int(np.count_nonzero(m & region.astype(bool)))
        if n:
            out[cid] = n
    return out


def locate_registers(items: list[dict], cams: dict[str, Camera], reg: dict[str, np.ndarray], min_cams: int = MIN_CAMS,
                     cm: float = REG_CM, z_levels: tuple[float, ...] = REG_Z) -> tuple[np.ndarray, Grid, float]:
    """Register cells on the map: one plane sweep over z_levels for the whole scene (grid = the items' extent + 1 m).
    With two cameras the projected masks overlap at every height, only displaced, so the height is the one where the
    overlap is largest (the register's real height). Returns (cells (h, w) bool, grid, z)."""
    from camera2d.furniture import sweep
    p = np.concatenate([np.asarray(it["polygon"], float).reshape(-1, 2) for it in items]) if items else np.zeros((1, 2))
    lo, hi = p.min(0) - 1.0, p.max(0) + 1.0
    grid = Grid(lo[0], hi[0], lo[1], hi[1], cm)
    use = {c: m for c, m in reg.items() if c in cams and m.any()}
    if len(use) < min_cams or not items:
        return np.zeros((grid.h, grid.w), bool), grid, 0.0
    occ, _ = sweep({c: cams[c] for c in use}, use, grid, max_range=1e9, z_levels=z_levels, dilate_px=2,
                   min_votes=min_cams, min_ratio=0.0, min_deg=0.0)
    zi = int(np.argmax(occ.reshape(len(z_levels), -1).sum(1)))
    return occ[zi], grid, float(z_levels[zi])


def label(items: list[dict], cams: dict[str, Camera], reg: dict[str, np.ndarray], min_cams: int = MIN_CAMS,
          min_m2: float = REG_MIN_M2, near_m: float = REG_NEAR_M) -> list[int]:
    """Each connected group of register cells goes to the one item whose footprint (grown by near_m) holds most of it;
    that item becomes a checkout when it holds >= min_m2 (class "checkout", old class kept as "class_before").
    Writes "register_m2" (area of register cells assigned to the item) and "register_px" (diagnostic) on every item.
    Returns the ids labelled checkout."""
    cells, grid, z = locate_registers(items, cams, reg, min_cams)
    a = (grid.cm_per_px / 100) ** 2
    k = max(1, int(round(near_m * grid.s)))
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1))
    feet = []
    for it in items:
        it["register_px"] = register_support(it, cams, reg)
        it["register_m2"] = 0.0
        f = np.zeros(cells.shape, np.uint8)
        cv2.fillPoly(f, [np.round(grid.to_px(it["polygon"])).astype(np.int32)], 1)
        feet.append(cv2.dilate(f, kern).astype(bool))
    n, lab = cv2.connectedComponents(cells.astype(np.uint8), connectivity=8)
    for c in range(1, n):
        comp = lab == c
        over = [float(np.count_nonzero(comp & f)) * a for f in feet]
        if over and max(over) > 0:
            best = int(np.argmax(over))
            items[best]["register_m2"] = round(items[best]["register_m2"] + over[best], 4)
    done = []
    for it in items:
        if it["register_m2"] >= min_m2:
            it["class_before"] = it.get("class")
            it["class"] = "checkout"
            it["register_z_m"] = round(z, 2)
            done.append(int(it["id"]))
    return done


def pick_desks(cams: dict[str, Camera], reg_xy: np.ndarray, reg_z: float, reg: dict[str, np.ndarray],
                desks: dict[str, tuple[np.ndarray, np.ndarray]]) -> dict[str, np.ndarray]:
    """Per camera the desk instance under the register: the one whose mask (holes under the register closed) holds most of
    the register cells projected at reg_z, at least DESK_HOLD of those in the image; ties go to the better score."""
    X = np.c_[reg_xy, np.full(len(reg_xy), reg_z), np.ones(len(reg_xy))]
    out = {}
    for cid, (masks, scores) in desks.items():
        if cid not in cams or not len(masks):
            continue
        q = X @ cams[cid].P.T
        h, w = masks.shape[1:]
        uv = np.round(q[:, :2] / np.maximum(q[:, 2:3], 1e-6)).astype(int)
        ok = (q[:, 2] > 0) & (uv >= 0).all(1) & (uv[:, 0] < w) & (uv[:, 1] < h)
        if ok.mean() < 0.5:
            continue
        u, v = uv[ok].T
        best = None
        for m, sc in zip(masks, scores):
            r = reg.get(cid)
            touch = r is not None and (r & cv2.dilate(m.astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)).any()
            body = m | r if touch else m
            full = _closed(body)
            if full.mean() > 0.5 or full.sum() > 1.5 * body.sum():     # the room or a ring around the desk, not a desk
                continue
            hold = float(full[v, u].mean())
            if hold >= DESK_HOLD and (best is None or (round(hold, 1), sc) > best[0]):
                best = ((round(hold, 1), sc), full)
        if best:
            out[cid] = best[1]
    return out


def _closed(m: np.ndarray) -> np.ndarray:
    """The mask with its holes filled (things standing on the desk)."""
    c, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    out = np.zeros(m.shape, np.uint8)
    cv2.drawContours(out, c, -1, 1, cv2.FILLED)
    return out.astype(bool)


def _rect(p: np.ndarray) -> np.ndarray:
    x, y, w, d, a = p[:5]
    c, s = np.cos(a), np.sin(a)
    q = np.array([[-w, -d], [w, -d], [w, d], [-w, d]]) / 2
    return q @ np.array([[c, s], [-s, c]]) + [x, y]


def _draw_poly(cam: Camera, X: np.ndarray, shape: tuple[int, int], k: float, hull: bool = False) -> np.ndarray | None:
    q = np.c_[X, np.ones(len(X))] @ cam.P.T
    if (q[:, 2] <= 0.05).any():
        return None
    uv = np.clip(q[:, :2] / q[:, 2:3] * k, -1e4, 1e4).astype(np.float32)
    if hull:
        uv = cv2.convexHull(uv).reshape(-1, 2)
    out = np.zeros(shape, np.uint8)
    cv2.fillPoly(out, [np.round(uv * 16).astype(np.int32)], 1, shift=4)
    return out.astype(bool)


def counter_cost(p: np.ndarray, cams: dict[str, Camera], masks: dict[str, np.ndarray], k: float) -> float:
    """How badly a table (x, y, w, d, angle, top height) explains the desk masks, 0 = perfectly. The top must lie inside the
    mask; the mask must lie inside the outline of the whole box down to the floor (legs, panels and boxes below the top are
    in some masks and not in others, so what lies between the two is free). Both as a share of the mask, cameras averaged."""
    r = _rect(p)
    top, foot = np.c_[r, np.full(4, p[5])], np.c_[r, np.zeros(4)]
    cost = []
    for cid, m in masks.items():
        t = _draw_poly(cams[cid], top, m.shape, k)
        b = _draw_poly(cams[cid], np.r_[top, foot], m.shape, k, hull=True)
        if t is None or b is None:
            cost.append(2.0)
            continue
        n = max(1, np.count_nonzero(m))
        cost.append(min(1.0, (np.count_nonzero(t & ~m) + np.count_nonzero(m & ~b)) / n))
    return float(np.mean(cost))


def fit_counter(cams: dict[str, Camera], masks: dict[str, np.ndarray], reg_xy: np.ndarray, reg_z: float) -> dict | None:
    """The rectangle (world metres) under the register that best explains the desk masks of >= MIN_CAMS cameras."""
    from scipy.optimize import minimize
    if len(masks) < MIN_CAMS:
        return None
    k = 0.5
    small = {c: cv2.resize(m.astype(np.uint8), None, fx=k, fy=k, interpolation=cv2.INTER_AREA).astype(bool) for c, m in masks.items()}
    c0 = reg_xy.mean(0)

    def f(p: np.ndarray) -> float:
        lim = max(0, p[2] - 3.5) + max(0, 0.5 - p[2]) + max(0, p[3] - 1.5) + max(0, 0.35 - p[3]) + max(0, p[5] - 1.2) + max(0, 0.6 - p[5])
        q = (c0 - p[:2]) @ np.array([[np.cos(p[4]), -np.sin(p[4])], [np.sin(p[4]), np.cos(p[4])]])
        off = max(0, abs(q[0]) - p[2] / 2) + max(0, abs(q[1]) - p[3] / 2)      # the register stands on the top
        return counter_cost(p, cams, small, k) + 2 * lim + 2 * off

    start = []
    for a in np.arange(0, np.pi, np.pi / 12):
        e, n = np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])
        for w, d in ((1.2, 0.6), (1.8, 0.75)):
            for u in (-0.35, 0.0, 0.35):
                for v in (-0.2, 0.2):
                    p = np.array([*(c0 + u * w * e + v * d * n), w, d, a, min(0.95, max(0.65, reg_z - 0.1))])
                    start.append((f(p), p))
    start.sort(key=lambda t: t[0])
    best = None
    for _, p in start[:6]:
        for _ in range(2):                                   # restarted once: the simplex collapses on a step-like cost
            sim = np.r_[[p], p + np.diag([0.15, 0.15, 0.25, 0.12, 0.2, 0.08])]
            r = minimize(f, p, method="Nelder-Mead", options={"initial_simplex": sim, "maxiter": 220, "xatol": 0.003, "fatol": 1e-4})
            p = r.x
        if best is None or r.fun < best.fun:
            best = r
    p = best.x.copy()
    if p[3] > p[2]:
        p[2], p[3], p[4] = p[3], p[2], p[4] + np.pi / 2
    each = {c: round(counter_cost(p, cams, {c: m}, k), 3) for c, m in small.items()}
    return {"center": np.round(p[:2], 3).tolist(), "size_m": np.round(p[2:4], 3).tolist(), "angle_deg": round(float(np.degrees(p[4]) % 180), 1),
            "z_m": round(float(p[5]), 3), "polygon": np.round(_rect(p), 3).tolist(), "cost": round(float(best.fun), 3), "cost_by_camera": each}


def find_counter(cams: dict[str, Camera], reg: dict[str, np.ndarray], desks: dict[str, tuple[np.ndarray, np.ndarray]],
                 around: list[dict]) -> dict | None:
    """The checkout counter from images alone: register located by two cameras -> the desk under it per camera -> rectangle.
    around: anything with a "polygon" near which registers are searched (furniture items or shelves)."""
    cells, grid, z = locate_registers(around, cams, reg)
    n, lab, st, _ = cv2.connectedComponentsWithStats(cells.astype(np.uint8), connectivity=8)
    if n < 2:
        return None
    k = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    v, u = np.nonzero(lab == k)
    xy = grid.to_world(np.c_[u, v].astype(float))
    if len(xy) * (grid.cm_per_px / 100) ** 2 < REG_MIN_M2:
        return None
    masks = pick_desks(cams, xy, z, reg, desks)
    out = fit_counter(cams, masks, xy, z)
    if out is None or out["cost"] > MAX_COST:
        return None
    return {**out, "class": "checkout", "register": {"center": np.round(xy.mean(0), 3).tolist(), "z_m": z}, "cameras": sorted(masks)}


def room_counter(fits: list[dict | None], max_cost: float = GOOD_COST, spread_m: float = 0.25) -> dict | None:
    """One counter for a room from several recordings by the same cameras. People, bags and carts hide the top in some of
    them; those fit badly. Keeps fits with cost <= max_cost, then their median; needs >= 2 whose centres agree."""
    good = [f for f in fits if f and f["cost"] <= max_cost]
    if len(good) < 2:
        return None
    c = np.array([f["center"] for f in good])
    good = [f for f, d in zip(good, np.linalg.norm(c - np.median(c, 0), axis=1)) if d <= spread_m]
    if len(good) < 2:
        return None
    a0 = good[0]["angle_deg"]
    ang = a0 + float(np.median([(f["angle_deg"] - a0 + 90) % 180 - 90 for f in good]))
    x, y = np.median([f["center"] for f in good], 0)
    w, d = np.median([f["size_m"] for f in good], 0)
    z = float(np.median([f["z_m"] for f in good]))
    c = np.array([f["center"] for f in good])
    return {"center": [round(float(x), 3), round(float(y), 3)], "size_m": [round(float(w), 3), round(float(d), 3)], "angle_deg": round(ang % 180, 1),
            "z_m": round(z, 3), "polygon": np.round(_rect(np.array([x, y, w, d, np.radians(ang)])), 3).tolist(), "class": "checkout",
            "recordings": len(good), "spread_m": round(float(np.linalg.norm(c - [x, y], axis=1).max()), 3)}


def put_counter(store: dict, counter: dict, own: float = 0.5, grow_m: float = 0.15) -> dict:
    """store_map.json with the counter as an obstacle of class "checkout". Earlier checkout labels are taken back, and
    furniture items lying mostly (>= own of their area) on the counter are dropped: they are the desk itself or things on it."""
    w, d = counter["size_m"]
    p = np.asarray(counter["polygon"], float)
    a = np.radians(counter.get("angle_deg", 0.0))
    grown = _rect(np.array([*p.mean(0), w + 2 * grow_m, d + 2 * grow_m, a])).astype(np.float32)
    keep = []
    for o in store["obstacles"]:
        o = dict(o)
        for k in ("class", "furn_class"):
            if o.get(k) == "checkout":
                o[k] = "furniture"
        a = cv2.convexHull(np.asarray(o["polygon"], np.float32))
        area = cv2.contourArea(a)
        if o.get("source") != "tri" and area > 0 and cv2.intersectConvexConvex(a, cv2.convexHull(grown))[0] >= own * area:
            continue
        keep.append(o)
    keep.append({"id": 1 + max((int(o["id"]) for o in store["obstacles"]), default=-1), "kind": "obstacle", "source": "counter", "class": "checkout",
                 "corners": counter["polygon"], "polygon": counter["polygon"], "polygon_raw": None, "tidy": None, "area_m2": round(w * d, 2),
                 "center": counter["center"], "size_m": [w, d], "contact_clusters": 0, "shape": "rect", "z_m": counter["z_m"]})
    return {**store, "obstacles": keep}


def load_registers(reg_dir: Path, scene: str) -> dict[str, np.ndarray]:
    out = {}
    for f in sorted(reg_dir.glob(f"{scene}_Camera_*_register.npz")):
        cid = re.search(r"(Camera_\d+)", f.name).group(1)
        with np.load(f) as z:
            out[cid] = z["register"].astype(bool)
    return out


def load_desks(desk_dir: Path, scene: str) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    out = {}
    for f in sorted(desk_dir.glob(f"{scene}_Camera_*_desk.npz")):
        with np.load(f) as z:
            out[re.search(r"(Camera_\d+)", f.name).group(1)] = (z["masks"].astype(bool), z["scores"])
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("segment")
    s.add_argument("images", type=Path, nargs="+")
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--fp16", action="store_true")
    lab = sub.add_parser("label")
    lab.add_argument("--furniture", type=Path, required=True)
    lab.add_argument("--calib", type=Path, required=True)
    lab.add_argument("--reg", type=Path, required=True)
    lab.add_argument("--scene", required=True)
    dk = sub.add_parser("desks", help="GPU: desk instances per camera image")
    dk.add_argument("images", type=Path, nargs="+")
    dk.add_argument("--out", type=Path, required=True)
    dk.add_argument("--backend", default="sam3", choices=["sam3", "gsam2"])
    ct = sub.add_parser("counter", help="CPU: one counter for a room from its recordings; --map writes it into their store_map.json")
    ct.add_argument("--scenes", nargs="+", required=True, help="recordings by the same cameras in the same room")
    ct.add_argument("--calib", type=Path, required=True)
    ct.add_argument("--reg", type=Path, required=True)
    ct.add_argument("--desks", type=Path, required=True)
    ct.add_argument("--maps", type=Path, required=True, help="folder with <scene>/store_map.json")
    ct.add_argument("--out", type=Path, required=True, help="counter.json and <scene>/store_map.json are written here")
    a = p.parse_args()
    if a.cmd == "desks":
        segment_desks(a.images, a.out, a.backend)
        return
    if a.cmd == "counter":
        cams, fits, maps = load_calibration(a.calib), {}, {}
        for sc in a.scenes:
            maps[sc] = json.loads((a.maps / sc / "store_map.json").read_text())
            fits[sc] = find_counter(cams, load_registers(a.reg, sc), load_desks(a.desks, sc), maps[sc]["obstacles"])
            print(sc, "no counter" if fits[sc] is None else {k: fits[sc][k] for k in ("center", "size_m", "angle_deg", "cost")}, flush=True)
        room = room_counter(list(fits.values()))
        print("room:", room)
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "counter.json").write_text(json.dumps({"room": room, "recordings": fits}, indent=1))
        for sc in a.scenes if room else []:
            (a.out / sc).mkdir(exist_ok=True)
            (a.out / sc / "store_map.json").write_text(json.dumps(put_counter(maps[sc], room)))
        return
    if a.cmd == "segment":
        segment(a.images, a.out, fp16=a.fp16)
        return
    data = json.loads(a.furniture.read_text())
    reg = load_registers(a.reg, a.scene)
    ids = label(data["items"], load_calibration(a.calib), reg)
    a.furniture.write_text(json.dumps(data, indent=1))
    print(f"{a.scene}: {len(reg)} register masks; checkout items {ids}; "
          + "; ".join(f"#{it['id']} {it['register_m2']} m2 {it.get('register_px')}" for it in data["items"] if it.get("register_px")))


if __name__ == "__main__":
    main()
