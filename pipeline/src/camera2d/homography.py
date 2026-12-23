"""Step 3: project each camera's segmentation onto the shared floor plane (bird's-eye view, BEV).

Uses the calibrated floor homographies from calibration.json (see calibration.py). Only things that lie
ON the floor are projected, because a homography is exact only for Z = 0:
  * the floor mask (walkable area),
  * the floor-contact edges of obstacles and walls (where a rack / wall meets the floor).
Obstacle masks themselves are NOT projected: a 2 m rack smeared onto Z = 0 would stretch away from the camera.

Per scene this writes, in <out>/<scene>/:
  bev.npz          floor_votes, seen (cameras covering each cell), obstacle_contact, wall_contact (vote counts),
                   plus x0, y1, cm_per_px: map pixel (col, row) = ((X - x0), (y1 - Y)) * 100 / cm_per_px
                   With obstacle masks (step 2 `obstacle`): occ_votes (cameras that see occupancy in the cell,
                   see hull_support) and hull (uint8 0/1: occupied-space hull, see build_bev)
  bev_texture.png  the people-free backgrounds warped onto the floor and averaged (visual alignment check:
                   floor markings seen by two cameras must line up)
  map.png          floor (green, brighter = more cameras), obstacle contact (red), wall contact (blue), cameras
  report.json      per-camera floor area; per camera pair: shared floor and the residual misalignment of the
                   two warped textures there (phase correlation, cm; trust it only when response is high)

Usage (Colab / Kaggle):
    python -m camera2d.homography --seg data/output/seg_gsam2_v4 \
        --calib data/hf/MTMC_Tracking_2026/test/Warehouse_027/calibration.json --out data/output/bev
"""
from __future__ import annotations

import argparse
import json
import re
from itertools import combinations
from pathlib import Path

import cv2
import numpy as np

from camera2d.calibration import Camera, load_calibration

MAX_SIDE = 6000  # map pixels; cm_per_px is raised automatically if the scene would be bigger
HULL_Z = (0.15, 0.5, 0.9)  # heights (m) of the column points tested per cell; ascending: the first is the lowest
HULL_DILATE_PX = 3         # tolerance of the obstacle mask (px) when testing a column point


class Grid:
    """World metres <-> map pixels. Y points up in the world, rows go down in the map."""

    def __init__(self, x0: float, x1: float, y0: float, y1: float, cm_per_px: float):
        self.cm_per_px = cm_per_px
        self.s = 100.0 / cm_per_px  # px per metre
        self.x0, self.y1 = x0, y1
        self.w = int(np.ceil((x1 - x0) * self.s))
        self.h = int(np.ceil((y1 - y0) * self.s))

    @property
    def A(self) -> np.ndarray:
        """world (X, Y, 1) -> map (col, row, 1)."""
        s = self.s
        return np.array([[s, 0, -self.x0 * s], [0, -s, self.y1 * s], [0, 0, 1]])

    def to_px(self, xy: np.ndarray) -> np.ndarray:
        xy = np.asarray(xy, float).reshape(-1, 2)
        return np.c_[(xy[:, 0] - self.x0) * self.s, (self.y1 - xy[:, 1]) * self.s]

    def to_world(self, px: np.ndarray) -> np.ndarray:
        px = np.asarray(px, float).reshape(-1, 2)
        return np.c_[px[:, 0] / self.s + self.x0, self.y1 - px[:, 1] / self.s]


def scene_grid(cams: dict[str, Camera], floors: dict[str, np.ndarray], max_range: float,
               cm_per_px: float, margin: float = 1.0) -> Grid:
    """Bounding box of every camera's floor pixels (within max_range of that camera) plus the cameras."""
    pts = []
    for cid, floor in floors.items():
        cam = cams[cid]
        v, u = np.nonzero(floor[::8, ::8])
        xy, ok = cam.image_to_floor(np.c_[u * 8, v * 8])
        ok &= np.linalg.norm(xy - cam.centre[:2], axis=1) <= max_range
        pts += [xy[ok], cam.centre[None, :2]]
    pts = np.concatenate(pts)
    (x0, y0), (x1, y1) = pts.min(0) - margin, pts.max(0) + margin
    cm = max(cm_per_px, 100.0 * max(x1 - x0, y1 - y0) / MAX_SIDE)
    return Grid(x0, x1, y0, y1, cm)


def valid_region(cam: Camera, grid: Grid, max_range: float) -> np.ndarray:
    """Map cells that lie in front of the camera, inside its image and within max_range metres.
    Done in row chunks: a 6000x6000 map at once would need several GB."""
    out = np.zeros((grid.h, grid.w), bool)
    w, ht = cam.size
    cols = np.arange(grid.w)
    for r0 in range(0, grid.h, 256):
        rows = np.arange(r0, min(r0 + 256, grid.h))
        cc, rr = np.meshgrid(cols, rows)
        xy = grid.to_world(np.c_[cc.ravel(), rr.ravel()])
        near = np.linalg.norm(xy - cam.centre[:2], axis=1) <= max_range
        h = np.c_[xy, np.ones(len(xy))] @ cam.G.T
        front = h[:, 2] > 1e-6
        uv = h[:, :2] / np.where(front, h[:, 2], 1.0)[:, None]
        inside = (uv[:, 0] >= 0) & (uv[:, 0] < w) & (uv[:, 1] >= 0) & (uv[:, 1] < ht)
        out[rows] = (near & front & inside).reshape(len(rows), grid.w)
    return out


def warp_to_map(img: np.ndarray, cam: Camera, grid: Grid, valid: np.ndarray, nearest: bool) -> np.ndarray:
    """Inverse-warp an image (mask or colour) onto the map; cells outside `valid` are zero."""
    M = cam.G @ np.linalg.inv(grid.A)  # map -> image
    flags = (cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR) | cv2.WARP_INVERSE_MAP
    out = cv2.warpPerspective(img, M, (grid.w, grid.h), flags=flags, borderValue=0)
    out[~valid] = 0
    return out


def splat_points(mask: np.ndarray, cam: Camera, grid: Grid, valid: np.ndarray, radius_cm: float = 3.0) -> np.ndarray:
    """Forward-project the pixels of a thin mask (contact edges) as dots: inverse warping would miss 1-px lines."""
    out = np.zeros((grid.h, grid.w), np.uint8)
    v, u = np.nonzero(mask)
    if not len(u):
        return out
    xy, ok = cam.image_to_floor(np.c_[u, v])
    px = np.round(grid.to_px(xy[ok])).astype(int)
    keep = (px[:, 0] >= 0) & (px[:, 0] < grid.w) & (px[:, 1] >= 0) & (px[:, 1] < grid.h)
    px = px[keep]
    px = px[valid[px[:, 1], px[:, 0]]]
    out[px[:, 1], px[:, 0]] = 1
    r = max(1, int(round(radius_cm / grid.cm_per_px)))
    return cv2.dilate(out, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))


def residual_shift(ga: np.ndarray, gb: np.ndarray, both: np.ndarray, cm_per_px: float,
                   work_cm: float = 2.0, inset_cm: float = 25.0) -> tuple[float, float]:
    """Misalignment of two cameras' warped floor textures where both see the floor.
    Phase correlation of their edge maps inside the overlap -> (shift in cm, peak response 0..1).
    A low response means the shared floor has too little texture to tell (shift is then unreliable)."""
    # stay away from the floor's border: wall bases / rack feet there stand above Z = 0, so each camera
    # projects them to a different place (parallax) and they would dominate the correlation
    k = max(1, int(round(inset_cm / cm_per_px)))
    inner = cv2.erode(both.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1)))
    if inner.sum() > 0.1 * both.sum():
        both = inner.astype(bool)
    r, c = np.nonzero(both)
    sl = np.s_[r.min():r.max() + 1, c.min():c.max() + 1]
    f = cm_per_px / work_cm  # resample to work_cm per px: plenty for markings, much faster
    def edges(g):
        e = np.abs(cv2.Laplacian(cv2.GaussianBlur(g[sl].astype(np.float32), (5, 5), 0), cv2.CV_32F))
        e[~both[sl]] = 0
        return cv2.resize(e, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else e
    ea, eb = edges(ga), edges(gb)
    win = cv2.createHanningWindow(ea.shape[::-1], cv2.CV_32F)
    (dx, dy), resp = cv2.phaseCorrelate(ea, eb, win)
    px_cm = cm_per_px / f if f < 1 else cm_per_px
    return float(np.hypot(dx, dy) * px_cm), float(resp)


def height_homography(cam: Camera, z: float) -> np.ndarray:
    """World (X, Y, 1) -> image (u, v, 1) for points at height z: P (X, Y, z, 1)^T = H_z (X, Y, 1)^T.
    H_z equals cam.G at z = 0. Uses the full P as calibrated (no floor-only correction)."""
    P = cam.P
    return np.c_[P[:, 0], P[:, 1], P[:, 3] + z * P[:, 2]]


def _warp_h(img: np.ndarray, H: np.ndarray, grid: Grid) -> np.ndarray:
    """Inverse-warp an image with a world->image homography H onto the map (nearest, zero outside the image)."""
    M = H @ np.linalg.inv(grid.A)  # map -> image
    return cv2.warpPerspective(img, M, (grid.w, grid.h), flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP,
                               borderValue=0)


def _ahead(depth_coef: np.ndarray, grid: Grid) -> np.ndarray:
    """Map cells whose point lies in front of the camera. depth_coef = (a, b, c): depth = a*col + b*row + c.
    Row chunks as in valid_region."""
    cols = np.arange(grid.w, dtype=float)
    out = np.empty((grid.h, grid.w), bool)
    for r0 in range(0, grid.h, 256):
        rows = np.arange(r0, min(r0 + 256, grid.h), dtype=float)
        out[r0:r0 + len(rows)] = (depth_coef[0] * cols[None, :] + depth_coef[1] * rows[:, None] + depth_coef[2]) > 0
    return out


def hull_support(cam: Camera, obstacle: np.ndarray, grid: Grid, valid: np.ndarray,
                 z_levels: tuple[float, ...] = HULL_Z, dilate_px: int = HULL_DILATE_PX) -> np.ndarray:
    """Map cells (bool, within `valid`) where this camera supports occupancy: for each column point (X, Y, z)
    that is in front of the camera and inside the image, its pixel lies on the obstacle mask dilated by dilate_px;
    and the lowest point (z_levels[0]) is inside the image. Each height is one inverse warp of the mask plus one
    warp of a ones-image (the image-inside test); no per-cell loops."""
    w, ht = cam.size
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * dilate_px + 1, 2 * dilate_px + 1))
    obs = cv2.dilate(np.asarray(obstacle, bool).astype(np.uint8), k)
    ones = np.ones((ht, w), np.uint8)
    ok = np.asarray(valid, bool).copy()
    Ainv = np.linalg.inv(grid.A)
    for i, z in enumerate(z_levels):
        H = height_homography(cam, z)
        inside = _warp_h(ones, H, grid) > 0
        on_obstacle = _warp_h(obs, H, grid) > 0
        ok &= ~inside | on_obstacle
        if i == 0:
            ok &= inside
        ok &= _ahead(H[2] @ Ainv, grid)  # depth = H[2] . (X, Y, 1)
    return ok


def diverse_support(supports: list[np.ndarray], cams: list[Camera], grid: Grid, min_deg: float) -> np.ndarray:
    """Map cells where two supporting cameras see the cell from bearings (cell -> camera centre, 2D) that differ
    by at least min_deg. Cameras on one side of an object all block the same rays and agree on the bearing, so
    they cannot tell the object's extent behind it. Row chunks; per pair the angle test is a dot product of unit
    bearings (no per-cell loops)."""
    cos_max = np.cos(np.radians(min_deg))
    centres = np.array([cam.centre[:2] for cam in cams])
    out = np.zeros((grid.h, grid.w), bool)
    pairs = [(a, b) for a in range(len(cams)) for b in range(a + 1, len(cams))]
    for r0 in range(0, grid.h, 256):
        rows = np.arange(r0, min(r0 + 256, grid.h))
        cc, rr = np.meshgrid(np.arange(grid.w), rows)
        xy = grid.to_world(np.c_[cc.ravel(), rr.ravel()])
        units, sup = [], []
        for c, cen in enumerate(centres):
            v = cen[None, :] - xy
            units.append(v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9))
            sup.append(supports[c][rows].ravel())
        chunk = out[rows].ravel()
        for a, b in pairs:
            both = sup[a] & sup[b]
            if not both.any():
                continue
            cosang = np.einsum("ij,ij->i", units[a], units[b])
            chunk |= both & (cosang <= cos_max)
        out[rows] = chunk.reshape(len(rows), grid.w)
    return out


def build_bev(cams: dict[str, Camera], seg: dict[str, dict[str, np.ndarray]], images: dict[str, np.ndarray],
              max_range: float = 25.0, cm_per_px: float = 1.0, wall_extra: float = 4.0,
              wall_margin: float = 3.0, hull_max_free: int = 0, hull_min_angle_deg: float = 45.0,
              ) -> tuple[Grid, dict, dict, dict]:
    """seg[cam_id] holds the step-2 masks ('floor', 'obstacle_contact', 'wall_contact', optionally 'wall');
    images[cam_id] the matching background (may be missing).
    hull: if any camera has an 'obstacle' mask, occ_votes (cameras with hull_support per cell) and
    hull = (occ_votes >= 2) & (floor_votes <= hull_max_free) & (occ_votes >= ceil(0.6 * seen)): space that several
    cameras see as occupied and no camera sees as floor. With hull_min_angle_deg > 0 the "occ_votes >= 2" test is
    replaced by diverse_support: two supporting cameras whose bearings from the cell differ by that much (0 = off).
    Cameras without an obstacle mask add to seen only.
    wall_shadow: wall pixels warped onto the floor plane. A wall stands above Z = 0, so its pixels land behind
    its base; the shadow's near edge is the wall base wherever some camera sees the base, farther where goods
    hide it. Kept up to wall_extra m beyond max_range so walls at the edge of the range still cast one.
    The grid is the floor's bounding box + 1 m; with wall masks it gets wall_margin m more on every side, else
    the shadow behind a wall at the floor's edge falls off the grid (Warehouse_008: 38 cm left past one wall)."""
    has_wall = any("wall" in s for s in seg.values())
    grid = scene_grid(cams, {c: s["floor"] for c, s in seg.items()}, max_range, cm_per_px,
                      margin=1.0 + (wall_margin if has_wall else 0.0))
    has_obs = any("obstacle" in s for s in seg.values())
    obs_support: dict[str, np.ndarray] = {}
    keys = ("seen", "floor_votes", "obstacle_contact", "wall_contact", "wall_shadow") + (("occ_votes",) if has_obs else ())
    layers = {k: np.zeros((grid.h, grid.w), np.uint8) for k in keys}
    tex_sum = np.zeros((grid.h, grid.w, 3), np.float32)
    tex_n = np.zeros((grid.h, grid.w), np.float32)
    per_cam = {}
    for cid, s in seg.items():
        cam = cams[cid]
        valid = valid_region(cam, grid, max_range)
        floor = warp_to_map(s["floor"].astype(np.uint8), cam, grid, valid, nearest=True).astype(bool)
        layers["seen"] += valid
        layers["floor_votes"] += floor
        for k in ("obstacle_contact", "wall_contact"):
            if k in s:
                layers[k] += splat_points(s[k], cam, grid, valid)
        if "wall" in s:
            far = valid_region(cam, grid, max_range + wall_extra)
            layers["wall_shadow"] += warp_to_map(s["wall"].astype(np.uint8), cam, grid, far, nearest=True) > 0
        if "obstacle" in s:
            obs_support[cid] = hull_support(cam, s["obstacle"], grid, valid)
            layers["occ_votes"] += obs_support[cid]
        gray = None
        if cid in images:
            tex = warp_to_map(images[cid], cam, grid, valid, nearest=False)
            tex_sum[floor] += tex[floor]
            tex_n[floor] += 1
            gray = cv2.cvtColor(tex, cv2.COLOR_BGR2GRAY)
        per_cam[cid] = {"floor": floor, "gray": gray}
    if has_obs:
        occ, seen = layers["occ_votes"], layers["seen"]
        if hull_min_angle_deg > 0:
            ids = list(obs_support)
            multi = diverse_support([obs_support[c] for c in ids], [cams[c] for c in ids], grid, hull_min_angle_deg)
        else:
            multi = occ >= 2
        layers["hull"] = (multi & (layers["floor_votes"] <= hull_max_free)
                          & (occ >= np.ceil(0.6 * seen))).astype(np.uint8)
    texture = (tex_sum / np.maximum(tex_n, 1)[..., None]).astype(np.uint8)
    report = make_report(grid, per_cam)
    return grid, layers, {"texture": texture}, report


def make_report(grid: Grid, per_cam: dict) -> dict:
    m2 = (grid.cm_per_px / 100.0) ** 2
    rep = {"cm_per_px": grid.cm_per_px, "size_px": [grid.w, grid.h],
           "cameras": {c: {"floor_m2": round(float(v["floor"].sum() * m2), 1)} for c, v in per_cam.items()},
           "pairs": []}
    for a, b in combinations(sorted(per_cam), 2):
        both = per_cam[a]["floor"] & per_cam[b]["floor"]
        n = int(both.sum())
        if n * m2 < 1.0:  # less than 1 m^2 of shared floor
            continue
        pair = {"cams": [a, b], "overlap_m2": round(n * m2, 1)}
        ga, gb = per_cam[a]["gray"], per_cam[b]["gray"]
        if ga is not None and gb is not None:
            # edges, not raw intensity: the two cameras see the floor with different exposure
            shift, resp = residual_shift(ga, gb, both, grid.cm_per_px)
            pair["shift_cm"], pair["response"] = round(shift, 1), round(resp, 3)
        rep["pairs"].append(pair)
    return rep


def render_map(grid: Grid, layers: dict, cams: dict[str, Camera]) -> np.ndarray:
    img = np.full((grid.h, grid.w, 3), 25, np.uint8)
    img[layers["seen"] > 0] = (70, 70, 70)
    votes = layers["floor_votes"]
    if votes.max():
        g = (110 + 145 * np.clip(votes / max(2, votes.max()), 0, 1)).astype(np.uint8)
        img[votes > 0] = np.stack([np.zeros_like(g), g, np.zeros_like(g)], -1)[votes > 0]
    if "hull" in layers:
        img[layers["hull"] > 0] = (0, 140, 255)  # BGR orange
    img[layers["wall_contact"] > 0] = (255, 120, 0)
    img[layers["obstacle_contact"] > 0] = (0, 0, 255)
    return draw_cameras(img, grid, cams)


def draw_cameras(img: np.ndarray, grid: Grid, cams: dict[str, Camera]) -> np.ndarray:
    r = max(4, int(30 / grid.cm_per_px))
    for cid, cam in cams.items():
        c = grid.to_px(cam.centre[:2])[0]
        if not (0 <= c[0] < grid.w and 0 <= c[1] < grid.h):
            continue
        look = cam.Rt[2, :3]  # optical axis in world coordinates
        tip = grid.to_px(cam.centre[:2] + 1.5 * look[:2] / max(np.linalg.norm(look[:2]), 1e-6))[0]
        p, q = tuple(int(x) for x in c), tuple(int(x) for x in tip)
        cv2.arrowedLine(img, p, q, (0, 255, 255), max(2, r // 3), tipLength=0.3)
        cv2.circle(img, p, r, (0, 255, 255), -1)
        cv2.putText(img, cid.replace("Camera_", "C"), (p[0] + r, p[1] - r), cv2.FONT_HERSHEY_SIMPLEX,
                    max(0.6, r / 12), (255, 255, 255), max(1, r // 4))
    return img


def load_scene(seg_dir: Path, scene: str, raw_dir: Path) -> tuple[dict, dict]:
    """Step-2 npz files named <scene>_<Camera_XXXX>_bg_seg.npz, backgrounds data/raw/<scene>/<Camera_XXXX>_bg.png."""
    seg, images = {}, {}
    for f in sorted(seg_dir.glob(f"{scene}_Camera_*_seg.npz")):
        cid = re.search(r"(Camera_\d+)", f.name).group(1)
        z = np.load(f)
        seg[cid] = {k: z[k] for k in ("floor", "wall", "obstacle", "obstacle_contact", "wall_contact") if k in z.files}
        bg = raw_dir / scene / f"{cid}_bg.png"
        if bg.exists():
            images[cid] = cv2.imread(str(bg))
    return seg, images


def run(seg_dir: Path, calib: Path, out_dir: Path, raw_dir: Path, scene: str | None,
        max_range: float, cm_per_px: float, hull_max_free: int = 0, hull_min_angle_deg: float = 45.0) -> dict:
    scene = scene or calib.parent.name
    cams = load_calibration(calib)
    seg, images = load_scene(seg_dir, scene, raw_dir)
    missing = sorted(set(seg) - set(cams))
    if missing:
        print(f"no calibration for {missing}: skipped")
    seg = {c: s for c, s in seg.items() if c in cams}
    if not seg:
        raise SystemExit(f"no step-2 masks for {scene} in {seg_dir}")
    for c, s in seg.items():
        if (s["floor"].shape[1], s["floor"].shape[0]) != cams[c].size:
            raise SystemExit(f"{c}: mask size {s['floor'].shape[::-1]} != calibrated frame size {cams[c].size}")
    print(f"{scene}: {len(seg)} cameras with masks ({', '.join(seg)})")
    grid, layers, extra, report = build_bev(cams, seg, images, max_range, cm_per_px, hull_max_free=hull_max_free,
                                            hull_min_angle_deg=hull_min_angle_deg)
    out = out_dir / scene
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out / "bev.npz", **layers, x0=grid.x0, y1=grid.y1, cm_per_px=grid.cm_per_px)
    cv2.imwrite(str(out / "map.png"), render_map(grid, layers, {c: cams[c] for c in seg}))
    cv2.imwrite(str(out / "bev_texture.png"), draw_cameras(extra["texture"].copy(), grid, {c: cams[c] for c in seg}))
    report["scene"] = scene
    (out / "report.json").write_text(json.dumps(report, indent=1))
    print(f"map {grid.w}x{grid.h} px at {grid.cm_per_px:.1f} cm/px "
          f"({grid.w * grid.cm_per_px / 100:.1f} x {grid.h * grid.cm_per_px / 100:.1f} m)")
    if "hull" in layers:
        print(f"  hull {round(float(layers['hull'].sum()) * (grid.cm_per_px / 100) ** 2, 1)} m2")
    for c, v in report["cameras"].items():
        print(f"  {c}: floor {v['floor_m2']} m2")
    for p in report["pairs"]:
        print(f"  {p['cams'][0]} & {p['cams'][1]}: overlap {p['overlap_m2']} m2  shift {p.get('shift_cm', '-')} cm (response {p.get('response', '-')})")
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seg", type=Path, required=True, help="step-2 output dir (*_seg.npz)")
    p.add_argument("--calib", type=Path, required=True, help="the scene's calibration.json")
    p.add_argument("--scene", help="scene name prefix of the npz files (default: calib's folder name)")
    p.add_argument("--raw", type=Path, default=Path("data/raw"), help="dir with <scene>/Camera_XXXX_bg.png")
    p.add_argument("--out", type=Path, default=Path("data/output/bev"))
    p.add_argument("--max-range", type=float, default=25.0, help="ignore floor farther than this from a camera (m)")
    p.add_argument("--cm-per-px", type=float, default=1.0)
    p.add_argument("--hull-max-free", type=int, default=0,
                   help="hull cells may be seen as floor by at most this many cameras (1 may be needed on real data)")
    p.add_argument("--hull-min-angle", type=float, default=45.0,
                   help="hull cells need two supporting cameras whose bearings differ by this many degrees (0 = off)")
    a = p.parse_args()
    run(a.seg, a.calib, a.out, a.raw, a.scene, a.max_range, a.cm_per_px, a.hull_max_free, a.hull_min_angle)


if __name__ == "__main__":
    main()
