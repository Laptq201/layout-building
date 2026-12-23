"""Parse NVIDIA MTMC calibration.json into floor-plane homographies.

World frame: metres, Z up, floor at Z = 0. `cameraMatrix` is P = K [R | t] up to scale (rescaled here to exactly K [R | t], so that P[2] . X is
the point's depth: dividing by P[2,3] instead flips the sign whenever the world origin is behind the camera), so the
floor plane maps to the image through G = P[:, [0, 1, 3]]  (world (X, Y, 1) -> image (u, v, 1)).
The file's own `homography` field maps to something else (map.png pixels) and is not used here.
No lens distortion coefficients are given: images are treated as undistorted.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass
class Camera:
    id: str
    K: np.ndarray        # 3x3 intrinsics
    Rt: np.ndarray       # 3x4 extrinsics (world -> camera)
    P: np.ndarray        # 3x4 projection
    size: tuple[int, int]  # (width, height)

    @property
    def G(self) -> np.ndarray:
        """Floor (Z=0) -> image homography."""
        return self.P[:, [0, 1, 3]]

    @property
    def G_inv(self) -> np.ndarray:
        """Image -> floor (Z=0) homography."""
        return np.linalg.inv(self.G)

    @property
    def centre(self) -> np.ndarray:
        """Camera centre in world metres (X, Y, Z)."""
        R, t = self.Rt[:, :3], self.Rt[:, 3]
        return -R.T @ t

    def image_to_floor(self, uv: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(N,2) pixels -> (N,2) floor points in metres, plus a mask of rays that hit the floor in front."""
        uv = np.asarray(uv, float).reshape(-1, 2)
        h = np.c_[uv, np.ones(len(uv))] @ self.G_inv.T
        xy = h[:, :2] / h[:, 2:3]
        # a pixel above the horizon gives a "floor point" behind the camera: check its depth when re-projected
        depth = np.c_[xy, np.zeros(len(xy)), np.ones(len(xy))] @ self.P[2]
        return xy, depth > 0

    def floor_to_image(self, xy: np.ndarray) -> np.ndarray:
        xy = np.asarray(xy, float).reshape(-1, 2)
        h = np.c_[xy, np.ones(len(xy))] @ self.G.T
        return h[:, :2] / h[:, 2:3]


def _attr(sensor: dict, name: str, default: str) -> str:
    return next((a["value"] for a in sensor.get("attributes", []) if a.get("name") == name), default)


def load_calibration(path: Path) -> dict[str, Camera]:
    data = json.loads(Path(path).read_text())
    sensors = data["sensors"] if isinstance(data, dict) else data
    cams = {}
    for s in sensors:
        if s.get("type", "camera") != "camera":
            continue
        P = np.array(s["cameraMatrix"], float)
        KRt = np.array(s["intrinsicMatrix"], float) @ np.array(s["extrinsicMatrix"], float)
        scale = float((P * KRt).sum() / (KRt * KRt).sum())   # P = scale * K [R | t] (scale may be negative)
        cams[s["id"]] = Camera(
            id=s["id"], K=np.array(s["intrinsicMatrix"], float), Rt=np.array(s["extrinsicMatrix"], float),
            P=P / scale,
            size=(int(_attr(s, "frameWidth", "1920")), int(_attr(s, "frameHeight", "1080"))))
    return cams
