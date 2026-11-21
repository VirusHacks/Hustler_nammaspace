"""Reprojection known-answer test (Architecture 5.1, M0 exit criterion).

ARKit frames from the synthetic bundle are converted to a COLMAP text model by namma.arkit_io, read back with the
existing readers (namma.colmap_io.read_images_txt, namma.views.read_cameras_txt), and used to project marker corners
and LiDAR points. The expected pixels were computed independently by shared/fixtures/arkit/generate.py (basis-vector
dot products, no namma code). Every projection must land within 1 px.
"""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from namma.arkit_io import (ARKIT_TO_CV, arkit_to_colmap, camera_to_world, depth_intrinsics, matrix_from_column_major,
                            project_colmap, read_depth, rotmat_to_qvec, unproject_depth, write_colmap_text_model)
from namma.bundle import load_frames
from namma.colmap_io import quat_to_rotmat, read_images_txt
from namma.views import read_cameras_txt

FIXTURES = Path(__file__).resolve().parents[2] / "shared" / "fixtures"
EXPECTED = json.loads((FIXTURES / "reprojection" / "expected.json").read_text())
BUNDLE = FIXTURES / EXPECTED["bundle"]
THRESHOLD_PX = 1.0
assert EXPECTED["thresholdPx"] == THRESHOLD_PX  # the gate is never weakened


@pytest.fixture(scope="module")
def model(tmp_path_factory):
    """COLMAP model of the bundle, read back through the pipeline's existing COLMAP readers."""
    frames = load_frames(BUNDLE)
    out = tmp_path_factory.mktemp("colmap")
    ids = write_colmap_text_model(frames, out)
    cams = read_cameras_txt(out / "cameras.txt")
    poses = {p.name: p for p in read_images_txt(out / "images.txt")}
    by_id = {}
    for f in frames:
        p = poses[f["image"]]
        R_cw = p.rotation.T
        by_id[f["id"]] = {"frame": f, "R": R_cw, "t": -R_cw @ p.center, "cam": cams[p.camera_id]}
        assert p.camera_id == ids[f["id"]]  # one camera per frame: per-frame intrinsics
    return by_id


def _project(entry, X):
    cam = entry["cam"]
    assert cam["model"] == "PINHOLE"
    return project_colmap(entry["R"], entry["t"], cam["params"], X)


def lidar_world(model, item):
    f = model[item["frameId"]]["frame"]
    depth = read_depth(BUNDLE / f["depth"], 256, 192)
    Kd = depth_intrinsics(f["intrinsics"], (f["width"], f["height"]), (256, 192))
    return camera_to_world(f["transform"], unproject_depth(depth, Kd, [item["depthPixel"]]))[0]


def test_bundle_is_synthetic_and_landscape():
    manifest = json.loads((BUNDLE / "manifest.json").read_text())
    assert manifest["synthetic"] is True
    assert manifest["image"]["orientation"] == "landscape-native"
    for f in load_frames(BUNDLE):
        assert (f["width"], f["height"]) == (1920, 1440)  # native landscape even for the portrait-held kf_0005


def test_intrinsics_are_per_frame(model):
    params = {tuple(e["cam"]["params"]) for e in model.values()}
    assert len(params) == len(model)
    for e in model.values():
        assert e["cam"]["params"] == pytest.approx(e["frame"]["intrinsics"], abs=0)


def test_marker_corners_within_one_pixel(model):
    errors = []
    for m in EXPECTED["markers"]:
        uv = _project(model[m["frameId"]], m["cornersWorld"])
        assert (uv[:, 2] > 0).all()
        errors += list(np.linalg.norm(uv[:, :2] - np.array(m["cornersPx"]), axis=1))
    assert len(errors) == 4 * len(EXPECTED["markers"]) >= 16
    assert max(errors) < THRESHOLD_PX, max(errors)


def test_marker_observation_transforms_give_the_same_corners():
    """Corners rebuilt from markers.jsonl (worldFromMarker + size, TL/TR/BR/BL convention) match the generator's."""
    obs = [json.loads(line) for line in (BUNDLE / "markers.jsonl").read_text().splitlines()]
    assert len(obs) == len(EXPECTED["markers"])
    for o, m in zip(obs, EXPECTED["markers"]):
        T = matrix_from_column_major(o["worldFromMarker"])
        w, h = o["size"]
        local = np.array([[-w / 2, 0, -h / 2], [w / 2, 0, -h / 2], [w / 2, 0, h / 2], [-w / 2, 0, h / 2]])
        np.testing.assert_allclose(local @ T[:3, :3].T + T[:3, 3], m["cornersWorld"], atol=1e-9)


def test_lidar_points_within_one_pixel(model):
    errors, world_err = [], []
    for item in EXPECTED["lidar"]:
        X = lidar_world(model, item)
        world_err.append(float(np.linalg.norm(X - np.array(item["world"]))))
        for ob in item["observations"]:
            uv = _project(model[ob["frameId"]], X)[0]
            assert uv[2] > 0
            errors.append(float(np.hypot(*(uv[:2] - np.array(ob["px"])))))
    assert len(errors) >= 500 and len({i["frameId"] for i in EXPECTED["lidar"]}) == 6
    assert max(world_err) < 1e-4  # metres: float32 depth round-trip only
    assert max(errors) < THRESHOLD_PX, max(errors)


def test_keyframe_anchored_pois_land_on_their_world_points(model):
    pois = {json.loads(line)["id"]: json.loads(line) for line in (BUNDLE / "pois.jsonl").read_text().splitlines()}
    for exp in EXPECTED["pois"]:
        p = pois[exp["id"]]
        world = camera_to_world(model[p["keyframeId"]]["frame"]["transform"], [p["offsetCam"]])[0]
        assert np.linalg.norm(world - np.array(exp["world"])) < 1e-5  # offsetCam stored to 1 µm
        uv = _project(model[p["keyframeId"]], world)[0]
        assert abs(uv[0] - 960) < THRESHOLD_PX and abs(uv[1] - 720) < THRESHOLD_PX  # dropped at the image centre


def test_report_max_reprojection_error(model, capsys):
    """Prints the figure recorded in docs/milestones/M0.md (run with -s to see it)."""
    errs = []
    for m in EXPECTED["markers"]:
        errs += list(np.linalg.norm(_project(model[m["frameId"]], m["cornersWorld"])[:, :2] - m["cornersPx"], axis=1))
    for item in EXPECTED["lidar"]:
        X = lidar_world(model, item)
        for ob in item["observations"]:
            errs.append(float(np.hypot(*(_project(model[ob["frameId"]], X)[0][:2] - ob["px"]))))
    with capsys.disabled():
        print(f"\n[reprojection KAT] {len(errs)} projections, max error {max(errs):.3e} px, "
              f"mean {np.mean(errs):.3e} px (threshold {THRESHOLD_PX} px)")
    assert max(errs) < THRESHOLD_PX


# --- hand-computed cases: written out by hand, no generator involved ----------------------------------------------

K_HAND = (1000.0, 1000.0, 960.0, 720.0)


def hand_project(transform, X):
    R_cw, t = arkit_to_colmap(transform)
    return project_colmap(R_cw, t, K_HAND, [X])[0][:2]


def test_hand_identity_pose():
    # ARKit identity: camera looks down world -Z, +Y up. (0.5, 0.25, -2): right of centre, ABOVE centre.
    I = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    np.testing.assert_allclose(hand_project(I, (0.5, 0.25, -2.0)), [1210.0, 595.0], atol=1e-9)
    np.testing.assert_allclose(hand_project(I, (0.0, 0.0, -3.0)), [960.0, 720.0], atol=1e-9)


def test_hand_yaw_90_and_translation():
    # Yaw +90 deg about +Y: camera looks down world -X, its right is world -Z. Camera centre at (1, 0.5, 2).
    T = [0, 0, -1, 0, 0, 1, 0, 0, 1, 0, 0, 0, 1, 0.5, 2, 1]  # columns: right=(0,0,-1), up=(0,1,0), back=(1,0,0)
    # Point 2 m ahead (x = -1), 0.5 m to the right (z = 1.5), 0.5 m below the camera (y = 0).
    np.testing.assert_allclose(hand_project(T, (-1.0, 0.0, 1.5)), [1210.0, 970.0], atol=1e-9)


def test_hand_portrait_roll():
    # Device rolled 90 deg (portrait): camera +X points world -Y, +Y points world +X, still looking down -Z.
    T = [0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    # A point above the camera (world +Y) appears at the image's LEFT (smaller u) in the native landscape buffer.
    np.testing.assert_allclose(hand_project(T, (0.0, 0.5, -2.0)), [710.0, 720.0], atol=1e-9)


def test_depth_intrinsics_scale_to_256x192():
    assert depth_intrinsics((1452.3, 1452.3, 957.5, 721.3), (1920, 1440), (256, 192)) == pytest.approx(
        (193.64, 193.64, 127.66666666666667, 96.17333333333333))


def test_qvec_round_trip_through_colmap_reader():
    for f in load_frames(BUNDLE):
        R_cw, _ = arkit_to_colmap(f["transform"])
        np.testing.assert_allclose(quat_to_rotmat(*rotmat_to_qvec(R_cw)), R_cw, atol=1e-12)


# --- negative controls: each wrong convention must FAIL the 1 px gate (proves the test can catch it) --------------

def _max_marker_error(convert):
    errs = []
    frames = {f["id"]: f for f in load_frames(BUNDLE)}
    for m in EXPECTED["markers"]:
        f = frames[m["frameId"]]
        R, t = convert(f["transform"])
        uv = project_colmap(R, t, f["intrinsics"], m["cornersWorld"])
        errs += list(np.linalg.norm(uv[:, :2] - m["cornersPx"], axis=1))
    return max(errs)


def _no_axis_flip(tr):
    T = matrix_from_column_major(tr)
    R = T[:3, :3].T
    return R, -R @ T[:3, 3]


def _no_inversion(tr):
    T = matrix_from_column_major(tr)
    return T[:3, :3] @ ARKIT_TO_CV, T[:3, 3]


def _row_major(tr):
    return arkit_to_colmap(np.asarray(tr, dtype=float).reshape(4, 4))  # matrix read in the wrong order


def _y_flip_only(tr):
    T = matrix_from_column_major(tr)
    R = (T[:3, :3] @ np.diag([1.0, -1.0, 1.0])).T
    return R, -R @ T[:3, 3]


@pytest.mark.parametrize("wrong", [_no_axis_flip, _no_inversion, _row_major, _y_flip_only])
def test_wrong_conventions_fail_the_gate(wrong):
    with np.errstate(all="ignore"):
        err = _max_marker_error(wrong)
    assert not err < THRESHOLD_PX * 10, f"{wrong.__name__} should be caught, max error {err}"


def test_unscaled_depth_intrinsics_fail_the_gate(model):
    item = next(i for i in EXPECTED["lidar"] if i["observations"] and i["depthPixel"] != [128, 96])
    f = model[item["frameId"]]["frame"]
    depth = read_depth(BUNDLE / f["depth"], 256, 192)
    X = camera_to_world(f["transform"], unproject_depth(depth, f["intrinsics"], [item["depthPixel"]]))[0]
    ob = item["observations"][0]
    err = math.hypot(*(_project(model[ob["frameId"]], X)[0][:2] - ob["px"]))
    assert err > THRESHOLD_PX * 10
