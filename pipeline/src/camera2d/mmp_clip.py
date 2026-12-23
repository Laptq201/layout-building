"""Clip from an MMPTrack scene: 4 cameras side by side, the layout drawn over the real frames, to see what moves.

The dataset stores a recording as one JPG per camera and frame (rgb_<frame>_<cam>.jpg) inside the scene's images zip, which
sits inside the big dataset zip on Drive. Frames are taken evenly over the whole recording (a time-lapse), so a shopping cart
that is parked in one frame and gone in the next shows up as exactly that. Shelves (blue) and Zone X (grey) are the layout
footprints projected with the original calibration; the cameras are the ones that see the Zone X footprints best.

Usage (Colab, the zip is on the mounted Drive; only the small clip is downloaded):
    python -m camera2d.mmp_clip --images retail_0.zip --scene retail_0 --calib calibration.json --cams 1 2 4 5 --step 3 --fps 5 \\
        --plain --out clip.mp4      (real-time video for the store page: every 3rd frame, nothing drawn on it)
    python -m camera2d.mmp_clip --zip MMPTracking_validation.zip --scene retail_0 --calib calibration.json \\
        --layout retail_layout.json --out clip_retail_0.mp4 [--n 48] [--fps 3] [--cams 1 2 4 5]
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import cv2
import numpy as np

from camera2d.calibration import load_calibration
from camera2d.mmp_prep import _IMG_RE, _Source, _index
from camera2d.verify_overlay import SHELF, ZONE, draw_poly, project


def visible_score(cam, layout: dict) -> float:
    """How well a camera sees the Zone X and shelf footprints: share of footprint corners inside its image."""
    w, h = cam.size
    pts = [p for z in layout.get("zone_x", []) for f in z["footprints"] for p in f]
    pts += [p for o in layout.get("shelves", []) for p in o["polygon"]]
    pts += [p for t in layout.get("transient", []) for p in t.get("polygon", [])]
    if not pts:
        return 0.0
    uv, ok = project(cam.P, np.c_[np.asarray(pts, float), np.zeros(len(pts))])
    inside = ok & (uv[:, 0] >= 0) & (uv[:, 0] < w) & (uv[:, 1] >= 0) & (uv[:, 1] < h)
    zone = sum(len(f) for z in layout.get("zone_x", []) for f in z["footprints"])
    return float(inside[:zone].sum() * 2 + inside[zone:].sum()) / (len(pts) + zone)


def pick_cameras(cams: dict, layout: dict, n: int = 4) -> list[str]:
    ranked = sorted(cams, key=lambda c: (-visible_score(cams[c], layout), c))
    return sorted(ranked[:n])


def _label(out, cam, poly, name, colour) -> None:
    uv, ok = project(cam.P, np.c_[np.asarray(poly, float), np.zeros(len(poly))])
    if ok.all():
        c = tuple(int(v) for v in uv.mean(0))
        cv2.putText(out, str(name), c, cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 6, cv2.LINE_AA)
        cv2.putText(out, str(name), c, cv2.FONT_HERSHEY_SIMPLEX, 1.2, colour, 3, cv2.LINE_AA)


def overlay(img: np.ndarray, cam, layout: dict) -> np.ndarray:
    """Footprints on the floor with their layout ids: shelves/checkouts blue, Zone X grey, removed (movable) red."""
    out = img.copy()
    for o in layout.get("shelves", []) + layout.get("checkouts", []):
        draw_poly(out, cam.P, o["polygon"], 0.0, SHELF, 4, fill=0.25)
        _label(out, cam, o["polygon"], o["id"], SHELF)
    for z in layout.get("zone_x", []):
        for f in z["footprints"]:
            draw_poly(out, cam.P, f, 0.0, ZONE, 4, fill=0.35)
            _label(out, cam, f, z["id"], (90, 90, 90))
    for t in layout.get("transient", []):
        if t.get("polygon"):
            draw_poly(out, cam.P, t["polygon"], 0.0, (40, 40, 230), 4, fill=0.35)
            _label(out, cam, t["polygon"], f"removed {t['source_id']}", (40, 40, 230))
    return out


def caption(img: np.ndarray, text: str) -> np.ndarray:
    cv2.rectangle(img, (0, 0), (img.shape[1], 34), (0, 0, 0), -1)
    cv2.putText(img, text, (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2, cv2.LINE_AA)
    return img


def mosaic(tiles: list[np.ndarray], cols: int = 2) -> np.ndarray:
    rows = [np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]
    return np.vstack(rows)


def sample_frames(frames: list[int], n: int) -> list[int]:
    frames = sorted(frames)
    if len(frames) <= n:
        return frames
    return [frames[i] for i in np.linspace(0, len(frames) - 1, n).round().astype(int)]


def write_video(frames, path: Path, fps: float, crf: int = 28, gop: int | None = None) -> str:
    """mp4 from an iterable of frames (one in memory at a time), H.264 with ffmpeg when it exists (plays everywhere)."""
    frames = iter(frames)
    first = next(frames)
    h, w = first.shape[:2]
    if shutil.which("ffmpeg") and b"libx264" in subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True).stdout:
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264",
               "-pix_fmt", "yuv420p", "-crf", str(crf), "-movflags", "+faststart", *(["-g", str(gop)] if gop else []), str(path)]
        pr = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        for f in (x for part in ([first], frames) for x in part):
            pr.stdin.write(np.ascontiguousarray(f).tobytes())
        pr.stdin.close()
        if pr.wait() != 0:
            raise RuntimeError("ffmpeg failed")
        return "h264"
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    for f in (x for part in ([first], frames) for x in part):
        vw.write(f)
    vw.release()
    return "mp4v"


def _open_images(src: _Source, scene: str, session: str | None):
    ses = re.escape(session) if session else "[^/]+"
    hits = [m for nme in src.outer.namelist() if (m := re.fullmatch(rf"[^/]+/images/{ses}/{re.escape(scene)}\.zip", nme))]
    if len(hits) != 1:
        raise FileNotFoundError(f"expected one images zip for {scene}, found {len(hits)}")
    return src.inner(hits[0].group(0))


def run(zip_path: Path | None, scene: str, calib: Path, layout_path: Path | None, out: Path, n: int = 48, fps: float = 3.0,
        cams_sel: list[int] | None = None, tile_w: int = 640, session: str | None = None, images: Path | None = None,
        step: int | None = None, plain: bool = False, crf: int = 28) -> dict:
    """step: every step-th frame number from the first, a frame missing in the recording repeats the one before, so video time
    stays (frame - first) / (step * fps); else n frames spread evenly. plain: no footprints, no captions."""
    layout = json.loads(layout_path.read_text()) if layout_path else {}
    cams = load_calibration(calib)
    ids = [f"Camera_{k:04d}" for k in cams_sel] if cams_sel else pick_cameras(cams, layout, 4)
    src = None if images else _Source(zip_path, Path(tempfile.gettempdir()))
    size = []
    try:
        z = zipfile.ZipFile(images) if images else _open_images(src, scene, session)
        index = _index(z, _IMG_RE)                                    # (cam, frame) -> member
        nums = [int(re.search(r"(\d+)$", c).group(1)) for c in ids]
        common = sorted(set.intersection(*[{f for (c, f) in index if c == k} for k in nums]))
        t0, have = common[0], set(common)
        chosen = list(range(t0, common[-1] + 1, step)) if step else sample_frames(common, n)

        def make():
            last = None
            for f in chosen:
                if f in have:
                    tiles = []
                    for cid, k in zip(ids, nums):
                        img = cv2.imdecode(np.frombuffer(z.read(index[(k, f)]), np.uint8), cv2.IMREAD_COLOR)
                        if not plain:
                            img = overlay(img, cams[cid], layout)
                        s = tile_w / img.shape[1]
                        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s != 1 else img
                        tiles.append(img if plain else caption(img, f"{cid}   frame {f}  (+{f - t0})"))
                    last = mosaic(tiles)
                    size[:] = [int(last.shape[1]), int(last.shape[0])]
                yield last
        out.parent.mkdir(parents=True, exist_ok=True)
        codec = write_video(make(), out, fps, crf, gop=int(2 * fps) if step else None)
    finally:
        if src:
            src.close()
    return {"cameras": ids, "frames_total": len(common), "frames_used": len(chosen), "missing": sum(f not in have for f in chosen), "first": chosen[0],
            "last": chosen[-1], "codec": codec, "size_px": size, "mb": round(out.stat().st_size / 1e6, 2)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--zip", type=Path, help="the dataset zip")
    g.add_argument("--images", type=Path, help="the scene's own images zip")
    p.add_argument("--scene", required=True)
    p.add_argument("--calib", type=Path, required=True, help="pipeline calibration.json of the scene")
    p.add_argument("--layout", type=Path)
    p.add_argument("--step", type=int, help="every step-th frame instead of --n")
    p.add_argument("--plain", action="store_true", help="nothing drawn on the frames")
    p.add_argument("--crf", type=int, default=28)
    p.add_argument("--tile-w", type=int, default=640)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--n", type=int, default=48, help="frames sampled evenly over the recording")
    p.add_argument("--fps", type=float, default=3.0)
    p.add_argument("--cams", type=int, nargs="+")
    p.add_argument("--session")
    a = p.parse_args()
    print(json.dumps(run(a.zip, a.scene, a.calib, a.layout, a.out, a.n, a.fps, a.cams, a.tile_w, a.session, a.images, a.step, a.plain, a.crf)))


if __name__ == "__main__":
    main()
