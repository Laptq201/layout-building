from camera2d import store_scene as ss


def layout():
    return {"scene": "s", "boundary": {"polygon": [[0, 0], [4, 0], [4, 3], [0, 3]]},
            "shelves": [{"id": "S00", "polygon": [[1, 1], [2, 1], [2, 1.5], [1, 1.5]]}],
            "zone_x": [{"id": "X01", "footprints": [[[3, 2], [3.5, 2], [3.5, 2.5], [3, 2.5]]]}],
            "walkable": {"confirmed": [{"exterior": [[0, 0], [2, 0], [2, 3], [0, 3]], "holes": [[[0, 2], [1, 2], [1, 3], [0, 3]]]}]}}


def at(g, x, y):
    return g["rows"][int((y - g["y0"]) / g["cell"])][int((x - g["x0"]) / g["cell"])]


def test_grid_codes():
    L = layout()
    g = ss.floor_grid(L, L)
    assert (g["nx"], g["ny"]) == (40, 30) and all(len(r) == 40 for r in g["rows"])
    assert at(g, 0.5, 0.5) == "."          # seen
    assert at(g, 3.0, 0.5) == "?"          # inside the store, no camera
    assert at(g, 0.5, 2.5) == "?"          # hole in the seen floor
    assert at(g, 1.5, 1.2) == "#" and at(g, 3.2, 2.2) == "#"


def test_resample_step_and_gap():
    r = ss.resample([(0, 0, 0), (15, 1, 0), (60, 4, 0), (75, 5, 0)], fps=15, dt=0.5, t0_frame=0)
    assert r["start"] == 0 and len(r["xy"]) == 11
    assert r["xy"][1] == [0.5, 0.0] and r["xy"][2] == [1.0, 0.0]
    assert r["xy"][4] is None              # 3 s without a sample
    assert r["xy"][-1] == [5.0, 0.0]


def test_build_starts_at_first_frame():
    L = layout()
    S = ss.build(L, L, {"7": [(100, 1, 0.5), (115, 1.5, 0.5)]}, entry=(0, 0), stock=(0, 0), home=(0, 0))
    assert S["people"][0]["id"] == "7" and S["people"][0]["start"] == 0
    assert S["zone_x"][0]["id"] == "X01"
