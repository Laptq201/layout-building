import json

import cv2
import numpy as np
import pytest

from camera2d.evaluate_map import MapFrame, evaluate, run, walked_mask

S = 20.0
FRAME = MapFrame(tx=1.0, ty=1.0, scale=S, height=400)


def _store() -> dict:
    return {"outline": [[[0, 0], [10, 0], [10, 8], [0, 8]]],
            "obstacles": [{"kind": "rack", "polygon": [[4, 3], [6, 3], [6, 4], [4, 4]]}],
            "walls": [{"kind": "wall", "p1": [0, 0], "p2": [10, 0], "length_m": 10.0},
                      {"kind": "wall", "p1": [0, 2], "p2": [10, 2], "length_m": 10.0}]}


def _gt(n: int = 200) -> dict:
    """One person walking x 1 -> 9 m along y = 5 m, every frame."""
    return {str(k): [{"object id": 1, "3d location": [1 + 8 * k / (n - 1), 5.0, 0.0],
                      "3d bounding box scale": [0.5, 0.5, 1.7]}] for k in range(n)}


def _map_scene() -> np.ndarray:
    """Room x 0..10 m, y 0..8 m on a dark map with floor markings (for registration-free metrics)."""
    rng = np.random.default_rng(0)
    img = np.full((400, 400, 3), 10, np.uint8)
    cv2.fillPoly(img, [np.round(FRAME.to_px([[0, 0], [10, 0], [10, 8], [0, 8]])).astype(np.int32)], (120, 120, 120))
    for _ in range(60):
        a = FRAME.to_px([rng.uniform(0.5, 9.5, 2)])[0]
        b = FRAME.to_px([rng.uniform(0.5, 7.5, 2)])[0]
        cv2.line(img, tuple(int(v) for v in a), tuple(int(v) for v in b), (220, 220, 220), 2)
    return img


def test_mapless_scene_gives_walkway_metrics_and_overlay(tmp_path):
    scene, bev = tmp_path / "scene", tmp_path / "bev"
    scene.mkdir()
    bev.mkdir()
    (scene / "ground_truth.json").write_text(json.dumps(_gt()))
    (bev / "store_map.json").write_text(json.dumps(_store()))
    res = run(scene, bev)
    assert res["map"] is False
    assert set(res) == {"outline_m2", "walkways", "map"}
    assert 78 < res["outline_m2"] < 82
    assert res["walkways"]["coverage"] > 0.9 and res["walkways"]["false_obstacle"] == 0
    assert res["walkways"]["obstacle_on_walkway"] == 0
    saved = json.loads((bev / "eval.json").read_text())
    assert saved == json.loads(json.dumps(res))
    overlay = cv2.imread(str(bev / "eval_overlay.png"))
    assert overlay is not None and overlay.ndim == 3
    assert overlay[0, 0].tolist() == [40, 40, 40]       # uniform grey canvas corner


def test_map_scene_keeps_full_metrics(tmp_path):
    scene, bev = tmp_path / "scene", tmp_path / "bev"
    scene.mkdir()
    bev.mkdir()
    cv2.imwrite(str(scene / "map.png"), _map_scene())
    (scene / "calibration.json").write_text(json.dumps(
        {"sensors": [{"translationToGlobalCoordinates": {"x": 1.0, "y": 1.0}, "scaleFactor": 20.0}]}))
    (scene / "ground_truth.json").write_text(json.dumps(_gt()))
    (bev / "store_map.json").write_text(json.dumps(_store()))
    res = run(scene, bev)
    assert "map" not in res
    assert {"outline_m2", "room_m2", "outline_inside_room", "room_covered", "walkways", "walls"} <= set(res)
    img = _map_scene()
    walked = walked_mask(_gt(), FRAME, img.shape[:2], 10)
    expected, _ = evaluate(_store(), img, FRAME, walked)
    assert res == json.loads(json.dumps(expected))
    assert res["walls"]["per_wall"][0]["median_cm"] <= 10


def test_no_map_and_no_ground_truth_exits(tmp_path):
    scene, bev = tmp_path / "scene", tmp_path / "bev"
    scene.mkdir()
    bev.mkdir()
    (bev / "store_map.json").write_text(json.dumps(_store()))
    with pytest.raises(SystemExit):
        run(scene, bev)
