"""Camera capture test: open a camera, preview it, save frames to data/raw.

Usage:
    python -m camera2d.capture --camera 0
Keys: [s] save frame, [q] quit.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import cv2

RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "raw"


def open_camera(index: int, width: int | None = None, height: int | None = None) -> cv2.VideoCapture:
    cap = cv2.VideoCapture(index)
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open camera {index}")
    if width:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    if height:
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    return cap


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--camera", type=int, default=0)
    p.add_argument("--width", type=int)
    p.add_argument("--height", type=int)
    p.add_argument("--out", type=Path, default=RAW_DIR)
    args = p.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    cap = open_camera(args.camera, args.width, args.height)
    print("Press [s] to save a frame, [q] to quit.")
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                print("Frame grab failed")
                break
            cv2.imshow("camera2d capture", frame)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("s"):
                path = args.out / f"frame_{time.strftime('%Y%m%d_%H%M%S')}.png"
                cv2.imwrite(str(path), frame)
                print(f"saved {path}")
            elif key == ord("q"):
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
