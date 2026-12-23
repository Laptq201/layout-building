"""Person re-identification embeddings (OSNet-AIN) for detected boxes in an MMPTrack scene.

Reads the scene's images zip from the outer dataset zip the same way camera2d.mmp_clip does: zip bytes are read in the
main thread, then JPEG decode, box crop, and resize (128x256 RGB) run in a ThreadPoolExecutor. Each crop is embedded as
model(x) + model(flip(x)), L2-normalised, in float16 on CUDA when available. Rows keep the exact order of dets.npz;
detections below min_score or with an empty crop receive an all-zero row.

Limits:
  * images are grouped by (cam, frame) so each JPEG is decoded once, but very large scenes should still be run on Colab;
  * --arch must point to torchreid's standalone osnet_ain.py (which only imports torch).

Usage (Colab GPU):
    python -m camera2d.people_reid --zip MMPTracking_validation.zip --scene retail_0 --dets dets.npz \\
        --weights osnet_ain.pth --arch osnet_ain.py --out reid.npz [--batch 256] [--session S] [--min-score 0.5]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from camera2d.mmp_prep import _IMG_RE, _Source, _index

CROP_W = 128
CROP_H = 256
EMB_DIM = 512
MODEL_NAME = "osnet_ain_x1_0"
IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)
READ_CHUNK = 64  # frames read from zip per submission window


def _decode_and_crop(raw: bytes, items: list[tuple[int, np.ndarray]]) -> tuple[list[tuple[int, np.ndarray]], int]:
    """Decode one JPEG and return RGB 128x256 crops for its (row_idx, box) detections plus empty-crop count."""
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return [], len(items)
    h, w = img.shape[:2]
    crops: list[tuple[int, np.ndarray]] = []
    empty = 0
    for row_idx, box in items:
        x1 = max(0, min(w, int(np.floor(box[0]))))
        y1 = max(0, min(h, int(np.floor(box[1]))))
        x2 = max(0, min(w, int(np.ceil(box[2]))))
        y2 = max(0, min(h, int(np.ceil(box[3]))))
        if x2 <= x1 or y2 <= y1:
            empty += 1
            continue
        crop = cv2.resize(img[y1:y2, x1:x2], (CROP_W, CROP_H), interpolation=cv2.INTER_LINEAR)
        crops.append((row_idx, cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)))
    return crops, empty


def load_model(arch_path: Path, weights_path: Path, device):
    """Load osnet_ain_x1_0 from a standalone osnet_ain.py and load weights strictly (ignoring classifier.*)."""
    import torch

    spec = importlib.util.spec_from_file_location("_osnet_ain", arch_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load architecture module from {arch_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    model = mod.osnet_ain_x1_0(num_classes=1, pretrained=False)

    raw = torch.load(weights_path, map_location="cpu", weights_only=True)
    sd = raw["state_dict"] if isinstance(raw, dict) and "state_dict" in raw else raw
    clean = {}
    for k, v in sd.items():
        if k.startswith("module."):
            k = k[len("module."):]
        if k.startswith("classifier"):
            continue
        clean[k] = v

    res = model.load_state_dict(clean, strict=False)
    missing = [k for k in res.missing_keys if not k.startswith("classifier")]
    if missing or res.unexpected_keys:
        raise RuntimeError(f"weight mismatch: missing={missing[:10]}, unexpected={list(res.unexpected_keys)[:10]}")
    model.eval()
    model.to(device)
    if device.type == "cuda":
        model.half()
    return model


def _embed_batch(model, batch_rgb: np.ndarray, device, mean, std, torch) -> np.ndarray:
    """Compute L2-normalised flip-averaged embeddings for a (B, H, W, 3) uint8 RGB batch."""
    x = torch.from_numpy(batch_rgb).to(device, non_blocking=True)
    x = x.permute(0, 3, 1, 2).contiguous().float().div_(255.0)
    x = (x - mean) / std
    if device.type == "cuda":
        x = x.half()
    with torch.inference_mode():
        feat = model(x).float() + model(torch.flip(x, dims=[3])).float()
        norm = feat.norm(dim=1, keepdim=True)
        feat = torch.where(norm > 0, feat / norm.clamp(min=1e-12), torch.zeros_like(feat))
    return feat.cpu().numpy()


def run(zip_path: Path, scene: str, dets_path: Path, weights_path: Path, arch_path: Path, out_path: Path,
        batch: int = 256, session: str | None = None, min_score: float = 0.5, workers: int = 4) -> dict:
    """Extract flip-averaged OSNet-AIN embeddings for all boxes in dets.npz above min_score."""
    import torch

    dets = np.load(dets_path)
    cam = np.asarray(dets["cam"], np.int16)
    frame = np.asarray(dets["frame"], np.int32)
    box = np.asarray(dets["box"], np.float32)
    score = np.asarray(dets["score"], np.float32)
    n = len(score)

    emb = np.zeros((n, EMB_DIM), np.float16)
    active = np.flatnonzero(score >= min_score)
    groups: dict[tuple[int, int], list[tuple[int, np.ndarray]]] = {}
    for idx in active:
        key = (int(cam[idx]), int(frame[idx]))
        groups.setdefault(key, []).append((int(idx), box[idx]))
    keys = sorted(groups)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = load_model(arch_path, weights_path, device)
    mean = torch.tensor(IMAGENET_MEAN, device=device, dtype=torch.float32).view(1, 3, 1, 1)
    std = torch.tensor(IMAGENET_STD, device=device, dtype=torch.float32).view(1, 3, 1, 1)

    t0 = time.monotonic()
    n_batches = 0
    n_done = 0
    n_empty = 0
    n_missing = 0
    pending: list[tuple[int, np.ndarray]] = []

    def flush(force: bool = False) -> None:
        nonlocal n_batches, n_done
        while len(pending) >= batch or (force and pending):
            chunk = pending[:batch]
            del pending[:batch]
            idx = np.array([i for i, _ in chunk], np.int64)
            arr = np.stack([c for _, c in chunk], axis=0)
            vec = _embed_batch(model, arr, device, mean, std, torch)
            if vec.shape[1] != EMB_DIM:
                raise RuntimeError(f"expected {EMB_DIM}-d embeddings, got {vec.shape[1]}")
            emb[idx] = vec.astype(np.float16)
            n_done += len(chunk)
            n_batches += 1
            if n_batches % 50 == 0:
                dt = time.monotonic() - t0
                print(f"[reid] batch {n_batches}: {n_done}/{len(active)} crops ({n_done / max(dt, 1e-6):.1f}/s)", flush=True)

    src = _Source(zip_path, Path(tempfile.gettempdir()))
    try:
        ses = re.escape(session) if session else "[^/]+"
        hits = [m for nme in src.outer.namelist() if (m := re.fullmatch(rf"[^/]+/images/{ses}/{re.escape(scene)}\.zip", nme))]
        if len(hits) != 1:
            raise FileNotFoundError(f"expected one images zip for {scene}, found {len(hits)}")
        z = src.inner(hits[0].group(0))
        index = _index(z, _IMG_RE)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for start in range(0, len(keys), READ_CHUNK):
                futs = []
                for k in keys[start:start + READ_CHUNK]:
                    if k not in index:
                        n_missing += len(groups[k])
                        continue
                    data = z.read(index[k])
                    futs.append(ex.submit(_decode_and_crop, data, groups[k]))
                for fut in futs:
                    crops, empty = fut.result()
                    n_empty += empty
                    pending.extend(crops)
                    flush()
        flush(force=True)
    finally:
        src.close()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(out_path, emb=emb, model=MODEL_NAME)
    dt = time.monotonic() - t0
    return {
        "model": MODEL_NAME,
        "device": str(device),
        "total_dets": n,
        "active_dets": int(len(active)),
        "embedded": n_done,
        "empty_crops": n_empty,
        "missing_frames": n_missing,
        "batches": n_batches,
        "seconds": round(dt, 2),
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--zip", type=Path, required=True)
    p.add_argument("--scene", required=True)
    p.add_argument("--dets", type=Path, required=True)
    p.add_argument("--weights", type=Path, required=True)
    p.add_argument("--arch", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--batch", type=int, default=256)
    p.add_argument("--session")
    p.add_argument("--min-score", type=float, default=0.5)
    a = p.parse_args()
    print(json.dumps(run(a.zip, a.scene, a.dets, a.weights, a.arch, a.out, a.batch, a.session, a.min_score)), flush=True)


if __name__ == "__main__":
    main()
