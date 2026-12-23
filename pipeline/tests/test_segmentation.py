from camera2d.segmentation import CLASSES, COLORS, OBSTACLE


def test_furniture_is_a_prompted_obstacle_class():
    assert CLASSES["furniture"] == ["table", "desk", "shopping cart"]
    assert "furniture" in OBSTACLE
    assert "furniture" in COLORS
    assert set(OBSTACLE) <= set(CLASSES)
