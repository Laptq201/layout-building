"""Leave-one-camera-out: compare the store map built without one camera against the full-camera map.

Each variant is a store_map.json produced by the unchanged pipeline on caches with one camera removed
(scripts/colab_loco.sh). This tool only compares. Whole-map: outline / seen floor / obstacle areas, IoU of the
outline, seen floor and obstacle union against the baseline. Per shelf (obstacles of kind "obstacle", matched to
the baseline by IoU, not by id): IoU, centre shift, change of orientation, length and width, and whether the
shelf is missing, split in two or merged with another.

Usage:
    python -m camera2d.loco --base base/store_map.json --variant c1=c1/store_map.json --variant c2=... --out dir
Writes <out>/loco.json, loco_maps.csv and loco_shelves.csv and prints a table. Areas in m2, shifts in cm.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np

RES = 0.05            # raster cell, metres
MISSING_IOU = 0.10    # best IoU under this: the shelf is gone
PART = 0.5            # a shelf counts as part of another when this share of its area lies inside it


def _poly(p):
    return np.asarray(p, float).reshape(-1, 2)


def layer_polys(store: dict, name: str) -> list[tuple[np.ndarray, list[np.ndarray]]]:
    """[(exterior, holes)] of a layer of the store map."""
    if name == "outline":
        return [(_poly(p), []) for p in store.get("outline", [])]
    if name == "obstacle":
        return [(_poly(o["polygon"]), []) for o in store.get("obstacles", []) if o.get("kind") == "obstacle"]
    return [(_poly(p["exterior"]), [_poly(h) for h in p.get("holes", [])]) for p in store.get(name, [])]


class Grid:
    def __init__(self, stores: list[dict]):
        pts = [_poly(e) for s in stores for n in ("outline", "obstacle", "floor_seen") for e, _ in layer_polys(s, n)]
        pts = np.vstack(pts) if pts else np.zeros((1, 2))
        self.lo = pts.min(0) - 0.5
        hi = pts.max(0) + 0.5
        self.shape = (int(np.ceil((hi[1] - self.lo[1]) / RES)), int(np.ceil((hi[0] - self.lo[0]) / RES)))

    def px(self, p: np.ndarray) -> np.ndarray:
        return np.round((p - self.lo) / RES).astype(np.int32)

    def raster(self, polys) -> np.ndarray:
        m = np.zeros(self.shape, np.uint8)
        for ext, holes in polys:
            cv2.fillPoly(m, [self.px(ext)], 1)
            for h in holes:
                cv2.fillPoly(m, [self.px(h)], 0)
        return m.astype(bool)


def iou(a: np.ndarray, b: np.ndarray) -> float:
    u = (a | b).sum()
    return float((a & b).sum() / u) if u else 1.0


def rect_of(poly: np.ndarray) -> dict:
    (cx, cy), (w, h), ang = cv2.minAreaRect(poly.astype(np.float32))
    if w < h:
        w, h, ang = h, w, ang + 90.0
    return {"centre": np.array([cx, cy]), "length": float(w), "width": float(h), "angle": float(ang) % 180.0}


def whole_map(base: dict, var: dict, g: Grid) -> dict:
    out = {}
    cell = RES * RES
    for name, key in (("outline", "outline"), ("seen", "floor_seen"), ("unknown", "floor_unknown"),
                      ("obstacle", "obstacle")):
        a, b = g.raster(layer_polys(base, key)), g.raster(layer_polys(var, key))
        out[name] = {"base_m2": round(float(a.sum() * cell), 2), "var_m2": round(float(b.sum() * cell), 2),
                     "change_m2": round(float((b.sum() - a.sum()) * cell), 2), "iou": round(iou(a, b), 3)}
    out["obstacle_count"] = {"base": len(layer_polys(base, "obstacle")), "var": len(layer_polys(var, "obstacle"))}
    return out


def shelves(base: dict, var: dict, g: Grid) -> list[dict]:
    B = [(o, g.raster([(_poly(o["polygon"]), [])])) for o in base.get("obstacles", []) if o.get("kind") == "obstacle"]
    V = [(o, g.raster([(_poly(o["polygon"]), [])])) for o in var.get("obstacles", []) if o.get("kind") == "obstacle"]
    rows = []
    for ob, mb in B:
        ious = [iou(mb, mv) for _, mv in V]
        j = int(np.argmax(ious)) if ious else -1
        best = ious[j] if j >= 0 else 0.0
        parts = [k for k, (_, mv) in enumerate(V) if mv.sum() and (mv & mb).sum() / mv.sum() >= PART]
        merged = j >= 0 and sum(1 for _, m2 in B if V[j][1].sum() and (V[j][1] & m2).sum() / m2.sum() >= PART) > 1
        row = {"shelf": ob.get("id"), "source": ob.get("source"), "iou": round(best, 3),
               "status": "missing" if best < MISSING_IOU else "split" if len(parts) > 1 else "merged" if merged else "ok"}
        if best >= MISSING_IOU:
            rb, rv = rect_of(_poly(ob["polygon"])), rect_of(_poly(V[j][0]["polygon"]))
            da = abs(rb["angle"] - rv["angle"]) % 180.0
            row.update(centre_shift_cm=round(float(np.linalg.norm(rb["centre"] - rv["centre"]) * 100), 1),
                       angle_change_deg=round(float(min(da, 180.0 - da)), 1),
                       length_change_cm=round((rv["length"] - rb["length"]) * 100, 1),
                       width_change_cm=round((rv["width"] - rb["width"]) * 100, 1))
        rows.append(row)
    return rows


def find_key(obj, key):
    if isinstance(obj, dict):
        if key in obj and isinstance(obj[key], (int, float)):
            return obj[key]
        for v in obj.values():
            r = find_key(v, key)
            if r is not None:
                return r
    return None


def compare(base_path: Path, variants: dict[str, Path]) -> dict:
    base = json.loads(base_path.read_text())
    stores = {k: json.loads(p.read_text()) for k, p in variants.items()}
    g = Grid([base] + list(stores.values()))
    res = {"base": str(base_path), "variants": {}}
    for tag, s in stores.items():
        ev = variants[tag].parent / "eval.json"
        cov = find_key(json.loads(ev.read_text()), "coverage") if ev.exists() else None
        res["variants"][tag] = {"map": whole_map(base, s, g), "shelves": shelves(base, s, g), "walkway_coverage": cov}
    bev = base_path.parent / "eval.json"
    res["base_walkway_coverage"] = find_key(json.loads(bev.read_text()), "coverage") if bev.exists() else None
    return res


def write(res: dict, out: Path) -> str:
    out.mkdir(parents=True, exist_ok=True)
    (out / "loco.json").write_text(json.dumps(res, indent=1))
    lines = ["variant | outline m2 (IoU) | seen m2 (IoU) | obstacle m2 (IoU) | obstacles | coverage | shelves ok/split/merged/missing"]
    with open(out / "loco_maps.csv", "w", newline="") as f, open(out / "loco_shelves.csv", "w", newline="") as g:
        w, ws = csv.writer(f), csv.writer(g)
        w.writerow(["variant", "outline_m2", "outline_iou", "seen_m2", "seen_iou", "obstacle_m2", "obstacle_iou",
                    "obstacles_base", "obstacles_var", "unknown_change_m2", "walkway_coverage"])
        ws.writerow(["variant", "shelf", "source", "iou", "status", "centre_shift_cm", "angle_change_deg",
                     "length_change_cm", "width_change_cm"])
        for tag, v in res["variants"].items():
            m = v["map"]
            w.writerow([tag, m["outline"]["var_m2"], m["outline"]["iou"], m["seen"]["var_m2"], m["seen"]["iou"],
                        m["obstacle"]["var_m2"], m["obstacle"]["iou"], m["obstacle_count"]["base"],
                        m["obstacle_count"]["var"], m["unknown"]["change_m2"], v["walkway_coverage"]])
            st = {k: sum(1 for r in v["shelves"] if r["status"] == k) for k in ("ok", "split", "merged", "missing")}
            lines.append(f"{tag} | {m['outline']['var_m2']} ({m['outline']['iou']}) | {m['seen']['var_m2']} ({m['seen']['iou']}) | "
                         f"{m['obstacle']['var_m2']} ({m['obstacle']['iou']}) | {m['obstacle_count']['var']} | "
                         f"{v['walkway_coverage']} | {st['ok']}/{st['split']}/{st['merged']}/{st['missing']}")
            for r in v["shelves"]:
                ws.writerow([tag, r["shelf"], r["source"], r["iou"], r["status"], r.get("centre_shift_cm"),
                             r.get("angle_change_deg"), r.get("length_change_cm"), r.get("width_change_cm")])
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--variant", action="append", required=True, metavar="TAG=PATH")
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    variants = {}
    for item in a.variant:
        tag, _, path = item.partition("=")
        variants[tag] = Path(path)
    res = compare(a.base, variants)
    base_cov = res["base_walkway_coverage"]
    print(f"base walkway coverage: {base_cov}")
    print(write(res, a.out))


if __name__ == "__main__":
    main()
