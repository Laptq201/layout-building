"""Diagnostic: how far does the floor refinement move the shelf feet that shelf_points triangulated?

shelf_points triangulates with the ORIGINAL calibration, while the floor map uses the refined floor homography
G' = G . C^-1 (refine_homography). A shelf foot (X, Y, 0) seen by camera c projects with G to a pixel; sending that
pixel back to the floor with G'^-1 = C . G^-1 gives C_c(X, Y). So the displacement of a foot in the refined floor
frame is C_c(X, Y) - (X, Y), and the pair (ca, cb) of a point gives one value per camera. C_c is recovered from the
two calibration files: C = inv(G^-1 . G').

Measures only; it changes nothing in the map. Usage:
    python -m camera2d.consistency --calib <calibration.json> --refined <calibration_refined.json> \
        --tri <tri_points.npz> --out <dir>
Writes <out>/homography_consistency.json (+ displacement_per_camera.csv, displacement_hist.png / _vectors.png when
matplotlib is installed). Units: centimetres on the floor.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np

from camera2d.calibration import load_calibration


def correction(cam, cam_ref) -> np.ndarray:
    """C with G' = G . C^-1, normalised to C[2,2] = 1."""
    C = np.linalg.inv(np.linalg.inv(cam.G) @ cam_ref.G)
    return C / C[2, 2]


def apply_h(H: np.ndarray, xy: np.ndarray) -> np.ndarray:
    h = np.c_[xy, np.ones(len(xy))] @ H.T
    return h[:, :2] / h[:, 2:3]


def stats(d_cm: np.ndarray, dxy_cm: np.ndarray) -> dict:
    if len(d_cm) == 0:
        return {"n": 0}
    q = np.percentile(d_cm, [50, 90, 95])
    return {"n": int(len(d_cm)), "mean_cm": round(float(d_cm.mean()), 2), "median_cm": round(float(q[0]), 2),
            "p90_cm": round(float(q[1]), 2), "p95_cm": round(float(q[2]), 2), "max_cm": round(float(d_cm.max()), 2),
            "mean_dx_cm": round(float(dxy_cm[:, 0].mean()), 2), "mean_dy_cm": round(float(dxy_cm[:, 1].mean()), 2)}


def verdict(median_cm: float) -> str:
    return ("negligible (<2 cm)" if median_cm < 2 else "acceptable for a heatmap (2-5 cm)" if median_cm < 5
            else "check footprints and walkway (5-10 cm)" if median_cm < 10 else "investigate (>10 cm)")


def measure(calib: Path, refined: Path, tri: Path) -> dict:
    cams, refs = load_calibration(calib), load_calibration(refined)
    with np.load(tri) as z:
        xyz, pair, names = z["xyz"].astype(float), z["pair"], [str(n) for n in z["pairs"]]
    C = {cid: correction(cams[cid], refs[cid]) for cid in cams if cid in refs}
    rows = []                                   # one row per (point, camera)
    for k, name in enumerate(names):
        ids = np.where(pair == k)[0]
        sel = xyz[ids][:, :2]
        for cid in name.split("&"):
            if len(sel) and cid in C:
                dxy = (apply_h(C[cid], sel) - sel) * 100.0
                rows.append((cid, name, sel, dxy, ids))
    if not rows:
        return {"n_points": int(len(xyz)), "error": "no points with a refined camera"}
    cid_all = np.concatenate([[r[0]] * len(r[2]) for r in rows])
    pair_all = np.concatenate([[r[1]] * len(r[2]) for r in rows])
    pid_all = np.concatenate([r[4] for r in rows])
    xy_all = np.concatenate([r[2] for r in rows])
    dxy_all = np.concatenate([r[3] for r in rows])
    d_all = np.linalg.norm(dxy_all, axis=1)
    per_cam = {c: stats(d_all[cid_all == c], dxy_all[cid_all == c]) for c in sorted(set(cid_all))}
    per_pair = {p: stats(d_all[pair_all == p], dxy_all[pair_all == p]) for p in sorted(set(pair_all))}
    pair_medians = [v["median_cm"] for v in per_pair.values() if v["n"]]
    overall = stats(d_all, dxy_all)
    return {"n_points": int(len(xyz)), "overall": overall,
            "median_of_pair_medians_cm": round(float(np.median(pair_medians)), 2) if pair_medians else None,
            "verdict": verdict(overall["median_cm"]),
            "correction_size_cm": {c: round(float(np.linalg.norm(apply_h(C[c], np.array([[0., 0.]])) * 100)), 1)
                                   for c in C},
            "per_camera": per_cam, "per_pair": per_pair,
            "_arrays": {"xy": xy_all, "dxy": dxy_all, "d": d_all, "cam": cid_all, "pair": pair_all, "pid": pid_all}}


def shelf_polygons(store_map: dict, kinds=("obstacle",)) -> list[dict]:
    """Obstacles of store_map.json as {id, polygon (N,2) metres, source, axis (unit long axis), n (unit normal)}."""
    shelves = []
    for i, o in enumerate(store_map.get("obstacles", [])):
        if o.get("kind") not in kinds:
            continue
        poly = np.asarray(o["polygon"], np.float32).reshape(-1, 2)
        if len(poly) < 3:
            continue
        (_, _), (w, h), ang = cv2.minAreaRect(poly)
        a = np.deg2rad(ang if w >= h else ang + 90.0)
        axis = np.array([np.cos(a), np.sin(a)])
        shelves.append({"id": i, "source": o.get("source", "?"), "polygon": poly, "axis": axis,
                        "n": np.array([-axis[1], axis[0]])})
    return shelves


def associate(xy: np.ndarray, shelves: list[dict], tol_m: float) -> np.ndarray:
    """Shelf index per point: nearest polygon within tol_m of its boundary (inside counts); -1 = unassigned,
    -2 = ambiguous (a second shelf is within 5 cm of the best one)."""
    out = np.full(len(xy), -1, int)
    if not shelves:
        return out
    dist = np.array([[cv2.pointPolygonTest(sh["polygon"].reshape(-1, 1, 2), (float(x), float(y)), True)
                      for x, y in xy] for sh in shelves])           # (S, N), > 0 inside
    best = dist.argmax(0)
    top = dist[best, np.arange(len(xy))]
    ok = top >= -tol_m
    out[ok] = best[ok]
    if len(shelves) > 1:
        second = np.sort(dist, axis=0)[-2]
        out[ok & (second >= top - 0.05) & (second >= -tol_m)] = -2
    return out


def per_shelf(arr: dict, shelves: list[dict], tol_m: float) -> dict:
    """Per-shelf displacement statistics (cm); normal/tangent split along each shelf's long axis."""
    pid = arr["pid"]
    uniq, first = np.unique(pid, return_index=True)
    shelf_of = np.full(pid.max() + 1, -1, int)
    shelf_of[uniq] = associate(arr["xy"][first], shelves, tol_m)
    row_shelf = shelf_of[pid]
    rows = {}
    for key, name in [(i, f"shelf_{sh['id']:02d}") for i, sh in enumerate(shelves)] + [(-1, "unassigned"), (-2, "ambiguous")]:
        m = row_shelf == key
        if not m.any():
            rows[name] = {"n": 0, "points": 0}
            continue
        st = stats(arr["d"][m], arr["dxy"][m])
        st["points"] = int(len(np.unique(pid[m])))
        st["cameras"] = int(len(set(arr["cam"][m])))
        pairs = sorted(set(arr["pair"][m]))
        st["pairs"] = len(pairs)
        pm = {p: float(np.median(arr["d"][m & (arr["pair"] == p)])) for p in pairs if (m & (arr["pair"] == p)).sum() >= 20}
        if pm:
            w = max(pm, key=pm.get)
            st["worst_pair"], st["worst_pair_median_cm"] = w, round(pm[w], 2)
        if key >= 0:
            sh = shelves[key]
            dn, dt = arr["dxy"][m] @ sh["n"], arr["dxy"][m] @ sh["axis"]
            st.update(source=sh["source"], mean_signed_normal_cm=round(float(dn.mean()), 2),
                      median_abs_normal_cm=round(float(np.median(np.abs(dn))), 2),
                      p95_abs_normal_cm=round(float(np.percentile(np.abs(dn), 95)), 2),
                      median_abs_tangent_cm=round(float(np.median(np.abs(dt))), 2),
                      p95_abs_tangent_cm=round(float(np.percentile(np.abs(dt), 95)), 2))
        rows[name] = st
    share = {n: int(len(np.unique(pid[row_shelf == k]))) for n, k in (("assigned", None), ("ambiguous", -2), ("unassigned", -1))
             if k is not None}
    share["assigned"] = int(len(uniq) - share["ambiguous"] - share["unassigned"])
    return {"tolerance_m": tol_m, "points_unique": int(len(uniq)), "share_points": share, "shelves": rows}


def draw_shelf_maps(res: dict, shelves: list[dict], out: Path) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Polygon
    except ImportError:
        return
    def colour(v):                       # diagnostic scale, cm
        return "lightgrey" if v is None else "#2e9d4a" if v < 2 else "#9bd36b" if v < 5 else "#f2d12e" if v < 10 \
            else "#f28e2b" if v < 15 else "#d62728"
    for fname, key in (("shelf_displacement_median.png", "median_cm"), ("shelf_displacement_p95.png", "p95_cm"),
                       ("shelf_normal_displacement.png", "median_abs_normal_cm")):
        fig, ax = plt.subplots(figsize=(7, 7))
        for sh in shelves:
            st = res["shelves"].get(f"shelf_{sh['id']:02d}", {})
            v = st.get(key)
            ax.add_patch(Polygon(sh["polygon"], closed=True, fc=colour(v), ec="k", lw=1))
            c = sh["polygon"].mean(0)
            ax.text(c[0], c[1], f"{sh['id']}\n{'-' if v is None else v}", ha="center", va="center", fontsize=8)
        pts = np.concatenate([sh["polygon"] for sh in shelves]) if shelves else np.zeros((1, 2))
        ax.set_xlim(pts[:, 0].min() - 1, pts[:, 0].max() + 1); ax.set_ylim(pts[:, 1].min() - 1, pts[:, 1].max() + 1)
        ax.set_aspect("equal"); ax.set_title(f"{key} per shelf (cm)  <2 green, <5 light, <10 yellow, <15 orange, else red")
        fig.tight_layout(); fig.savefig(out / fname, dpi=120); plt.close(fig)


def write_outputs(res: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    arr = res.pop("_arrays", None)
    (out / "homography_consistency.json").write_text(json.dumps(res, indent=1))
    with open(out / "displacement_per_camera.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["camera", "n", "mean_cm", "median_cm", "p90_cm", "p95_cm", "max_cm", "mean_dx_cm", "mean_dy_cm"])
        for c, s in res.get("per_camera", {}).items():
            w.writerow([c] + [s.get(k) for k in ("n", "mean_cm", "median_cm", "p90_cm", "p95_cm", "max_cm",
                                                 "mean_dx_cm", "mean_dy_cm")])
    if arr is None:
        return
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    plt.figure(figsize=(5, 3)); plt.hist(arr["d"], bins=60); plt.xlabel("displacement (cm)"); plt.ylabel("points")
    plt.tight_layout(); plt.savefig(out / "displacement_hist.png", dpi=120); plt.close()
    sub = np.linspace(0, len(arr["d"]) - 1, min(len(arr["d"]), 600)).astype(int)
    plt.figure(figsize=(6, 6))
    plt.quiver(arr["xy"][sub, 0], arr["xy"][sub, 1], arr["dxy"][sub, 0], arr["dxy"][sub, 1], arr["d"][sub],
               angles="xy", scale_units="xy", scale=100.0, width=0.003)  # scale: 100 cm of shift = 1 m of arrow
    plt.axis("equal"); plt.colorbar(label="cm"); plt.title("shift of shelf feet (arrows: true size)")
    plt.tight_layout(); plt.savefig(out / "displacement_vectors.png", dpi=120); plt.close()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--calib", type=Path, required=True)
    p.add_argument("--refined", type=Path, required=True)
    p.add_argument("--tri", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--store-map", type=Path, help="store_map.json: adds per-shelf statistics")
    p.add_argument("--tol", type=float, default=0.15, help="point-to-shelf tolerance in metres (default 0.15)")
    a = p.parse_args()
    res = measure(a.calib, a.refined, a.tri)
    arr = res.get("_arrays")
    shelf_res = None
    if a.store_map and arr is not None:
        shelves = shelf_polygons(json.loads(a.store_map.read_text()))
        shelf_res = per_shelf(arr, shelves, a.tol)
        shelf_res["sensitivity"] = {f"{t:.2f}": per_shelf(arr, shelves, t)["share_points"] for t in (0.10, 0.15, 0.20)}
        res["per_shelf"] = shelf_res
    write_outputs(res, a.out)
    if shelf_res is not None:
        pd = a.out
        with open(pd / "displacement_per_shelf.csv", "w", newline="") as f:
            w = csv.writer(f)
            cols = ["points", "n", "cameras", "pairs", "median_cm", "mean_cm", "p90_cm", "p95_cm", "max_cm", "mean_dx_cm",
                    "mean_dy_cm", "median_abs_normal_cm", "p95_abs_normal_cm", "mean_signed_normal_cm",
                    "median_abs_tangent_cm", "p95_abs_tangent_cm", "worst_pair", "worst_pair_median_cm", "source"]
            w.writerow(["shelf"] + cols)
            for name, st in shelf_res["shelves"].items():
                w.writerow([name] + [st.get(c) for c in cols])
        draw_shelf_maps(shelf_res, shelves, pd)
    print(json.dumps({k: res[k] for k in ("n_points", "overall", "median_of_pair_medians_cm", "verdict")
                      if k in res}, indent=1))
    if shelf_res is not None:
        print("SHARE", shelf_res["share_points"], "sensitivity", shelf_res["sensitivity"])
        for name, st in shelf_res["shelves"].items():
            print(name, {k: st.get(k) for k in ("points", "median_cm", "p95_cm", "median_abs_normal_cm",
                                                  "median_abs_tangent_cm", "worst_pair", "worst_pair_median_cm")})


if __name__ == "__main__":
    main()
