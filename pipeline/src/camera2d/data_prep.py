"""Step 1: get the NVIDIA PhysicalAI-SmartSpaces data and build clean (people-free) backgrounds.

People / robots are removed in two ways:
  * train scenes have ground_truth.json with per-frame 2D boxes of every moving object
    (Person, AgilityDigit, ...): those pixels are masked out before the median;
  * the temporal median over many frames removes anything that moves (works on test scenes too,
    which have no ground truth). A person standing still in most frames can survive; the SAM3
    check (`person` prompt in segmentation.py) shows if that happened.

Usage (on Kaggle):
    python -m camera2d.data_prep MTMC_Tracking_2026/train/Warehouse_008 --cams 0 1 2 --frames 60
    python -m camera2d.data_prep MTMC_Tracking_2026/test/Warehouse_027 --frames 60
Writes data/raw/<scene>/Camera_XXXX_bg.png (+ _frame.png: one raw frame, for comparison).
"""
from __future__ import annotations

import argparse
import json
import warnings
from pathlib import Path

import cv2
import numpy as np

REPO = "nvidia/PhysicalAI-SmartSpaces"
ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "hf"
RAW = ROOT / "data" / "raw"


def download_scene(scene: str, cams: list[int] | None = None, ground_truth: bool = True) -> Path:
    """Download videos + calibration (+ ground_truth.json, map.png). Never the huge depth_maps/*.h5."""
    from huggingface_hub import snapshot_download

    vids = [f"{scene}/videos/Camera_{c:04d}.mp4" for c in cams] if cams else [f"{scene}/videos/*.mp4"]
    patterns = vids + [f"{scene}/calibration.json", f"{scene}/map.png", f"{scene}/*.txt"]
    if ground_truth:
        patterns.append(f"{scene}/ground_truth.json")
    snapshot_download(REPO, repo_type="dataset", local_dir=CACHE, allow_patterns=patterns)
    return CACHE / scene


def sample_frames(video: Path, n: int) -> tuple[list[int], list[np.ndarray]]:
    """n frames evenly spread over the whole video."""
    cap = cv2.VideoCapture(str(video))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if total <= 0:
        raise RuntimeError(f"Cannot read {video}")
    idxs = np.linspace(0, total - 1, min(n, total)).astype(int).tolist()
    out_idx, frames = [], []
    for i in idxs:
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, f = cap.read()
        if ok:
            out_idx.append(i)
            frames.append(f)
    cap.release()
    return out_idx, frames


def load_ground_truth(path: Path) -> dict:
    with open(path) as f:
        return json.load(f)


def object_mask(gt: dict, frame: int, cam: str, shape: tuple[int, int], pad: int = 10) -> np.ndarray:
    """True where any ground-truth object (person, robot, ...) is visible in this frame/camera."""
    h, w = shape
    m = np.zeros((h, w), bool)
    for obj in gt.get(str(frame), []):
        box = obj.get("2d bounding box visible", {}).get(cam)
        if box:
            x1, y1, x2, y2 = box
            m[max(0, y1 - pad):min(h, y2 + pad + 1), max(0, x1 - pad):min(w, x2 + pad + 1)] = True
    return m


def median_background(frames: list[np.ndarray], masks: list[np.ndarray] | None = None, rows: int = 64) -> np.ndarray:
    """Per-pixel temporal median, ignoring masked pixels. Processed in row chunks to bound memory.
    Pixels masked in every frame fall back to the plain median."""
    h, w, c = frames[0].shape
    out = np.zeros((h, w, c), np.uint8)
    for y in range(0, h, rows):
        stack = np.stack([f[y:y + rows] for f in frames]).astype(np.float32)  # (T, r, w, c)
        med = np.median(stack, axis=0)
        if masks is not None:
            mk = np.stack([m[y:y + rows] for m in masks])  # (T, r, w)
            if mk.any():
                stack[mk] = np.nan
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN slices
                    masked_med = np.nanmedian(stack, axis=0)
                med = np.where(np.isnan(masked_med), med, masked_med)
        out[y:y + rows] = np.clip(med, 0, 255).astype(np.uint8)
    return out


def build_backgrounds(scene_dir: Path, out_dir: Path, cams: list[int] | None, n_frames: int,
                      use_gt: bool = True) -> list[Path]:
    gt_path = scene_dir / "ground_truth.json"
    gt = load_ground_truth(gt_path) if use_gt and gt_path.exists() else None
    print(f"ground truth: {'yes -> masking objects' if gt else 'no -> median only'}")
    videos = sorted((scene_dir / "videos").glob("*.mp4"))
    if cams:
        videos = [v for v in videos if int(v.stem.split("_")[-1]) in cams]
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for v in videos:
        cam = v.stem
        idxs, frames = sample_frames(v, n_frames)
        masks = [object_mask(gt, i, cam, frames[0].shape[:2]) for i in idxs] if gt else None
        bg = median_background(frames, masks)
        p = out_dir / f"{cam}_bg.png"
        cv2.imwrite(str(p), bg)
        cv2.imwrite(str(out_dir / f"{cam}_frame.png"), frames[len(frames) // 2])
        cover = f", masked {np.mean([m.mean() for m in masks]):.1%} px/frame" if masks else ""
        print(f"{cam}: {len(frames)} frames{cover} -> {p}")
        written.append(p)
    return written


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("scene", help="e.g. MTMC_Tracking_2026/train/Warehouse_008")
    p.add_argument("--cams", type=int, nargs="*", help="camera numbers (default: all)")
    p.add_argument("--frames", type=int, default=60)
    p.add_argument("--no-gt", action="store_true", help="do not download/use ground_truth.json")
    args = p.parse_args()

    scene_dir = download_scene(args.scene, args.cams, ground_truth=not args.no_gt)
    build_backgrounds(scene_dir, RAW / Path(args.scene).name, args.cams, args.frames, use_gt=not args.no_gt)


if __name__ == "__main__":
    main()
