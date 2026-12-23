"""Do the people on the map move when the real ones do? Tracks against the dataset's own labels (same frame numbers as the video).

Every frame, tracks and labelled people are paired (closest pairs first by total distance, at most max_m apart). For the pairs:
position error, walking / standing agreement, correlation of speed, and the time shift at which the speeds agree best.

Usage:
    python -m camera2d.people_motion --tracks retail_0_tracks.json --gt retail_0_gt.json [--fps 15] [--out motion.json]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

HALF_S = 0.5          # speed = displacement over +- this
WALK, STAND = 0.4, 0.15   # m/s: a labelled person clearly walks / clearly stands
CUT = 0.25            # m/s: a track counts as moving above this


def load_gt(path: Path) -> dict[str, dict[int, tuple[float, float]]]:
    """{"tracks": {id: [[frame, x, y], ...]}} or the dataset form {frame: [{"object id", "3d location"}]}."""
    d = json.loads(path.read_text())
    if "tracks" in d:
        return {k: {int(f): (x, y) for f, x, y in v} for k, v in d["tracks"].items()}
    out: dict[str, dict] = {}
    for f, people in d.items():
        for p in people:
            out.setdefault(str(p["object id"]), {})[int(f)] = tuple(p["3d location"][:2])
    return out


def speeds(tr: dict[int, tuple[float, float]], h: int, fps: float) -> dict[int, float]:
    return {f: float(np.hypot(tr[f + h][0] - tr[f - h][0], tr[f + h][1] - tr[f - h][1])) / (2 * h / fps)
            for f in tr if f - h in tr and f + h in tr}


def compare(tracks: dict, gt: dict, stride: int, fps: float = 15.0, max_m: float = 1.0) -> dict:
    from scipy.optimize import linear_sum_assignment
    h = max(stride, int(round(HALF_S * fps / stride)) * stride)
    vt, vg = ({k: speeds(v, h, fps) for k, v in d.items()} for d in (tracks, gt))
    frames = sorted({f for v in gt.values() for f in v if f % stride == 0} & set(range(0, 1 + max(max(v) for v in tracks.values()))))
    pairs, n_gt, n_tr = [], 0, 0
    for f in frames:
        G, T = [k for k in gt if f in gt[k]], [k for k in tracks if f in tracks[k]]
        n_gt, n_tr = n_gt + len(G), n_tr + len(T)
        if not G or not T:
            continue
        D = np.hypot(*(np.array([gt[k][f] for k in G])[:, None] - np.array([tracks[k][f] for k in T])[None]).transpose(2, 0, 1))
        for i, j in zip(*linear_sum_assignment(np.where(D <= max_m, D, 1e3))):
            if D[i, j] <= max_m:
                pairs.append((f, G[i], T[j], float(D[i, j])))
    both = np.array([(vg[g][f], vt[t][f]) for f, g, t, _ in pairs if f in vg[g] and f in vt[t]])
    walk, stand = both[:, 0] >= WALK, both[:, 0] <= STAND
    lags = {}
    for k in range(-10, 11):                     # the track's speed k strides later against the label's now
        q = np.array([(vg[g][f], vt[t][f + k * stride]) for f, g, t, _ in pairs if f in vg[g] and f + k * stride in vt[t]])
        lags[round(k * stride / fps, 2)] = float(np.corrcoef(q.T)[0, 1])
    best = max(lags, key=lags.get)
    err = np.array([p[3] for p in pairs])
    return {"label_positions": n_gt, "found": round(len(pairs) / n_gt, 3), "real": round(len(pairs) / n_tr, 3),
            "error_m_median": round(float(np.median(err)), 3), "error_m_p90": round(float(np.percentile(err, 90)), 3),
            "walk_agree": round(float((both[walk, 1] > CUT).mean()), 3), "stand_agree": round(float((both[stand, 1] <= CUT).mean()), 3),
            "n_walk": int(walk.sum()), "n_stand": int(stand.sum()), "speed_corr": round(lags[0.0], 3), "best_shift_s": best,
            "corr_at_best": round(lags[best], 3)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tracks", type=Path, required=True)
    p.add_argument("--gt", type=Path, required=True)
    p.add_argument("--fps", type=float, default=15.0)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    d = json.loads(a.tracks.read_text())
    r = compare({k: {int(f): (x, y) for f, x, y in v} for k, v in d["tracks"].items()}, load_gt(a.gt), int(d.get("stride", 3)), a.fps)
    print(json.dumps(r))
    if a.out:
        a.out.write_text(json.dumps(r, indent=1))


if __name__ == "__main__":
    main()
