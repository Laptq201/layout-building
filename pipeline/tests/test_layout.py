import numpy as np

from camera2d.layout import birdseye, extract_layout


def test_birdseye_shape():
    img = np.zeros((480, 640, 3), dtype=np.uint8)
    pts = np.float32([[100, 100], [540, 100], [600, 460], [40, 460]])
    out = birdseye(img, pts, out_size=(300, 200))
    assert out.shape == (200, 300, 3)


def test_extract_layout_finds_line():
    img = np.zeros((300, 300, 3), dtype=np.uint8)
    img[:, 150:] = 255  # one strong vertical edge
    layout = extract_layout(img)
    assert layout.shape == img.shape
    assert (layout == 0).any()  # a line was drawn
