"""Tests for camera2d.layout_svg: transform, SVG structure of both modes, PNG output."""
import json
import xml.etree.ElementTree as ET

import numpy as np

from camera2d import layout_svg as ls
from camera2d import retail_layout as rl


def box(x0, y0, w, h):
    return [[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]]


def layout():
    obstacles = [{"id": 0, "kind": "obstacle", "source": "tri", "polygon": box(1, 1, 4, 0.8), "corners": box(1, 1, 4, 0.8)},
                 {"id": 1, "kind": "obstacle", "source": "furniture", "class": "goods", "polygon": box(6, 5, 0.6, 0.6),
                  "corners": box(6, 5, 0.6, 0.6)},
                 {"id": 2, "kind": "occluded", "source": "furniture", "polygon": box(8, 1, 0.5, 0.5), "corners": box(8, 1, 0.5, 0.5)}]
    s = {"scene": "synthetic", "outline": [box(-1, -0.5, 10, 7)], "obstacles": obstacles,
         "floor_seen": [{"exterior": box(-1, -0.5, 10, 4), "holes": []}],
         "entrances": [{"p1": [-1, 2], "p2": [-1, 3.2], "events": 5}],
         "zones": [{"id": 0, "kind": "shelving", "polygon": box(0.5, 0.5, 5, 1.8), "dwell": 3.0}]}
    return rl.build_layout(s)


def ids(root, tag="{http://www.w3.org/2000/svg}"):
    return {e.get("id") for e in root.iter() if e.get("id")}


def test_transform_round_trip_and_known_points():
    L = layout()
    fr, meta = ls.world_to_svg(L, px_per_m=50.0, margin_px=40.0)
    fwd, inv = np.array(meta["world_to_svg"]), np.array(meta["svg_to_world"])
    assert np.allclose(fwd @ inv, np.eye(3), atol=1e-9)
    b = meta["bounds_world"]
    assert np.allclose(fwd @ [b["xmin"], b["ymax"], 1], [40, 40, 1])          # top-left of the map area; +Y is up
    assert np.allclose(fwd @ [b["xmax"], b["ymin"], 1], [meta["size_px"][0] - 40, 40 + (b["ymax"] - b["ymin"]) * 50, 1])
    for x, y in ((0.0, 0.0), (3.2, 4.1)):
        p = fwd @ [x, y, 1]
        assert np.allclose(inv @ p, [x, y, 1], atol=1e-9) and np.allclose(fr.pt(x, y), p[:2], atol=0.01)
    assert abs(fwd[0, 0]) == abs(fwd[1, 1]) == 50.0       # same scale on both axes: metres stay metres


def test_both_modes_are_valid_svg_with_ids_and_the_same_map_area(tmp_path):
    L = layout()
    meta = ls.write_all(L, tmp_path, px_per_m=80.0)
    lay, ana = (ET.fromstring((tmp_path / n).read_text()) for n in ("retail_layout.svg", "retail_analytics.svg"))
    for root in (lay, ana):
        assert {"S00", "X01", "P01", "boundary"} <= ids(root)
        assert root.get("data-px-per-m") == "80"
        assert root.get("viewBox") == meta["viewBox"]
    lay_groups = {e.get("id") for e in lay.iter() if e.tag.endswith("}g")}
    ana_groups = {e.get("id") for e in ana.iter() if e.tag.endswith("}g")}
    assert "dimensions" in lay_groups and "dimensions" not in ana_groups
    assert "analytics_zones" in ana_groups and "analytics_zones" not in lay_groups and "grid" in ana_groups
    shelf = next(e for e in ana.iter() if e.get("id") == "S00")
    assert shelf.get("class") == "shelf" and float(shelf.get("data-length-m")) == 4.0 and shelf.get("data-source-id") == "0"
    assert "unverified_2" in ids(ana) and "unverified_2" not in ids(lay)       # occluded: analytics only, never Zone X
    assert (tmp_path / "retail_layout.png").stat().st_size > 5000
    assert json.loads((tmp_path / "world_to_svg.json").read_text())["units"] == "m"


def test_dimension_text_matches_the_geometry(tmp_path):
    L = layout()
    fr, _ = ls.world_to_svg(L)
    texts = [p["s"] for p in ls.build_primitives(L, "layout", fr) if p["t"] == "text"]
    assert "4.00 m" in texts and "0.80 m" in texts            # shelf length and width
    assert f"{10.0:.2f} m" in texts and f"{7.0:.2f} m" in texts   # store bounding box


def test_empty_layout_sections_do_not_crash(tmp_path):
    L = rl.build_layout({"outline": [box(0, 0, 4, 3)]})
    ls.write_all(L, tmp_path)
    ET.fromstring((tmp_path / "retail_layout.svg").read_text())
    ET.fromstring((tmp_path / "retail_analytics.svg").read_text())


def test_cli_from_store_map(tmp_path):
    import subprocess, sys
    from pathlib import Path
    s = {"scene": "cli", "outline": [box(0, 0, 6, 4)],
         "obstacles": [{"id": 3, "kind": "obstacle", "source": "tri", "polygon": box(1, 1, 3, 0.5), "corners": box(1, 1, 3, 0.5)}]}
    f = tmp_path / "store_map.json"
    f.write_text(json.dumps(s))
    src = Path(ls.__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-m", "camera2d.layout_svg", "--map", str(f), "--out", str(tmp_path / "o")],
                       capture_output=True, text=True, env={"PYTHONPATH": str(src), "PATH": ""}, timeout=120)
    assert r.returncode == 0, r.stderr
    assert {p.name for p in (tmp_path / "o").iterdir()} == {"retail_layout.json", "retail_layout.svg", "retail_layout.png",
                                                            "retail_analytics.svg", "world_to_svg.json"}
