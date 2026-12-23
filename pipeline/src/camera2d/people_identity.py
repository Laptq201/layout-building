"""Correct multi-camera person track identities using appearance embeddings (pure numpy).

Fixes two tracker errors:
  * identity swaps when two people pass close to each other: each track is cut at the middle of every interval where it is
    within near_m of another track, and embeddings inside that interval (padded by near_pad_s) are excluded from appearance;
  * fragmented tracks of one person: pieces are joined by greedy agglomerative average-linkage clustering on appearance
    subject to no time overlap beyond overlap_s and physically possible jumps (slack_m + max_speed * gap_s).

Limits:
  * pure appearance + kinematics: two people who look identical and cross or leave in sequence may still be confused;
  * pieces with no embedding can only rejoin consecutive parts of the same source track;
  * expects L2-normalised embedding rows (all-zero row = missing embedding).

Usage (library):
    from camera2d.people_identity import IdentityOpts, cut, link, piece_mean, resolve
    identities = resolve(tracks, frames, fps=15.0, opts=IdentityOpts())
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass
class IdentityOpts:
    near_m: float = 0.6
    near_pad_s: float = 0.4
    min_piece_s: float = 0.6
    link_sim: float = 0.5
    max_speed: float = 2.5
    slack_m: float = 0.8
    overlap_s: float = 0.2
    min_id_s: float = 3.0
    fill_s: float = 2.0           # gaps up to this are filled along a line
    stay_s: float = 0.0           # ... and up to this when the person reappears within stay_m (hidden, not gone); 0 = off
    stay_m: float = 1.0


def _piece_duration(frames: np.ndarray, fps: float) -> float:
    return float(frames[-1] - frames[0]) / fps if len(frames) >= 2 else 0.0


def _near_intervals(frames: np.ndarray, near_mask: np.ndarray, fps: float, pad_s: float) -> list[tuple[int, int]]:
    """Contiguous near intervals (frame start, frame end), merged when separated by less than 2 * near_pad_s."""
    idx = np.flatnonzero(near_mask)
    if len(idx) == 0:
        return []
    intervals: list[list[int]] = []
    start = end = int(idx[0])
    for k in idx[1:]:
        k = int(k)
        if k == end + 1:
            end = k
        else:
            intervals.append([int(frames[start]), int(frames[end])])
            start = end = k
    intervals.append([int(frames[start]), int(frames[end])])

    merged = [intervals[0]]
    merge_gap_f = 2.0 * pad_s * fps
    for f0, f1 in intervals[1:]:
        if (f0 - merged[-1][1]) < merge_gap_f:
            merged[-1][1] = f1
        else:
            merged.append([f0, f1])
    return [(a, b) for a, b in merged]


def _slice_piece(track: dict, start: int, end: int, clean: np.ndarray) -> dict:
    p = {k: v for k, v in track.items() if k not in ("frames", "xy", "emb", "clean")}
    p["frames"] = np.asarray(track["frames"][start:end], np.int64)
    p["xy"] = np.asarray(track["xy"][start:end], np.float64)
    p["emb"] = np.asarray(track["emb"][start:end], np.float64)
    p["clean"] = clean[start:end].copy()
    return p


def _concat_pieces(a: dict, b: dict) -> dict:
    p = {k: v for k, v in a.items() if k not in ("frames", "xy", "emb", "clean")}
    p["frames"] = np.concatenate([a["frames"], b["frames"]])
    p["xy"] = np.concatenate([a["xy"], b["xy"]], axis=0)
    p["emb"] = np.concatenate([a["emb"], b["emb"]], axis=0)
    p["clean"] = np.concatenate([a["clean"], b["clean"]])
    return p


def cut(tracks: list[dict], fps: float, opts: IdentityOpts | None = None) -> list[dict]:
    """Cut tracks at midpoints of close-approach intervals and flag padded interval rows as clean=False."""
    if not tracks:
        return []
    opts = opts or IdentityOpts()

    # Map each frame to the observations present on it for O(total_obs) proximity checks.
    by_frame: dict[int, list[tuple[int, float, float]]] = {}
    for ti, tr in enumerate(tracks):
        fr = np.asarray(tr["frames"], np.int64)
        xy = np.asarray(tr["xy"], np.float64)
        for f, (x, y) in zip(fr, xy):
            by_frame.setdefault(int(f), []).append((ti, float(x), float(y)))

    near_sq = opts.near_m * opts.near_m
    pad_f = opts.near_pad_s * fps
    out: list[dict] = []

    for ti, tr in enumerate(tracks):
        fr = np.asarray(tr["frames"], np.int64)
        xy = np.asarray(tr["xy"], np.float64)
        n = len(fr)
        if n == 0:
            continue

        near = np.zeros(n, bool)
        for k in range(n):
            xk, yk = float(xy[k, 0]), float(xy[k, 1])
            for tj, xj, yj in by_frame[int(fr[k])]:
                if tj != ti:
                    dx = xk - xj
                    dy = yk - yj
                    if dx * dx + dy * dy <= near_sq:
                        near[k] = True
                        break

        intervals = _near_intervals(fr, near, fps, opts.near_pad_s)
        clean = np.ones(n, bool)
        cuts: list[int] = []
        for f0, f1 in intervals:
            clean[(fr >= f0 - pad_f) & (fr <= f1 + pad_f)] = False
            mid = 0.5 * (f0 + f1)
            sp = int(np.searchsorted(fr, mid, side="left"))
            if 0 < sp < n:
                cuts.append(sp)

        bounds = [0] + sorted(set(cuts)) + [n]
        parts = [_slice_piece(tr, a, b, clean) for a, b in zip(bounds[:-1], bounds[1:]) if b > a]

        # Merge pieces shorter than min_piece_s back into their longer neighbour from the same track.
        while len(parts) >= 2:
            durs = [_piece_duration(p["frames"], fps) for p in parts]
            short_idx = int(np.argmin(durs))
            if durs[short_idx] >= opts.min_piece_s:
                break
            if short_idx == 0:
                merge_with = 1
            elif short_idx == len(parts) - 1:
                merge_with = short_idx - 1
            else:
                left_d, right_d = durs[short_idx - 1], durs[short_idx + 1]
                if left_d > right_d or (left_d == right_d and len(parts[short_idx - 1]["frames"]) >= len(parts[short_idx + 1]["frames"])):
                    merge_with = short_idx - 1
                else:
                    merge_with = short_idx + 1
            lo, hi = min(short_idx, merge_with), max(short_idx, merge_with)
            parts[lo:hi + 1] = [_concat_pieces(parts[lo], parts[hi])]

        for pi, p in enumerate(parts):
            p["track"] = ti
            p["part"] = pi
            out.append(p)
    return out


def piece_mean(piece: dict) -> tuple[np.ndarray, float]:
    """(L2-normalised mean embedding, weight) from clean non-zero rows, or all non-zero rows with weight * 0.25."""
    emb = np.asarray(piece["emb"], np.float64)
    dim = emb.shape[1] if emb.ndim == 2 else 0
    if len(emb) == 0:
        return np.zeros(dim, np.float64), 0.0
    nz = np.linalg.norm(emb, axis=1) > 0
    clean = piece.get("clean")
    if clean is not None:
        sel = nz & np.asarray(clean, bool)
        scale = 1.0
        if not sel.any():
            sel = nz
            scale = 0.25
    else:
        sel = nz
        scale = 1.0
    if not sel.any():
        return np.zeros(dim, np.float64), 0.0
    vec = emb[sel].sum(axis=0)
    norm = float(np.linalg.norm(vec))
    if norm == 0.0:
        return np.zeros(dim, np.float64), 0.0
    return vec / norm, float(sel.sum()) * scale


def _pair_stats(
    m_a: list[int],
    m_b: list[int],
    t0: np.ndarray,
    t1: np.ndarray,
    p0: np.ndarray,
    p1: np.ndarray,
    track: np.ndarray,
    part: np.ndarray,
    opts: IdentityOpts,
) -> tuple[float, bool] | None:
    """Return (bonus, any_consecutive_same_track) for merging time-sorted groups m_a and m_b, or None if jump infeasible."""
    ia = ib = 0
    na, nb = len(m_a), len(m_b)
    prev_i = -1
    prev_s = -1
    best_bonus = -1.0
    any_consec = False
    max_speed = opts.max_speed
    slack_m = opts.slack_m
    while ia < na or ib < nb:
        if ib == nb or (ia < na and (t0[m_a[ia]], t1[m_a[ia]], m_a[ia]) <= (t0[m_b[ib]], t1[m_b[ib]], m_b[ib])):
            cur_i = m_a[ia]
            cur_s = 0
            ia += 1
        else:
            cur_i = m_b[ib]
            cur_s = 1
            ib += 1
        if prev_s != -1 and cur_s != prev_s:
            gap_s = float(t0[cur_i] - t1[prev_i])
            if gap_s < 0.0:
                gap_s = 0.0
            jump_m = math.hypot(float(p0[cur_i, 0] - p1[prev_i, 0]), float(p0[cur_i, 1] - p1[prev_i, 1]))
            if jump_m > slack_m + max_speed * gap_s:
                return None
            b = 0.10 * math.exp(-gap_s * 0.5) * math.exp(-jump_m)
            if b > best_bonus:
                best_bonus = b
            if track[prev_i] == track[cur_i] and part[cur_i] == part[prev_i] + 1:
                any_consec = True
        prev_i = cur_i
        prev_s = cur_s
    bonus = (best_bonus if best_bonus > 0.0 else 0.0) + (0.05 if any_consec else 0.0)
    return bonus, any_consec


def link(pieces: list[dict], fps: float, opts: IdentityOpts | None = None) -> list[int]:
    """Agglomerative identity linking across pieces; returns an integer identity label per piece."""
    n = len(pieces)
    if n == 0:
        return []
    if n == 1:
        return [0]
    opts = opts or IdentityOpts()

    t0 = np.array([float(p["frames"][0]) / fps for p in pieces], np.float64)
    t1 = np.array([float(p["frames"][-1]) / fps for p in pieces], np.float64)
    p0 = np.array([p["xy"][0] for p in pieces], np.float64)
    p1 = np.array([p["xy"][-1] for p in pieces], np.float64)
    track = np.array([int(p.get("track", i)) for i, p in enumerate(pieces)], np.int64)
    part = np.array([int(p.get("part", 0)) for p in pieces], np.int64)

    means = [piece_mean(p) for p in pieces]
    dim = len(means[0][0])
    wsum = np.zeros((n, dim), np.float64)
    unit = np.zeros((n, dim), np.float64)
    has_emb = np.zeros(n, bool)
    for i, (vec, w) in enumerate(means):
        if w > 0.0 and dim > 0:
            wsum[i] = w * vec
            unit[i] = vec
            has_emb[i] = True

    ov = np.minimum(t1[:, None], t1[None, :]) - np.maximum(t0[:, None], t0[None, :])
    compat = ov <= opts.overlap_s
    np.fill_diagonal(compat, False)

    consec_hint = (track[:, None] == track[None, :]) & (np.abs(part[:, None] - part[None, :]) == 1)
    np.fill_diagonal(consec_hint, False)

    members: list[list[int]] = [[i] for i in range(n)]
    active = np.ones(n, bool)
    scores = np.full((n, n), -np.inf, np.float64)
    min_thr = opts.link_sim - 0.15

    def eval_pair(a: int, b: int, sim: float) -> float:
        both_emb = bool(has_emb[a] and has_emb[b])
        if both_emb and sim < min_thr and not consec_hint[a, b]:
            return -np.inf
        if not both_emb and not consec_hint[a, b]:
            return -np.inf
        st = _pair_stats(members[a], members[b], t0, t1, p0, p1, track, part, opts)
        if st is None:
            return -np.inf
        bonus, any_consec = st
        if both_emb:
            thr = min_thr if any_consec else opts.link_sim
            return sim + bonus if sim >= thr else -np.inf
        return bonus if any_consec else -np.inf

    # Initial upper-triangular score matrix.
    sim_all = unit @ unit.T if dim > 0 else np.zeros((n, n), np.float64)
    cand_i, cand_j = np.nonzero(np.triu(compat, k=1) & (((sim_all >= min_thr) & has_emb[:, None] & has_emb[None, :]) | consec_hint))
    for i, j in zip(cand_i.tolist(), cand_j.tolist()):
        scores[i, j] = eval_pair(i, j, float(sim_all[i, j]))

    while True:
        flat = int(np.argmax(scores))
        best = float(scores.flat[flat])
        if not math.isfinite(best):
            break
        a, b = divmod(flat, n)
        if a > b:
            a, b = b, a

        # Merge group b into group a, keeping members[a] sorted by (t0, t1, idx).
        merged: list[int] = []
        ia = ib = 0
        ma, mb = members[a], members[b]
        while ia < len(ma) or ib < len(mb):
            if ib == len(mb) or (ia < len(ma) and (t0[ma[ia]], t1[ma[ia]], ma[ia]) <= (t0[mb[ib]], t1[mb[ib]], mb[ib])):
                merged.append(ma[ia])
                ia += 1
            else:
                merged.append(mb[ib])
                ib += 1
        members[a] = merged
        members[b] = []
        active[b] = False

        if dim > 0:
            wsum[a] += wsum[b]
            nrm = float(np.linalg.norm(wsum[a]))
            if nrm > 0.0:
                unit[a] = wsum[a] / nrm
                has_emb[a] = True
            else:
                unit[a] = 0.0
                has_emb[a] = False

        compat[a] &= compat[b]
        compat[:, a] = compat[a]
        compat[a, a] = False
        compat[b, :] = False
        compat[:, b] = False

        consec_hint[a] |= consec_hint[b]
        consec_hint[:, a] = consec_hint[a]
        consec_hint[a, a] = False
        consec_hint[b, :] = False
        consec_hint[:, b] = False

        scores[b, :] = -np.inf
        scores[:, b] = -np.inf
        scores[a, :] = -np.inf
        scores[:, a] = -np.inf

        # Recompute only pairs involving the newly merged group a.
        others = np.flatnonzero(active & compat[a])
        if len(others) == 0:
            continue
        sims = unit[others] @ unit[a] if dim > 0 else np.zeros(len(others), np.float64)
        for c, sim in zip(others.tolist(), sims.tolist()):
            sc = eval_pair(a, c, sim)
            if a < c:
                scores[a, c] = sc
            else:
                scores[c, a] = sc

    labels = [0] * n
    gid = 0
    for grp in members:
        if not grp:
            continue
        for i in grp:
            labels[i] = gid
        gid += 1
    return labels


def resolve(tracks: list[dict], frames: list[int] | np.ndarray, fps: float,
            opts: IdentityOpts | None = None) -> dict[str, list[list[float | int]]]:
    """Cut, link, deduplicate slight overlaps, fill short gaps linearly on frames, and drop short identities."""
    if not tracks:
        return {}
    opts = opts or IdentityOpts()
    pieces = cut(tracks, fps, opts)
    if not pieces:
        return {}
    labels = link(pieces, fps, opts)

    frames_arr = np.asarray(sorted(frames), np.int64) if len(frames) > 0 else np.empty(0, np.int64)
    step_f = float(np.median(np.diff(frames_arr))) if len(frames_arr) >= 2 else 1.0

    groups: dict[int, list[dict]] = {}
    for p, lab in zip(pieces, labels):
        groups.setdefault(lab, []).append(p)

    survivors: list[list[list[float | int]]] = []
    for grp in groups.values():
        # For frames shared by slightly overlapping pieces, keep the observation from the piece with more rows.
        by_frame: dict[int, tuple[int, float, float]] = {}
        for p in grp:
            nrows = len(p["frames"])
            for f, (x, y) in zip(p["frames"], p["xy"]):
                fi = int(f)
                prev = by_frame.get(fi)
                if prev is None or nrows > prev[0]:
                    by_frame[fi] = (nrows, float(x), float(y))

        obs_f = sorted(by_frame)
        if not obs_f:
            continue
        obs_s = len(obs_f) * step_f / fps
        if obs_s < opts.min_id_s:
            continue

        rows: list[list[float | int]] = []
        for idx, fa in enumerate(obs_f):
            _, xa, ya = by_frame[fa]
            rows.append([fa, round(xa, 4), round(ya, 4)])
            if idx + 1 >= len(obs_f) or len(frames_arr) == 0:
                continue
            fb = obs_f[idx + 1]
            gap_f = fb - fa
            _, xb, yb = by_frame[fb]
            if 0 < gap_f <= opts.fill_s * fps or gap_f <= opts.stay_s * fps and math.hypot(xb - xa, yb - ya) <= opts.stay_m:
                lo = int(np.searchsorted(frames_arr, fa, side="right"))
                hi = int(np.searchsorted(frames_arr, fb, side="left"))
                for fi in frames_arr[lo:hi].tolist():
                    t = (fi - fa) / gap_f
                    rows.append([int(fi), round(xa + t * (xb - xa), 4), round(ya + t * (yb - ya), 4)])
        survivors.append(rows)

    survivors.sort(key=lambda r: (r[0][0], r[-1][0]))
    return {str(i + 1): rows for i, rows in enumerate(survivors)}
