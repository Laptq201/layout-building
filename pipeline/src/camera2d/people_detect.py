"""Detect people in synchronised MMPTrack camera frames and save boxes + torso colour histograms.

GPU stage: reads rgb_<frame>_<cam>.jpg from the scene's inner zip inside the outer MMPTracking zip (reusing
`camera2d.mmp_prep._Source`, `_index`, `_IMG_RE`), runs a pretrained Hugging Face object detector (default RT-DETR v2)
keeping only the "person" class, and computes a 24-bin L1-normalised CIE Lab histogram of each person's torso crop
(x: 25-75%, y: 20-55%).

Limits:
  - ZipFile handles are not thread-safe, so raw JPEG bytes are read on the main thread and decoded in a thread pool.
  - `torch` and `transformers` are imported lazily inside functions so CPU-only modules/tests never require them.
  - No tracking or 3D projection happens here; see `camera2d.people_track`.

Usage (on Colab / GPU):
    python -m camera2d.people_detect --zip OUTER.zip --scene retail_0 --out dets.npz \\
        [--stride 3] [--batch 32] [--model PekingU/rtdetr_v2_r50vd] [--min-score 0.3] \\
        [--cams 1 2 4 5] [--session S] [--limit N]
"""
from __future__ import annotations

import argparse
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from camera2d.mmp_prep import _IMG_RE, _Source, _index

DEFAULT_MODEL = "PekingU/rtdetr_v2_r50vd"


def _decode_bgr(buf: bytes) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(buf, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("cannot decode JPEG bytes")
    return img


def torso_hist(bgr: np.ndarray, box: np.ndarray) -> np.ndarray:
    """24-value L1-normalised CIE Lab histogram (8 bins each of L, a, b) of the torso crop."""
    h, w = bgr.shape[:2]
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    tx1 = max(0, min(w, int(round(x1 + 0.25 * bw))))
    tx2 = max(0, min(w, int(round(x1 + 0.75 * bw))))
    ty1 = max(0, min(h, int(round(y1 + 0.20 * bh))))
    ty2 = max(0, min(h, int(round(y1 + 0.55 * bh))))
    if tx2 <= tx1 or ty2 <= ty1:
        return np.zeros(24, dtype=np.float32)
    lab = cv2.cvtColor(bgr[ty1:ty2, tx1:tx2], cv2.COLOR_BGR2LAB)
    hist = np.concatenate([
        cv2.calcHist([lab], [ch], None, [8], [0, 256]).ravel()
        for ch in range(3)
    ]).astype(np.float32)
    s = float(hist.sum())
    if s > 0.0:
        hist /= s
    return hist


def _load_detector(model_name: str):
    """Lazily import torch/transformers and load the detector + processor on CUDA (fp16) when available."""
    import torch
    from transformers import AutoImageProcessor, AutoModelForObjectDetection

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.float16 if device.type == "cuda" else torch.float32
    processor = AutoImageProcessor.from_pretrained(model_name)
    model = AutoModelForObjectDetection.from_pretrained(model_name).to(device=device, dtype=dtype).eval()
    id2label = {int(k): str(v) for k, v in model.config.id2label.items()}
    person_ids = [k for k, v in id2label.items() if v.strip().lower() == "person"]
    if not person_ids:
        raise ValueError(f"model {model_name} has no 'person' label in id2label: {id2label}")
    return torch, processor, model, device, dtype, person_ids[0]


def _save_npz(
    out_path: Path,
    cams: list[int],
    det_frames: list[int],
    boxes: list[np.ndarray],
    scores: list[float],
    apps: list[np.ndarray],
    processed_frames: list[int],
    stride: int,
    model_name: str,
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if boxes:
        box_arr = np.asarray(boxes, dtype=np.float32).reshape(-1, 4)
        app_arr = np.asarray(apps, dtype=np.float32).reshape(-1, 24)
    else:
        box_arr = np.empty((0, 4), dtype=np.float32)
        app_arr = np.empty((0, 24), dtype=np.float32)
    np.savez_compressed(
        out_path,
        cam=np.asarray(cams, dtype=np.int16),
        frame=np.asarray(det_frames, dtype=np.int32),
        box=box_arr,
        score=np.asarray(scores, dtype=np.float32),
        app=app_arr,
        frames=np.asarray(processed_frames, dtype=np.int32),
        stride=np.int32(stride),
        model=str(model_name),
    )


def run(
    zip_path: Path,
    scene: str,
    out_path: Path,
    stride: int = 3,
    batch_size: int = 32,
    model_name: str = DEFAULT_MODEL,
    min_score: float = 0.3,
    cams_sel: list[int] | None = None,
    session: str | None = None,
    limit: int | None = None,
    workers: int = 4,
) -> dict:
    """Run person detection over sampled frames of one scene and save dets.npz."""
    if stride < 1:
        raise ValueError(f"stride must be >= 1, got {stride}")
    if batch_size < 1:
        raise ValueError(f"batch_size must be >= 1, got {batch_size}")

    torch, processor, model, device, dtype, person_id = _load_detector(model_name)

    det_cams: list[int] = []
    det_frames: list[int] = []
    det_boxes: list[np.ndarray] = []
    det_scores: list[float] = []
    det_apps: list[np.ndarray] = []

    src = _Source(Path(zip_path), Path(tempfile.gettempdir()))
    try:
        ses = re.escape(session) if session else "[^/]+"
        hits = [m for nme in src.outer.namelist() if (m := re.fullmatch(rf"[^/]+/images/{ses}/{re.escape(scene)}\.zip", nme))]
        if len(hits) != 1:
            raise FileNotFoundError(f"expected one images zip for {scene}, found {len(hits)}")
        z = src.inner(hits[0].group(0))
        index = _index(z, _IMG_RE)

        all_cams = sorted({c for c, _ in index})
        cam_ids = sorted(set(cams_sel) & set(all_cams)) if cams_sel else all_cams
        if not cam_ids:
            raise ValueError(f"no matching cameras for {scene} (available: {all_cams})")

        cam_set = set(cam_ids)
        union_frames = sorted({f for c, f in index if c in cam_set})
        chosen_frames = union_frames[::stride]
        if limit is not None:
            chosen_frames = chosen_frames[:limit]

        items: list[tuple[int, int, str]] = [
            (c, f, index[(c, f)])
            for f in chosen_frames
            for c in cam_ids
            if (c, f) in index
        ]
        size = getattr(processor, "size", None) or {}
        side = (size.get("height"), size.get("width"))
        fast = "rtdetr" in model_name.lower() and all(side) and not getattr(processor, "do_normalize", False)
        n_batches = (len(items) + batch_size - 1) // batch_size

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for bi in range(n_batches):
                batch = items[bi * batch_size:(bi + 1) * batch_size]
                # Read bytes from the zip on the main thread; decode JPEGs in parallel workers.
                raw_bytes = [z.read(member) for _, _, member in batch]
                bgr_imgs = list(pool.map(_decode_bgr, raw_bytes))
                rgb_imgs = [cv2.cvtColor(img, cv2.COLOR_BGR2RGB) for img in bgr_imgs]
                target_sizes = torch.tensor([[img.shape[0], img.shape[1]] for img in bgr_imgs], device=device)

                if fast:   # RT-DETR's own steps (resize to a square, / 255) on the GPU: the CPU version was the bottleneck
                    x = torch.from_numpy(np.stack(rgb_imgs)).to(device).permute(0, 3, 1, 2).float()
                    x = torch.nn.functional.interpolate(x, size=side, mode="bilinear", align_corners=False) / 255.0
                    inputs = {"pixel_values": x.to(dtype)}
                else:
                    inputs = {k: (v.to(device=device, dtype=dtype) if v.is_floating_point() else v.to(device))
                              for k, v in processor(images=rgb_imgs, return_tensors="pt").items()}
                with torch.inference_mode():
                    outputs = model(**inputs)
                results = processor.post_process_object_detection(
                    outputs, threshold=min_score, target_sizes=target_sizes,
                )

                for (cam_num, frame_num, _), bgr, res in zip(batch, bgr_imgs, results):
                    labels = res["labels"].detach().cpu().numpy()
                    scores = res["scores"].detach().float().cpu().numpy()
                    boxes = res["boxes"].detach().float().cpu().numpy()
                    keep = labels == person_id
                    for box, sc in zip(boxes[keep], scores[keep]):
                        det_cams.append(cam_num)
                        det_frames.append(frame_num)
                        det_boxes.append(box.astype(np.float32))
                        det_scores.append(float(sc))
                        det_apps.append(torso_hist(bgr, box))

                if (bi + 1) % 50 == 0 or bi == 0 or bi + 1 == n_batches:
                    print(
                        f"[{bi + 1}/{n_batches}] images={(bi + 1) * batch_size if bi + 1 < n_batches else len(items)}"
                        f"/{len(items)} dets={len(det_scores)}",
                        flush=True,
                    )
    finally:
        src.close()

    _save_npz(
        Path(out_path),
        det_cams,
        det_frames,
        det_boxes,
        det_scores,
        det_apps,
        chosen_frames,
        stride,
        model_name,
    )
    return {
        "out": str(out_path),
        "frames": len(chosen_frames),
        "detections": len(det_scores),
        "cameras": cam_ids,
        "stride": stride,
        "model": model_name,
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--zip", type=Path, required=True, help="MMPTracking outer zip")
    p.add_argument("--scene", required=True, help="scene name, e.g. retail_0")
    p.add_argument("--out", type=Path, required=True, help="output .npz path")
    p.add_argument("--stride", type=int, default=3, help="process every N-th frame")
    p.add_argument("--batch", type=int, default=32, help="batch size for detector inference")
    p.add_argument("--model", default=DEFAULT_MODEL, help="Hugging Face object detection model id")
    p.add_argument("--min-score", type=float, default=0.3, help="minimum person detection score")
    p.add_argument("--cams", type=int, nargs="+", help="optional camera numbers to include")
    p.add_argument("--session", default=None, help="optional recording session folder")
    p.add_argument("--limit", type=int, default=None, help="optional cap on processed frames")
    a = p.parse_args()
    run(
        zip_path=a.zip,
        scene=a.scene,
        out_path=a.out,
        stride=a.stride,
        batch_size=a.batch,
        model_name=a.model,
        min_score=a.min_score,
        cams_sel=a.cams,
        session=a.session,
        limit=a.limit,
    )


if __name__ == "__main__":
    main()
