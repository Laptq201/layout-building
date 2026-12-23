"""Minimal metric SVG / PNG renderer for retail_layout.json.

One list of drawing primitives (already in SVG pixels) feeds both the SVG writer and the matplotlib PNG writer, so
the two never differ. Two modes share the same map area and transform:
  layout     id labels, dimension lines (shelves, store outline), scale bar, legend: a drawing for people
  analytics  1 m grid, behaviour zones (shelving / interaction) over the layout, compact legend; every object is an
             SVG element with id, class and data-* attributes for tools that draw tracks or heatmaps on top
world_to_svg.json carries the forward and inverse transform: svg = M . (x, y, 1), +Y of the world points up.

Usage:
    python -m camera2d.layout_svg --map store_map.json --out DIR [--px-per-m 100]    (builds the layout first)
    python -m camera2d.layout_svg --layout retail_layout.json --out DIR
Writes DIR/retail_layout.svg, retail_layout.png, retail_analytics.svg, world_to_svg.json (and retail_layout.json with --map).
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

COL = {"shelf": ("#3b6ea5", "#1d3b5c"), "checkout": ("#e8872f", "#8a4a10"), "portal": ("#2e9e4f", "#1b6b33"),
       "zone_x": ("#c9c9c9", "#6b6b6b"), "confirmed": ("#e3f1e3", "#9bbf9b"), "inferred": ("#f1efd9", "#c9c59a"),
       "boundary": ("#fbfbfb", "#2b2b2b"), "unverified": ("none", "#9a9a9a")}
ZONE_COL = {"shelving": "#d62728", "interaction": "#ff7f0e"}
FONT = "Helvetica, Arial, sans-serif"


class Frame:
    """world metres -> svg pixels: x' = margin + s (x - xmin), y' = margin + s (ymax - y)."""

    def __init__(self, bounds, px_per_m: float, margin_px: float, extra_h_px: float):
        self.xmin, self.ymin, self.xmax, self.ymax = bounds
        self.s, self.m = px_per_m, margin_px
        self.map_w = (self.xmax - self.xmin) * px_per_m
        self.map_h = (self.ymax - self.ymin) * px_per_m
        self.w = self.map_w + 2 * margin_px
        self.h = self.map_h + 2 * margin_px + extra_h_px

    def pt(self, x, y):
        return (round(self.m + self.s * (x - self.xmin), 2), round(self.m + self.s * (self.ymax - y), 2))

    def pts(self, ps):
        return [self.pt(x, y) for x, y in ps]

    def matrices(self) -> tuple[list, list]:
        fwd = np.array([[self.s, 0, self.m - self.s * self.xmin], [0, -self.s, self.m + self.s * self.ymax], [0, 0, 1]])
        return fwd.tolist(), np.linalg.inv(fwd).tolist()


def _bounds(L: dict, pad_m: float = 0.0):
    pts = list(L.get("boundary", {}).get("polygon", []))
    for k in ("shelves", "checkouts"):
        for o in L.get(k, []):
            pts += o["polygon"]
    for z in L.get("zone_x", []):
        for d in z["display"]:
            pts += d["exterior"]
    for p in L.get("portals", []):
        pts += [p["p1"], p["p2"]]
    a = np.asarray(pts, float).reshape(-1, 2)
    lo, hi = a.min(0) - pad_m, a.max(0) + pad_m
    return float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])


def world_to_svg(L: dict, px_per_m: float = 100.0, margin_px: float = 90.0, extra_h_px: float = 130.0) -> tuple[Frame, dict]:
    fr = Frame(_bounds(L), px_per_m, margin_px, extra_h_px)
    fwd, inv = fr.matrices()
    meta = {"schema": "world_to_svg/1", "units": "m", "px_per_m": px_per_m, "margin_px": margin_px,
            "size_px": [round(fr.w, 2), round(fr.h, 2)], "viewBox": f"0 0 {fr.w:.2f} {fr.h:.2f}",
            "bounds_world": {"xmin": round(fr.xmin, 3), "ymin": round(fr.ymin, 3), "xmax": round(fr.xmax, 3),
                             "ymax": round(fr.ymax, 3)},
            "world_to_svg": fwd, "svg_to_world": inv,
            "note": "svg = world_to_svg . [x, y, 1]; world +Y points up, SVG y points down; both SVG modes use this transform"}
    return fr, meta


# ---- primitives -------------------------------------------------------------------------------------------------
def poly(rings, fill, stroke, sw=1.0, dash=None, op=1.0, id=None, cls=None, data=None, group="misc"):
    return {"t": "poly", "rings": rings, "fill": fill, "stroke": stroke, "sw": sw, "dash": dash, "op": op, "id": id,
            "cls": cls, "data": data or {}, "group": group}


def line(a, b, stroke, sw=1.0, dash=None, op=1.0, group="annotations", id=None, cls=None, data=None):
    return {"t": "line", "a": a, "b": b, "stroke": stroke, "sw": sw, "dash": dash, "op": op, "group": group, "id": id,
            "cls": cls, "data": data or {}}


def text(at, s, size=13, fill="#222", anchor="middle", group="annotations", weight="normal", halo=True):
    return {"t": "text", "at": at, "s": s, "size": size, "fill": fill, "anchor": anchor, "group": group,
            "weight": weight, "halo": halo}


def _rings(item, fr):
    return [fr.pts(item["exterior"])] + [fr.pts(h) for h in item.get("holes", [])]


def _dim(fr, a, b, label, off_dir, off_m=0.28):
    """Dimension line a-b (world), offset sideways by off_m, with end ticks and a label."""
    n = np.asarray(off_dir, float)
    a2, b2 = np.asarray(a, float) + n * off_m, np.asarray(b, float) + n * off_m
    p, q = fr.pt(*a2), fr.pt(*b2)
    out = [line(p, q, "#555", 1.0, group="dimensions"),
           line(fr.pt(*(np.asarray(a) + n * off_m * 0.4)), fr.pt(*(np.asarray(a) + n * off_m * 1.3)), "#555", 1.0, group="dimensions"),
           line(fr.pt(*(np.asarray(b) + n * off_m * 0.4)), fr.pt(*(np.asarray(b) + n * off_m * 1.3)), "#555", 1.0, group="dimensions")]
    mid = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2 - 4)
    out.append(text(mid, label, 12, "#333", group="dimensions"))
    return out


def _nice(x: float) -> float:
    for v in (0.5, 1, 2, 5, 10, 20):
        if v >= x:
            return v
    return 20


def build_primitives(L: dict, mode: str, fr: Frame) -> list[dict]:
    P: list[dict] = []
    b = L.get("boundary", {}).get("polygon", [])
    if b:
        P.append(poly([fr.pts(b)], *COL["boundary"], sw=2.5, id="boundary", cls="boundary", group="boundary",
                      data={"area_m2": L["boundary"]["area_m2"]}))
    for key, name in (("inferred", "inferred"), ("confirmed", "confirmed")):
        for i, w in enumerate(L.get("walkable", {}).get(key, [])):
            P.append(poly(_rings(w, fr), COL[name][0], COL[name][1], 0.8, dash=None if key == "confirmed" else "4 3",
                          id=f"walkable_{key}_{i:02d}", cls=f"walkable {key}", group="walkable"))
    if mode == "analytics":
        x0, x1 = math.floor(fr.xmin), math.ceil(fr.xmax)
        y0, y1 = math.floor(fr.ymin), math.ceil(fr.ymax)
        for x in range(x0, x1 + 1):
            if fr.xmin <= x <= fr.xmax:
                P.append(line(fr.pt(x, fr.ymin), fr.pt(x, fr.ymax), "#d7d7d7", 0.6, group="grid"))
                if x % 5 == 0:
                    P.append(text((fr.pt(x, fr.ymin)[0], fr.pt(x, fr.ymin)[1] + 14), f"{x} m", 10, "#888", group="grid", halo=False))
        for y in range(y0, y1 + 1):
            if fr.ymin <= y <= fr.ymax:
                P.append(line(fr.pt(fr.xmin, y), fr.pt(fr.xmax, y), "#d7d7d7", 0.6, group="grid"))
                if y % 5 == 0:
                    P.append(text((fr.pt(fr.xmin, y)[0] - 6, fr.pt(fr.xmin, y)[1] + 4), f"{y} m", 10, "#888", "end", "grid", halo=False))
    for z in L.get("zone_x", []):
        for i, d in enumerate(z["display"]):
            P.append(poly(_rings(d, fr), COL["zone_x"][0], COL["zone_x"][1], 1.4, dash="6 4", op=0.75, id=z["id"] if i == 0 else f"{z['id']}_{i}",
                          cls="zone_x", group="zone_x", data={"members": ",".join(map(str, z["member_ids"])),
                                                               "display_m2": z["display_m2"], "footprint_m2": z["footprint_m2"]}))
        for f in z["footprints"]:
            P.append(poly([fr.pts(f)], "none", "#555", 0.8, id=None, cls="zone_x_footprint", group="zone_x"))
    if mode == "analytics":
        for zn in L.get("analytics", {}).get("zones", []):
            c = ZONE_COL.get(zn.get("kind"), "#9467bd")
            P.append(poly([fr.pts(zn["polygon"])], c, c, 1.0, op=0.3, id=f"zone_{zn.get('kind')}_{zn.get('id')}",
                          cls=f"behaviour_zone {zn.get('kind')}", group="analytics_zones",
                          data={k: v for k, v in zn.items() if isinstance(v, (int, float, str)) and k != "polygon"}))
        for u in L.get("unverified", []):
            P.append(poly([fr.pts(u["polygon"])], "none", COL["unverified"][1], 1.0, dash="3 3", id=f"unverified_{u['source_id']}",
                          cls="unverified", group="unverified"))
    for key, name in (("shelves", "shelf"), ("checkouts", "checkout")):
        for o in L.get(key, []):
            rect = o["oriented_rect"]
            P.append(poly([fr.pts(o["polygon"])], COL[name][0], COL[name][1], 1.6, id=o["id"], cls=name, group=key,
                          data={"source_id": o["source_id"], "area_m2": o["area_m2"], "center": f"{rect['center'][0]},{rect['center'][1]}",
                                "angle_deg": rect["angle_deg"], "length_m": rect["size_m"][0], "width_m": rect["size_m"][1]}))
    for p in L.get("portals", []):
        a, c = fr.pt(*p["p1"]), fr.pt(*p["p2"])
        P.append(line(a, c, COL["portal"][0], 7.0, group="portals", id=p["id"], cls="portal",
                      data={"width_m": p["width_m"], "inferred": "true"}))
        P.append(line(a, c, COL["portal"][1], 1.2, group="portals", cls="portal_edge"))
    if mode == "layout":
        for key in ("shelves", "checkouts"):
            for o in L.get(key, []):
                rect = o["oriented_rect"]
                cx, cy = rect["center"]
                P.append(text(fr.pt(cx, cy), o["id"], 13, "#fff", weight="bold", halo=False))
                a = math.radians(rect["angle_deg"])
                u, n = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)])
                ln, wd = rect["size_m"]
                c = np.array([cx, cy])
                P += _dim(fr, c - u * ln / 2 + n * wd / 2, c + u * ln / 2 + n * wd / 2, f"{ln:.2f} m", n)
                P += _dim(fr, c + u * ln / 2 - n * wd / 2, c + u * ln / 2 + n * wd / 2, f"{wd:.2f} m", u)
        for z in L.get("zone_x", []):
            pts = np.asarray([p for d in z["display"] for p in d["exterior"]], float)
            if len(pts):
                P.append(text(fr.pt(*pts.mean(0)), z["id"], 13, "#333", weight="bold"))
        for p in L.get("portals", []):
            P.append(text(fr.pt(*p["center"]), p["id"], 12, COL["portal"][1], weight="bold"))
        w, h = fr.xmax - fr.xmin, fr.ymax - fr.ymin
        P += _dim(fr, (fr.xmin, fr.ymax), (fr.xmax, fr.ymax), f"{w:.2f} m", (0, 1), 0.4)
        P += _dim(fr, (fr.xmin, fr.ymin), (fr.xmin, fr.ymax), f"{h:.2f} m", (-1, 0), 0.45)
    # scale bar + legend below the map
    y = fr.m + fr.map_h + 40
    bar = _nice(max(1.0, (fr.xmax - fr.xmin) / 4))
    x0 = fr.m
    P.append(line((x0, y), (x0 + bar * fr.s, y), "#222", 3, group="annotations"))
    for k in range(int(bar) + 1) if bar >= 1 else (0,):
        P.append(line((x0 + k * fr.s, y - 5), (x0 + k * fr.s, y + 5), "#222", 1.5, group="annotations"))
    P.append(text((x0 + bar * fr.s / 2, y - 10), f"{bar:g} m", 12, "#222"))
    items = [("shelf", "shelf"), ("checkout", "checkout"), ("portal", "portal (door or entry, may be inferred)"),
             ("zone_x", "zone X (other objects, drawing shape)"), ("confirmed", "walkable, seen"), ("inferred", "walkable, inferred")]
    present = {"shelf": bool(L.get("shelves")), "checkout": bool(L.get("checkouts")), "portal": bool(L.get("portals")),
               "zone_x": bool(L.get("zone_x")), "confirmed": True, "inferred": bool(L.get("walkable", {}).get("inferred"))}
    lx, ly = x0, y + 26
    col_w = max(200.0, fr.map_w / 3)
    k = 0
    if mode == "analytics":
        items += [("shelving", "behaviour zone: shelving"), ("interaction", "behaviour zone: interaction")]
    for key, label in items:
        if key in ("shelving", "interaction"):
            if not any(z.get("kind") == key for z in L.get("analytics", {}).get("zones", [])):
                continue
        elif not present.get(key, True):
            continue
        cx, cy = lx + (k % 3) * col_w, ly + (k // 3) * 22
        fill = ZONE_COL[key] if key in ZONE_COL else COL[key][0]
        edge = ZONE_COL[key] if key in ZONE_COL else COL[key][1]
        if key == "portal":
            P.append(line((cx, cy + 7), (cx + 22, cy + 7), COL["portal"][0], 7, group="legend"))
        else:
            P.append(poly([[(cx, cy), (cx + 22, cy), (cx + 22, cy + 14), (cx, cy + 14)]], fill, edge, 1.0,
                          op=0.5 if key in ZONE_COL else 1.0, group="legend"))
        P.append(text((cx + 30, cy + 12), label, 12, "#222", "start", "legend", halo=False))
        k += 1
    scene = L.get("scene") or ""
    P.append(text((fr.m, 24), f"{scene}  -  {'retail layout' if mode == 'layout' else 'retail analytics base map'}  ({fr.s:g} px per metre)",
                  16, "#111", "start", weight="bold", halo=False))
    return P


# ---- writers ----------------------------------------------------------------------------------------------------
def _ring_d(ring) -> str:
    return "M" + " L".join(f"{x:g},{y:g}" for x, y in ring) + " Z"


def _attrs(p) -> str:
    a = ""
    if p.get("id"):
        a += f' id="{escape(str(p["id"]))}" data-id="{escape(str(p["id"]))}"'
    if p.get("cls"):
        a += f' class="{escape(p["cls"])}"'
    for k, v in (p.get("data") or {}).items():
        if k == "id":
            k = "zone_id"                       # the element already carries data-id
        a += f' data-{escape(str(k)).replace("_", "-")}="{escape(str(v))}"'
    return a


def to_svg(prims: list[dict], fr: Frame, meta: dict) -> str:
    order = ["boundary", "walkable", "grid", "heat_density", "heat_dwell", "heatmap", "zone_x", "analytics_zones", "unverified",
             "shelves", "checkouts", "portals", "flow", "dimensions", "annotations", "legend"]
    groups: dict[str, list[str]] = {g: [] for g in order}
    for p in prims:
        g = p.get("group", "misc")
        groups.setdefault(g, [])
        dash = f' stroke-dasharray="{p["dash"]}"' if p.get("dash") else ""
        if p["t"] == "poly":
            d = " ".join(_ring_d(r) for r in p["rings"])
            groups[g].append(f'<path d="{d}" fill="{p["fill"]}" fill-rule="evenodd" fill-opacity="{p["op"]}" stroke="{p["stroke"]}" '
                             f'stroke-width="{p["sw"]}"{dash}{_attrs(p)}/>')
        elif p["t"] == "line":
            (x1, y1), (x2, y2) = p["a"], p["b"]
            groups[g].append(f'<line x1="{x1:g}" y1="{y1:g}" x2="{x2:g}" y2="{y2:g}" stroke="{p["stroke"]}" stroke-width="{p["sw"]}" '
                             f'stroke-opacity="{p["op"]}"{dash}{_attrs(p)}/>')
        else:
            halo = ' stroke="#ffffff" stroke-width="3" paint-order="stroke"' if p["halo"] else ""
            groups[g].append(f'<text x="{p["at"][0]:g}" y="{p["at"][1]:g}" font-size="{p["size"]}" fill="{p["fill"]}" '
                             f'text-anchor="{p["anchor"]}" font-weight="{p["weight"]}" font-family="{FONT}"{halo}>{escape(p["s"])}</text>')
    body = "\n".join(f'<g id="{g}">\n' + "\n".join(items) + "\n</g>" for g, items in groups.items() if items)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{fr.w:.0f}" height="{fr.h:.0f}" viewBox="{meta["viewBox"]}" '
            f'data-px-per-m="{fr.s:g}" data-units="m">\n<metadata>world_to_svg.json holds the transform; +Y of the world points up</metadata>\n'
            f'<rect width="100%" height="100%" fill="#ffffff"/>\n{body}\n</svg>\n')


def to_png(prims: list[dict], fr: Frame, path: Path, dpi: int = 100) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import PathPatch
    from matplotlib.path import Path as MPath
    fig = plt.figure(figsize=(fr.w / dpi, fr.h / dpi), dpi=dpi)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, fr.w); ax.set_ylim(fr.h, 0); ax.axis("off")
    for p in prims:
        ls = (0, tuple(float(v) for v in p["dash"].split())) if p.get("dash") else "-"
        if p["t"] == "poly":
            verts, codes = [], []
            for r in p["rings"]:
                r = list(r) + [r[0]]
                verts += r
                codes += [MPath.MOVETO] + [MPath.LINETO] * (len(r) - 2) + [MPath.CLOSEPOLY]
            nofill = p["fill"] == "none"
            ax.add_patch(PathPatch(MPath(verts, codes), fill=not nofill, facecolor="none" if nofill else p["fill"],
                                   edgecolor=p["stroke"], lw=p["sw"] * 72 / dpi, ls=ls, alpha=1.0 if nofill else p["op"]))
        elif p["t"] == "line":
            ax.plot([p["a"][0], p["b"][0]], [p["a"][1], p["b"][1]], color=p["stroke"], lw=p["sw"] * 72 / dpi, ls=ls,
                    alpha=p["op"], solid_capstyle="butt")
        else:
            ax.text(p["at"][0], p["at"][1], p["s"], fontsize=p["size"] * 72 / dpi, color=p["fill"], ha={"middle": "center", "start": "left", "end": "right"}[p["anchor"]],
                    va="baseline", fontweight=p["weight"])
    fig.savefig(path, dpi=dpi, facecolor="white")
    plt.close(fig)


def write_all(L: dict, out: Path, px_per_m: float = 100.0) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    fr, meta = world_to_svg(L, px_per_m)
    lay = build_primitives(L, "layout", fr)
    ana = build_primitives(L, "analytics", fr)
    (out / "retail_layout.svg").write_text(to_svg(lay, fr, meta))
    (out / "retail_analytics.svg").write_text(to_svg(ana, fr, meta))
    to_png(lay, fr, out / "retail_layout.png")
    (out / "world_to_svg.json").write_text(json.dumps(meta, indent=1))
    return meta


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--map", type=Path, help="store_map.json (builds retail_layout.json first)")
    g.add_argument("--layout", type=Path, help="retail_layout.json")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--px-per-m", type=float, default=100.0)
    p.add_argument("--gap", type=float, default=0.8, help="Zone X grouping distance with --map")
    a = p.parse_args()
    if a.map:
        from camera2d.retail_layout import build_layout
        L = build_layout(json.loads(a.map.read_text()), gap_m=a.gap)
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "retail_layout.json").write_text(json.dumps(L, indent=1))
    else:
        L = json.loads(a.layout.read_text())
    meta = write_all(L, a.out, a.px_per_m)
    print(f"{L.get('scene')}: {meta['size_px']} px, {L.get('counts')}")


if __name__ == "__main__":
    main()
