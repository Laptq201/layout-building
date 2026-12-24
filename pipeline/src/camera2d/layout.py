"""Image -> 2D layout pipeline (starting point).

Current baseline: perspective warp to a top-down (bird's-eye) view using 4
points that map to a rectangle on the ground plane, then edge extraction to
get a rough 2D layout. Replace / extend each stage as the project evolves
(e.g. depth estimation, segmentation, multi-view stitching).

Usage:
    python -m camera2d.layout data/raw/frame.png --points x1,y1 x2,y2 x3,y3 x4,y4
Points order: top-left, top-right, bottom-right, bottom-left (in the image).
"""
from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

OUT_DIR = Path(__file__).resolve().parents[2] / "data" / "output"


def birdseye(image: np.ndarray, src_pts: np.ndarray, out_size: tuple[int, int] = (600, 600)) -> np.ndarray:
    """Warp the quad `src_pts` (4x2, TL/TR/BR/BL) onto a top-down rectangle."""
    w, h = out_size
    dst = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    H = cv2.getPerspectiveTransform(np.float32(src_pts), dst)
    return cv2.warpPerspective(image, H, (w, h))


def extract_layout(topdown: np.ndarray) -> np.ndarray:
    """Very simple layout: Canny edges + straight lines drawn on a blank canvas."""
    gray = cv2.cvtColor(topdown, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)
    canvas = np.full_like(topdown, 255)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=60, minLineLength=40, maxLineGap=10)
    if lines is not None:
        for x1, y1, x2, y2 in lines.reshape(-1, 4):  # shape differs across OpenCV versions
            cv2.line(canvas, (int(x1), int(y1)), (int(x2), int(y2)), (0, 0, 0), 2)
    return canvas


def _parse_pt(s: str) -> tuple[float, float]:
    x, y = s.split(",")
    return float(x), float(y)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("image", type=Path)
    p.add_argument("--points", nargs=4, type=_parse_pt, help="4 image points TL TR BR BL; default = full image")
    p.add_argument("--out", type=Path, default=OUT_DIR)
    args = p.parse_args()

    img = cv2.imread(str(args.image))
    if img is None:
        raise SystemExit(f"Cannot read {args.image}")
    h, w = img.shape[:2]
    pts = np.array(args.points or [(0, 0), (w - 1, 0), (w - 1, h - 1), (0, h - 1)], dtype=np.float32)

    top = birdseye(img, pts)
    layout = extract_layout(top)

    args.out.mkdir(parents=True, exist_ok=True)
    stem = args.image.stem
    cv2.imwrite(str(args.out / f"{stem}_topdown.png"), top)
    cv2.imwrite(str(args.out / f"{stem}_layout.png"), layout)
    print(f"wrote {args.out / f'{stem}_topdown.png'} and {args.out / f'{stem}_layout.png'}")


if __name__ == "__main__":
    main()
