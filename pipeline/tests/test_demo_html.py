"""Tests for camera2d.demo_html."""
from camera2d import demo_html as dh
from camera2d import retail_layout as rl
from camera2d import track_refine as tr
from tests.test_track_refine import STORE, tracks


def test_page_has_layers_tables_and_badge():
    ev = tr.evaluate(STORE, tracks())
    L = rl.build_layout(STORE, persistence=ev, walked=tr.walked_polygons(tracks()))
    html = dh.build(L, tracks(), 10, "SIMULATED test", ["note one"], ev)
    assert html.startswith("<!DOCTYPE html>") and "SIMULATED test" in html and "note one" in html
    for g in ("heat_density", "heat_dwell", "flow", "unverified"):
        assert f'id="{g}"' in html and f'data-g="{g}"' in html
    assert "removed #1" in html and "tracked persons" in html and "<svg" in html and html.count("<svg") == 1
