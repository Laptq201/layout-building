import json
import sys

import cv2
import numpy as np

from camera2d.entrances import cluster_points, find_entrances, main, track_events
from camera2d.vectorize_map import LEGEND_W, render

SQUARE = [[[0, 0], [10, 0], [10, 8], [0, 8]]]  # 10 x 8 m room; west edge = polygon 0, edge 3
ORANGE = (0, 140, 255)


def _ref_tracks(n=301):
    """Two tracks spanning the whole clip (frames 0..n-1) in the middle of the room: they set the clip edges and
    give no births or deaths."""
    return {"mid1": [(f, 6.0, 2.0) for f in range(n)], "mid2": [(f, 7.0, 6.0) for f in range(n)]}


def _west_door_tracks(prefix="w", ys=(3.8, 3.9, 4.1, 4.2), x=0.2):
    """Tracks that appear at (x, y) and vanish at (x, y') near the west wall, moving through the room."""
    tracks = {}
    for i, y in enumerate(ys):
        tracks[f"{prefix}{i}"] = ([(100, x, y)] + [(f, 5.0, 4.0) for f in range(101, 200)]
                                  + [(200, x, 8.0 - y)])
    return tracks


MAIN_SHRUNK = [{"exterior": [[1.5, 0], [10, 0], [10, 8], [1.5, 8]], "holes": []}]  # west side at x = 1.5


def test_track_events_ignores_clip_edges_and_splits_on_long_gaps():
    tracks = {"a": [(f, 1.0, 1.0) for f in range(0, 101)], "b": [(f, 5.0, 5.0) for f in range(50, 151)]}
    births, deaths = track_events(tracks)
    assert [tuple(b) for b in births] == [(5.0, 5.0)]          # a starts at the first clip frame: ignored
    assert [tuple(d) for d in deaths] == [(1.0, 1.0)]          # b ends at the last clip frame: ignored

    gap = {"g": [(f, 2.0, 2.0) for f in range(50, 81)] + [(f, 3.0, 3.0) for f in range(120, 151)],
           **_ref_tracks(201)}                                  # 39 missing frames > 30: two pieces
    births, deaths = track_events(gap)
    assert len(births) == 2 and len(deaths) == 2
    assert [tuple(b) for b in births] == [(2.0, 2.0), (3.0, 3.0)]
    assert [tuple(d) for d in deaths] == [(2.0, 2.0), (3.0, 3.0)]

    short_gap = {"g": [(f, 2.0, 2.0) for f in range(50, 81)] + [(f, 3.0, 3.0) for f in range(111, 142)],
                 **_ref_tracks(201)}                             # exactly 30 missing frames: not split
    births, deaths = track_events(short_gap)
    assert len(births) == 1 and len(deaths) == 1


def test_cluster_points_two_groups_and_an_outlier():
    A = [(0, 0), (0.1, 0), (0, 0.1), (0.1, 0.1), (0.05, 0.05)]
    B = [(5, 5), (5.1, 5), (5, 5.1)]
    P = np.array(A + B + [(20, 20)], float)
    clusters = cluster_points(P, radius=0.6)
    assert [len(m) for _, m in clusters] == [5, 3, 1]
    assert np.linalg.norm(clusters[0][0] - np.array([0.05, 0.05])) <= 0.05
    assert np.linalg.norm(clusters[1][0] - np.array([5.033, 5.033])) <= 0.05
    assert sorted(np.concatenate([m for _, m in clusters]).tolist()) == list(range(len(P)))


def test_find_entrances_on_west_wall_of_a_square_room():
    tracks = {**_ref_tracks(), **_west_door_tracks()}
    store = {"outline": SQUARE}
    found = find_entrances(tracks, store)
    assert len(found) == 1
    e = found[0]
    assert e["edge"] == [0, 3]
    assert abs(e["p1"][0]) < 0.01 and abs(e["p2"][0]) < 0.01
    assert abs(e["center"][1] - 4.0) < 0.3
    assert e["width_m"] >= 0.9
    assert e["events"] == 8 and e["births"] == 4 and e["deaths"] == 4
    assert e["evidence"] == "tracks"
    assert abs(e["dist_m"] - 0.2) < 0.01  # cluster centre at x = 0.2
    assert e["anchor"] == "outline"


def test_entrance_anchored_on_main_map_boundary():
    tracks = {**_ref_tracks(), **_west_door_tracks(prefix="m", x=1.7)}
    found = find_entrances(tracks, {"outline": SQUARE, "main_map": MAIN_SHRUNK})
    assert len(found) == 1
    e = found[0]
    assert e["anchor"] == "main" and e["edge"] == [0, 3]
    assert abs(e["p1"][0] - 1.5) < 0.01 and abs(e["p2"][0] - 1.5) < 0.01
    assert abs(e["p1"][0] - e["p2"][0]) < 1e-6                 # vertical
    assert abs(e["center"][1] - 4.0) < 0.3
    assert e["width_m"] >= 0.9
    assert abs(e["dist_m"] - 0.2) < 0.01
    assert e["events"] == 8


def test_cluster_deep_inside_main_map_gives_no_entrance():
    tracks = {**_ref_tracks(), **_west_door_tracks(prefix="d", x=3.5)}   # 2 m from the main map west boundary
    assert find_entrances(tracks, {"outline": SQUARE, "main_map": MAIN_SHRUNK}) == []


def test_main_map_notch_keeps_entrance_vertical():
    # west boundary x = 1.5 for y < 4, x = 2.0 for y >= 4: the short horizontal notch edge must not set direction
    notch = [{"exterior": [[1.5, 0], [10, 0], [10, 8], [2.0, 8], [2.0, 4], [1.5, 4]], "holes": []}]
    tracks = {**_ref_tracks()}
    for i, y in enumerate((3.7, 3.75, 3.8, 3.85)):
        tracks[f"n{i}"] = [(100, 1.6, y)] + [(f, 5.0, 4.0) for f in range(101, 200)] + [(200, 1.6, y)]
    found = find_entrances(tracks, {"outline": SQUARE, "main_map": notch})
    assert len(found) == 1
    e = found[0]
    assert e["anchor"] == "main"
    assert abs(e["p1"][0] - e["p2"][0]) < 1e-6                 # vertical, not horizontal
    assert abs(e["p1"][0] - 1.5) < 0.01
    assert e["width_m"] >= 0.9


def test_cluster_far_from_every_edge_gives_no_entrance():
    # 4 tracks start and end at (5, 4), 4-5 m from every wall of the 10 x 8 m room
    tracks = {**_ref_tracks()}
    for i, y in enumerate((3.8, 3.9, 4.1, 4.2)):
        tracks[f"m{i}"] = [(100, 5.0, y)] + [(f, 5.0, 4.0) for f in range(101, 200)] + [(200, 5.0, 8.0 - y)]
    assert find_entrances(tracks, {"outline": SQUARE}, snap_m=1.0) == []


def test_overlapping_entrances_on_one_edge_are_merged():
    tracks = {**_ref_tracks()}
    starts = (1.95, 2.0, 2.05, 2.0)   # births of cluster 1
    ends = (2.75, 2.8, 2.85, 2.8)     # deaths of cluster 2, 0.7 m further along the same wall
    for i, (y0, y1) in enumerate(zip(starts, ends)):
        tracks[f"t{i}"] = [(100, 0.2, y0)] + [(f, 5.0, 4.0) for f in range(101, 200)] + [(200, 0.2, y1)]
    found = find_entrances(tracks, {"outline": SQUARE})
    assert len(found) == 1
    assert found[0]["events"] == 8 and found[0]["births"] == 4 and found[0]["deaths"] == 4
    assert abs(found[0]["width_m"] - 1.7) < 0.01


def test_render_with_and_without_entrances():
    store = {"outline": SQUARE, "obstacles": [], "walls": [], "counts": {}}
    base = render(store)
    assert np.array_equal(render({**store, "entrances": []}), base)   # no entrances: nothing extra drawn
    assert not np.any(np.all(base[:, -LEGEND_W:] == ORANGE, axis=-1))

    e = {"p1": [0.0, 4.45], "p2": [0.0, 3.55], "center": [0.0, 4.0], "width_m": 0.9, "events": 8,
         "births": 4, "deaths": 4, "edge": [0, 3], "dist_m": 0.0, "evidence": "tracks"}
    img = render({**store, "entrances": [e]})
    assert img.ndim == 3
    assert np.any(np.all(img[:, :-LEGEND_W] == ORANGE, axis=-1))       # the segment is drawn
    assert np.any(np.all(img[:, -LEGEND_W:] == ORANGE, axis=-1))       # legend row for entrances
    assert img.shape[0] >= 50 + 11 * 30


def test_cli_adds_entrances_to_store_json_and_writes_png(tmp_path, monkeypatch, capsys):
    gt = {}
    for tid, pts in {**_ref_tracks(), **_west_door_tracks()}.items():
        for frame, x, y in pts:
            gt.setdefault(str(frame), []).append({"object id": tid, "3d location": [x, y, 0.0]})
    scene_dir = tmp_path / "scene"
    scene_dir.mkdir()
    (scene_dir / "ground_truth.json").write_text(json.dumps(gt))
    map_path = tmp_path / "store_map.json"
    map_path.write_text(json.dumps({"scene": "synthetic", "outline": SQUARE, "obstacles": [], "walls": [],
                                    "counts": {"walls": 0}}))
    monkeypatch.setattr(sys, "argv", ["entrances", "--scene-dir", str(scene_dir), "--map", str(map_path)])
    main()

    store = json.loads(map_path.read_text())
    assert len(store["entrances"]) == 1
    assert store["counts"]["entrances"] == 1
    png = cv2.imread(str(tmp_path / "store_map.png"))
    assert png is not None and png.ndim == 3
    assert capsys.readouterr().out.startswith("ENTRANCES synthetic [")


def test_direction_follows_walking_when_outline_edges_tie():
    # cluster 1.7 m from the west outline edge and 1.6 m from the south one; people walk east from it (across the
    # west edge), so the entrance is vertical even though the south outline edge is nearer
    main = [{"exterior": [[1.6, 0.1], [10, 0.1], [10, 8], [1.6, 8]], "holes": []}]
    tracks = {**_ref_tracks()}
    for i, y in enumerate((1.5, 1.55, 1.65, 1.7)):
        tracks[f"t{i}"] = [(100, 1.7, y)] + [(f, 5.0, 4.0) for f in range(101, 200)] + [(200, 1.7, y)]
    found = find_entrances(tracks, {"outline": SQUARE, "main_map": main})
    assert len(found) == 1
    e = found[0]
    assert e["edge"] == [0, 3]                                  # the west outline edge
    assert abs(e["p1"][0] - e["p2"][0]) < 1e-6 and abs(e["p1"][0] - 1.6) < 0.01


def test_track_events_motions_point_into_the_room():
    tracks = {"a": [(100 + i, 0.2 + 0.1 * i, 4.0) for i in range(20)], **_ref_tracks()}
    motions: list = []
    births, deaths = track_events(tracks, motions=motions)
    assert len(motions) == len(births) + len(deaths)
    i = next(k for k, b in enumerate(births) if abs(b[0] - 0.2) < 1e-9)
    assert np.allclose(motions[i], [1.0, 0.0])                       # born at x = 0.2, walks east
    j = len(births) + next(k for k, d in enumerate(deaths) if abs(d[0] - 2.1) < 1e-9)
    assert np.allclose(motions[j], [-1.0, 0.0])                      # dies at x = 2.1, came from the west
