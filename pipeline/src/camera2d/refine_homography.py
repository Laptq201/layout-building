"""Step 3b: refine the floor homographies with image matching (FlexGlue) between camera pairs.

Calibration can be off (Warehouse_027 Camera_0003: ~0.5 m). Two cameras that see the same floor point must
project it to the same world (X, Y). So:
  1. match every camera pair's people-free backgrounds with FlexGlue (ALIKED keypoints),
     keep matches whose BOTH ends lie on the step-2 floor mask (eroded: no wall bases / rack feet, Z > 0);
  2. send both ends to the floor with the current calibration -> pairs of world points (Xa, Xb);
  3. per pair, RANSAC a similarity Xa ~ Xb (0.3 m) to drop wrong matches;
  4. jointly solve one small floor correction C_c per camera (world -> world: similarity or full homography)
     minimising |C_a(Xa) - C_b(Xb)| (Huber) + a prior keeping every C_c near identity (fixes the gauge:
     the map does not drift away from the calibrated frame).
The refined floor homography is image -> floor = C_c . G_c^-1. It is written as calibration_refined.json:
`cameraMatrix` columns 0, 1, 3 (the floor plane) replaced, so homography.py uses it unchanged.
Only the floor plane is corrected; the Z column is left as it was.

Usage (Colab GPU):
    pip install git+https://github.com/cvg/LightGlue.git git+https://github.com/cvg/FlexGlue.git
    python -m camera2d.refine_homography --calib data/hf/.../Warehouse_027/calibration.json \
        --seg data/output/seg_gsam2_v4 --out data/output/refine
Report: per pair, median floor disagreement of the matched points before / after (metres).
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


# ---------------------------------------------------------------- matching (needs GPU + flexglue)

class FlexGlueMatcher:
    def __init__(self, max_keypoints: int = 4096, resize: int = 640, device: str | None = None):
        import torch
        from flexglue import FlexGlue
        from lightglue import ALIKED

        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.detector = ALIKED(origin="corner", max_num_keypoints=max_keypoints).eval().to(self.device)
        self.matcher = FlexGlue(describe_resize=(resize, resize)).eval().to(self.device)

    def _tensor(self, bgr: np.ndarray):
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        return self.torch.from_numpy(rgb).permute(2, 0, 1).float().div(255).to(self.device)

    def __call__(self, img0: np.ndarray, img1: np.ndarray) -> dict:
        from flexglue.utils import pack_matches, rbd

        torch = self.torch
        with torch.inference_mode():
            i0, i1 = self._tensor(img0), self._tensor(img1)
            in0, in1 = {"image": i0[None]}, {"image": i1[None]}
            in0.update(self.detector.extract(i0))
            in1.update(self.detector.extract(i1))
            out = self.matcher.match(in0, in1)
            covis = float(out["covisibility_score"].reshape(-1)[0]) if "covisibility_score" in out else float("nan")
            m = rbd(pack_matches(out))
            mm = m["matches"]
            p0 = m["keypoints0"][mm[..., 0]].cpu().numpy()
            p1 = m["keypoints1"][mm[..., 1]].cpu().numpy()
            sc = m["scores"].cpu().numpy() if "scores" in m else np.ones(len(p0))
        return {"p0": p0, "p1": p1, "scores": sc, "covisibility": covis}


# ---------------------------------------------------------------- geometry

def apply_h(H: np.ndarray, xy: np.ndarray) -> np.ndarray:
    h = np.c_[xy, np.ones(len(xy))] @ H.T
    return h[:, :2] / h[:, 2:3]


def on_mask(mask: np.ndarray, pts: np.ndarray) -> np.ndarray:
    p = np.round(pts).astype(int)
    h, w = mask.shape
    ok = (p[:, 0] >= 0) & (p[:, 0] < w) & (p[:, 1] >= 0) & (p[:, 1] < h)
    out = np.zeros(len(p), bool)
    out[ok] = mask[p[ok, 1], p[ok, 0]]
    return out


def floor_pairs(cam_a: Camera, cam_b: Camera, p_a: np.ndarray, p_b: np.ndarray,
                floor_a: np.ndarray, floor_b: np.ndarray, erode_px: int = 15,
                ransac_m: float = 0.3, max_range: float = 25.0) -> tuple[np.ndarray, np.ndarray, dict]:
    """Image matches -> world point pairs (Xa, Xb) on the floor, outliers removed."""
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * erode_px + 1, 2 * erode_px + 1))
    fa = cv2.erode(floor_a.astype(np.uint8), k).astype(bool)
    fb = cv2.erode(floor_b.astype(np.uint8), k).astype(bool)
    keep = on_mask(fa, p_a) & on_mask(fb, p_b)
    xa, oka = cam_a.image_to_floor(p_a[keep])
    xb, okb = cam_b.image_to_floor(p_b[keep])
    ok = oka & okb
    ok &= np.linalg.norm(xa - cam_a.centre[:2], axis=1) <= max_range
    ok &= np.linalg.norm(xb - cam_b.centre[:2], axis=1) <= max_range
    xa, xb = xa[ok], xb[ok]
    info = {"matches": int(len(p_a)), "on_floor": int(len(xa)), "inliers": 0}
    if len(xa) < 6:
        return np.zeros((0, 2)), np.zeros((0, 2)), info
    _, inl = cv2.estimateAffinePartial2D(xb, xa, method=cv2.RANSAC, ransacReprojThreshold=ransac_m,
                                         maxIters=5000, confidence=0.999)
    inl = inl.ravel().astype(bool) if inl is not None else np.zeros(len(xa), bool)
    info["inliers"] = int(inl.sum())
    return xa[inl], xb[inl], info


# ---------------------------------------------------------------- joint correction

# parameters per camera: tx, ty (m), rotation (rad) | log-scale, x/y stretch, shear, perspective g, h (per 10 m).
# The first three get the sparse (group-L1) prior; the rest a stiff L2 prior: a change common to all cameras
# (e.g. shrinking every floor to a point, where they all agree) is invisible to the matches.
N_PARAMS = {"translation": 2, "rigid": 3, "similarity": 4, "homography": 8}


def correction(p: np.ndarray, model: str, centre: np.ndarray) -> np.ndarray:
    """Parameter vector -> 3x3 world->world correction, rotating / scaling about the camera's floor centre
    `centre` (where it looks), not about the world origin."""
    q = np.zeros(8)
    q[:len(p)] = p
    tx, ty, th, ls, st, sh, g, h = q
    s = np.exp(ls)
    Rs = s * np.array([[np.cos(th), -np.sin(th)], [np.sin(th), np.cos(th)]])
    Rs = Rs @ np.array([[np.exp(st), sh], [0.0, np.exp(-st)]])
    A = np.array([[Rs[0, 0], Rs[0, 1], tx], [Rs[1, 0], Rs[1, 1], ty], [g * 0.1, h * 0.1, 1.0]])
    T = np.array([[1, 0, centre[0]], [0, 1, centre[1]], [0, 0, 1.0]])
    return T @ A @ np.linalg.inv(T)


def solve_corrections(pairs: list[tuple[str, str, np.ndarray, np.ndarray]], cams: list[str],
                      centres: dict[str, np.ndarray], model: str = "rigid", prior: float = 1.0,
                      huber_m: float = 0.1, sparse_delta: float = 0.005, lever_m: float = 5.0,
                      stiff: float = 2.0, gauge: float = 1e4, iters: int = 60) -> dict[str, np.ndarray]:
    """Gauss-Newton with reweighting (IRLS).
    Data residuals: C_a(Xa) - C_b(Xb) for every matched pair (metres, Huber weights).
    Prior per camera: (tx, ty, lever * rotation) as a group-L1 (IRLS weight delta / max(|g|, delta)): matches
    only fix the cameras relative to each other, an L2 prior would spread one bad camera's error over all of
    them, while L1 prefers moving as few cameras as possible. Scale / stretch / perspective: a small L2 prior per
    camera, and their sums over all cameras are held at 0 (a common shrink / warp is invisible to the matches
    and would otherwise collapse every floor toward one point): the cameras' average keeps the calibrated metric."""
    n = N_PARAMS[model]
    idx = {c: i for i, c in enumerate(cams)}
    x = np.zeros(n * len(cams))
    soft = min(n, 3)

    def residuals(x):
        r = []
        for a, b, xa, xb in pairs:
            Ca = correction(x[idx[a] * n:(idx[a] + 1) * n], model, centres[a])
            Cb = correction(x[idx[b] * n:(idx[b] + 1) * n], model, centres[b])
            r.append((apply_h(Ca, xa) - apply_h(Cb, xb)).ravel())
        data = np.concatenate(r) if r else np.zeros(0)
        X = x.reshape(len(cams), n)
        g = X[:, :soft] * np.r_[1.0, 1.0, lever_m][:soft]
        pri = [prior * g.ravel()]
        if n > 3:   # non-rigid part: small per-camera L2 + hard gauge (sums over cameras = 0, no common shrink)
            pri += [stiff * X[:, 3:].ravel(), gauge * X[:, 3:].sum(axis=0)]
        return np.r_[data, np.concatenate(pri)], len(data)

    for _ in range(iters):
        r, nd = residuals(x)
        J = np.zeros((len(r), len(x)))
        eps = 1e-6
        for j in range(len(x)):
            xp = x.copy()
            xp[j] += eps
            J[:, j] = (residuals(xp)[0] - r) / eps
        w = np.ones(len(r))
        if nd:                                       # Huber on each matched point (x and y together)
            e = np.linalg.norm(r[:nd].reshape(-1, 2), axis=1)
            w[:nd] = np.repeat(np.where(e <= huber_m, 1.0, huber_m / np.maximum(e, 1e-12)), 2)
        g = r[nd:nd + soft * len(cams)].reshape(len(cams), soft) / max(prior, 1e-12)
        w[nd:nd + soft * len(cams)] = np.repeat(sparse_delta / np.maximum(np.linalg.norm(g, axis=1), sparse_delta),
                                                 soft)
        Jw = J * w[:, None]
        step = np.linalg.lstsq(Jw.T @ J + 1e-9 * np.eye(len(x)), -(Jw.T @ r), rcond=None)[0]
        x += step
        if np.abs(step).max() < 1e-8:
            break
    C = {c: correction(x[idx[c] * n:(idx[c] + 1) * n], model, centres[c]) for c in cams}
    if model == "homography" and pairs:
        C = remove_common_warp(C, pairs)
    return C


def remove_common_warp(C: dict[str, np.ndarray], pairs) -> dict[str, np.ndarray]:
    """A warp applied to every camera at once leaves the matches as they are, so the solve can drift with it.
    Fit that common homography S (least squares, corrected -> calibrated positions of all matched points) and
    take it out: the cameras keep agreeing with each other, and on average stay where the calibration put them."""
    src = np.concatenate([apply_h(C[a], xa) for a, _, xa, _ in pairs] + [apply_h(C[b], xb) for _, b, _, xb in pairs])
    dst = np.concatenate([xa for _, _, xa, _ in pairs] + [xb for _, _, _, xb in pairs])
    S, _ = cv2.findHomography(src.astype(np.float64), dst.astype(np.float64), 0)
    if S is None:
        return C
    out = {}
    for c, H in C.items():
        H2 = S @ H
        out[c] = H2 / H2[2, 2]
    return out


def disagreement(pairs, C=None) -> dict:
    out = {}
    for a, b, xa, xb in pairs:
        if C is not None:
            xa, xb = apply_h(C[a], xa), apply_h(C[b], xb)
        e = np.linalg.norm(xa - xb, axis=1)
        out[f"{a}&{b}"] = round(float(np.median(e)), 3) if len(e) else None
    return out


def refined_calibration(calib_path: Path, C: dict[str, np.ndarray], cams: dict[str, Camera]) -> dict:
    """calibration.json with each corrected camera's floor columns replaced: G' = G . C^-1."""
    data = json.loads(Path(calib_path).read_text())
    sensors = data["sensors"] if isinstance(data, dict) else data
    for s in sensors:
        cid = s.get("id")
        if cid not in C:
            continue
        P = cams[cid].P.copy()
        G2 = P[:, [0, 1, 3]] @ np.linalg.inv(C[cid])   # C ~ identity (last row ~ 0 0 1): same scale, so the
        P[:, 0], P[:, 1], P[:, 3] = G2[:, 0], G2[:, 1], G2[:, 2]   # depth signs of floor points are kept
        s["cameraMatrix"] = P.tolist()
        s["floorCorrection"] = np.round(C[cid], 8).tolist()
    return data


# ---------------------------------------------------------------- CLI

def load_inputs(seg_dir: Path, raw_dir: Path, scene: str) -> tuple[dict, dict]:
    floors, imgs = {}, {}
    for f in sorted(seg_dir.glob(f"{scene}_Camera_*_seg.npz")):
        cid = re.search(r"(Camera_\d+)", f.name).group(1)
        bg = raw_dir / scene / f"{cid}_bg.png"
        if bg.exists():
            floors[cid] = np.load(f)["floor"]
            imgs[cid] = cv2.imread(str(bg))
    return floors, imgs


def match_scene(cams: dict, floors: dict, imgs: dict, ids: list[str], out: Path) -> list[dict]:
    """FlexGlue on every camera pair; the floor matches (pixels) are saved to out/matches.npz for re-solving."""
    print(f"matching {len(ids) * (len(ids) - 1) // 2} pairs with FlexGlue")
    matcher = FlexGlueMatcher()
    saved, infos = {}, []
    for a, b in combinations(ids, 2):
        m = matcher(imgs[a], imgs[b])
        saved[f"{a}&{b}"] = np.c_[m["p0"], m["p1"]].astype(np.float32)
        infos.append({"cams": [a, b], "covisibility": round(m["covisibility"], 3)})
    np.savez_compressed(out / "matches.npz", **saved)
    (out / "matches_info.json").write_text(json.dumps(infos))
    return infos


def run(calib: Path, seg_dir: Path, raw_dir: Path, out_dir: Path, scene: str | None, model: str,
        prior: float = 1.0, stiff: float = 2.0, min_inliers: int = 15, min_covis: float = 0.0,
        rematch: bool = False) -> dict:
    scene = scene or calib.parent.name
    cams = load_calibration(calib)
    floors, imgs = load_inputs(seg_dir, raw_dir, scene)
    ids = [c for c in floors if c in cams]
    out = out_dir / scene
    out.mkdir(parents=True, exist_ok=True)
    print(f"{scene}: {len(ids)} cameras, model {model}")
    if rematch or not (out / "matches.npz").exists():
        match_scene(cams, floors, imgs, ids, out)
    else:
        print(f"reusing {out / 'matches.npz'} (--rematch to match again)")
    saved = np.load(out / "matches.npz")
    covis = {f"{i['cams'][0]}&{i['cams'][1]}": i["covisibility"]
             for i in json.loads((out / "matches_info.json").read_text())}
    pairs, rep_pairs = [], []
    for a, b in combinations(ids, 2):
        k = f"{a}&{b}"
        if k not in saved:
            continue
        mm = saved[k].astype(float)
        xa, xb, info = floor_pairs(cams[a], cams[b], mm[:, :2], mm[:, 2:], floors[a], floors[b])
        info.update({"cams": [a, b], "covisibility": covis.get(k)})
        used = info["inliers"] >= min_inliers and not ((covis.get(k) or 1.0) < min_covis)
        info["used"] = bool(used)
        if used:
            pairs.append((a, b, xa, xb))
        rep_pairs.append(info)
        print(f"  {a} & {b}: covis {info['covisibility']}  matches {info['matches']}  on floor {info['on_floor']}"
              f"  inliers {info['inliers']}{'' if used else '  (not used)'}")
    linked = sorted({c for a, b, *_ in pairs for c in (a, b)})
    centres = {}
    for c in linked:
        h, w = floors[c].shape
        xy, ok = cams[c].image_to_floor(np.array([[w / 2, h * 0.75]]))
        centres[c] = xy[0] if ok[0] else cams[c].centre[:2]
    before = disagreement(pairs)
    C = solve_corrections(pairs, linked, centres, model=model, prior=prior, stiff=stiff) if pairs else {}
    after = disagreement(pairs, C)
    for p in rep_pairs:
        k = f"{p['cams'][0]}&{p['cams'][1]}"
        if k in before:
            p["median_err_m_before"], p["median_err_m_after"] = before[k], after[k]
    shifts = {}
    for c, H in C.items():
        h, w = floors[c].shape
        v, u = np.nonzero(floors[c][::20, ::20])
        xy, ok = cams[c].image_to_floor(np.c_[u * 20, v * 20])
        xy = xy[ok & (np.linalg.norm(xy - cams[c].centre[:2], axis=1) < 25)]
        d = np.linalg.norm(apply_h(H, xy) - xy, axis=1) if len(xy) else np.zeros(1)
        shifts[c] = {"median_move_m": round(float(np.median(d)), 3), "max_move_m": round(float(d.max()), 3)}
    (out / "calibration_refined.json").write_text(json.dumps(refined_calibration(calib, C, cams), indent=1))
    report = {"scene": scene, "model": model, "prior": prior, "stiff": stiff, "pairs": rep_pairs, "camera_moves": shifts,
              "not_linked": sorted(set(ids) - set(linked))}
    (out / "refine_report.json").write_text(json.dumps(report, indent=1))
    print("median floor disagreement of matched points, before -> after (m):")
    for k in before:
        print(f"  {k}: {before[k]} -> {after[k]}")
    print("how far each camera's floor moved (median / max, m):")
    for c, s in shifts.items():
        print(f"  {c}: {s['median_move_m']} / {s['max_move_m']}")
    if report["not_linked"]:
        print(f"not linked to any other camera (left as calibrated): {report['not_linked']}")
    print(f"wrote {out / 'calibration_refined.json'}")
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--calib", type=Path, required=True)
    p.add_argument("--seg", type=Path, required=True, help="step-2 output dir (*_seg.npz with floor masks)")
    p.add_argument("--raw", type=Path, default=Path("data/raw"))
    p.add_argument("--out", type=Path, default=Path("data/output/refine"))
    p.add_argument("--scene")
    p.add_argument("--model", choices=sorted(N_PARAMS), default="rigid")
    p.add_argument("--prior", type=float, default=1.0, help="weight keeping corrections near the calibration")
    p.add_argument("--stiff", type=float, default=2.0, help="L2 weight on scale / stretch / perspective")
    p.add_argument("--rematch", action="store_true", help="run FlexGlue again even if matches.npz exists")
    p.add_argument("--min-inliers", type=int, default=15)
    p.add_argument("--min-covis", type=float, default=0.0, help="skip pairs FlexGlue thinks are not covisible")
    a = p.parse_args()
    run(a.calib, a.seg, a.raw, a.out, a.scene, a.model, a.prior, a.stiff, a.min_inliers, a.min_covis, a.rematch)


if __name__ == "__main__":
    main()
