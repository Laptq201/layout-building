"""Multi-camera person floor projection, fusion, tracking and evaluation (CPU stage).

Projects 2D person bounding boxes from calibrated cameras onto the floor (combining foot Z=0 and head Z=1.65 m estimates
with edge-truncation quality weights), fuses simultaneous detections across cameras (at most one box per camera per
cluster), tracks fused people with a constant-velocity Kalman filter + Hungarian assignment (distance + Lab histogram
intersection), interpolates short gaps, stitches longer gaps with speed/appearance checks, and evaluates against ground
truth with CLEAR MOT (MOTA) and global IDF1.

Limits:
  - Assumes a flat floor at Z = 0 and standing people of roughly `head_z` height.
  - Appearance matching uses a 24-bin CIE Lab torso histogram; lighting shifts across cameras reduce similarity.
  - The defaults of TrackOpts were chosen on MMPTrack retail_0 (6 cameras): expect to retune elsewhere. Someone seen by one
    camera only is dropped (`min_cams`).

With --reid (recommended) none of this tracking is used: people_follow + people_identity do it, better.

Usage:
    python -m camera2d.people_track --dets dets.npz --calib calibration.json --out tracks.json \\
        [--gt gt.json] [--layout retail_layout.json] [--fps 15] [--min-score 0.6] \\
        [--reid reid.npz]
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment

from camera2d.calibration import Camera, load_calibration

_BIG_COST = 1e6
_MAX_GATE_M = 1.6
_GATE_GROW_MPS = 0.5
_BOUNDARY_MARGIN_M = 0.3
_HEAD_FOOT_AGREE_M = 0.6


@dataclass
class TrackOpts:
    gate_m: float = 0.8
    app_weight: float = 1.5
    birth_hits: int = 3
    max_gap_s: float = 2.0
    new_min_cams: int = 3        # a lone or paired view may start a track only at new_min_score
    min_cams: int = 2            # people seen by fewer cameras are dropped before tracking
    fuse_radius_m: float = 1.2   # views of one person land up to ~1 m apart when the feet are hidden
    new_min_score: float = 2.0   # > 1 = never
    stitch_gap_s: float = 6.0
    stitch_mps: float = 1.6
    min_len_s: float = 3.0


def _hist_intersection(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.minimum(a, b).sum())


def _unit(v: np.ndarray) -> np.ndarray:
    return v / max(float(np.linalg.norm(v)), 1e-9)


def _cos(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity; 0.5 (undecided) when either side has no embedding."""
    n = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b) / n if n > 1e-9 else 0.5


def _normalise_hist(h: np.ndarray) -> np.ndarray:
    out = np.asarray(h, dtype=np.float32)
    s = float(out.sum())
    if s > 0.0:
        out = out / s
    return out


def ground_points(
    boxes: np.ndarray,
    cam: Camera,
    head_z: float = 1.65,
    edge_px: float = 3,
) -> tuple[np.ndarray, np.ndarray]:
    """Project (N, 4) xyxy boxes onto the floor (Z=0) using foot (Z=0) and head (Z=head_z).

    Returns (xy (N, 2) float64, quality (N,) float64).
    """
    boxes = np.asarray(boxes, dtype=float).reshape(-1, 4)
    n = len(boxes)
    if n == 0:
        return np.empty((0, 2), dtype=float), np.empty(0, dtype=float)

    _, h = cam.size
    cx = 0.5 * (boxes[:, 0] + boxes[:, 2])
    y1 = boxes[:, 1]
    y2 = boxes[:, 3]

    # Foot: bottom centre -> Z = 0
    foot_uv = np.column_stack([cx, y2])
    with np.errstate(divide="ignore", invalid="ignore"):
        foot_xy, foot_ok = cam.image_to_floor(foot_uv)
    foot_ok = foot_ok & np.isfinite(foot_xy).all(axis=1)

    # Head: top centre -> Z = head_z homography
    g_head = np.column_stack([cam.P[:, 0], cam.P[:, 1], head_z * cam.P[:, 2] + cam.P[:, 3]])
    try:
        g_head_inv = np.linalg.inv(g_head)
        head_uv = np.column_stack([cx, y1])
        hh = np.c_[head_uv, np.ones(n)] @ g_head_inv.T
        with np.errstate(divide="ignore", invalid="ignore"):
            head_xy = hh[:, :2] / hh[:, 2:3]
            head_depth = np.c_[head_xy, np.full(n, head_z), np.ones(n)] @ cam.P[2]
        head_ok = (head_depth > 0) & np.isfinite(head_xy).all(axis=1) & np.isfinite(head_depth)
    except np.linalg.LinAlgError:
        head_xy = np.full((n, 2), np.nan, dtype=float)
        head_ok = np.zeros(n, dtype=bool)

    cut_bot = y2 >= h - edge_px
    cut_top = y1 <= edge_px

    xy = np.full((n, 2), np.nan, dtype=float)
    quality = np.zeros(n, dtype=float)

    for i in range(n):
        if cut_bot[i] and cut_top[i]:
            continue
        if cut_bot[i]:
            if head_ok[i]:
                xy[i] = head_xy[i]
                quality[i] = 0.6
        elif cut_top[i]:
            if foot_ok[i]:
                xy[i] = foot_xy[i]
                quality[i] = 0.8
        elif head_ok[i] and foot_ok[i]:
            if float(np.linalg.norm(head_xy[i] - foot_xy[i])) <= _HEAD_FOOT_AGREE_M:
                xy[i] = 0.5 * (head_xy[i] + foot_xy[i])
                quality[i] = 1.0
            else:
                xy[i] = head_xy[i]
                quality[i] = 0.5
        elif head_ok[i]:
            xy[i] = head_xy[i]
            quality[i] = 0.5
        elif foot_ok[i]:
            xy[i] = foot_xy[i]
            quality[i] = 0.8

    bad = ~np.isfinite(xy).all(axis=1)
    quality[bad] = 0.0
    return xy, quality


def fuse(
    points: np.ndarray,
    cams: Sequence[int],
    scores: Sequence[float],
    apps: np.ndarray,
    radius: float = 0.6,
    qualities: Sequence[float] | None = None,
    embs: np.ndarray | None = None,
    emb_weight: float = 1.0,
) -> list[dict]:
    """Agglomeratively fuse detections of ONE frame across cameras.

    Each cluster holds at most one detection per camera. Repeatedly merges the closest pair of clusters whose centres
    are within `radius` and whose camera sets are disjoint. With re-ID embeddings, closeness is distance / radius
    + emb_weight * (1 - cosine), so two people standing together are not mixed across cameras.
    """
    pts = np.asarray(points, dtype=float).reshape(-1, 2)
    n = len(pts)
    if n == 0:
        return []

    cam_arr = np.asarray(cams, dtype=int)
    score_arr = np.asarray(scores, dtype=float)
    app_arr = np.asarray(apps, dtype=np.float32).reshape(n, -1)
    q_arr = np.ones(n, dtype=float) if qualities is None else np.asarray(qualities, dtype=float)
    weights = np.maximum(q_arr * score_arr, 0.0)

    clusters = [
        {"members": [i], "cams": {int(cam_arr[i])}, "centre": pts[i].copy(), "emb": None if embs is None else embs[i]}
        for i in range(n)
    ]

    while len(clusters) > 1:
        best_dist = np.inf
        best_pair: tuple[int, int] | None = None
        m = len(clusters)
        for i in range(m):
            ci = clusters[i]["centre"]
            cams_i = clusters[i]["cams"]
            for j in range(i + 1, m):
                if not cams_i.isdisjoint(clusters[j]["cams"]):
                    continue
                d = float(np.linalg.norm(ci - clusters[j]["centre"]))
                if d > radius:
                    continue
                if embs is not None:
                    d = d / radius + emb_weight * (1.0 - _cos(clusters[i]["emb"], clusters[j]["emb"]))
                if d < best_dist:
                    best_dist = d
                    best_pair = (i, j)
        if best_pair is None:
            break
        a, b = best_pair
        merged_members = clusters[a]["members"] + clusters[b]["members"]
        w = weights[merged_members]
        w_sum = float(w.sum())
        if w_sum > 0.0:
            centre = (pts[merged_members] * w[:, None]).sum(axis=0) / w_sum
        else:
            centre = pts[merged_members].mean(axis=0)
        clusters[a] = {
            "members": merged_members,
            "cams": clusters[a]["cams"] | clusters[b]["cams"],
            "centre": centre,
            "emb": None if embs is None else clusters[a]["emb"] + clusters[b]["emb"],
        }
        del clusters[b]

    out: list[dict] = []
    for cl in clusters:
        idx = cl["members"]
        w = weights[idx]
        w_sum = float(w.sum())
        if w_sum > 0.0:
            app = _normalise_hist((app_arr[idx] * w[:, None]).sum(axis=0) / w_sum)
        else:
            app = _normalise_hist(app_arr[idx].mean(axis=0))
        s = np.clip(score_arr[idx], 0.0, 1.0)
        out.append({
            "x": float(cl["centre"][0]),
            "y": float(cl["centre"][1]),
            "n_cams": len(cl["cams"]),
            "members": list(idx),
            "score": float(1.0 - np.prod(1.0 - s)),
            "app": app,
            "emb": None if cl["emb"] is None else _unit(cl["emb"]),
        })
    return out


# ---------------------------------------------------------------- tracking

_H_MEAS = np.array([[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]], dtype=float)
_R_MEAS = (0.25 ** 2) * np.eye(2, dtype=float)
_SIGMA_A = 1.0


@dataclass
class _Track:
    state: np.ndarray           # [x, y, vx, vy]
    cov: np.ndarray             # 4x4
    pred_frame: int
    last_hit_frame: int
    app: np.ndarray
    hits: int = 1
    confirmed: bool = False
    obs: list[tuple[int, float, float]] = field(default_factory=list)

    def predict_to(self, frame: int, fps: float) -> None:
        dt = (frame - self.pred_frame) / fps
        if dt <= 0.0:
            return
        f_mat = np.array([
            [1.0, 0.0, dt, 0.0],
            [0.0, 1.0, 0.0, dt],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ], dtype=float)
        dt2, dt3, dt4 = dt * dt, dt ** 3, dt ** 4
        q = (_SIGMA_A ** 2) * np.array([
            [0.25 * dt4, 0.0, 0.5 * dt3, 0.0],
            [0.0, 0.25 * dt4, 0.0, 0.5 * dt3],
            [0.5 * dt3, 0.0, dt2, 0.0],
            [0.0, 0.5 * dt3, 0.0, dt2],
        ], dtype=float)
        self.state = f_mat @ self.state
        self.cov = f_mat @ self.cov @ f_mat.T + q
        self.pred_frame = frame

    def update(self, frame: int, x: float, y: float, app: np.ndarray, birth_hits: int) -> None:
        z = np.array([x, y], dtype=float)
        innov = z - _H_MEAS @ self.state
        s_mat = _H_MEAS @ self.cov @ _H_MEAS.T + _R_MEAS
        k_gain = self.cov @ _H_MEAS.T @ np.linalg.inv(s_mat)
        self.state = self.state + k_gain @ innov
        self.cov = (np.eye(4) - k_gain @ _H_MEAS) @ self.cov
        self.last_hit_frame = frame
        self.hits += 1
        if self.hits >= birth_hits:
            self.confirmed = True
        self.app = _normalise_hist(0.9 * self.app + 0.1 * np.asarray(app, dtype=np.float32))
        self.obs.append((int(frame), float(self.state[0]), float(self.state[1])))


def _fill_gaps(
    obs: list[tuple[int, float, float]],
    frame_list: list[int],
    frame_pos: dict[int, int],
    max_gap_s: float,
    fps: float,
) -> list[tuple[int, float, float]]:
    if len(obs) <= 1:
        return list(obs)
    out = [obs[0]]
    for prev, cur in zip(obs[:-1], obs[1:]):
        f0, x0, y0 = prev
        f1, x1, y1 = cur
        if f1 > f0 and (f1 - f0) / fps <= max_gap_s:
            i0 = frame_pos.get(f0)
            i1 = frame_pos.get(f1)
            if i0 is not None and i1 is not None and i1 > i0 + 1:
                for fm in frame_list[i0 + 1:i1]:
                    alpha = (fm - f0) / (f1 - f0)
                    out.append((fm, x0 + alpha * (x1 - x0), y0 + alpha * (y1 - y0)))
        out.append(cur)
    return out


def _stitch_tracks(
    tracks: list[_Track],
    frame_list: list[int],
    frame_pos: dict[int, int],
    fps: float,
    opts: TrackOpts,
) -> list[list[tuple[int, float, float]]]:
    n = len(tracks)
    if n == 0:
        return []

    # Candidate pairs (cost, a, b) where B starts after A ends.
    candidates: list[tuple[float, int, int]] = []
    for a in range(n):
        f_end, x_end, y_end = tracks[a].obs[-1]
        for b in range(n):
            if a == b:
                continue
            f_start, x_start, y_start = tracks[b].obs[0]
            gap_s = (f_start - f_end) / fps
            if gap_s <= 0.0 or gap_s > opts.stitch_gap_s:
                continue
            dist = float(np.hypot(x_start - x_end, y_start - y_end))
            max_dist = opts.stitch_mps * gap_s + 0.5
            if dist > max_dist:
                continue
            sim = _hist_intersection(tracks[a].app, tracks[b].app)
            if sim < 0.5:
                continue
            cost = dist / max(max_dist, 1e-9) + opts.app_weight * (1.0 - sim)
            candidates.append((cost, a, b))

    candidates.sort(key=lambda item: item[0])
    next_of: dict[int, int] = {}
    has_prev: set[int] = set()
    used_end: set[int] = set()
    for _, a, b in candidates:
        if a in used_end or b in has_prev:
            continue
        next_of[a] = b
        used_end.add(a)
        has_prev.add(b)

    merged: list[list[tuple[int, float, float]]] = []
    for start in range(n):
        if start in has_prev:
            continue
        obs = list(tracks[start].obs)
        cur = start
        while cur in next_of:
            nxt = next_of[cur]
            f0, x0, y0 = obs[-1]
            f1, x1, y1 = tracks[nxt].obs[0]
            i0 = frame_pos.get(f0)
            i1 = frame_pos.get(f1)
            if i0 is not None and i1 is not None and i1 > i0 + 1:
                for fm in frame_list[i0 + 1:i1]:
                    alpha = (fm - f0) / (f1 - f0)
                    obs.append((fm, x0 + alpha * (x1 - x0), y0 + alpha * (y1 - y0)))
            obs.extend(tracks[nxt].obs)
            cur = nxt
        merged.append(obs)
    return merged


def track(
    frames: Sequence[int],
    people: Sequence[Sequence[dict]],
    fps: float,
    opts: TrackOpts | None = None,
) -> dict[str, list[list[float]]]:
    """Track fused people across processed frames using Kalman + Hungarian assignment."""
    if opts is None:
        opts = TrackOpts()
    if fps <= 0:
        raise ValueError(f"fps must be > 0, got {fps}")

    frame_list = [int(f) for f in frames]
    frame_pos = {f: i for i, f in enumerate(frame_list)}

    active: list[_Track] = []
    finished: list[_Track] = []

    for f, dets in zip(frame_list, people):
        # Retire tracks that have exceeded max_gap_s.
        still_active: list[_Track] = []
        for trk in active:
            if (f - trk.last_hit_frame) / fps > opts.max_gap_s:
                if trk.confirmed:
                    finished.append(trk)
            else:
                trk.predict_to(f, fps)
                still_active.append(trk)
        active = still_active

        matched_trks: set[int] = set()
        matched_dets: set[int] = set()

        if active and dets:
            cost_mat = np.full((len(active), len(dets)), _BIG_COST, dtype=float)
            for i, trk in enumerate(active):
                dt_hit = (f - trk.last_hit_frame) / fps
                gate = min(_MAX_GATE_M, opts.gate_m + _GATE_GROW_MPS * dt_hit)
                px, py = float(trk.state[0]), float(trk.state[1])
                for j, det in enumerate(dets):
                    dist = float(np.hypot(det["x"] - px, det["y"] - py))
                    if dist > gate:
                        continue
                    sim = _hist_intersection(trk.app, det["app"])
                    cost_mat[i, j] = dist / max(gate, 1e-9) + opts.app_weight * (1.0 - sim)

            row_ind, col_ind = linear_sum_assignment(cost_mat)
            for r, c in zip(row_ind, col_ind):
                if cost_mat[r, c] < _BIG_COST * 0.5:
                    det = dets[c]
                    active[r].update(f, det["x"], det["y"], det["app"], opts.birth_hits)
                    matched_trks.add(r)
                    matched_dets.add(c)

        # Spawn new tracks from qualifying unmatched detections.
        for j, det in enumerate(dets):
            if j in matched_dets:
                continue
            if det["n_cams"] >= opts.new_min_cams or det["score"] >= opts.new_min_score:
                trk = _Track(
                    state=np.array([det["x"], det["y"], 0.0, 0.0], dtype=float),
                    cov=np.diag([0.25, 0.25, 1.0, 1.0]),
                    pred_frame=f,
                    last_hit_frame=f,
                    app=_normalise_hist(det["app"]),
                    hits=1,
                    confirmed=(opts.birth_hits <= 1),
                    obs=[(f, float(det["x"]), float(det["y"]))],
                )
                active.append(trk)

    for trk in active:
        if trk.confirmed:
            finished.append(trk)

    # Interpolate internal gaps <= max_gap_s.
    for trk in finished:
        trk.obs = _fill_gaps(trk.obs, frame_list, frame_pos, opts.max_gap_s, fps)

    # Stitch fragmented tracks, then drop short ones.
    merged = _stitch_tracks(finished, frame_list, frame_pos, fps, opts)
    kept = [
        obs for obs in merged
        if len(obs) >= 2 and (obs[-1][0] - obs[0][0]) / fps >= opts.min_len_s
    ]
    kept.sort(key=lambda obs: (obs[0][0], obs[0][1], obs[0][2]))

    return {
        str(idx + 1): [[int(f), round(float(x), 4), round(float(y), 4)] for f, x, y in obs]
        for idx, obs in enumerate(kept)
    }


# ---------------------------------------------------------------- evaluation

def evaluate(
    tracks: dict[str, list[list[float]]],
    gt: dict[str, list[list[float]]],
    frames: Sequence[int],
    radius: float = 0.5,
) -> dict:
    """Evaluate predicted tracks against ground truth using CLEAR MOT and global IDF1."""
    gt_by_frame: dict[int, dict[str, np.ndarray]] = {}
    for gid, pts in gt.items():
        for f, x, y in pts:
            gt_by_frame.setdefault(int(f), {})[str(gid)] = np.array([float(x), float(y)], dtype=float)

    tr_by_frame: dict[int, dict[str, np.ndarray]] = {}
    for tid, pts in tracks.items():
        for f, x, y in pts:
            tr_by_frame.setdefault(int(f), {})[str(tid)] = np.array([float(x), float(y)], dtype=float)

    eval_frames = sorted({int(f) for f in frames if int(f) in gt_by_frame})

    gt_total = 0
    tr_total = 0
    matched = 0
    misses = 0
    false_positives = 0
    id_switches = 0
    errors: list[float] = []
    prev_match: dict[str, str] = {}
    overlap: dict[tuple[str, str], int] = {}
    gt_ids_seen: set[str] = set()
    tr_ids_seen: set[str] = set()

    for f in eval_frames:
        gf = gt_by_frame[f]
        tf = tr_by_frame.get(f, {})
        gt_ids_seen.update(gf.keys())
        tr_ids_seen.update(tf.keys())
        gt_total += len(gf)
        tr_total += len(tf)

        matched_g: set[str] = set()
        matched_t: set[str] = set()
        frame_pairs: list[tuple[str, str, float]] = []

        # Step 1: keep previous GT -> track pairings still within radius.
        for gid, gpos in gf.items():
            prev_tid = prev_match.get(gid)
            if prev_tid is not None and prev_tid in tf and prev_tid not in matched_t:
                d = float(np.linalg.norm(gpos - tf[prev_tid]))
                if d <= radius:
                    matched_g.add(gid)
                    matched_t.add(prev_tid)
                    frame_pairs.append((gid, prev_tid, d))

        # Step 2: Hungarian match remaining GT and tracks.
        rem_g = [gid for gid in gf if gid not in matched_g]
        rem_t = [tid for tid in tf if tid not in matched_t]
        if rem_g and rem_t:
            cost_mat = np.full((len(rem_g), len(rem_t)), _BIG_COST, dtype=float)
            for i, gid in enumerate(rem_g):
                for j, tid in enumerate(rem_t):
                    d = float(np.linalg.norm(gf[gid] - tf[tid]))
                    if d <= radius:
                        cost_mat[i, j] = d
            row_ind, col_ind = linear_sum_assignment(cost_mat)
            for r, c in zip(row_ind, col_ind):
                d = float(cost_mat[r, c])
                if d < _BIG_COST * 0.5:
                    gid, tid = rem_g[r], rem_t[c]
                    if gid in prev_match and prev_match[gid] != tid:
                        id_switches += 1
                    prev_match[gid] = tid
                    matched_g.add(gid)
                    matched_t.add(tid)
                    frame_pairs.append((gid, tid, d))

        matched += len(frame_pairs)
        misses += len(gf) - len(matched_g)
        false_positives += len(tf) - len(matched_t)
        for gid, tid, d in frame_pairs:
            errors.append(d)
            overlap[(gid, tid)] = overlap.get((gid, tid), 0) + 1

    gt_id_list = sorted(gt_ids_seen)
    tr_id_list = sorted(tr_ids_seen)
    if gt_id_list and tr_id_list:
        m_mat = np.zeros((len(gt_id_list), len(tr_id_list)), dtype=float)
        for i, gid in enumerate(gt_id_list):
            for j, tid in enumerate(tr_id_list):
                m_mat[i, j] = overlap.get((gid, tid), 0)
        ri, ci = linear_sum_assignment(-m_mat)
        idtp = int(m_mat[ri, ci].sum())
    else:
        idtp = 0

    recall = round(matched / gt_total, 4) if gt_total > 0 else 0.0
    precision = round(matched / (matched + false_positives), 4) if (matched + false_positives) > 0 else 0.0
    mota = round(1.0 - (misses + false_positives + id_switches) / gt_total, 4) if gt_total > 0 else 0.0
    mean_err = round(float(np.mean(errors)), 4) if errors else 0.0
    median_err = round(float(np.median(errors)), 4) if errors else 0.0
    idf1 = round(2.0 * idtp / (gt_total + tr_total), 4) if (gt_total + tr_total) > 0 else 0.0

    return {
        "gt": int(gt_total),
        "matched": int(matched),
        "misses": int(misses),
        "false_positives": int(false_positives),
        "id_switches": int(id_switches),
        "recall": float(recall),
        "precision": float(precision),
        "mota": float(mota),
        "mean_error_m": float(mean_err),
        "median_error_m": float(median_err),
        "idf1": float(idf1),
        "persons_gt": int(len(gt_id_list)),
        "tracks": int(len(tr_id_list)),
    }


def load_gt(path: Path | str) -> dict[str, list[list[float]]]:
    """Load ground truth tracks from either {'tracks': {id: [[f,x,y],...]}} or MMPTrack frame dict."""
    data = json.loads(Path(path).read_text())
    if isinstance(data, dict) and "tracks" in data and isinstance(data["tracks"], dict):
        return {
            str(tid): [[int(f), float(x), float(y)] for f, x, y in pts]
            for tid, pts in data["tracks"].items()
        }
    out: dict[str, list[list[float]]] = {}
    for frame_key in sorted(data, key=lambda k: int(k)):
        f = int(frame_key)
        for obj in data[frame_key]:
            oid = str(obj["object id"])
            loc = obj["3d location"]
            out.setdefault(oid, []).append([f, float(loc[0]), float(loc[1])])
    return out


# ---------------------------------------------------------------- pipeline + CLI

def run(
    dets_path: Path | str,
    calib_path: Path | str,
    fps: float,
    opts: TrackOpts | None = None,
    boundary: Sequence[Sequence[float]] | None = None,
    min_score: float | None = None,
    reid_path: Path | str | None = None,
) -> dict[str, list[list[float]]]:
    """Run floor projection, optional boundary filtering, multi-camera fusion and tracking on a dets.npz file."""
    opts = opts or TrackOpts()
    data = np.load(dets_path, allow_pickle=False)
    cams_cal = load_calibration(Path(calib_path))

    det_cam = data["cam"]
    det_frame = data["frame"]
    det_box = data["box"]
    det_score = data["score"]
    det_app = data["app"]
    frames = [int(f) for f in data["frames"]]
    if reid_path is not None:                    # with appearance: follow people camera by camera, then settle identities
        from camera2d.people_follow import follow, prepare
        from camera2d.people_identity import IdentityOpts, resolve
        emb = np.load(reid_path, allow_pickle=False)["emb"].astype(np.float32)
        if len(emb) != len(det_box):
            raise ValueError("reid and dets have different numbers of boxes")
        boxes = prepare({k: data[k] for k in ("box", "cam", "frame", "score", "frames")}, emb, cams_cal, boundary, 0.6 if min_score is None else min_score)
        return resolve(follow(frames, boxes, fps), frames, fps, IdentityOpts(link_sim=0.3, stay_s=10.0))

    if min_score is not None:
        keep = det_score >= min_score
        det_cam = det_cam[keep]
        det_frame = det_frame[keep]
        det_box = det_box[keep]
        det_score = det_score[keep]
        det_app = det_app[keep]

    poly = None
    if boundary is not None:
        poly = np.asarray(boundary, dtype=np.float32).reshape(-1, 1, 2)

    by_frame: dict[int, list[int]] = {}
    for i, f in enumerate(det_frame):
        by_frame.setdefault(int(f), []).append(i)

    people_per_frame: list[list[dict]] = []
    for f in frames:
        idxs = by_frame.get(f, [])
        if not idxs:
            people_per_frame.append([])
            continue

        by_cam: dict[int, list[int]] = {}
        for i in idxs:
            by_cam.setdefault(int(det_cam[i]), []).append(i)

        pts_list: list[np.ndarray] = []
        cam_list: list[int] = []
        score_list: list[float] = []
        qual_list: list[float] = []
        app_list: list[np.ndarray] = []

        for cam_num, cidxs in by_cam.items():
            cid = f"Camera_{cam_num:04d}"
            if cid not in cams_cal:
                continue
            xy, qual = ground_points(det_box[cidxs], cams_cal[cid])
            for k, i in enumerate(cidxs):
                if qual[k] <= 0.0:
                    continue
                if poly is not None:
                    d_poly = cv2.pointPolygonTest(poly, (float(xy[k, 0]), float(xy[k, 1])), True)
                    if d_poly < -_BOUNDARY_MARGIN_M:
                        continue
                pts_list.append(xy[k])
                cam_list.append(cam_num)
                score_list.append(float(det_score[i]))
                qual_list.append(float(qual[k]))
                app_list.append(det_app[i])

        if pts_list:
            people_per_frame.append(
                [p for p in fuse(
                    np.asarray(pts_list, dtype=float),
                    cam_list,
                    score_list,
                    np.asarray(app_list, dtype=np.float32),
                    radius=opts.fuse_radius_m,
                    qualities=qual_list,
                ) if p["n_cams"] >= opts.min_cams]
            )
        else:
            people_per_frame.append([])

    return track(frames, people_per_frame, fps, opts)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dets", type=Path, required=True, help="detections .npz from camera2d.people_detect")
    p.add_argument("--calib", type=Path, required=True, help="calibration.json")
    p.add_argument("--reid", type=Path, default=None, help="optional embeddings .npz from camera2d.people_reid")
    p.add_argument("--out", type=Path, required=True, help="output tracks.json")
    p.add_argument("--gt", type=Path, default=None, help="optional ground truth json")
    p.add_argument("--layout", type=Path, default=None, help="optional retail_layout.json (uses boundary.polygon)")
    p.add_argument("--fps", type=float, default=15.0, help="recording frame rate")
    p.add_argument("--min-score", type=float, default=0.6, help="minimum detection score")
    a = p.parse_args()

    boundary = None
    if a.layout is not None:
        layout = json.loads(a.layout.read_text())
        boundary = layout.get("boundary", {}).get("polygon")

    meta = np.load(a.dets, allow_pickle=False)
    frames = [int(f) for f in meta["frames"]]
    stride = int(meta["stride"]) if "stride" in meta.files else 1
    model = str(meta["model"]) if "model" in meta.files else ""

    tracks = run(a.dets, a.calib, a.fps, TrackOpts(), boundary=boundary, min_score=a.min_score, reid_path=a.reid)
    out = {
        "tracks": tracks,
        "source": f"detector {model}",
        "frames": [frames[0], frames[-1]] if frames else [],
        "stride": stride,
    }
    if a.gt is not None:
        gt = load_gt(a.gt)
        ev = evaluate(tracks, gt, frames)
        out["eval"] = ev
        print(json.dumps(ev))

    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out))


if __name__ == "__main__":
    main()
