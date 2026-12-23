import cv2
import numpy as np

from camera2d.evaluate_map import MapFrame, evaluate, room_interior, texture_to_map, registration_shift

S = 20.0  # px per metre
FRAME = MapFrame(tx=1.0, ty=1.0, scale=S, height=400)   # world (-1..19, -1..19) m -> 400 x 400 px


def scene():
    """Room x 0..10 m, y 0..8 m on a dark map; a 2 x 1 m rack at x 4..6, y 3..4."""
    rng = np.random.default_rng(0)
    img = np.full((400, 400, 3), 10, np.uint8)
    room = np.round(FRAME.to_px([[0, 0], [10, 0], [10, 8], [0, 8]])).astype(np.int32)
    cv2.fillPoly(img, [room], (120, 120, 120))
    for _ in range(60):  # floor markings to register against
        a, b = FRAME.to_px([rng.uniform(0.5, 9.5, 2)])[0], FRAME.to_px([rng.uniform(0.5, 7.5, 2)])[0]
        cv2.line(img, tuple(int(v) for v in a), tuple(int(v) for v in b), (220, 220, 220), 2)
    rack = [[4, 3], [6, 3], [6, 4], [4, 4]]
    store = {"outline": [[[0, 0], [10, 0], [10, 8], [0, 8]]],
             "obstacles": [{"kind": "rack", "polygon": rack}],
             "walls": [{"kind": "wall", "p1": [0, 0], "p2": [10, 0], "length_m": 10.0},
                       {"kind": "wall", "p1": [0, 2], "p2": [10, 2], "length_m": 10.0}]}  # 2 m off: wrong
    return img, store


def test_frame_roundtrip_and_y_flip():
    xy = np.array([[0.0, 0.0], [3.5, -0.5]])
    uv = FRAME.to_px(xy)
    assert np.allclose(uv[0], [20, 380]) and uv[1, 1] > uv[0, 1]   # smaller y -> lower in the image
    assert np.allclose(FRAME.to_world(uv), xy)


def test_room_walls_and_walkways():
    img, store = scene()
    assert abs(room_interior(img).sum() / S ** 2 - 80) < 5   # 80 m2 + the drawn border pixels
    walked = np.zeros(img.shape[:2], bool)
    u, v = np.round(FRAME.to_px([[1, 5], [9, 5]])).astype(int)       # a walkway along y = 5 (free)
    walked[v[1] - 5:v[1] + 5, u[0]:u[0] + 160] = True
    res, overlay = evaluate(store, img, FRAME, walked)
    assert overlay.shape == img.shape
    assert res["outline_inside_room"] > 0.97 and res["room_covered"] > 0.95
    assert res["walkways"]["coverage"] > 0.99 and res["walkways"]["false_obstacle"] == 0
    good, bad = res["walls"]["per_wall"]
    assert good["median_cm"] <= 10 and bad["median_cm"] > 150
    assert res["walls"]["within_25cm_m"] == 10.0
    assert 34 < res["walls"]["perimeter_m"] < 44   # 10 + 8 + 10 + 8 m, plus floor markings drawn past the edge
    assert 0.25 < res["walls"]["perimeter_within_50cm"] < 0.4        # only the bottom 10 m (+ bits of the sides)

    on_rack = walked.copy()
    (u, v), = np.round(FRAME.to_px([[5, 3.5]])).astype(int)
    on_rack[v - 3:v + 3, u - 3:u + 3] = True                          # someone walks "through" the rack
    res2, _ = evaluate(store, img, FRAME, on_rack)
    assert res2["walkways"]["obstacle_on_walkway"] > 0 and res2["walkways"]["obstacle_core_on_walkway"] > 0
    rim = walked.copy()
    (u, v), = np.round(FRAME.to_px([[4.05, 3.5]])).astype(int)
    rim[v - 2:v + 2, u - 1:u + 1] = True                              # only brushes the rack's edge
    res3, _ = evaluate(store, img, FRAME, rim)
    assert res3["walkways"]["obstacle_on_walkway"] > 0 and res3["walkways"]["obstacle_core_on_walkway"] == 0


def test_registration_recovers_a_known_offset():
    img, _ = scene()
    cm = 5.0                                                          # texture grid: 5 cm / px
    x0, y1 = -0.5, 8.5
    # build the "step-3 texture" from map.png itself, shifted by +0.30 m in x and -0.20 m in y
    k = cm / 100 * S
    (u0, v0), = FRAME.to_px([[x0 - 0.30, y1 + 0.20]])
    A = np.float32([[k, 0, u0], [0, k, v0]])
    tex = cv2.warpAffine(img, A, (int(11 / 0.05), int(9.5 / 0.05)), flags=cv2.WARP_INVERSE_MAP | cv2.INTER_LINEAR)
    warped, valid = texture_to_map(tex, x0, y1, cm, FRAME, img.shape[:2])
    r = registration_shift(img, warped, valid, FRAME)
    assert r["response"] > 0.1
    assert abs(r["shift_cm"][0] + 30) < 6 and abs(r["shift_cm"][1] - 20) < 6
