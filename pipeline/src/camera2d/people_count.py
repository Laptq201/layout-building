"""Share of time with the right number of people on the map: tracks.json against the dataset's labels, frame by frame.

"right" compares with the people labelled in that same frame, so a label that starts late counts as one person too many.

Usage:
    python -m camera2d.people_count --tracks tracks.json --gt ground_truth.json [--fps 15]
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path


def compare(tracks: dict, gt: dict, frames: tuple[int, int], stride: int, fps: float = 15.0) -> dict:
    """tracks: {id: [[frame, x, y], ...]}; gt: {frame: [person, ...]}; frames: first and last frame, both included."""
    n = Counter(int(p[0]) for t in tracks.values() for p in t)
    rows = [(f, n[f] - len(gt[str(f)])) for f in range(frames[0], frames[1] + 1, stride) if str(f) in gt]
    if not rows:
        raise ValueError("no frame has both tracks and labels")
    runs: list[list] = []                       # stretches with the same error, gaps under 1 s bridged
    for f, d in rows:
        if d and runs and f / fps - runs[-1][1] < 1 and runs[-1][2] == d:
            runs[-1][1] = f / fps
        elif d:
            runs.append([f / fps, f / fps, d])
    share = lambda test: round(sum(test(d) for _, d in rows) / len(rows), 4)
    return {"frames": len(rows), "right": share(lambda d: d == 0), "too_many": share(lambda d: d > 0), "too_few": share(lambda d: d < 0),
            "longest_errors_s": [[round(a, 1), round(b, 1), d] for a, b, d in sorted(runs, key=lambda r: r[0] - r[1])[:6]]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tracks", type=Path, required=True)
    p.add_argument("--gt", type=Path, required=True)
    p.add_argument("--fps", type=float, default=15.0)
    a = p.parse_args()
    t = json.loads(a.tracks.read_text())
    print(json.dumps(compare(t["tracks"], json.loads(a.gt.read_text()), tuple(t["frames"]), t["stride"], a.fps)))


if __name__ == "__main__":
    main()
