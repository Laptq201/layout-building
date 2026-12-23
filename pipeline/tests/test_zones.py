"""Functional zones (camera2d.zones) on synthetic store maps and tracks, and the furniture item class."""
import cv2
import numpy as np

from camera2d.furniture import classify_items
from camera2d.vectorize_map import render
from camera2d.zones import ZONE_CELL_M, ZONE_STOP_K, build_zones
from tests.test_furniture import CAMS, TOP_Z, top_mask

ROOM = [[[0, 0], [20, 0], [20, 10], [0, 10]]]  # 20 x 10 m
ROOM_AREA = 200.0


def box(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def obs(i, poly, source="tri", kind="obstacle", **extra):
    xs, ys = np.asarray(poly, float)[:, 0], np.asarray(poly, float)[:, 1]
    return {"id": i, "kind": kind, "source": source, "polygon": poly,
            "center": [float(xs.mean()), float(ys.mean())], **extra}


def store(obstacles, outline=ROOM):
    return {"outline": outline, "obstacles": obstacles}


def stand(spots, frames=400):
    """One track per spot, standing still for `frames` frames."""
    return {f"s{i}": [(f, x, y) for f in range(frames)] for i, (x, y) in enumerate(spots)}


def walker(y=2.0, x0=1.0, x1=19.0, step=0.05):
    """A track walking across the room at height y, one point per 5 cm (one pass)."""
    xs = np.arange(x0, x1, step)
    return {"walk": [(f, float(x), y) for f, x in enumerate(xs)]}


def around(x0, y0, x1, y1, d=0.3):
    """Eight spots about d metres outside a box (inside the 0.6 m reach)."""
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return [(x0 - d, cy), (x1 + d, cy), (cx, y0 - d), (cx, y1 + d),
            (x0 - d, y0 - d), (x1 + d, y1 + d), (x0 - d, y1 + d), (x1 + d, y0 - d)]


def poly_mask(poly, shape_grid_xy):
    """Raster of a world polygon on the test grid (x0, y0, cell) for overlap checks."""
    x0, y0, cell, h, w = shape_grid_xy
    px = np.round((np.asarray(poly) - [x0, y0]) / cell).astype(np.int32)
    px[:, 1] = h - 1 - px[:, 1]
    m = np.zeros((h, w), np.uint8)
    cv2.fillPoly(m, [px], 1)
    return m


def test_close_objects_form_one_cluster_and_a_far_box_its_own_zone():
    s = store([obs(0, box(4, 4, 5, 5), source="furniture"), obs(1, box(5.4, 4, 6.4, 5), source="furniture"),
               obs(2, box(9.4, 4, 10.4, 5))])
    zones, _, _ = build_zones(s, {})
    assert sorted(z["members"] for z in zones) == [[0, 1], [2]], zones


def test_two_tri_boxes_0_4_m_apart_are_two_zones():
    s = store([obs(0, box(4, 4, 5, 5)), obs(1, box(5.4, 4, 6.4, 5))])
    zones, _, _ = build_zones(s, {})
    assert sorted(z["members"] for z in zones) == [[0], [1]], zones


def test_furniture_between_two_tri_boxes_links_all_three():
    s = store([obs(0, box(4, 4, 5, 5)), obs(1, box(5.4, 4, 6.4, 5)),
               obs(2, box(5.0, 4.2, 5.4, 4.8), source="furniture")])
    zones, _, _ = build_zones(s, {})
    assert [sorted(z["members"]) for z in zones] == [[0, 1, 2]], zones


def test_standing_next_to_a_table_is_seating():
    table = obs(0, box(9.5, 4.5, 10.5, 5.5), source="furniture", **{"class": "furniture", "z_m": 0.75})
    tracks = {**stand(around(9.5, 4.5, 10.5, 5.5), 400), **walker()}
    zones, walk, info = build_zones(store([table]), tracks)
    assert [z["kind"] for z in zones] == ["seating"], zones
    assert zones[0]["dwell_ratio"] >= 1.5 and info["walk_ref"] > 0
    assert info["stop_points"] == 8 * (400 - 2 * ZONE_STOP_K)  # 8 spots, every point but the first and last 5


def test_people_passing_a_box_on_the_outline_is_storage():
    box_at_wall = obs(0, box(0, 4, 1, 5))
    tracks = {"pass": [(f, 2.2, 0.5 + 0.05 * f) for f in range(180)]}  # one pass, 0.2 m off the box
    tracks.update(walker())
    zones, _, _ = build_zones(store([box_at_wall]), tracks)
    assert [z["kind"] for z in zones] == ["storage"], zones
    assert zones[0]["against_wall"] is True


def test_people_stopping_at_a_tri_box_is_shelving():
    shelf = obs(0, box(9, 4, 10, 5), source="tri")
    tracks = {**stand(around(9, 4, 10, 5), 400), **walker()}
    zones, _, _ = build_zones(store([shelf]), tracks)
    assert [z["kind"] for z in zones] == ["shelving"], zones


def test_people_stopping_at_a_cabinet_is_counter():
    cab = obs(0, box(9, 4, 10, 5), source="furniture", **{"class": "cabinet", "z_m": 0.9})
    tracks = {**stand(around(9, 4, 10, 5), 400), **walker()}
    zones, _, _ = build_zones(store([cab]), tracks)
    assert [z["kind"] for z in zones] == ["counter"], zones


def test_long_tri_row_with_a_small_cabinet_beside_it_is_shelving():
    # the cabinet item is smaller than the row: the main member is the row, so the kind is shelving, not counter
    row = obs(0, box(9, 4, 14, 5), source="tri")
    cab = obs(1, box(14.3, 4, 14.6, 4.3), source="furniture", **{"class": "cabinet", "z_m": 0.9})
    tracks = {**stand(around(9, 4, 14, 5), 400), **walker()}
    zones, _, _ = build_zones(store([row, cab]), tracks)
    assert [z["kind"] for z in zones] == ["shelving"], zones


def test_compact_tri_box_tagged_as_furniture_table_with_dwell_is_seating():
    tagged = obs(0, box(9, 4, 10, 5), source="tri", furn_class="furniture", furn_z=0.75)
    tracks = {**stand(around(9, 4, 10, 5), 400), **walker()}
    zones, _, _ = build_zones(store([tagged]), tracks)
    assert [z["kind"] for z in zones] == ["seating"], zones


def test_tagged_tri_box_0_4_by_1_1_m_with_dwell_is_seating():
    # a table top cut into a partial box: 0.44 m2 and 1.1 m long, under ZONE_TABLE_MAX_LEN_M
    tagged = obs(0, box(9, 4, 9.4, 5.1), source="tri", furn_class="furniture", furn_z=0.75)
    tracks = {**stand(around(9, 4, 9.4, 5.1), 400), **walker()}
    zones, _, _ = build_zones(store([tagged]), tracks)
    assert [z["kind"] for z in zones] == ["seating"], zones


def test_tagged_tri_box_0_5_by_2_0_m_with_dwell_is_shelving():
    # 2.0 m long is over ZONE_TABLE_MAX_LEN_M, so the tag does not make it a table
    tagged = obs(0, box(9, 4, 9.5, 6), source="tri", furn_class="furniture", furn_z=0.75)
    tracks = {**stand(around(9, 4, 9.5, 6), 400), **walker()}
    zones, _, _ = build_zones(store([tagged]), tracks)
    assert [z["kind"] for z in zones] == ["shelving"], zones


def test_long_tri_row_tagged_as_furniture_with_dwell_is_shelving():
    # 5 m2 is above ZONE_TABLE_MAX_M2: a long row is a shelf even when a furniture item sat on it
    tagged = obs(0, box(9, 4, 14, 5), source="tri", furn_class="furniture", furn_z=0.75)
    tracks = {**stand(around(9, 4, 14, 5), 400), **walker()}
    zones, _, _ = build_zones(store([tagged]), tracks)
    assert [z["kind"] for z in zones] == ["shelving"], zones


def test_zones_do_not_overlap_and_walkway_plus_zones_is_the_room():
    obstacles = [obs(0, box(4, 4, 5, 5)), obs(1, box(5.3, 4, 6.3, 5)), obs(2, box(6.8, 4.2, 7.8, 5.2)),
                 obs(3, box(0, 7, 1, 8)), obs(4, box(12, 2, 13, 3))]
    tracks = {**stand(around(4, 4, 5, 5), 200), **walker()}
    zones, walk, _ = build_zones(store(obstacles), tracks)
    assert len(zones) >= 3
    total = walk + sum(z["area_m2"] for z in zones)
    assert abs(total - ROOM_AREA) / ROOM_AREA < 0.01, (total, zones)
    # rasterised zone polygons must not share any cell
    grid = (-1.0, -1.0, ZONE_CELL_M, int(12 / ZONE_CELL_M), int(22 / ZONE_CELL_M))
    cover = sum(poly_mask(z["polygon"], grid).astype(int) for z in zones)
    # the contour polygons are rasterised with their border, so neighbours share a line of cells: allow that only
    assert (cover >= 2).sum() <= 0.02 * (cover >= 1).sum(), (cover >= 2).sum()


def test_render_with_zones_draws_them_and_zone_less_drawing_is_unchanged():
    obstacles = [obs(0, box(9, 4, 10, 5), source="tri")]
    base = store(obstacles)
    empty = {**base, "zones": []}
    zones, walk, info = build_zones(base, {**stand(around(9, 4, 10, 5), 400), **walker()})
    with_zones = {**base, "zones": zones, "walkway_m2": walk, "zones_info": info}
    img = render(with_zones)
    assert img.ndim == 3 and img.shape[2] == 3
    assert np.array_equal(render(base), render(empty))
    assert not np.array_equal(render(base), img)


def test_furniture_item_gets_the_class_under_its_projection():
    # a 1 m square table top at z 0.75; the goods mask is exactly its projection, cabinet mask lies far away
    inside = lambda x, y: (np.abs(x) <= 0.5) & (np.abs(y) <= 0.5)  # noqa: E731
    goods = {cid: top_mask(cam, TOP_Z, inside) for cid, cam in CAMS.items()}
    cabinet = {cid: top_mask(cam, TOP_Z, lambda x, y: (x > 3.0) & (np.abs(y) < 1.0)) for cid, cam in CAMS.items()}
    class_masks = {cid: {"goods": goods[cid], "cabinet": cabinet[cid]} for cid in CAMS}
    items = [{"id": 0, "z_m": TOP_Z, "polygon": box(-0.5, -0.5, 0.5, 0.5)}]
    classify_items(items, CAMS, class_masks)
    assert items[0]["class"] == "goods", items
    assert items[0]["class_share"] == {"goods": 1.0}


def test_furniture_item_with_no_mask_pixels_is_unknown():
    empty = {cid: {"goods": np.zeros((240, 320), bool)} for cid in CAMS}
    items = [{"id": 0, "z_m": TOP_Z, "polygon": box(-0.5, -0.5, 0.5, 0.5)}]
    classify_items(items, CAMS, empty)
    assert items[0]["class"] == "unknown" and items[0]["class_share"] == {}


def test_standing_still_counts_stopped_points_and_walking_counts_none():
    _, _, still = build_zones(store([]), {"s": [(f, 5.0, 5.0) for f in range(20)]})
    assert still["stop_points"] == 20 - 2 * ZONE_STOP_K  # 20 frames, the first and last 5 cannot be stopped
    _, _, walk = build_zones(store([]), {"w": [(f, 1.0 + 0.1 * f, 5.0) for f in range(60)]})
    assert walk["stop_points"] == 0


def test_ring_with_three_times_the_walkway_stop_density_has_ratio_about_three():
    box_tri = obs(0, box(9, 4, 10, 5), source="tri")
    lattice = [(x, y) for x in np.arange(1.0, 19.0) for y in np.arange(1.0, 9.0)
               if np.hypot(x - 9.5, y - 4.5) > 2.5]  # walkway spots, 10 stopped points each
    ring = around(9, 4, 10, 5)  # ring spots, 9 stopped points each (about 3x the walkway density per m2)
    tracks = {**{f"w{i}": [(f, x, y) for f in range(20)] for i, (x, y) in enumerate(lattice)},
              **{f"r{i}": [(f, x, y) for f in range(19)] for i, (x, y) in enumerate(ring)}}
    zones, _, info = build_zones(store([box_tri]), tracks)
    assert len(zones) == 1 and info["walk_stop_density"] > 0
    assert 2.5 <= zones[0]["dwell_ratio"] <= 3.5, zones[0]["dwell_ratio"]
