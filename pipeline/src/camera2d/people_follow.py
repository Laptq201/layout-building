"""Follow people camera by camera: a person already on the map needs one camera only; a new one needs several.

Fusing the cameras first and tracking after (people_track.track) loses whoever only one camera sees for a while, and makes a
person out of boxes of two. Here every known person first takes their box in each camera, and only the boxes left over may start
somebody new:
  1. predict every track (constant velocity, damped);
  2. per camera, assign its boxes to tracks: Mahalanobis distance + re-ID; confirmed tracks choose before tentative ones;
  3. update with each box's own error: a camera knows the direction to a person well and the distance along it badly. The top of
     a box gives a distance only with the person's height, so every track keeps its own (somebody on a chair is 1.2 m high);
  4. fuse the boxes left over; a cluster seen by enough cameras, away from known people, starts a tentative track;
  5. two tracks that stay on one spot, hardly ever in the same camera, and look alike are one person: the younger one goes.

Limits: error sizes measured on MMPTrack (cameras ~2.5 m high, 640x360); a person hidden from all cameras coasts for max_gap_s;
someone only one camera ever sees never starts a track.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

_BIG = 1e6
HEIGHT_M = 1.65                                 # top of the box of somebody standing
LOW_M, HIGH_M = 0.9, 1.95
AGREE_M = 0.6                                   # head and feet point at the same place


@dataclass
class FollowOpts:
    gate: float = 3.5             # Mahalanobis distance a box may have from the predicted place
    max_m: float = 1.5            # ... and metres
    emb_weight: float = 3.0       # (1 - cosine) counts this many sigmas
    min_sim: float = -0.1         # a box less alike than this is never taken
    accel: float = 1.2            # m/s^2, process noise
    damp_s: float = 1.5           # an unseen person stops: velocity halves about every second
    birth_cams: int = 2
    birth_radius_m: float = 1.0
    birth_heights: tuple = (1.65, 1.2)   # boxes that do not meet as somebody standing may as somebody sitting
    birth_free_m: float = 0.5     # leftover boxes closer than this to a known person start nobody
    birth_score: float = 6.0      # boxes collected, minus 1 for each frame unseen, before a tentative track counts
    tentative_gap_s: float = 0.6
    max_gap_s: float = 2.0
    solo_s: float = 6.0           # a person no second camera confirms for this long was a thing, or part of somebody else
    min_pair: float = 0.4         # share of a track's observations that need two cameras or more
    height_rate: float = 0.1
    twin_m: float = 0.5
    twin_s: float = 1.0
    twin_sim: float = 0.3


def box_error(cam_xy: np.ndarray, xy: np.ndarray, quality: np.ndarray) -> np.ndarray:
    """(N, 2, 2) covariance of floor points from boxes: small across the line of sight, large along it."""
    d = np.atleast_2d(xy) - cam_xy
    L = np.maximum(np.linalg.norm(d, axis=1), 1e-6)
    r = d / L[:, None]
    q = np.asarray(quality, float)
    full = q >= 0.95                              # head and feet both seen, and they agree
    along = np.where(full, 0.08 + 0.05 * L, np.where(q >= 0.75, 0.20 + 0.09 * L, 0.10 + 0.10 * L))
    across = np.where(full, 0.08, np.where(q >= 0.75, 0.17, 0.27))
    side = np.column_stack([-r[:, 1], r[:, 0]])
    return (along ** 2)[:, None, None] * (r[:, :, None] * r[:, None, :]) + (across ** 2)[:, None, None] * (side[:, :, None] * side[:, None, :])



def view(boxes: np.ndarray, cam, edge_px: float = 3) -> dict:
    """What (N, 4) xyxy boxes of one camera say about the floor: foot points, and head rays as metres per metre below the camera."""
    boxes = np.asarray(boxes, float).reshape(-1, 4)
    M = np.linalg.inv(cam.P[:, :3])
    o = -M @ cam.P[:, 3]
    u = (boxes[:, 0] + boxes[:, 2]) / 2

    def ray(v):
        d = np.column_stack([u, v, np.ones(len(u))]) @ M.T
        d *= np.sign(np.linalg.det(cam.P[:, :3]))
        down = np.where(d[:, 2] < -1e-6, -d[:, 2], np.nan)
        return d[:, :2] / down[:, None]

    foot, head = o[:2] + o[2] * ray(boxes[:, 3]), ray(boxes[:, 1])
    return {"o": np.tile(o, (len(boxes), 1)), "foot": foot, "ray": head,
            "foot_ok": (boxes[:, 3] < cam.size[1] - edge_px) & np.isfinite(foot).all(1),
            "head_ok": (boxes[:, 1] > edge_px) & np.isfinite(head).all(1)}


def locate(b: dict, height: float = HEIGHT_M) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Floor point, quality and covariance of every box if it shows a person of this height; quality 0 = no idea."""
    o, n = b["o"], len(b["o"])
    head = o[:, :2] + (o[:, 2] - height)[:, None] * np.where(b["head_ok"][:, None], b["ray"], 0)
    foot = np.where(b["foot_ok"][:, None], b["foot"], 0)
    both = b["head_ok"] & b["foot_ok"]
    far = np.linalg.norm(foot - o[:, :2], axis=1) - np.linalg.norm(head - o[:, :2], axis=1)
    agree = both & (np.abs(far) <= AGREE_M)
    # Feet beyond the head: hidden feet (the head is right) or a lower person; one box cannot tell, so the height must come from
    # several cameras (_see_height, birth_heights). Feet nearer than the head: a taller person, the feet are right.
    use_foot = b["foot_ok"] & (~b["head_ok"] | (both & (far < -AGREE_M)))
    xy = np.where(agree[:, None], (head + foot) / 2, np.where(use_foot[:, None], foot, head))
    q = np.where(agree, 1.0, np.where(use_foot, 0.8, np.where(b["head_ok"], 0.5, 0.0)))
    return xy, q, box_error(o[:, :2], xy, q) if n else np.zeros((0, 2, 2))


@dataclass
class _Person:
    x: np.ndarray
    cov: np.ndarray
    emb: np.ndarray
    frame: int                                  # last seen
    score: float
    born: int
    height: float = HEIGHT_M
    confirmed: bool = False
    frames: list = field(default_factory=list)
    xy: list = field(default_factory=list)
    embs: list = field(default_factory=list)
    cams: list = field(default_factory=list)    # cameras per observation
    pair: int = 0                               # last frame seen by two cameras or more
    pair_n: int = 1                             # observations up to and including it
    twin: dict = field(default_factory=dict)    # id(other) -> [frames close, frames sharing a camera]


def _unit(v):
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else v


def _predict(p: _Person, dt: float, o: FollowOpts) -> None:
    k = float(np.exp(-dt / o.damp_s))
    F = np.array([[1, 0, dt, 0], [0, 1, 0, dt], [0, 0, k, 0], [0, 0, 0, k]], float)
    g = np.array([[dt * dt / 2, 0], [0, dt * dt / 2], [dt, 0], [0, dt]])
    p.x = F @ p.x
    # noise per second rather than per step, so the result does not depend on the frame step
    p.cov = F @ p.cov @ F.T + (o.accel ** 2) * (g @ g.T) / max(dt, 1e-6) * 0.2


def _update(p: _Person, z: np.ndarray, R: np.ndarray) -> None:
    K = p.cov[:, :2] @ np.linalg.inv(p.cov[:2, :2] + R)
    p.x = p.x + K @ (z - p.x[:2])
    p.cov = p.cov - K @ p.cov[:2, :]
    p.cov = 0.5 * (p.cov + p.cov.T)


def _assign(people: list[_Person], places: list, emb: np.ndarray, idx: np.ndarray, o: FollowOpts) -> list[tuple[int, int]]:
    """Pairs (person, box) among the boxes idx; places[i] = locate() of all boxes for person i."""
    if not people or not len(idx):
        return []
    cost = np.full((len(people), len(idx)), _BIG)
    for i, (p, (z, q, R)) in enumerate(zip(people, places)):
        d = z[idx] - p.x[:2]
        m = np.sqrt(np.maximum(np.einsum("jk,jkl,jl->j", d, np.linalg.inv(p.cov[:2, :2] + R[idx]), d), 0))
        sim = np.where(np.linalg.norm(emb[idx], axis=1) < 1e-6, 0.5, emb[idx] @ p.emb)
        ok = (m <= o.gate) & (np.linalg.norm(d, axis=1) <= o.max_m) & (sim >= o.min_sim) & (q[idx] > 0)
        cost[i, ok] = (m + o.emb_weight * (1 - sim))[ok]
    return [(int(i), int(j)) for i, j in zip(*linear_sum_assignment(cost)) if cost[i, j] < _BIG / 2]


def _heights(xy: np.ndarray, b: dict, js) -> np.ndarray:
    """Height of the box tops above the floor if the person stands at xy."""
    js = [j for j in js if b["head_ok"][j]]
    r = b["ray"][js]
    return b["o"][js, 2] - np.einsum("ij,ij->i", xy - b["o"][js, :2], r) / np.maximum(np.einsum("ij,ij->i", r, r), 1e-6)


def _see_height(p: _Person, b: dict, js: list[int], place, rate: float) -> None:
    """Learn the height where the place does not rest on it: two cameras, or feet in view."""
    sure = [j for j in js if place[1][j] >= 0.75]
    if len(js) < 2 and not sure:
        return
    xy = place[0][sure].mean(0) if len(js) < 2 and place[1][sure[0]] < 0.95 else p.x[:2]
    h = _heights(xy, b, js)
    if len(h):
        p.height += rate * (float(np.clip(np.median(h), LOW_M, HIGH_M)) - p.height)


def centred(emb: np.ndarray) -> np.ndarray:
    """Unit embeddings minus what everybody in the recording shares: same person ~0.5, others ~-0.1 (raw: 0.80 and 0.59)."""
    e = emb / np.maximum(np.linalg.norm(emb, axis=1, keepdims=True), 1e-9)
    seen = np.linalg.norm(emb, axis=1) > 1e-6
    if seen.any():
        e[seen] -= e[seen].mean(0)
    return e / np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-9)


def _single(rows: list[int], box: np.ndarray, cam: np.ndarray, score: np.ndarray, emb: np.ndarray) -> list[int]:
    """One frame's boxes without the second box of a person in the same camera."""
    keep: list[int] = []
    for a in sorted(rows, key=lambda r: -score[r]):
        for b in keep:
            if cam[a] != cam[b]:
                continue
            wh = np.minimum(box[a, 2:], box[b, 2:]) - np.maximum(box[a, :2], box[b, :2])
            if (wh <= 0).any():
                continue
            sa, sb, both = np.prod(box[a, 2:] - box[a, :2]), np.prod(box[b, 2:] - box[b, :2]), wh.prod()
            if both > 0.6 * (sa + sb - both) or (both > 0.8 * min(sa, sb) and emb[a] @ emb[b] > 0.3):
                break
        else:
            keep.append(a)
    return sorted(keep)


def prepare(dets: dict, emb: np.ndarray, cams: dict, boundary=None, min_score: float = 0.6, margin_m: float = 0.3) -> list[dict]:
    """The boxes of follow(), per entry of dets["frames"]; dets = arrays of people_detect, cams = {id: Camera}."""
    import cv2
    box, cam, score, n = np.asarray(dets["box"], float), np.asarray(dets["cam"]).astype(int), np.asarray(dets["score"], float), len(dets["box"])
    V = {"o": np.zeros((n, 3)), "foot": np.zeros((n, 2)), "ray": np.zeros((n, 2)), "foot_ok": np.zeros(n, bool), "head_ok": np.zeros(n, bool)}
    for c in np.unique(cam):
        if f"Camera_{c:04d}" in cams:
            m = np.flatnonzero(cam == c)
            for k, v in view(box[m], cams[f"Camera_{c:04d}"]).items():
                V[k][m] = v
    xy, q, _ = locate(V)
    ok = (score >= min_score) & (q > 0)
    if boundary is not None:
        poly = np.asarray(boundary, np.float32).reshape(-1, 1, 2)
        ok[ok] = [cv2.pointPolygonTest(poly, (float(x), float(y)), True) >= -margin_m for x, y in xy[ok]]
    e = np.zeros_like(emb, dtype=np.float32)
    good = score >= min_score
    e[good] = centred(np.asarray(emb[good], np.float32))
    rows: dict[int, list[int]] = {}
    for r in np.flatnonzero(ok):
        rows.setdefault(int(dets["frame"][r]), []).append(int(r))
    out = []
    for f in dets["frames"]:
        j = np.array(_single(rows.get(int(f), []), box, cam, score, e), int)
        out.append({**{k: v[j] for k, v in V.items()}, "cam": cam[j], "score": score[j], "emb": e[j]})
    return out


def follow(frames: list[int], boxes: list[dict], fps: float, opts: FollowOpts | None = None) -> list[dict]:
    """boxes: per frame the arrays of view() plus "cam" (N,), "score" (N,), "emb" (N, D; mean over the recording removed, unit).

    Returns tracks [{"frames", "xy", "emb"}], the input of people_identity.resolve.
    """
    from camera2d.people_track import fuse
    o = opts or FollowOpts()
    live: list[_Person] = []
    done: list[_Person] = []
    last = None
    for f, b in zip(frames, boxes):
        dt = 0.0 if last is None else (f - last) / fps
        last = f
        keep = []
        for p in live:
            gap = (f - p.frame) / fps
            if gap > (o.max_gap_s if p.confirmed else o.tentative_gap_s):
                if p.confirmed:
                    done.append(p)
                continue
            if (f - p.pair) / fps > o.solo_s:
                for v in (p.frames, p.xy, p.embs, p.cams):   # what followed the last confirmation goes too
                    del v[p.pair_n:]
                if p.confirmed:
                    done.append(p)
                continue
            if dt > 0:
                _predict(p, dt, o)
            keep.append(p)
        live = keep
        n = len(b["cam"])
        places = [locate(b, p.height) for p in live] if n else []
        free = np.ones(n, bool)
        got: dict[int, list[int]] = {}
        for c in np.unique(b["cam"]) if n else ():
            for stage in (True, False):
                who = [i for i, p in enumerate(live) if p.confirmed == stage]
                idx = np.flatnonzero((b["cam"] == c) & free)
                for i, j in _assign([live[i] for i in who], [places[i] for i in who], b["emb"], idx, o):
                    got.setdefault(who[i], []).append(int(idx[j]))
                    free[idx[j]] = False
        for i, js in got.items():
            p = live[i]
            for j in sorted(js, key=lambda j: np.trace(places[i][2][j])):
                _update(p, places[i][0][j], places[i][2][j])
            _see_height(p, b, js, places[i], o.height_rate)
            e = _unit(b["emb"][js].sum(0))
            p.emb = _unit(0.95 * p.emb + 0.05 * e) if np.linalg.norm(e) > 0 else p.emb
            p.frame, p.score = f, p.score + len(js)
            p.frames.append(f), p.xy.append(p.x[:2].copy()), p.embs.append(e), p.cams.append(frozenset(int(b["cam"][j]) for j in js))
            if len(p.cams[-1]) >= 2:
                p.pair, p.pair_n = f, len(p.frames)
            p.confirmed = p.confirmed or p.score >= o.birth_score
        for i, p in enumerate(live):
            if i not in got and not p.confirmed:
                p.score -= 1
        live = _drop_twins(live, f, fps, o)
        for h in o.birth_heights if free.any() else ():
            xy, q, _ = locate(b, h)
            idx = np.flatnonzero(free & (q > 0))
            for c in fuse(xy[idx], b["cam"][idx], b["score"][idx], np.ones((len(idx), 1), np.float32), radius=o.birth_radius_m,
                          qualities=q[idx], embs=b["emb"][idx]):
                z = np.array([c["x"], c["y"]])
                if c["n_cams"] < o.birth_cams or any(np.linalg.norm(p.x[:2] - z) < o.birth_free_m for p in live):
                    continue
                live.append(_Person(np.r_[z, 0, 0], np.diag([0.1, 0.1, 0.5, 0.5]), c["emb"], f, float(c["n_cams"]), f, height=h,
                                    frames=[f], xy=[z], embs=[c["emb"]], cams=[frozenset()], pair=f))
                free[idx[c["members"]]] = False
    done += [p for p in live if p.confirmed]
    return [{"frames": np.array(p.frames, np.int64), "xy": np.array(p.xy, float), "emb": np.array(p.embs, float), "cams": list(p.cams)} for p in done if p.frames and np.mean([len(c) >= 2 for c in p.cams]) >= o.min_pair]


def _drop_twins(live: list[_Person], f: int, fps: float, o: FollowOpts) -> list[_Person]:
    drop = set()
    seen = [p for p in live if p.confirmed and p.frame == f]
    for i, a in enumerate(seen):
        for b in seen[i + 1:]:
            old, new = (a, b) if a.born <= b.born else (b, a)
            if np.linalg.norm(a.x[:2] - b.x[:2]) > o.twin_m or a.emb @ b.emb < o.twin_sim:
                new.twin.pop(id(old), None)
                continue
            t = new.twin.setdefault(id(old), [f, 0, 0])
            t[1] += 1
            t[2] += bool(a.cams[-1] & b.cams[-1])
            if (f - t[0]) / fps >= o.twin_s and t[2] <= 0.1 * t[1]:
                k = next(k for k, g in enumerate(new.frames) if g >= t[0])
                new.frames, new.xy, new.embs, new.cams = new.frames[:k], new.xy[:k], new.embs[:k], new.cams[:k]
                drop.add(id(new))
    return [p for p in live if id(p) not in drop]
