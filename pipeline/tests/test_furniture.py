"""Furniture footprints (camera2d.furniture) on a synthetic table with exact ray-cast masks, and its vectorize step."""
import cv2
import numpy as np

from camera2d.calibration import Camera
from camera2d.furniture import FURN_CIRCLE_FILL, _shape_item, footprints, see_through, sweep
from camera2d.homography import Grid
from camera2d.vectorize_map import _world_px, vectorize

W, H, F = 320, 240, 400.0
TOP_Z = 0.75  # the table top
GRID = Grid(-2.5, 2.5, -2.5, 2.5, 2.0)  # 2 cm/px over a 5 x 5 m square around the table

def look_cam(cid, centre, target):
    """Camera at `centre` (m, Z up) looking at `target`; same convention as test_hull.look_cam."""
    centre, target = np.asarray(centre, float), np.asarray(target, float)
    fwd = target - centre
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, [0.0, 0.0, 1.0])
    right /= np.linalg.norm(right)
    down = np.cross(fwd, right)
    R = np.stack([right, down, fwd])
    Rt = np.c_[R, -R @ centre]
    K = np.array([[F, 0, W / 2], [0, F, H / 2], [0, 0, 1]])
    return Camera(cid, K, Rt, K @ Rt, (W, H))

def top_mask(cam, z, inside):
    """Pixels whose ray hits the plane Z = z inside `inside(x, y) -> bool`: what the camera sees of a horizontal top."""
    v, u = np.mgrid[0:H, 0:W]
    d_cam = np.linalg.inv(cam.K) @ np.c_[u.ravel(), v.ravel(), np.ones(W * H)].T
    d = (cam.Rt[:, :3].T @ d_cam).T
    dz = np.where(np.abs(d[:, 2]) < 1e-12, 1e-12, d[:, 2])
    t = (z - cam.centre[2]) / dz
    hit = cam.centre[None, :] + t[:, None] * d
    ok = (d[:, 2] < 0) & inside(hit[:, 0], hit[:, 1])
    return ok.reshape(H, W)

CAMS = {c.id: c for c in [look_cam("A", (-4, -4, 3), (0, 0, 0.75)), look_cam("B", (4, -4, 3), (0, 0, 0.75)),
                          look_cam("C", (4, 4, 3), (0, 0, 0.75)), look_cam("D", (-4, 4, 3), (0, 0, 0.75))]}

def table_masks(inside, cams=CAMS):
    return {cid: top_mask(cam, TOP_Z, inside) for cid, cam in cams.items()}

def region(grid, inside):
    """(h, w) bool: cells whose world (X, Y) satisfies inside(X, Y)."""
    cols, rows = np.meshgrid(np.arange(grid.w), np.arange(grid.h))
    xy = grid.to_world(np.c_[cols.ravel(), rows.ravel()])
    return inside(xy[:, 0], xy[:, 1]).reshape(grid.h, grid.w)

def run(masks, cams=CAMS):
    # dilate_px=1: the masks are exact renders, so the default 3 px tolerance would grow a 1 m table by ~10 cm
    occ, ratio = sweep(cams, masks, GRID, max_range=12.0, dilate_px=1)
    return occ, ratio, footprints(occ, ratio, np.zeros((GRID.h, GRID.w), bool), GRID)

def test_square_table_top_gives_one_footprint_at_its_height():
    _, _, items = run(table_masks(lambda x, y: (np.abs(x) <= 0.5) & (np.abs(y) <= 0.5)))
    assert len(items) == 1, [(i["center"], i["size_m"]) for i in items]
    it = items[0]
    assert it["z_m"] in (0.6, 0.75, 0.9)
    assert np.hypot(*it["center"]) < 0.1
    assert abs(it["area_m2"] - 1.0) < 0.3

def test_disc_table_is_a_circle():
    _, _, items = run(table_masks(lambda x, y: x * x + y * y <= 0.25))
    assert len(items) == 1 and items[0]["shape"] == "circle", items
    assert abs(items[0]["radius_m"] - 0.5) < 0.1
    assert len(items[0]["polygon"]) == 24

def test_long_box_is_a_rect_of_its_size():
    _, _, items = run(table_masks(lambda x, y: (np.abs(x) <= 0.8) & (np.abs(y) <= 0.3)))
    assert len(items) == 1 and items[0]["shape"] == "rect", items
    long, short = items[0]["size_m"]
    assert abs(long - 1.6) < 0.15 and abs(short - 0.6) < 0.15

def test_cells_marked_free_are_removed():
    masks = table_masks(lambda x, y: (np.abs(x) <= 0.5) & (np.abs(y) <= 0.5))
    occ, ratio = sweep(CAMS, masks, GRID, max_range=12.0, dilate_px=1)
    free = region(GRID, lambda x, y: (np.abs(x) <= 1.0) & (np.abs(y) <= 1.0))
    assert footprints(occ, ratio, free, GRID) == []

def test_one_camera_alone_gives_no_furniture():
    masks = {cid: np.zeros((H, W), bool) for cid in CAMS}
    masks["A"] = top_mask(CAMS["A"], TOP_Z, lambda x, y: (np.abs(x) <= 0.5) & (np.abs(y) <= 0.5))
    _, _, items = run(masks)
    assert items == []

def ragged_disc(x, y):
    """Disc of radius 0.5 m with four 30-degree sectors bitten out (raw pixel fill ~0.67)."""
    ang = np.arctan2(y, x)
    bites = [np.abs(np.angle(np.exp(1j * (ang - c)))) < np.radians(15) for c in (0, np.pi / 2, np.pi, -np.pi / 2)]
    return (x * x + y * y <= 0.25) & ~np.any(bites, axis=0)

def test_ragged_disc_is_a_circle_from_its_hull():
    foot = region(GRID, ragged_disc)
    pts = np.c_[np.nonzero(foot)[1], np.nonzero(foot)[0]].astype(np.float32)
    _, r_px = cv2.minEnclosingCircle(pts)
    assert len(pts) / (np.pi * r_px * r_px) < FURN_CIRCLE_FILL  # the raw pixels alone would not be a circle
    it = _shape_item(foot, GRID, 0.75, 0.9, 0)
    assert it["shape"] == "circle", it
    assert abs(it["radius_m"] - 0.5) < 0.1
    assert np.hypot(*it["center"]) < 0.05

def tri_bev(cm: float = 5.0, size: int = 400) -> dict:
    """The tri test bev: a 20 x 20 m room at 5 cm/px with two floor-hole obstacles."""
    floor = np.ones((size, size), np.uint8)
    floor[160:240, 94:106] = 0
    floor[160:240, 250:262] = 0
    return {"floor_votes": floor, "obstacle_contact": np.zeros((size, size), np.uint8),
            "wall_contact": np.zeros((size, size), np.uint8), "x0": np.float64(0), "y1": np.float64(20),
            "cm_per_px": np.float64(cm), "tri_xyz": np.zeros((0, 3))}

def furn_item(cx: float, cy: float, sx: float = 1.0, sy: float = 0.6) -> dict:
    """A furniture.py rect item (world m) centred at (cx, cy), axis-aligned."""
    poly = [[cx - sx / 2, cy - sy / 2], [cx + sx / 2, cy - sy / 2], [cx + sx / 2, cy + sy / 2], [cx - sx / 2, cy + sy / 2]]
    return {"id": 0, "shape": "rect", "center": [cx, cy], "size_m": [sx, sy], "angle_deg": 0.0, "polygon": poly,
            "z_m": 0.75, "area_m2": round(sx * sy, 3), "mean_ratio": 0.9}

def test_vectorize_adds_furniture_obstacle_only_when_given():
    base = vectorize(tri_bev(), "synthetic", obstacle_source="tri")
    none = vectorize(tri_bev(), "synthetic", obstacle_source="tri", furniture=None)
    assert none["obstacles"] == base["obstacles"] and "furniture" not in none["counts"]

    store = vectorize(tri_bev(), "synthetic", obstacle_source="tri", furniture=[furn_item(9.0, 15.0)])
    furn = [o for o in store["obstacles"] if o["source"] == "furniture"]
    assert len(furn) == 1, [(o["center"], o["size_m"]) for o in furn]
    o = furn[0]
    assert o["kind"] == "obstacle" and o["shape"] == "rect" and o["z_m"] == 0.75
    assert np.hypot(o["center"][0] - 9.0, o["center"][1] - 15.0) < 0.05
    assert abs(o["area_m2"] - 0.6) < 0.05
    assert store["counts"]["furniture"] == 1

def test_furniture_half_a_metre_outside_the_outline_grows_the_store_rectangle():
    base = vectorize(tri_bev(), "synthetic", obstacle_source="tri")
    store = vectorize(tri_bev(), "synthetic", obstacle_source="tri", furniture=[furn_item(20.5, 10.0)])
    furn = [o for o in store["obstacles"] if o["source"] == "furniture"]
    assert len(furn) == 1, [(o["center"], o["size_m"]) for o in furn]
    assert store["counts"]["furniture"] == 1
    outline = np.asarray(store["outline"][0], np.float32)
    assert cv2.pointPolygonTest(outline, (20.5, 10.0), False) >= 0, store["outline"]
    assert store["floor_outline_m2"] > base["floor_outline_m2"]

def test_furniture_three_metres_outside_the_outline_is_not_added():
    base = vectorize(tri_bev(), "synthetic", obstacle_source="tri")
    store = vectorize(tri_bev(), "synthetic", obstacle_source="tri", furniture=[furn_item(23.0, 10.0)])
    assert not [o for o in store["obstacles"] if o["source"] == "furniture"]
    assert store["counts"]["furniture"] == 0
    assert store["floor_outline_m2"] == base["floor_outline_m2"]

def tri_shelf(bev: dict, x0: float, y0: float, x1: float, y1: float) -> dict:
    """A tri shelf box (world m) as tri_obstacles returns it, in map px."""
    corners = _world_px(np.array([[x0, y0, 0], [x1, y0, 0], [x1, y1, 0], [x0, y1, 0]], float), bev)
    return {"kind": "obstacle", "source": "tri", "corners_px": corners, "size_px": corners.max(0) - corners.min(0),
            "polygon_px": corners, "area_px": float(cv2.contourArea(corners.astype(np.float32))),
            "contact_clusters": 0, "faces": [], "thickness_m": 0.5, "points": np.zeros((0, 3))}

def vectorize_with_shelf(monkeypatch, item: dict, shelf: tuple[float, float, float, float]) -> dict:
    """vectorize on tri_bev with one tri shelf box (patched in for tri_obstacles) and one furniture item."""
    import camera2d.vectorize_map as vm
    bev = tri_bev()
    x0, y0, x1, y1 = shelf  # a shelf is not seen floor: clear the votes under it (5 cm px, y up)
    bev["floor_votes"][int((20 - y1) / 0.05):int((20 - y0) / 0.05), int(x0 / 0.05):int(x1 / 0.05)] = 0
    info = {"d_est_m": vm.TRI_D_DEFAULT_M, "d_source": "default", "pairs": 0, "faces": 0}
    monkeypatch.setattr(vm, "tri_obstacles", lambda xyz, b, a, cm: ([tri_shelf(b, *shelf)], info))
    return vectorize(bev, "synthetic", obstacle_source="tri", furniture=[item])

def test_furniture_overlapping_a_shelf_box_by_30_percent_is_not_added(monkeypatch):
    # shelf 9..11 x 14..16 m; the 1 m wide item covers 10.7..11.7: 30 % of its area lies in the shelf
    store = vectorize_with_shelf(monkeypatch, furn_item(11.2, 15.0), (9.0, 14.0, 11.0, 16.0))
    assert [o["source"] for o in store["obstacles"]].count("tri") == 1
    assert not [o for o in store["obstacles"] if o["source"] == "furniture"]
    assert store["counts"]["furniture"] == 0

def test_furniture_overlapping_a_shelf_box_by_10_percent_is_kept(monkeypatch):
    store = vectorize_with_shelf(monkeypatch, furn_item(11.4, 15.0), (9.0, 14.0, 11.0, 16.0))  # 10.9..11.9
    assert len([o for o in store["obstacles"] if o["source"] == "furniture"]) == 1

def test_long_furniture_across_a_small_shelf_end_is_skipped_by_the_box_share(monkeypatch):
    # the item (4 x 1 m) covers only 12 % of its own area, but half of the 1 x 1 m shelf box
    store = vectorize_with_shelf(monkeypatch, furn_item(10.9, 15.0, sx=4.0, sy=1.0), (9.0, 14.0, 10.0, 15.0))
    assert not [o for o in store["obstacles"] if o["source"] == "furniture"]

def test_skipped_furniture_tags_the_shelf_box_it_overlaps_in_the_store(monkeypatch):
    # the 30 % overlap item is dropped, but its class and height reach the shelf box it sits on
    item = furn_item(11.2, 15.0)
    item["class"] = "furniture"
    store = vectorize_with_shelf(monkeypatch, item, (9.0, 14.0, 11.0, 16.0))
    tri = [o for o in store["obstacles"] if o["source"] == "tri"]
    assert len(tri) == 1 and tri[0]["furn_class"] == "furniture" and tri[0]["furn_z"] == 0.75, tri
    assert not [o for o in store["obstacles"] if o["source"] == "furniture"]

def test_skipped_furniture_without_class_leaves_the_shelf_box_untagged(monkeypatch):
    store = vectorize_with_shelf(monkeypatch, furn_item(11.2, 15.0), (9.0, 14.0, 11.0, 16.0))
    tri = [o for o in store["obstacles"] if o["source"] == "tri"]
    assert len(tri) == 1 and "furn_class" not in tri[0] and "furn_z" not in tri[0]

def test_furniture_fully_inside_a_shelf_box_still_tags_it(monkeypatch):
    # the item covers 100 % of its area inside the 2 x 2 m box: the tri rule runs first, so the box gets the tag
    item = furn_item(10.0, 15.0, sx=0.6, sy=0.6)
    item["class"] = "furniture"
    store = vectorize_with_shelf(monkeypatch, item, (9.0, 14.0, 11.0, 16.0))
    tri = [o for o in store["obstacles"] if o["source"] == "tri"]
    assert len(tri) == 1 and tri[0]["furn_class"] == "furniture" and tri[0]["furn_z"] == 0.75, tri
    assert not [o for o in store["obstacles"] if o["source"] == "furniture"]


def square(x, y):
    return (np.abs(x) <= 0.5) & (np.abs(y) <= 0.5)


def test_see_through_real_top_hides_the_floor():
    masks = table_masks(square)
    _, _, items = run(masks)
    floor = {cid: ~m for cid, m in masks.items()}  # each camera sees floor everywhere but on the top
    see_through(items, CAMS, floor)
    assert len(items) == 1 and set(items[0]["floor_through"]) == set(CAMS)
    assert items[0]["floor_through_max"] <= 0.2  # the footprint edge overhangs the top by a raster cell


def test_see_through_flags_a_ghost_one_camera_sees_floor_through():
    masks = table_masks(square)
    _, _, items = run(masks)
    floor = {cid: ~m for cid, m in masks.items()}
    floor["C"] = np.ones((H, W), bool)  # camera C looks at the spot and sees floor: nothing stands there
    see_through(items, CAMS, floor)
    assert items[0]["floor_through"]["C"] == 1.0 and items[0]["floor_through_max"] == 1.0


def test_see_through_skips_cameras_that_hold_too_little_of_the_top():
    item = {"polygon": [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]], "z_m": TOP_Z}
    see_through([item], CAMS, {"A": np.ones((H, W), bool)}, min_px=10 ** 9)
    assert item["floor_through"] == {} and item["floor_through_max"] == 0.0
