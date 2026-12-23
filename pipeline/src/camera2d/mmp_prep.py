"""MMPTrack adapter: read one scene from the MMPTracking zip (Drive) and write the pipeline's input folders.

For a scene such as retail_0 it writes
  data/hf/MMPTrack/<split>/<scene>/calibration.json   NVIDIA-style calibration in metres (load_calibration reads it)
  data/hf/MMPTrack/<split>/<scene>/ground_truth.json  person floor positions (world metres) from the topdown labels
  data/hf/MMPTrack/<split>/<scene>/mmp_check.json     convention scores, fit residuals, radial spread diagnostics
  data/raw/<scene>/Camera_000<k>_bg.png, Camera_000<k>_frame.png

The calibration convention (how Rotation/Translation map to world->camera) is detected from the labels, not assumed:
the multi-view spread of back-projected person feet is lowest for the right one. Nothing is downloaded.

Usage:
    python -m camera2d.mmp_prep --zip MMPTracking_validation.zip --scene retail_0 [--frames 80] [--out-root data]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import tempfile
import zipfile
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

import cv2
import numpy as np

from camera2d.calibration import Camera
from camera2d.data_prep import median_background

CAL_MIN_FRAMES = 200     # frames sampled for convention detection and the topdown fit
PAD = 10                 # px added around label boxes before the background median
SPREAD_OK_M = 0.5        # best median spread above this -> calibration_ok false
FIT_OK_M = 0.4           # topdown fit median residual above this -> topdown_ok false
FIT_INLIER_M = 0.3       # RANSAC inlier threshold (world metres)
BOX_SCALE = [0.5, 0.5, 1.7]
RADIAL_BINS = [(0.0, 0.4), (0.4, 0.7), (0.7, 1.0)]   # normalised radius of the box bottom-centre
CONVENTIONS = {
    1: "x_c = R X + T",
    2: "x_c = R (X - T)",
    3: "x_c = R^T (X - T)",
    4: "x_c = R^T X + T",
}

_IMG_RE = re.compile(r"rgb_(\d+)_(\d+)\.jpg$")    # frame, cam
_LAB_RE = re.compile(r"rgb_(\d+)_(\d+)\.json$")   # frame, cam
_TOP_RE = re.compile(r"topdown_(\d+)\.csv$")      # frame


# ---------------------------------------------------------------- zip access

class _Source:
    """Outer dataset zip. Inner zips are read in place when STORED, otherwise extracted to a temp dir."""

    def __init__(self, path: Path, tmp_root: Path):
        self.outer = zipfile.ZipFile(path)
        tmp_root.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="mmp_", dir=tmp_root))
        self._stack = ExitStack()

    def inner(self, member: str) -> zipfile.ZipFile:
        if self.outer.getinfo(member).compress_type == zipfile.ZIP_STORED:
            z = zipfile.ZipFile(self._stack.enter_context(self.outer.open(member)))
        else:
            z = zipfile.ZipFile(self.outer.extract(member, self.tmp))
        self._stack.callback(z.close)
        return z

    def close(self) -> None:
        self._stack.close()
        self.outer.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


def _locate(names: list[str], scene: str, session: str | None = None) -> tuple[str, dict[str, str]]:
    """Find the scene's member zips and calibration file; the split is the first path part.

    With session, only members in that session folder (e.g. 63am) are accepted."""
    env = scene.rsplit("_", 1)[0]
    ses = re.escape(session) if session else "[^/]+"
    pats = {
        "images": rf"([^/]+)/images/{ses}/{re.escape(scene)}\.zip",
        "labels": rf"([^/]+)/labels/{ses}/{re.escape(scene)}\.zip",
        "topdown": rf"([^/]+)/topdown_labels/{ses}/{re.escape(scene)}\.zip",
        "calib": rf"([^/]+)/calibrations/(?:[^/]+/)*{re.escape(env)}/calibrations\.json",
    }
    found = {}
    for key, pat in pats.items():
        hits = [m for n in names if (m := re.fullmatch(pat, n))]
        if key == "calib" and len(hits) > 1 and session:   # prefer the session's own calibration
            hits = [m for m in hits if f"/{session}/" in m.group(0)]
        if len(hits) != 1:
            raise FileNotFoundError(f"{key}: expected one member for scene {scene}, found {len(hits)}")
        found[key] = (hits[0].group(1), hits[0].group(0))
    splits = {s for s, _ in found.values()}
    if len(splits) != 1:
        raise ValueError(f"members of {scene} are in different splits: {sorted(splits)}")
    return splits.pop(), {k: n for k, (_, n) in found.items()}


def _index(z: zipfile.ZipFile, rx: re.Pattern) -> dict[tuple[int, int], str]:
    """(cam, frame) -> member name for rgb_<frame>_<cam> files."""
    out = {}
    for n in z.namelist():
        m = rx.search(n)
        if m:
            out[(int(m.group(2)), int(m.group(1)))] = n
    return out


def _index_topdown(z: zipfile.ZipFile) -> dict[int, str]:
    out = {}
    for n in z.namelist():
        m = _TOP_RE.search(n)
        if m:
            out[int(m.group(1))] = n
    return out


def _read_topdown_file(text: str) -> list[tuple[int, float, float]]:
    rows = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            rows.append((int(float(parts[0])), float(parts[1]), float(parts[2])))
        except ValueError:      # header or junk line
            continue
    return rows


def _read_image(z: zipfile.ZipFile, name: str) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(z.read(name), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"cannot decode {name}")
    return img


def _boxes(z: zipfile.ZipFile, labels: dict, cam: int, frame: int) -> dict:
    if (cam, frame) not in labels:
        return {}
    return json.loads(z.read(labels[(cam, frame)]))


def _sample(items: list, n: int) -> list:
    """n evenly spaced items (all of them if there are fewer)."""
    if len(items) <= n:
        return list(items)
    idx = np.linspace(0, len(items) - 1, n).round().astype(int)
    return [items[i] for i in idx]


def _box_mask(boxes, shape: tuple[int, int], pad: int = PAD) -> np.ndarray:
    h, w = shape
    m = np.zeros((h, w), bool)
    for x1, y1, x2, y2 in boxes:
        m[max(0, int(y1) - pad):min(h, int(y2) + pad + 1), max(0, int(x1) - pad):min(w, int(x2) + pad + 1)] = True
    return m


# ---------------------------------------------------------------- calibration

def _read_calibration(data: dict) -> dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """CameraId -> (K, R, T in metres) as stored in MMPTrack calibrations.json (T given in mm)."""
    out = {}
    for c in data["Cameras"]:
        ip, ep = c["IntrinsicParameters"], c["ExtrinsicParameters"]
        K = np.array([[ip["Fx"], 0, ip["Cx"]], [0, ip["Fy"], ip["Cy"]], [0, 0, 1]], float)
        R = np.array(ep["Rotation"], float).reshape(3, 3)
        T = np.array(ep["Translation"], float) / 1000.0
        out[int(c["CameraId"])] = (K, R, T)
    return out


def candidate_extrinsic(R: np.ndarray, T: np.ndarray, conv: int) -> tuple[np.ndarray, np.ndarray]:
    """File (R, T) -> world->camera (R_wc, t_wc) for one of the four candidate conventions."""
    if conv == 1:
        return R, T
    if conv == 2:
        return R, -R @ T
    if conv == 3:
        return R.T, -R.T @ T
    return R.T, T


def _cameras(calib: dict, sizes: dict[int, tuple[int, int]], conv: int, flip: bool) -> dict[int, Camera]:
    F = np.diag([1.0, 1.0, -1.0])
    out = {}
    for cam, (K, R, T) in calib.items():
        if cam not in sizes:
            continue
        R_wc, t = candidate_extrinsic(R, T, conv)
        if flip:                      # world z negated: R_wc F (floor points are unchanged)
            R_wc = R_wc @ F
        Rt = np.c_[R_wc, t]
        out[cam] = Camera(id=f"Camera_{cam:04d}", K=K, Rt=Rt, P=K @ Rt, size=sizes[cam])
    return out


def passes_filter(cam: Camera) -> bool:
    """Camera centre above the floor, and the image-centre ray goes down (hits Z = 0 in front)."""
    if cam.centre[2] <= 0.5:
        return False
    W, H = cam.size
    ray = cam.Rt[:, :3].T @ np.linalg.inv(cam.K) @ np.array([W / 2, H / 2, 1.0])
    return bool(ray[2] < 0)


def _project_groups(cams: dict[int, Camera], groups: list[list[tuple[int, np.ndarray]]]) -> list[list[tuple]]:
    """Per group: (cam, bottom-centre pixel, floor point) for every ray that hits the floor in front of the camera."""
    by_cam: dict[int, list[tuple[int, np.ndarray]]] = {}
    for g, members in enumerate(groups):
        for cid, uv in members:
            by_cam.setdefault(cid, []).append((g, uv))
    out: list[list[tuple]] = [[] for _ in groups]
    with np.errstate(all="ignore"):
        for cid, items in by_cam.items():
            xy, ok = cams[cid].image_to_floor(np.array([uv for _, uv in items], float))
            ok = ok & np.isfinite(xy).all(axis=1)
            for (g, uv), p, good in zip(items, xy, ok):
                if good:
                    out[g].append((cid, uv, p))
    return out


def _group_medians(projs: list[list[tuple]]) -> list[np.ndarray | None]:
    """Multi-view median floor point per group, None if fewer than 2 cameras give a valid ray."""
    return [np.median(np.array([p for _, _, p in pr]), axis=0) if len(pr) >= 2 else None for pr in projs]


def spread_score(cams: dict[int, Camera], groups) -> float:
    """Median distance of each camera's floor projection to its group's multi-view median (metres)."""
    projs = _project_groups(cams, groups)
    d = []
    for pr, med in zip(projs, _group_medians(projs)):
        if med is not None:
            d += [float(np.linalg.norm(p - med)) for _, _, p in pr]
    return float(np.median(d)) if d else float("inf")


def radial_diagnostics(cams: dict[int, Camera], groups) -> dict:
    """Diagnostic only: multi-view spread binned by the bottom-centre's normalised radius from the principal point."""
    projs = _project_groups(cams, groups)
    rows = []   # (cam, r, spread)
    for pr, med in zip(projs, _group_medians(projs)):
        if med is None:
            continue
        for cid, uv, p in pr:
            cam = cams[cid]
            half = float(np.hypot(cam.size[0] / 2, cam.size[1] / 2))
            r = float(np.hypot(uv[0] - cam.K[0, 2], uv[1] - cam.K[1, 2])) / half
            rows.append((cid, r, float(np.linalg.norm(p - med))))

    def summarise(sel) -> dict:
        out = {}
        for i, (lo, hi) in enumerate(RADIAL_BINS):
            last = i == len(RADIAL_BINS) - 1
            d = [s for _, r, s in sel if r >= lo and (r < hi or (last and r <= hi))]
            out[f"{lo}-{hi}"] = {"median_spread_m": float(np.median(d)) if d else None, "count": len(d)}
        out["outside_unit_radius"] = sum(1 for _, r, _ in sel if r > 1.0)
        return out

    return {"bins": [f"{lo}-{hi}" for lo, hi in RADIAL_BINS], "overall": summarise(rows),
            "per_camera": {f"Camera_{c:04d}": summarise([x for x in rows if x[0] == c])
                           for c in sorted({x[0] for x in rows})}}


def choose_convention(calib, sizes, groups) -> tuple[dict, list[dict], bool]:
    """Score the four conventions (plain first, Z-flipped only if none passes the filter).

    Returns (chosen record, all records, whether the chosen one passes the filter)."""
    records: list[dict] = []

    def run(flip: bool) -> list[dict]:
        recs = []
        for conv in (1, 2, 3, 4):
            cams = _cameras(calib, sizes, conv, flip)
            s = spread_score(cams, groups)
            recs.append({"convention": conv, "formula": CONVENTIONS[conv], "flip_z": flip,
                         "passes_filter": all(passes_filter(c) for c in cams.values()),
                         "score_m": s if math.isfinite(s) else None})
        return recs

    plain = run(False)
    records += plain
    pool = [r for r in plain if r["passes_filter"]]
    if not pool:
        flipped = run(True)
        records += flipped
        pool = [r for r in flipped if r["passes_filter"]]
    passed = bool(pool)
    if not pool:
        pool = plain   # nothing passes: still report the best spread, flagged as not ok

    def key(r):
        return r["score_m"] if r["score_m"] is not None else math.inf

    return min(pool, key=key), records, passed


# ---------------------------------------------------------------- topdown -> world

def _lstsq_sim(zp: np.ndarray, w: np.ndarray) -> tuple[complex, complex]:
    """Least squares for w = a * zp + b (complex a, b)."""
    n = len(zp)
    A = np.zeros((2 * n, 4))
    y = np.zeros(2 * n)
    A[0::2] = np.c_[zp.real, -zp.imag, np.ones(n), np.zeros(n)]
    A[1::2] = np.c_[zp.imag, zp.real, np.zeros(n), np.ones(n)]
    y[0::2], y[1::2] = w.real, w.imag
    s = np.linalg.lstsq(A, y, rcond=None)[0]
    return complex(s[0], s[1]), complex(s[2], s[3])


def _ransac_sim(zp: np.ndarray, w: np.ndarray, rng: np.random.Generator, thr: float, iters: int):
    n = len(zp)
    best, best_cnt = None, -1
    for _ in range(iters):
        i, j = rng.choice(n, 2, replace=False)
        dz = zp[i] - zp[j]
        if abs(dz) < 1e-9:
            continue
        a = (w[i] - w[j]) / dz
        b = w[i] - a * zp[i]
        inl = np.abs(w - (a * zp + b)) < thr
        if inl.sum() > best_cnt:
            best, best_cnt = inl, int(inl.sum())
    if best is None or best_cnt < 2:
        return None
    return _lstsq_sim(zp[best], w[best])


def fit_topdown(src: np.ndarray, dst: np.ndarray, rng: np.random.Generator,
                thr: float = FIT_INLIER_M, iters: int = 500) -> dict | None:
    """Similarity topdown (x, y) -> world (m), with or without reflection; keeps the lower median residual."""
    z = src[:, 0] + 1j * src[:, 1]
    w = dst[:, 0] + 1j * dst[:, 1]
    best = None
    for reflect in (False, True):
        zp = np.conj(z) if reflect else z
        fit = _ransac_sim(zp, w, rng, thr, iters)
        if fit is None:
            continue
        a, b = fit
        res = np.abs(w - (a * zp + b))
        cand = {"a": a, "b": b, "reflection": reflect, "residuals": res, "median": float(np.median(res)),
                "inliers": int((res < thr).sum()), "pairs": len(z)}
        if best is None or cand["median"] < best["median"]:
            best = cand
    return best


# ---------------------------------------------------------------- build

def build(zip_path, scene: str, frames: int = 80, out_root=Path("data"),
          tmp=Path("/content/mmp_tmp"), session: str | None = None, name: str | None = None) -> dict:
    """Process one scene; returns the mmp_check dict (also written to mmp_check.json)."""
    src = _Source(Path(zip_path), Path(tmp))
    try:
        return _build(src, scene, frames, Path(out_root), session, name)
    finally:
        src.close()


def _build(src: _Source, scene: str, frames: int, out_root: Path,
           session: str | None = None, name: str | None = None) -> dict:
    sid = name or (scene if session is None else f"{scene}_{session}")   # output scene id
    split, names = _locate(src.outer.namelist(), scene, session)
    calib = _read_calibration(json.loads(src.outer.read(names["calib"])))
    z_img = src.inner(names["images"])
    z_lab = src.inner(names["labels"])
    z_top = src.inner(names["topdown"])
    images = _index(z_img, _IMG_RE)
    labels = _index(z_lab, _LAB_RE)
    top_names = _index_topdown(z_top)
    cams_ids = sorted({c for c, _ in images} & set(calib))
    if not cams_ids:
        raise ValueError(f"{scene}: no camera has both images and calibration")

    # A. backgrounds (also image sizes)
    raw = out_root / "raw" / sid
    raw.mkdir(parents=True, exist_ok=True)
    sizes: dict[int, tuple[int, int]] = {}
    bg_frames: dict[int, list[int]] = {}
    bg_always: dict[str, int] = {}   # pixels masked in every sampled frame: they keep the plain median
    for cam in cams_ids:
        cam_frames = sorted(f for c, f in images if c == cam)
        chosen = _sample(cam_frames, frames)
        imgs, masks = [], []
        for f in chosen:
            img = _read_image(z_img, images[(cam, f)])
            masks.append(_box_mask(_boxes(z_lab, labels, cam, f).values(), img.shape[:2]))
            imgs.append(img)
        sizes[cam] = (imgs[0].shape[1], imgs[0].shape[0])
        bg_always[f"Camera_{cam:04d}"] = int(np.logical_and.reduce(masks).sum())
        cv2.imwrite(str(raw / f"Camera_{cam:04d}_bg.png"), median_background(imgs, masks))
        cv2.imwrite(str(raw / f"Camera_{cam:04d}_frame.png"), imgs[len(imgs) // 2])
        bg_frames[cam] = chosen

    # B. multi-view groups for convention detection
    count = Counter(f for c, f in labels if c in sizes)
    pool = sorted(f for f, n in count.items() if n >= 2)
    if not pool:
        raise ValueError(f"{scene}: no frame with labels from two cameras")
    cal_frames = _sample(pool, max(CAL_MIN_FRAMES, frames))
    groups: list[list[tuple[int, np.ndarray]]] = []
    keys: list[tuple[int, int]] = []
    for f in cal_frames:
        per_id: dict[int, list[tuple[int, np.ndarray]]] = {}
        for cam in cams_ids:
            W, H = sizes[cam]
            for pid, (x1, y1, x2, y2) in _boxes(z_lab, labels, cam, f).items():
                if not (y2 <= H - 3 and x1 >= 2 and x2 <= W - 3):
                    continue
                per_id.setdefault(int(pid), []).append((cam, np.array([(x1 + x2) / 2, y2], float)))
        for pid, members in per_id.items():
            if len({c for c, _ in members}) >= 2:
                groups.append(members)
                keys.append((f, pid))
    if not groups:
        raise ValueError(f"{scene}: no person seen by two cameras")

    best, records, filter_ok = choose_convention(calib, sizes, groups)
    cams_cal = _cameras(calib, sizes, best["convention"], best["flip_z"])
    score = best["score_m"]
    calibration_ok = filter_ok and score is not None and score <= SPREAD_OK_M
    if not calibration_ok:
        print(f"WARNING {scene}: calibration NOT ok (best spread {score}, filter passed: {filter_ok})")
    radial = radial_diagnostics(cams_cal, groups)
    radial["convention"] = best["convention"]
    radial["flip_z"] = best["flip_z"]

    # C. topdown -> world
    top = {f: _read_topdown_file(z_top.read(top_names[f]).decode()) for f in sorted(top_names)}
    meds = _group_medians(_project_groups(cams_cal, groups))
    src_xy, dst_xy = [], []
    for (f, pid), med in zip(keys, meds):
        row = {p: (x, y) for p, x, y in top.get(f, [])}
        if med is not None and pid in row:
            src_xy.append(row[pid])
            dst_xy.append(med)
    if len(src_xy) < 2:
        raise ValueError(f"{scene}: fewer than 2 pairs for the topdown fit")
    fit = fit_topdown(np.array(src_xy, float), np.array(dst_xy, float), np.random.default_rng(0))
    if fit is None:
        raise ValueError(f"{scene}: topdown fit failed")
    topdown_ok = fit["median"] <= FIT_OK_M
    if not topdown_ok:
        print(f"WARNING {scene}: topdown fit residual {fit['median']:.3f} m > {FIT_OK_M} m")

    a, b, refl = fit["a"], fit["b"], fit["reflection"]
    gt = {}
    for f in sorted(top):
        objs = []
        for pid, x, y in top[f]:
            zp = complex(x, y).conjugate() if refl else complex(x, y)
            w = a * zp + b
            objs.append({"object id": pid, "3d location": [round(w.real, 4), round(w.imag, 4), 0.0],
                         "3d bounding box scale": list(BOX_SCALE)})
        gt[str(f)] = objs

    # outputs
    hf = out_root / "hf" / "MMPTrack" / split / sid
    hf.mkdir(parents=True, exist_ok=True)
    sensors = []
    for cam in sorted(cams_cal):
        c = cams_cal[cam]
        W, H = sizes[cam]
        sensors.append({
            "type": "camera", "id": f"Camera_{cam:04d}",
            "intrinsicMatrix": c.K.tolist(), "extrinsicMatrix": c.Rt.tolist(), "cameraMatrix": c.P.tolist(),
            "attributes": [{"name": "frameWidth", "value": str(W)}, {"name": "frameHeight", "value": str(H)}]})
    (hf / "calibration.json").write_text(json.dumps({"sensors": sensors}, indent=1))
    (hf / "ground_truth.json").write_text(json.dumps(gt))

    check = {
        "scene": sid, "session": session, "split": split,
        "convention": best["convention"], "convention_formula": CONVENTIONS[best["convention"]],
        "flip_z": best["flip_z"], "calibration_ok": bool(calibration_ok),
        "filter_passed": bool(filter_ok), "best_spread_m": score,
        "scores": records,
        "camera_centres_m": {f"Camera_{c:04d}": [round(float(v), 3) for v in cams_cal[c].centre] for c in sorted(cams_cal)},
        "image_size": {f"Camera_{c:04d}": list(sizes[c]) for c in sorted(sizes)},
        "background_always_masked_px": bg_always,
        "groups_used": len(groups), "topdown_pairs": len(src_xy),
        "frames_used": {"background": {f"Camera_{c:04d}": bg_frames[c] for c in sorted(bg_frames)},
                        "calibration": cal_frames},
        "topdown_fit": {"scale_m_per_unit": abs(a), "rotation_deg": math.degrees(math.atan2(a.imag, a.real)),
                        "reflection": refl, "median_residual_m": fit["median"],
                        "inliers": fit["inliers"], "pairs": fit["pairs"]},
        "topdown_ok": bool(topdown_ok),
        "radial_spread": radial,
    }
    (hf / "mmp_check.json").write_text(json.dumps(check, indent=1))
    print(json.dumps({k: check[k] for k in ("scene", "convention", "flip_z", "calibration_ok",
                                              "best_spread_m", "topdown_ok", "topdown_fit")}, indent=1))
    return check


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--zip", type=Path, required=True, help="MMPTracking outer zip")
    p.add_argument("--scene", required=True, help="e.g. retail_0")
    p.add_argument("--session", default=None, help="recording session folder, e.g. 63am")
    p.add_argument("--name", default=None, help="output scene id (default: scene, or scene_session)")
    p.add_argument("--frames", type=int, default=80, help="frames per camera for the backgrounds")
    p.add_argument("--out-root", type=Path, default=Path("data"))
    p.add_argument("--tmp", type=Path, default=Path("/content/mmp_tmp"), help="temp dir for extracted inner zips")
    a = p.parse_args()
    build(a.zip, a.scene, a.frames, a.out_root, a.tmp, a.session, a.name)


if __name__ == "__main__":
    main()
