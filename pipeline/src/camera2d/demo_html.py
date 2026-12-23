"""One self-contained HTML page: the layout with toggleable layers (density, dwell, flow, dimensions, removed objects) and tables.

Works for any retail_layout.json plus tracks, so the simulated store and a reconstructed scene look the same. The page states
its data source (badge) and the assumptions (fps). Flow draws each person's path at 1 sample per second.

Usage:
    python -m camera2d.demo_html --layout retail_layout.json --gt ground_truth.json --out demo.html \\
        --badge "REAL: MMPTrack retail_0" [--evidence evidence.json] [--fps 15]
"""
from __future__ import annotations

import argparse
import colorsys
import json
from html import escape
from pathlib import Path

import numpy as np

from camera2d import heatmap
from camera2d.layout_svg import build_primitives, line, poly, text, to_svg, world_to_svg

LAYERS = [("walkable", "walkable floor", True), ("heat_density", "presence density", True), ("heat_dwell", "dwell (slow)", False),
          ("flow", "customer flow", False), ("dimensions", "dimensions", False), ("unverified", "removed / unverified objects", True)]


def flow_prims(sp: dict, fr, fps: float, step_s: float = 1.0) -> list[dict]:
    P = []
    step = max(1, int(round(step_s * fps)))
    for k, (tid, (f, xy, v)) in enumerate(sorted(sp.items(), key=lambda kv: str(kv[0]))):
        col = "#%02x%02x%02x" % tuple(int(255 * c) for c in colorsys.hsv_to_rgb((k * 0.137) % 1.0, 0.75, 0.75))
        pts = [fr.pt(*p) for p in xy[::step]]
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) < 0.8 * fr.s * 3:                 # skip jumps (track id reuse, gaps)
                P.append(line(a, b, col, 1.6, op=0.6, group="flow"))
    return P


def removed_prims(L: dict, fr) -> list[dict]:
    P = []
    for t in L.get("transient", []):
        if t.get("polygon"):
            P.append(poly([fr.pts(t["polygon"])], "none", "#d62728", 2.0, dash="5 3", cls="removed", group="unverified",
                          data={"reason": t.get("reason", "")}))
            c = np.mean(np.asarray(t["polygon"], float), 0)
            P.append(text(fr.pt(*c), f"removed #{t['source_id']}", 11, "#d62728", group="unverified"))
    return P


def build(L: dict, tracks: dict, fps: float, badge: str, notes: list[str], evidence: dict | None = None) -> str:
    fr, meta = world_to_svg(L, 90.0)
    sp = heatmap.speeds(tracks, fps)
    d, lo, c = heatmap.accumulate(sp, L, fps)
    w, _, _ = heatmap.accumulate(sp, L, fps, slow_only=True)
    vd, vw = (float(np.percentile(x[x > 0], 98)) if (x > 0).any() else 1.0 for x in (d, w))
    prims = [p for p in build_primitives(L, "layout", fr) if p["group"] != "analytics_zones"]
    prims += heatmap.heat_prims(d, lo, c, fr, vd, group="heat_density") + heatmap.colorbar(fr, vd, "person-s/m2", "heat_density")
    prims += heatmap.heat_prims(w, lo, c, fr, vw, group="heat_dwell") + heatmap.colorbar(fr, vw, "person-s/m2", "heat_dwell")
    prims += flow_prims(sp, fr, fps) + removed_prims(L, fr)
    for p in prims:
        if p["t"] == "text" and p.get("weight") == "bold" and p["size"] == 16:
            p["s"] = f"{L.get('scene') or 'layout'}"
    svg = to_svg(prims, fr, meta)
    eng = heatmap.engagement(sp, L, fps)
    rows = "".join(f"<tr><td>{e['id']}</td><td>{e['kind']}</td><td>{e['slow_person_seconds']}</td><td>{e['visitors']}</td></tr>" for e in eng)
    ev_rows = ""
    for t in L.get("transient", []):
        ev_rows += f"<tr><td>#{t['source_id']}</td><td>{escape(t.get('reason', ''))}</td></tr>"
    counts = L.get("counts", {})
    boxes = "".join(f'<label><input type="checkbox" data-g="{g}" {"checked" if on else ""}> {lab}</label>' for g, lab, on in LAYERS)
    note_html = "".join(f"<li>{escape(n)}</li>" for n in notes)
    wa = L.get("warnings", [])
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{escape(str(L.get('scene')))} - retail layout demo</title>
<style>body{{font-family:Helvetica,Arial,sans-serif;margin:0;color:#222;background:#f6f6f4}}header{{padding:12px 20px;background:#fff;border-bottom:1px solid #ddd}}
.badge{{display:inline-block;padding:3px 10px;border-radius:12px;background:#222;color:#fff;font-size:13px;margin-left:10px}}
main{{display:flex;gap:16px;padding:16px;align-items:flex-start}}#map{{background:#fff;border:1px solid #ddd;overflow:auto;max-width:72vw}}
aside{{min-width:300px;max-width:380px}}section{{background:#fff;border:1px solid #ddd;padding:10px 14px;margin-bottom:12px;font-size:13px}}
h3{{margin:0 0 6px;font-size:14px}}label{{display:block;margin:3px 0}}table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #eee;padding:3px 4px;text-align:left}}ul{{margin:4px 0;padding-left:18px}}</style></head>
<body><header><b>Retail layout demo</b><span class="badge">{escape(badge)}</span></header>
<main><div id="map">{svg}</div><aside>
<section><h3>Layers</h3>{boxes}</section>
<section><h3>Layout</h3>shelves {counts.get('shelves', 0)}, checkouts {counts.get('checkouts', 0)}, portals {counts.get('portals', 0)}, zone X {counts.get('zone_x', 0)},
removed {counts.get('transient', 0)}<br>walkable seen/walked {L.get('walkable', {}).get('confirmed_m2')} m2, inferred {L.get('walkable', {}).get('inferred_m2')} m2
{('<br><b>warnings:</b> ' + escape('; '.join(wa))) if wa else ''}</section>
<section><h3>Engagement (slow person-seconds within reach)</h3><table><tr><th>id</th><th>kind</th><th>sec</th><th>visitors</th></tr>{rows}</table></section>
{('<section><h3>Objects removed by track evidence</h3><table>' + ev_rows + '</table></section>') if ev_rows else ''}
<section><h3>Read this</h3><ul>{note_html}<li>Seconds assume {fps:g} fps.</li></ul></section></aside></main>
<script>document.querySelectorAll('input[data-g]').forEach(function(b){{var g=document.getElementById(b.dataset.g);function f(){{if(g)g.style.display=b.checked?'':'none'}}b.onchange=f;f()}});</script>
</body></html>"""


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--layout", type=Path, required=True)
    p.add_argument("--gt", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--badge", default="")
    p.add_argument("--note", action="append", default=[])
    p.add_argument("--fps", type=float, default=15.0)
    a = p.parse_args()
    from camera2d.entrances import load_tracks
    html = build(json.loads(a.layout.read_text()), load_tracks(a.gt), a.fps, a.badge, a.note)
    a.out.write_text(html)
    print(f"wrote {a.out} ({len(html) // 1024} KB)")


if __name__ == "__main__":
    main()
