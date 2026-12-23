"""Layer-2 check: compare a step-4 floor plan (store_map.json) with the dataset's own map.png and ground truth.

Only train scenes have map.png + ground_truth.json (e.g. Warehouse_008). map.png is a top-down render of the
warehouse, not a label image, so the checks use what it and the ground truth do give reliably:

* Frame. map pixel u = (x + tx) * s,  v = H - (y + ty) * s   (tx, ty = translationToGlobalCoordinates,
  s = scaleFactor px/m, H = map height; y is flipped). Checked on Warehouse_008: racks land on racks.
* Walkways (from ground_truth.json). Every person / robot footprint over the video is floor that is free.
  - coverage: share of walked floor inside our outline (limited by which cameras we used).
  - false obstacle: share of walked floor inside our outline that we marked as an obstacle (want ~0).
  - obstacle on walkway: share of our obstacle area that someone walked through (want ~0); "core" ignores
    each obstacle's outer 30 cm, so it counts wrong obstacles rather than slightly wide outlines.
* Walls (from map.png). The room interior is the big non-dark region of map.png; every wall we found should
  lie on its edge: distance of points along each wall to that edge (cm).
* Registration (from map.png). Our step-3 floor texture, put into map pixels, vs map.png: phase correlation
  gives the remaining global offset (cm) and how sure it is (response).

Usage:
    python -m camera2d.evaluate_map --scene-dir data/hf/MTMC_Tracking_2026/train/Warehouse_008 \\
        --bev data/output/bev_sam3/Warehouse_008
Writes <bev>/eval.json and <bev>/eval_overlay.png.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np


class MapFrame:
    """World metres (x, y) <-> map.png pixels (u right, v down)."""

    def __init__(self, tx: float, ty: float, scale: float, height: int):
        self.tx, self.ty, self.s, self.h = tx, ty, scale, height

    @classmethod
    def from_calibration(cls, calib: dict, height: int) -> "MapFrame":
        s = calib["sensors"][0]
        t = s["translationToGlobalCoordinates"]
        return cls(t["x"], t["y"], float(s["scaleFactor"]), height)

    def to_px(self, xy) -> np.ndarray:
        xy = np.asarray(xy, float).reshape(-1, 2)
        return np.c_[(xy[:, 0] + self.tx) * self.s, self.h - (xy[:, 1] + self.ty) * self.s]

    def to_world(self, uv) -> np.ndarray:
        uv = np.asarray(uv, float).reshape(-1, 2)
        return np.c_[uv[:, 0] / self.s - self.tx, (self.h - uv[:, 1]) / self.s - self.ty]


def polygons_mask(polys, frame: MapFrame, shape) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    for p in polys:
        if len(p) >= 3:
            cv2.fillPoly(m, [np.round(frame.to_px(p)).astype(np.int32)], 1)
    return m.astype(bool)


def walked_mask(gt: dict, frame: MapFrame, shape, step: int = 10) -> np.ndarray:
    """Union of ground-truth footprints (disk of the box's smaller half-width) over every `step`-th frame."""
    m = np.zeros(shape, np.uint8)
    for k in list(gt)[::step]:
        for o in gt[k]:
            (x, y, _), sc = o["3d location"], o["3d bounding box scale"]
            u, v = frame.to_px([x, y])[0]
            cv2.circle(m, (int(round(u)), int(round(v))), max(1, int(round(min(sc[0], sc[1]) / 2 * frame.s))), 1, -1)
    return m.astype(bool)


def room_interior(map_img: np.ndarray, dark: int = 45) -> np.ndarray:
    """Largest connected non-dark region of map.png = the warehouse floor (the render's outside is near black)."""
    bright = (map_img.max(2) > dark).astype(np.uint8)
    bright = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(bright)
    if n < 2:
        return bright.astype(bool)
    big = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    inside = lab == big
    ff = np.pad((~inside).astype(np.uint8), 1, constant_values=1)  # fill holes (dark racks / pillars inside the room)
    cv2.floodFill(ff, None, (0, 0), 2)
    return inside | (ff[1:-1, 1:-1] == 1)


def wall_errors_cm(walls: list[dict], interior: np.ndarray, frame: MapFrame, step_m: float = 0.25) -> list[dict]:
    """Distance (cm) from points along each wall to the room's edge (median and max per wall)."""
    edge = interior.astype(np.uint8) - cv2.erode(interior.astype(np.uint8), np.ones((3, 3), np.uint8))
    dist = cv2.distanceTransform((1 - edge).astype(np.uint8), cv2.DIST_L2, 5)
    out = []
    for w in walls:
        p1, p2 = np.asarray(w["p1"], float), np.asarray(w["p2"], float)
        n = max(2, int(np.linalg.norm(p2 - p1) / step_m) + 1)
        uv = np.round(frame.to_px(p1 + np.linspace(0, 1, n)[:, None] * (p2 - p1))).astype(int)
        ok = (uv[:, 0] >= 0) & (uv[:, 1] >= 0) & (uv[:, 0] < dist.shape[1]) & (uv[:, 1] < dist.shape[0])
        d = dist[uv[ok, 1], uv[ok, 0]] / frame.s * 100 if ok.any() else np.array([np.inf])
        out.append({"length_m": w["length_m"], "median_cm": round(float(np.median(d)), 1),
                    "max_cm": round(float(d.max()), 1)})
    return out


def perimeter_coverage(walls: list[dict], interior: np.ndarray, frame: MapFrame) -> tuple[dict, np.ndarray]:
    """Recall of the walls: share of the room's edge (map.png) that has one of our walls within 25 / 50 cm.
    Also returns the edge pixels with no wall within 50 cm (the gaps), for the overlay."""
    k = max(3, int(round(0.3 * frame.s)) | 1)  # drop thin bright bits (lines, labels) stuck to the room's edge
    room = cv2.morphologyEx(interior.astype(np.uint8), cv2.MORPH_OPEN, np.ones((k, k), np.uint8))
    edge = (room - cv2.erode(room, np.ones((3, 3), np.uint8))).astype(bool)
    drawn = np.zeros(interior.shape, np.uint8)
    for w in walls:
        (a, b) = np.round(frame.to_px([w["p1"], w["p2"]])).astype(int)
        cv2.line(drawn, (int(a[0]), int(a[1])), (int(b[0]), int(b[1])), 1, 1)
    dist_cm = cv2.distanceTransform((1 - drawn).astype(np.uint8), cv2.DIST_L2, 5) / frame.s * 100
    d = dist_cm[edge]
    n = max(int(edge.sum()), 1)
    res = {"perimeter_m": round(n / frame.s, 1),
           "perimeter_within_25cm": round(float((d <= 25).sum() / n), 3),
           "perimeter_within_50cm": round(float((d <= 50).sum() / n), 3)}
    return res, edge & (dist_cm > 50)


def texture_to_map(texture: np.ndarray, x0: float, y1: float, cm_per_px: float, frame: MapFrame,
                   shape) -> tuple[np.ndarray, np.ndarray]:
    """Step-3 texture (world grid: col = (X - x0) * 100 / cm, row = (y1 - Y) * 100 / cm) -> map pixels."""
    k = cm_per_px / 100 * frame.s
    (u0, v0), = frame.to_px([x0, y1])
    A = np.float32([[k, 0, u0], [0, k, v0]])
    warped = cv2.warpAffine(texture, A, shape[::-1], flags=cv2.INTER_LINEAR)
    valid = cv2.warpAffine((texture.max(2) > 0).astype(np.uint8), A, shape[::-1], flags=cv2.INTER_NEAREST)
    return warped, cv2.erode(valid, np.ones((15, 15), np.uint8)).astype(bool)


def registration_shift(map_img: np.ndarray, warped: np.ndarray, valid: np.ndarray, frame: MapFrame) -> dict:
    """Phase correlation of the edge images inside the textured area -> offset (cm) of our map vs map.png."""
    ys, xs = np.nonzero(valid)
    if len(ys) < 100:
        return {"shift_cm": None, "response": 0.0}
    sl = np.s_[ys.min():ys.max() + 1, xs.min():xs.max() + 1]

    def edges(img):
        g = cv2.GaussianBlur(cv2.cvtColor(img[sl], cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 2)
        e = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
        return e * valid[sl]

    win = cv2.createHanningWindow(valid[sl].shape[::-1], cv2.CV_32F)
    (dx, dy), resp = cv2.phaseCorrelate(edges(warped), edges(map_img), win)
    return {"shift_cm": [round(dx / frame.s * 100, 1), round(-dy / frame.s * 100, 1)],
            "shift_norm_cm": round(float(np.hypot(dx, dy)) / frame.s * 100, 1), "response": round(float(resp), 3)}


def _walkway_metrics(walked: np.ndarray, outline: np.ndarray, obstacles: np.ndarray, frame: MapFrame) -> dict:
    px_m2 = 1 / frame.s ** 2
    w_in = walked & outline
    r = int(round(0.3 * frame.s))
    core = cv2.erode(obstacles.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1,) * 2)).astype(bool)
    return {
        "walked_m2": round(walked.sum() * px_m2, 1),
        "coverage": round(float(w_in.sum() / max(walked.sum(), 1)), 3),
        "false_obstacle": round(float((w_in & obstacles).sum() / max(w_in.sum(), 1)), 3),
        "obstacle_on_walkway": round(float((obstacles & walked).sum() / max(obstacles.sum(), 1)), 3),
        # same, ignoring the outer 30 cm of each obstacle: walked-through cores are wrong obstacles,
        # a walked rim is only an outline drawn a bit too wide (people pass close to racks)
        "obstacle_core_on_walkway": round(float((core & walked).sum() / max(core.sum(), 1)), 3)}


def evaluate(store: dict, map_img: np.ndarray, frame: MapFrame, walked: np.ndarray | None,
             texture=None) -> tuple[dict, np.ndarray]:
    shape = map_img.shape[:2]
    px_m2 = 1 / frame.s ** 2
    outline = polygons_mask(store["outline"], frame, shape)
    obstacles = polygons_mask([o["polygon"] for o in store["obstacles"] if o.get("kind") != "occluded"], frame, shape)
    interior = room_interior(map_img)
    res = {"outline_m2": round(outline.sum() * px_m2, 1), "room_m2": round(interior.sum() * px_m2, 1),
           "outline_inside_room": round(float((outline & interior).sum() / max(outline.sum(), 1)), 3),
           "room_covered": round(float((outline & interior).sum() / max(interior.sum(), 1)), 3)}
    if walked is not None:
        res["walkways"] = _walkway_metrics(walked, outline, obstacles, frame)
    walls = [w for w in store["walls"] if w["kind"] == "wall"]
    errs = wall_errors_cm(walls, interior, frame)
    total = sum(e["length_m"] for e in errs)
    res["walls"] = {"count": len(errs), "length_m": round(total, 1), "per_wall": errs,
                    "within_25cm_m": round(sum(e["length_m"] for e in errs if e["median_cm"] <= 25), 1),
                    "within_50cm_m": round(sum(e["length_m"] for e in errs if e["median_cm"] <= 50), 1)}
    cover, gaps = perimeter_coverage(walls, interior, frame)
    res["walls"].update(cover)
    if texture is not None:
        warped, valid = texture_to_map(*texture, frame, shape)
        res["registration"] = registration_shift(map_img, warped, valid, frame)
    return res, draw_overlay(map_img, store, frame, walked, interior, gaps)


def draw_overlay(map_img, store, frame: MapFrame, walked, interior, gaps=None) -> np.ndarray:
    img = map_img.copy()
    if walked is not None:
        img[walked] = (0.6 * img[walked] + 0.4 * np.array([0, 200, 0])).astype(np.uint8)
    if interior is not None:   # map-less scenes have no room interior
        edge = interior.astype(np.uint8) - cv2.erode(interior.astype(np.uint8), np.ones((5, 5), np.uint8))
        img[edge.astype(bool)] = (255, 255, 0)
    P = lambda p: [np.round(frame.to_px(p)).astype(np.int32)]
    for p in store["outline"]:
        cv2.polylines(img, P(p), True, (0, 220, 255), 2)
    for o in store["obstacles"]:
        cv2.polylines(img, P(o["polygon"]), True, (128, 128, 128) if o.get("kind") == "occluded" else (255, 60, 0), 2)
    for w in store["walls"]:
        if w["kind"] == "wall":
            cv2.polylines(img, P([w["p1"], w["p2"]]), False, (0, 0, 255), 5)
    if gaps is not None:  # room edge with no wall of ours within 50 cm: magenta
        img[cv2.dilate(gaps.astype(np.uint8), np.ones((7, 7), np.uint8)).astype(bool)] = (255, 0, 255)
    return img


MAPLESS_SCALE = 50.0    # px per metre for scenes without map.png
MAPLESS_MARGIN_M = 1.0


def evaluate_mapless(store: dict, frame: MapFrame, walked: np.ndarray | None, shape) -> tuple[dict, np.ndarray]:
    """Walkway metrics only (no map.png): outline area, walkways, overlay on a flat grey canvas."""
    outline = polygons_mask(store["outline"], frame, shape)
    obstacles = polygons_mask([o["polygon"] for o in store["obstacles"] if o.get("kind") != "occluded"], frame, shape)
    res = {"outline_m2": round(outline.sum() / frame.s ** 2, 1)}
    if walked is not None:
        res["walkways"] = _walkway_metrics(walked, outline, obstacles, frame)
    res["map"] = False
    canvas = np.full(shape + (3,), 40, np.uint8)
    return res, draw_overlay(canvas, store, frame, walked, None)


def _run_mapless(scene_dir: Path, bev: Path, store: dict, step: int) -> dict:
    gt = json.loads((scene_dir / "ground_truth.json").read_text())
    pts = [o["3d location"][:2] for objs in gt.values() for o in objs]
    pts += [p for poly in store["outline"] for p in poly]
    xy = np.asarray(pts, float)
    x0, y0 = xy.min(0) - MAPLESS_MARGIN_M
    x1, y1 = xy.max(0) + MAPLESS_MARGIN_M
    shape = (int(np.ceil((y1 - y0) * MAPLESS_SCALE)), int(np.ceil((x1 - x0) * MAPLESS_SCALE)))
    frame = MapFrame(tx=-x0, ty=-y0, scale=MAPLESS_SCALE, height=shape[0])
    walked = walked_mask(gt, frame, shape, step)
    res, overlay = evaluate_mapless(store, frame, walked, shape)
    (bev / "eval.json").write_text(json.dumps(res, indent=1))
    cv2.imwrite(str(bev / "eval_overlay.png"), overlay)
    return res


def run(scene_dir: Path, bev: Path, step: int = 10) -> dict:
    if not (scene_dir / "map.png").exists() and (scene_dir / "ground_truth.json").exists():
        store = json.loads((bev / "store_map.json").read_text())
        return _run_mapless(scene_dir, bev, store, step)
    map_img = cv2.imread(str(scene_dir / "map.png"))
    if map_img is None:
        raise SystemExit(f"no map.png in {scene_dir} (only train scenes have one)")
    frame = MapFrame.from_calibration(json.loads((scene_dir / "calibration.json").read_text()), map_img.shape[0])
    store = json.loads((bev / "store_map.json").read_text())
    gt_path = scene_dir / "ground_truth.json"
    walked = walked_mask(json.loads(gt_path.read_text()), frame, map_img.shape[:2], step) if gt_path.exists() else None
    texture = None
    if (bev / "bev.npz").exists() and (bev / "bev_texture.png").exists():
        z = np.load(bev / "bev.npz")
        texture = (cv2.imread(str(bev / "bev_texture.png")), float(z["x0"]), float(z["y1"]), float(z["cm_per_px"]))
    res, overlay = evaluate(store, map_img, frame, walked, texture)
    (bev / "eval.json").write_text(json.dumps(res, indent=1))
    cv2.imwrite(str(bev / "eval_overlay.png"), overlay)
    return res


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scene-dir", type=Path, required=True, help="dataset scene folder with map.png, calibration.json")
    p.add_argument("--bev", type=Path, required=True, help="<bev>/<scene> folder with store_map.json (step 4)")
    p.add_argument("--gt-step", type=int, default=10, help="use every n-th ground-truth frame")
    a = p.parse_args()
    print(json.dumps(run(a.scene_dir, a.bev, a.gt_step), indent=1))


if __name__ == "__main__":
    main()
