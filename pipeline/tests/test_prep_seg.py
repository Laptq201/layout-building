import numpy as np

from camera2d.data_prep import median_background, object_mask
from camera2d.segmentation import contact_edges, merge_classes, resolve_overlaps


def test_object_mask_from_gt_boxes():
    gt = {"5": [{"2d bounding box visible": {"Camera_0001": [10, 20, 30, 40]}}]}
    m = object_mask(gt, 5, "Camera_0001", (100, 100), pad=0)
    assert m[20:41, 10:31].all() and m.sum() == 21 * 21
    assert not object_mask(gt, 5, "Camera_0002", (100, 100)).any()
    assert not object_mask(gt, 6, "Camera_0001", (100, 100)).any()


def test_median_removes_person_even_if_present_most_frames():
    bg = np.full((40, 40, 3), 100, np.uint8)
    frames, masks = [], []
    for t in range(10):
        f = bg.copy()
        if t < 7:  # "person" standing in the same spot in 70% of frames
            f[10:20, 10:20] = 255
        frames.append(f)
        m = np.zeros((40, 40), bool)
        if t < 7:
            m[10:20, 10:20] = True
        masks.append(m)
    assert (median_background(frames)[15, 15] == 255).all()  # plain median fails
    assert (median_background(frames, masks, rows=7) == 100).all()  # GT mask fixes it


def test_median_all_masked_falls_back():
    frames = [np.full((4, 4, 3), 50, np.uint8) for _ in range(3)]
    masks = [np.ones((4, 4), bool) for _ in range(3)]
    assert (median_background(frames, masks) == 50).all()


def test_contact_edges_keep_bottom_drop_sides():
    floor = np.zeros((20, 20), bool)
    floor[12:, :] = True
    floor[:, :5] = True  # floor visible beside the shelf too
    shelf = np.zeros((20, 20), bool)
    shelf[3:12, 5:15] = True
    e = contact_edges(shelf, floor, reach=3)
    assert e[11, 5:15].all()  # bottom row touches floor
    assert e.sum() == 10  # no side pixels


def test_merge_and_overlap():
    h, w = 10, 10
    a = np.zeros((1, h, w), bool); a[0, 5:] = True
    b = np.zeros((1, h, w), bool); b[0, 5:7, :3] = True
    per = {"floor": {"masks": a, "scores": np.array([0.9])},
           "shelf": {"masks": b, "scores": np.array([0.8])},
           "storage rack": {"masks": np.zeros((0, h, w), bool), "scores": np.array([])}}
    merged = merge_classes(per, (h, w), {"floor": ["floor"], "shelf": ["shelf", "storage rack"]})
    assert merged["shelf"]["scores"] == [0.8]
    res = resolve_overlaps({k: v["mask"] for k, v in merged.items()})
    assert not (res["floor"] & res["shelf"]).any()


def test_filter_drops_floor_grabbing_objects():
    from camera2d.segmentation import filter_instances
    h, w = 20, 20
    floor = np.zeros((1, h, w), bool); floor[0, 10:] = True
    huge = np.zeros((h, w), bool); huge[10:] = True          # "cabinet" that is really the floor
    small = np.zeros((h, w), bool); small[2:9, 2:6] = True    # real object above the floor
    classes = {"floor": ["floor"], "cabinet": ["cabinet"]}
    per = {"floor": {"masks": floor, "scores": np.array([0.9]), "boxes": np.array([[0, 10, 20, 20]])},
           "cabinet": {"masks": np.stack([huge, small]), "scores": np.array([0.5, 0.6]),
                       "boxes": np.array([[0, 0, 20, 20], [2, 2, 6, 9]])}}
    kept, dropped = filter_instances(per, (h, w), classes)
    assert dropped == {"cabinet": 1}
    assert len(kept["cabinet"]["masks"]) == 1 and kept["cabinet"]["scores"][0] == 0.6
    assert len(kept["floor"]["masks"]) == 1  # stuff classes untouched


def test_filter_keeps_big_object_near_camera():
    from camera2d.segmentation import filter_instances
    h, w = 20, 20
    floor = np.zeros((1, h, w), bool); floor[0, 17:] = True
    rack = np.zeros((1, h, w), bool); rack[0, 1:18, 1:19] = True  # fills the frame, stands on the floor
    per = {"floor": {"masks": floor, "scores": np.array([0.9]), "boxes": np.array([[0, 17, 20, 20]])},
           "pallet rack": {"masks": rack, "scores": np.array([0.7]), "boxes": np.array([[1, 1, 19, 18]])}}
    kept, dropped = filter_instances(per, (h, w), {"floor": ["floor"], "shelf": ["pallet rack"]})
    assert dropped == {"pallet rack": 0} and len(kept["pallet rack"]["masks"]) == 1


def test_fill_hull_turns_rack_frame_into_block():
    from camera2d.segmentation import contact_edges, fill_hull
    frame = np.zeros((30, 30), bool)
    frame[5:20, 5] = frame[5:20, 24] = True    # two uprights
    frame[5, 5:25] = frame[12, 5:25] = True    # two beams
    block = fill_hull(frame)
    assert block[8:19, 6:24].all()             # interior (goods) now covered
    floor = np.zeros((30, 30), bool); floor[20:] = True
    assert contact_edges(frame, floor).sum() == 2      # frame: only the two feet touch the floor
    assert contact_edges(block, floor).sum() == 20     # block: the whole front edge


def test_wall_contact_from_the_floor_side():
    from camera2d.segmentation import contact_edges, wall_contact_edges
    h, w = 100, 120
    floor = np.zeros((h, w), bool)
    floor[60:] = True                                  # floor ends at row 60 across the image
    wall = np.zeros((h, w), bool)
    wall[10:100, 0:40] = True                          # (a) wall mask bleeds down over the floor
    wall[10:50, 40:80] = True                          # (b) 10 px unlabelled gap above the floor edge
    rack = np.zeros((h, w), bool)
    rack[30:60, 80:120] = True                         # (c) a rack stands on the floor, wall behind it
    wall[0:30, 80:120] = True
    old = contact_edges(wall, floor)
    new = wall_contact_edges(wall, floor, rack, reach=25)
    assert old[:, :40].sum() == 0 and old[:, 40:80].sum() == 0   # the old rule misses both
    assert new[60, 0:40].all() and new[60, 40:80].all()          # floor edge row, under the wall
    assert not new[:, 80:].any()                                 # rack in front: not a wall
    assert new.sum() == 80
    assert not wall_contact_edges(wall, floor, rack, reach=5)[:, 40:80].any()   # gap > reach
    assert not wall_contact_edges(wall, floor, rack)[:, 40:80].any()   # default 8 % of 100 px = 8 < 10
