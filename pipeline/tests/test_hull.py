"""Multi-view obstacle hull (homography.hull_support / build_bev) on a synthetic box with exact ray-cast masks."""
import numpy as np

from camera2d.calibration import Camera
from camera2d.homography import HULL_Z, Grid, _warp_h, build_bev, height_homography

W, H = 640, 360
BOX_LO, BOX_HI = np.array([-0.3, 4.0, 0.0]), np.array([0.3, 7.0, 1.5])  # 0.6 x 3 x 1.5 m box on the floor


def look_cam(cid, centre, target, f=400.0):
    """Camera at `centre` (m, Z up) looking at `target`; same convention as test_homography.make_cam."""
    centre, target = np.asarray(centre, float), np.asarray(target, float)
    fwd = target - centre
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, [0.0, 0.0, 1.0])
    right /= np.linalg.norm(right)
    down = np.cross(fwd, right)
    R = np.stack([right, down, fwd])
    Rt = np.c_[R, -R @ centre]
    K = np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]])
    return Camera(cid, K, Rt, K @ Rt, (W, H))


def ray_cast(cam, lo, hi):
    """Exact masks for one camera: (floor visible, box visible). Floor is Z = 0; the box is an AABB."""
    v, u = np.mgrid[0:H, 0:W]
    d_cam = np.linalg.inv(cam.K) @ np.c_[u.ravel(), v.ravel(), np.ones(W * H)].T
    d = (cam.Rt[:, :3].T @ d_cam).T
    C = cam.centre
    inv = 1.0 / np.where(np.abs(d) < 1e-12, 1e-12, d)
    t1, t2 = (lo - C) * inv, (hi - C) * inv
    tmin, tmax = np.minimum(t1, t2).max(1), np.maximum(t1, t2).min(1)
    box = (tmax >= tmin) & (tmin > 0)
    tf = np.where(d[:, 2] < -1e-12, -C[2] / d[:, 2], np.inf)
    floor = np.isfinite(tf) & (tf > 0) & ~(box & (tmin < tf))
    return floor.reshape(H, W), box.reshape(H, W)


CAMS = [look_cam("A", (-4.5, 2.5, 3.0), (0, 5.5, 0.5)), look_cam("B", (4.5, 2.5, 3.0), (0, 5.5, 0.5)),
        look_cam("C", (-4.5, 9.0, 3.0), (0, 5.5, 0.5)), look_cam("D", (4.5, 9.0, 3.0), (0, 5.5, 0.5))]


def scene_masks(cams):
    seg = {}
    for cam in cams:
        floor, box = ray_cast(cam, BOX_LO, BOX_HI)
        seg[cam.id] = {"floor": floor, "obstacle": box}
    return seg


def test_height_homography_matches_direct_projection():
    cam = CAMS[0]
    rng = np.random.default_rng(1)
    xy = rng.uniform(-2, 2, (50, 2))
    for z in HULL_Z:
        h = np.c_[xy, np.ones(len(xy))] @ height_homography(cam, z).T
        got = h[:, :2] / h[:, 2:]
        p = np.c_[xy, np.full(len(xy), z), np.ones(len(xy))] @ cam.P.T
        want = p[:, :2] / p[:, 2:]
        assert np.abs(got - want).max() < 0.01, z


def test_height_warp_lands_on_the_projected_cell():
    cam = CAMS[0]
    grid = Grid(-2, 2, 2, 8, 2.0)
    z, X, Y = 0.5, 0.2, 5.0
    p = height_homography(cam, z) @ np.array([X, Y, 1.0])
    u, v = np.round(p[:2] / p[2]).astype(int)
    img = np.zeros((H, W), np.uint8)
    img[v - 2:v + 3, u - 2:u + 3] = 1
    out = _warp_h(img, height_homography(cam, z), grid)
    r, c = np.nonzero(out)
    wx, wy = grid.to_world(np.c_[c, r]).T
    near = np.hypot(wx - X, wy - Y) < 0.05
    assert near.any() and (np.abs(wx - X)[near].max() < 0.05)


def test_hull_covers_the_box_footprint_and_little_else():
    cams = CAMS
    seg = scene_masks(cams)
    grid, layers, _, _ = build_bev({c.id: c for c in cams}, seg, {}, max_range=20, cm_per_px=2)
    hull = layers["hull"] > 0
    cols, rows = np.meshgrid(np.arange(grid.w), np.arange(grid.h))
    xy = grid.to_world(np.c_[cols.ravel(), rows.ravel()]).reshape(grid.h, grid.w, 2)
    foot = ((xy[..., 0] >= BOX_LO[0]) & (xy[..., 0] <= BOX_HI[0])
            & (xy[..., 1] >= BOX_LO[1]) & (xy[..., 1] <= BOX_HI[1]))
    assert (hull & foot).sum() >= 0.9 * foot.sum()
    assert (hull & ~foot).sum() <= 0.1 * foot.sum()
    assert layers["occ_votes"].max() == len(cams)


def test_floor_seen_by_another_camera_behind_the_box_is_not_hull():
    behind = look_cam("E", (0.0, 12.0, 3.0), (0, 7.5, 0.0))  # sees the floor just behind the box
    cams = CAMS + [behind]
    seg = scene_masks(cams)
    grid, layers, _, _ = build_bev({c.id: c for c in cams}, seg, {}, max_range=20, cm_per_px=2)
    r, c = np.round(grid.to_px([[0.0, 7.5]])[0]).astype(int)[::-1]  # (row, col)
    assert layers["floor_votes"][r, c] > 0
    assert layers["hull"][r, c] == 0


def test_no_obstacle_masks_gives_no_hull_layers():
    cam = CAMS[0]
    floor, _ = ray_cast(cam, BOX_LO, BOX_HI)
    _, layers, _, _ = build_bev({cam.id: cam}, {cam.id: {"floor": floor}}, {}, max_range=20, cm_per_px=2)
    assert "hull" not in layers and "occ_votes" not in layers


def test_two_cameras_on_one_side_give_no_hull_behind_the_box():
    """Bearings from a cell behind the box to two nearby cameras differ by ~7 degrees: both block the same rays,
    so the diversity test (45 deg) keeps the space behind the box out of the hull."""
    near = [look_cam("A", (-4.5, 2.5, 3.0), (0, 5.5, 0.5)), look_cam("B", (-3.5, 2.5, 3.0), (0, 5.5, 0.5))]
    grid, layers, _, _ = build_bev({c.id: c for c in near}, scene_masks(near), {}, max_range=20, cm_per_px=2)
    cols, rows = np.meshgrid(np.arange(grid.w), np.arange(grid.h))
    xy = grid.to_world(np.c_[cols.ravel(), rows.ravel()]).reshape(grid.h, grid.w, 2)
    behind = (np.abs(xy[..., 0]) < 1.0) & (xy[..., 1] > 7.2) & (xy[..., 1] < 9.0)
    assert (layers["occ_votes"][behind] >= 2).sum() > 100   # both see occupancy there ...
    assert (layers["hull"][behind] > 0).sum() == 0          # ... but not from a common angle
    _, off, _, _ = build_bev({c.id: c for c in near}, scene_masks(near), {}, max_range=20, cm_per_px=2,
                             hull_min_angle_deg=0)
    assert (off["hull"][behind] > 0).sum() > 100            # control: without the angle test it is hull


def test_cameras_90_degrees_apart_give_the_box_in_the_hull():
    """Seen from the west and from the south, the box is seen from directions 90 deg apart."""
    cams = [look_cam("W", (-4.5, 5.5, 3.0), (0, 5.5, 0.5)), look_cam("S", (0.0, 0.5, 3.0), (0, 5.5, 0.5))]
    grid, layers, _, _ = build_bev({c.id: c for c in cams}, scene_masks(cams), {}, max_range=20, cm_per_px=2)
    cols, rows = np.meshgrid(np.arange(grid.w), np.arange(grid.h))
    xy = grid.to_world(np.c_[cols.ravel(), rows.ravel()]).reshape(grid.h, grid.w, 2)
    foot = ((xy[..., 0] >= BOX_LO[0]) & (xy[..., 0] <= BOX_HI[0])
            & (xy[..., 1] >= BOX_LO[1]) & (xy[..., 1] <= BOX_HI[1]))
    hull = layers["hull"] > 0
    assert (hull & foot).sum() >= 0.8 * foot.sum()
