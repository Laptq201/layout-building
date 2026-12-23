"""A furniture footprint wins over small non-shelf tri boxes inside it (table legs), not over shelves."""
import numpy as np
from camera2d import vectorize_map as vm

BEV = {"x0": 0.0, "y1": 10.0, "cm_per_px": 2.0}      # 50 px per metre


def box_px(x, y, w, h):                               # world metres (x, y up) -> map px polygon
    return np.array([[x * 50, (10 - y) * 50], [(x + w) * 50, (10 - y) * 50],
                     [(x + w) * 50, (10 - y - h) * 50], [x * 50, (10 - y - h) * 50]], float)


def item(x, y, w, h):
    return {"shape": "box", "z_m": 0.75, "class": "furniture",
            "polygon": [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]}


def run(items, tri_boxes):
    existing = [{"kind": "obstacle", "source": "tri", "polygon_px": b} for b in tri_boxes]
    outline = [np.array([[0, 0], [500, 0], [500, 500], [0, 500]], np.float32)]
    out = vm._furniture_obstacles(items, existing, outline, 2.0, BEV, (500, 500))
    return out, existing


def test_small_square_tri_box_inside_a_table_is_replaced():
    out, ex = run([item(2.0, 5.0, 1.2, 1.2)], [box_px(2.4, 5.4, 0.5, 0.5)])
    assert len(out) == 1 and ex[0].get("replaced_by_furniture")


def test_shelf_like_tri_box_still_blocks_the_item():
    out, ex = run([item(2.0, 5.0, 4.5, 1.2)], [box_px(2.2, 5.4, 4.0, 0.4)])
    assert out == [] and not ex[0].get("replaced_by_furniture")


def test_item_of_the_same_size_as_the_tri_box_is_skipped_as_before():
    out, ex = run([item(2.0, 5.0, 0.6, 0.6)], [box_px(2.0, 5.0, 0.6, 0.6)])
    assert out == [] and not ex[0].get("replaced_by_furniture")
