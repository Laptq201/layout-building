import io
import json
import sys
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pytest

from camera2d import mmp_prep
from camera2d.calibration import load_calibration
from camera2d.mmp_prep import build

SCENE = "retail_0"
W, H, F = 320, 240, 240.0
CAMS = {1: (0.0, 0.0, 3.0), 2: (10.0, 0.0, 3.0), 3: (10.0, 8.0, 3.0), 4: (0.0, 8.0, 3.0)}   # camera centres (m)
TOP_K, TOP_OFF = 37.0, (120.0, 80.0)     # topdown = (K x + ox, -K y + oy): a reflection
PEOPLE = {1: (1.0, 0.0), 2: (1.4, 1.0), 3: (1.8, 2.0), 4: (1.2, 3.0)}   # pid: (orbit radius, phase)
NF = 200


def _rot(C: np.ndarray) -> np.ndarray:
    """World->camera rotation (rows: right, down, forward) for a camera at C looking at the room centre."""
    f = np.array([5.0, 4.0, 0.0]) - C
    f /= np.linalg.norm(f)
    x = np.cross(f, [0.0, 0.0, 1.0])
    x /= np.linalg.norm(x)
    return np.array([x, np.cross(f, x), f])


def _cam(k: int):
    C = np.array(CAMS[k])
    R = _rot(C)
    return np.array([[F, 0, W / 2], [0, F, H / 2], [0, 0, 1.0]]), R, -R @ C, C


def _project(K, R, t, X):
    x = R @ X + t
    uv = K @ x
    return uv[:2] / uv[2], x[2]


def _person(pid: int, f: int) -> np.ndarray:
    r, phi = PEOPLE[pid]
    th = 2 * np.pi * f / NF + phi
    return np.array([5 + r * np.cos(th), 4 + r * np.sin(th)])


def _calibration(conv: int) -> dict:
    cams = []
    for k in CAMS:
        K, R, t, C = _cam(k)
        T = C if conv == 2 else t          # conv 2 stores the camera centre, conv 1 the translation
        cams.append({"CameraId": k,
                     "IntrinsicParameters": {"Fx": F, "Fy": F, "Cx": W / 2, "Cy": H / 2},
                     "ExtrinsicParameters": {"Rotation": R.flatten().tolist(), "Translation": (T * 1000).tolist()}})
    return {"Cameras": cams}


def _zip_bytes(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in members.items():
            z.writestr(n, d)
    return buf.getvalue()


def make_dataset(path: Path, conv: int = 2, inner: int = zipfile.ZIP_STORED) -> Path:
    """Tiny MMPTracking-like outer zip: 4 cameras, 4 people orbiting the floor, NF frames."""
    rng = np.random.default_rng(0)
    texture = {k: rng.integers(90, 130, (H, W, 3), dtype=np.uint8) for k in CAMS}
    imgs, labs, tops = {}, {}, {}
    for f in range(NF):
        for k in CAMS:
            K, R, t, _ = _cam(k)
            img = texture[k].copy()
            lab = {}
            for pid in PEOPLE:
                xy = _person(pid, f)
                uv, depth = _project(K, R, t, np.array([xy[0], xy[1], 0.0]))
                top, _ = _project(K, R, t, np.array([xy[0], xy[1], 1.7]))
                if depth <= 0 or not (0 < uv[0] < W and 0 < uv[1] < H):
                    continue
                half = 0.5 * F / depth / 2           # 0.5 m wide box at this depth
                box = [uv[0] - half, top[1], uv[0] + half, uv[1]]
                lab[str(pid)] = [float(v) for v in box]
                x1, y1, x2, y2 = (int(np.floor(v)) for v in box)
                img[max(0, y1):min(H, y2 + 1), max(0, x1):min(W, x2 + 1)] = (0, 0, 255)   # solid person
            imgs[f"{SCENE}/rgb_{f:05d}_{k}.jpg"] = cv2.imencode(".jpg", img)[1].tobytes()
            labs[f"{SCENE}/rgb_{f:05d}_{k}.json"] = json.dumps(lab).encode()
        rows = []
        for pid in PEOPLE:
            x, y = _person(pid, f)
            rows.append(f"{pid}, {TOP_K * x + TOP_OFF[0]:.2f}, {-TOP_K * y + TOP_OFF[1]:.2f}, 993.33")
        tops[f"{SCENE}/topdown_{f:05d}.csv"] = ("\n".join(rows) + "\n").encode()

    outer = zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED)
    outer.writestr("validation/calibrations/retail/calibrations.json", json.dumps(_calibration(conv)))
    for sub, members in (("images/64pm", imgs), ("labels/64pm", labs), ("topdown_labels/64pm", tops)):
        outer.writestr(f"validation/{sub}/{SCENE}.zip", _zip_bytes(members), compress_type=inner)
    outer.close()
    return path


def _run(tmp_path: Path, conv: int = 2, inner: int = zipfile.ZIP_STORED, frames: int = 8) -> tuple[dict, Path]:
    zp = make_dataset(tmp_path / "mmp.zip", conv, inner)
    out = tmp_path / "data"
    check = build(zp, SCENE, frames=frames, out_root=out, tmp=tmp_path / "mnt")
    return check, out / "hf" / "MMPTrack" / "validation" / SCENE


@pytest.mark.parametrize("inner", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_convention_2_and_reflected_topdown(tmp_path, inner):
    check, hf = _run(tmp_path, conv=2, inner=inner)
    assert check["convention"] == 2 and check["flip_z"] is False
    assert check["calibration_ok"] and check["best_spread_m"] < 0.05
    fit = check["topdown_fit"]
    assert fit["reflection"] is True and fit["median_residual_m"] < 0.05
    assert fit["scale_m_per_unit"] == pytest.approx(1 / TOP_K, rel=1e-3)
    assert check["topdown_ok"]
    assert not any(p.name.startswith("mmp_") for p in (tmp_path / "mnt").iterdir())   # temp dirs removed
    assert [s["convention"] for s in check["scores"][:4]] == [1, 2, 3, 4]
    assert check["radial_spread"]["bins"] == ["0.0-0.4", "0.4-0.7", "0.7-1.0"]
    assert sum(b["count"] for b in check["radial_spread"]["overall"].values() if isinstance(b, dict)) > 0


def test_convention_1_is_detected(tmp_path):
    check, _ = _run(tmp_path, conv=1)
    assert check["convention"] == 1 and check["calibration_ok"]
    assert check["best_spread_m"] < 0.05


def test_calibration_loads_and_projects(tmp_path):
    _, hf = _run(tmp_path, conv=2)
    cams = load_calibration(hf / "calibration.json")
    assert sorted(cams) == ["Camera_0001", "Camera_0002", "Camera_0003", "Camera_0004"]
    X = np.array([5.5, 3.2, 0.8, 1.0])
    for k in CAMS:
        K, R, t, _ = _cam(k)
        true = K @ (R @ X[:3] + t)
        true = true[:2] / true[2]
        cam = cams[f"Camera_{k:04d}"]
        got = cam.P @ X
        assert cam.size == (W, H)
        assert np.linalg.norm(got[:2] / got[2] - true) < 0.5


def test_background_has_no_people(tmp_path):
    _, hf = _run(tmp_path, conv=2, frames=40)   # with few frames, pixels masked in all of them keep people
    raw = hf.parents[3] / "raw" / SCENE
    for k in CAMS:
        bg = cv2.imread(str(raw / f"Camera_{k:04d}_bg.png"))
        assert bg is not None and bg.shape == (H, W, 3)
        person = (bg[..., 2] > 180) & (bg[..., 0] < 80) & (bg[..., 1] < 80)
        assert person.sum() == 0
        assert (raw / f"Camera_{k:04d}_frame.png").exists()


def test_ground_truth_matches_people(tmp_path):
    _, hf = _run(tmp_path, conv=2)
    gt = json.loads((hf / "ground_truth.json").read_text())
    assert len(gt) == NF
    for o in gt["5"]:
        truth = _person(o["object id"], 5)
        assert np.linalg.norm(np.array(o["3d location"][:2]) - truth) < 0.05
        assert o["3d location"][2] == 0 and o["3d bounding box scale"] == [0.5, 0.5, 1.7]


def test_candidate_extrinsic_formulas():
    R = _rot(np.array([1.0, 2.0, 3.0]))
    T = np.array([0.5, -1.0, 2.0])
    X = np.array([0.3, 0.7, -0.2])
    expect = {1: R @ X + T, 2: R @ (X - T), 3: R.T @ (X - T), 4: R.T @ X + T}
    for conv, want in expect.items():
        Rw, t = mmp_prep.candidate_extrinsic(R, T, conv)
        assert np.allclose(Rw @ X + t, want)


def test_cli(tmp_path, monkeypatch):
    zp = make_dataset(tmp_path / "mmp.zip", conv=2)
    out = tmp_path / "cli_data"
    monkeypatch.setattr(sys, "argv", ["mmp_prep", "--zip", str(zp), "--scene", SCENE, "--frames", "4",
                                      "--out-root", str(out), "--tmp", str(tmp_path / "mnt")])
    mmp_prep.main()
    hf = out / "hf" / "MMPTrack" / "validation" / SCENE
    assert json.loads((hf / "mmp_check.json").read_text())["convention"] == 2
    assert (hf / "calibration.json").exists() and (hf / "ground_truth.json").exists()


def _names(sessions: list[str], cal: str = "train/calibrations/retail/calibrations.json") -> list[str]:
    out = [cal]
    split = cal.split("/")[0]
    for s in sessions:
        out += [f"{split}/{k}/{s}/{SCENE}.zip" for k in ("images", "labels", "topdown_labels")]
    return out


def test_locate_two_sessions_needs_session():
    names = _names(["63am", "64am"])
    with pytest.raises(FileNotFoundError):
        mmp_prep._locate(names, SCENE)
    split, found = mmp_prep._locate(names, SCENE, "63am")
    assert split == "train"
    assert found["images"] == f"train/images/63am/{SCENE}.zip"
    assert found["labels"] == f"train/labels/63am/{SCENE}.zip"
    assert found["topdown"] == f"train/topdown_labels/63am/{SCENE}.zip"


def test_locate_calibration_in_subfolder():
    cal = "train/calibrations/63am/retail/calibrations.json"
    assert mmp_prep._locate(_names(["63am"], cal), SCENE)[1]["calib"] == cal


def test_locate_calibration_filtered_by_session():
    c1, c2 = (f"train/calibrations/{s}/retail/calibrations.json" for s in ("63am", "64am"))
    names = _names(["63am", "64am"], c1) + [c2]
    with pytest.raises(FileNotFoundError):
        mmp_prep._locate(names, SCENE)
    assert mmp_prep._locate(names, SCENE, "64am")[1]["calib"] == c2


def test_locate_validation_style_without_session():
    names = _names(["64pm"], "validation/calibrations/retail/calibrations.json")
    split, found = mmp_prep._locate(names, SCENE)
    assert split == "validation" and found["images"].endswith(f"images/64pm/{SCENE}.zip")
