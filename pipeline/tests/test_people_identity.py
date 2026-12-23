"""Synthetic unit tests for camera2d.people_identity (no torch, no dataset)."""
from __future__ import annotations

import time

import numpy as np

from camera2d.people_identity import IdentityOpts, cut, link, piece_mean, resolve

FPS = 15.0
STEP = 3  # 5 processed frames/s at 15 fps


def _unit(seed: int, dim: int = 16) -> np.ndarray:
    v = np.random.default_rng(seed).standard_normal(dim)
    return v / np.linalg.norm(v)


def _track(frames: np.ndarray, xy: np.ndarray, emb: np.ndarray) -> dict:
    return {
        "frames": np.asarray(frames, np.int64),
        "xy": np.asarray(xy, np.float64),
        "emb": np.asarray(emb, np.float64),
    }


def test_empty_input() -> None:
    assert cut([], FPS) == []
    assert link([], FPS) == []
    assert resolve([], [], FPS) == {}


def test_close_approach_swap_unswapped() -> None:
    # Two people pass within 0.3 m at t = 4 s (frame 60), where the tracker swaps their labels.
    t = np.arange(0, 8 * FPS + 1, STEP)  # 0..120 (8 s)
    n = len(t)
    sec = t / FPS
    ea, eb = _unit(1), _unit(2)

    # True paths: A moves left-to-right through (0, +0.15); B moves right-to-left through (0, -0.15).
    xy_a = np.c_[-4.0 + 1.0 * sec, np.full(n, 0.15)]
    xy_b = np.c_[4.0 - 1.0 * sec, np.full(n, -0.15)]
    mid = n // 2

    tr0 = _track(t, np.vstack([xy_a[:mid], xy_b[mid:]]), np.vstack([np.repeat(ea[None], mid, 0), np.repeat(eb[None], n - mid, 0)]))
    tr1 = _track(t, np.vstack([xy_b[:mid], xy_a[mid:]]), np.vstack([np.repeat(eb[None], mid, 0), np.repeat(ea[None], n - mid, 0)]))

    res = resolve([tr0, tr1], t.tolist(), FPS)
    assert len(res) == 2

    # Check each resolved identity stays on its own y-side (no swap).
    ys = [np.array([r[2] for r in rows]) for rows in res.values()]
    assert any(np.allclose(y, 0.15, atol=1e-3) for y in ys)
    assert any(np.allclose(y, -0.15, atol=1e-3) for y in ys)


def test_three_fragments_with_4s_gaps_join() -> None:
    e = _unit(10)
    # Three 2 s segments separated by 4 s gaps; moving at 0.5 m/s so jumps are 2 m <= 0.8 + 2.5*4.
    segs = [(0, 30), (90, 120), (180, 210)]
    tracks = []
    all_frames = np.arange(0, 211, STEP)
    for f0, f1 in segs:
        fr = np.arange(f0, f1 + 1, STEP)
        xy = np.c_[0.5 * (fr / FPS), np.zeros(len(fr))]
        tracks.append(_track(fr, xy, np.repeat(e[None], len(fr), 0)))

    res = resolve(tracks, all_frames.tolist(), FPS)
    assert list(res.keys()) == ["1"]
    # 4 s gaps are > 2 s so they must NOT be linearly filled.
    out_frames = [r[0] for r in res["1"]]
    assert out_frames == sorted(f for f0, f1 in segs for f in range(f0, f1 + 1, STEP))


def test_simultaneous_identical_embeddings_never_share_identity() -> None:
    e = _unit(42)
    fr = np.arange(0, 61, STEP)  # 4 s
    tr0 = _track(fr, np.c_[np.linspace(0, 2, len(fr)), np.full(len(fr), 0.0)], np.repeat(e[None], len(fr), 0))
    tr1 = _track(fr, np.c_[np.linspace(0, 2, len(fr)), np.full(len(fr), 3.0)], np.repeat(e[None], len(fr), 0))
    res = resolve([tr0, tr1], fr.tolist(), FPS)
    assert len(res) == 2


def test_impossible_jump_not_linked() -> None:
    e = _unit(7)
    fr0 = np.arange(0, 46, STEP)   # 0..3 s
    fr1 = np.arange(60, 106, STEP) # 4..7 s (1 s gap after frame 45)
    tr0 = _track(fr0, np.zeros((len(fr0), 2)), np.repeat(e[None], len(fr0), 0))
    tr1 = _track(fr1, np.tile([8.0, 0.0], (len(fr1), 1)), np.repeat(e[None], len(fr1), 0))
    all_fr = np.arange(0, 106, STEP)
    res = resolve([tr0, tr1], all_fr.tolist(), FPS)
    assert len(res) == 2


def test_cut_preserves_every_observation() -> None:
    fr = np.arange(0, 121, STEP)
    n = len(fr)
    # Two close encounters along the track.
    xy0 = np.c_[np.linspace(0, 8, n), np.zeros(n)]
    xy1 = np.full((n, 2), 10.0)
    xy1[8:12] = xy0[8:12] + np.array([0.0, 0.2])
    xy1[26:30] = xy0[26:30] + np.array([0.0, 0.2])
    tr0 = _track(fr, xy0, np.repeat(_unit(1)[None], n, 0))
    tr1 = _track(fr, xy1, np.repeat(_unit(2)[None], n, 0))

    pieces = cut([tr0, tr1], FPS, IdentityOpts())
    for ti, orig in enumerate([tr0, tr1]):
        mine = sorted([p for p in pieces if p["track"] == ti], key=lambda p: p["part"])
        assert [p["part"] for p in mine] == list(range(len(mine)))
        got_f = np.concatenate([p["frames"] for p in mine])
        got_xy = np.concatenate([p["xy"] for p in mine], axis=0)
        got_emb = np.concatenate([p["emb"] for p in mine], axis=0)
        assert np.array_equal(got_f, orig["frames"])
        assert np.array_equal(got_xy, orig["xy"])
        assert np.array_equal(got_emb, orig["emb"])


def test_short_pieces_merged_back() -> None:
    opts = IdentityOpts(min_piece_s=0.6)
    fr = np.arange(0, 61, STEP)  # 4 s
    n = len(fr)
    xy0 = np.c_[np.linspace(0, 4, n), np.zeros(n)]
    # Close encounter near the start (frame 3..6) would create a < 0.6 s leading piece.
    xy1 = np.full((n, 2), 10.0)
    xy1[1:3] = xy0[1:3] + np.array([0.0, 0.2])
    tr0 = _track(fr, xy0, np.repeat(_unit(3)[None], n, 0))
    tr1 = _track(fr, xy1, np.repeat(_unit(4)[None], n, 0))

    pieces = cut([tr0, tr1], FPS, opts)
    p0 = [p for p in pieces if p["track"] == 0]
    assert len(p0) == 1
    assert np.array_equal(p0[0]["frames"], fr)
    assert not p0[0]["clean"][1:3].any()
    # Fallback weight check: if all rows are unclean, piece_mean uses weight * 0.25.
    fake = {"emb": np.repeat(_unit(5)[None], 4, 0), "clean": np.zeros(4, bool)}
    v, w = piece_mean(fake)
    assert np.isclose(np.linalg.norm(v), 1.0)
    assert np.isclose(w, 1.0)


def test_link_400_pieces_fast() -> None:
    rng = np.random.default_rng(123)
    pieces = []
    for i in range(400):
        f0 = int(rng.integers(0, 3000))
        fr = np.arange(f0, f0 + 15, STEP)
        xy = rng.uniform(0.0, 10.0, size=(len(fr), 2))
        e = rng.standard_normal(64)
        e /= np.linalg.norm(e)
        pieces.append({
            "frames": fr,
            "xy": xy,
            "emb": np.repeat(e[None], len(fr), 0),
            "clean": np.ones(len(fr), bool),
            "track": i,
            "part": 0,
        })

    t_start = time.monotonic()
    labels = link(pieces, FPS, IdentityOpts())
    elapsed = time.monotonic() - t_start
    assert len(labels) == 400
    assert elapsed < 5.0
