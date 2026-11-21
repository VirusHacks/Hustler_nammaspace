"""M4 ARKit -> COLMAP: pose conversion, metric reprojection (known answers from the independent generators),
per-frame intrinsics, depth scaling, z-tested tracks, occlusion and confidence filtering, COLMAP's own tools."""

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

import tests.arkit_scene as A
from namma.arkit_io import (TRACK_DEFAULTS, build_colmap_model, colmap_verify, image_id, model_consistency_problems,
                            project_colmap, read_colmap_text_model, rotmat_to_qvec, sample_lidar_points, z_test)
from namma.bundle import load_bundle, select_keyframes
from namma.colmap_io import quat_to_rotmat

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "shared/fixtures/arkit/synthetic-zone-1"
EXPECTED = json.loads((REPO / "shared/fixtures/reprojection/expected.json").read_text())
THRESHOLD_PX = 1.0
assert EXPECTED["thresholdPx"] == THRESHOLD_PX


def pose_of(model, iid):
    im = model["images"][iid]
    R = quat_to_rotmat(*im["q"])
    return R, np.array(im["t"]), model["cameras"][im["camera"]]["params"]


@pytest.fixture(scope="module")
def fixture_model(tmp_path_factory):
    b = load_bundle(FIXTURE)
    sel = select_keyframes(b, "all")  # every normal-tracking frame, so the KAT covers the portrait-held kf_0005 too
    out = tmp_path_factory.mktemp("fx") / "ds"
    st = build_colmap_model(b, sel["used"], out / "sparse/0", images_dir=out / "images")
    return b, sel, out, st, read_colmap_text_model(out / "sparse/0")


@pytest.fixture(scope="module")
def room_model(tmp_path_factory):
    root = tmp_path_factory.mktemp("room")
    rec = A.build_bundle(root / "bundle", cams=A.loop_cameras(A.Room(), n=16))
    b = load_bundle(root / "bundle")
    sel = select_keyframes(b)
    st = build_colmap_model(b, sel["used"], root / "ds/sparse/0", images_dir=root / "ds/images")
    return b, rec, st, read_colmap_text_model(root / "ds/sparse/0")


def test_poses_are_arkit_converted_and_inverted(fixture_model):
    b, sel, _, _, model = fixture_model
    for k in sel["used"]:
        R, t, _ = pose_of(model, image_id(k))
        centre = -R.T @ t
        np.testing.assert_allclose(centre, k.center, atol=1e-9)           # camera centre preserved (metric, V)
        np.testing.assert_allclose(R.T, k.T[:3, :3] @ np.diag([1.0, -1.0, -1.0]), atol=1e-9)  # R_cv = R_arkit.diag


def test_identity_arkit_pose_hand_case():
    R = np.diag([1.0, -1.0, -1.0])  # ARKit identity: COLMAP world->camera flips y and z
    np.testing.assert_allclose(quat_to_rotmat(*rotmat_to_qvec(R)), R, atol=1e-12)


def test_per_frame_intrinsics_names_and_stable_ids(fixture_model):
    b, sel, out, _, model = fixture_model
    assert sorted(model["cameras"]) == [image_id(k) for k in sel["used"]] == [1, 2, 3, 4, 6]  # kf_0004 excluded: gap
    for k in sel["used"]:
        cam = model["cameras"][image_id(k)]
        assert cam["model"] == "PINHOLE" and (cam["width"], cam["height"]) == (1920, 1440)  # native landscape
        assert cam["params"] == list(k.K)
        assert model["images"][image_id(k)]["name"] == f"{k.id}.jpg" and (out / "images" / f"{k.id}.jpg").exists()


def test_marker_corners_reproject_within_one_pixel(fixture_model):
    b, sel, _, _, model = fixture_model
    ids = {k.id: image_id(k) for k in sel["used"]}
    errs = []
    for m in EXPECTED["markers"]:
        if m["frameId"] not in ids:
            continue
        R, t, K = pose_of(model, ids[m["frameId"]])
        uv = project_colmap(R, t, K, m["cornersWorld"])
        errs += list(np.linalg.norm(uv[:, :2] - np.array(m["cornersPx"]), axis=1))
    assert len(errs) >= 16 and max(errs) < THRESHOLD_PX


def test_lidar_known_answers_reproject_and_tracks_match_true_visibility(fixture_model):
    """Every generator LiDAR point, z-tested by the pipeline in every used frame: accepted observations are a subset
    of the generator's (independent) visibility, at its pixels within 1 px; and nothing visible with high-confidence
    depth there is missed."""
    b, sel, _, _, _ = fixture_model
    used = {k.id: k for k in sel["used"]}
    X = np.array([i["world"] for i in EXPECTED["lidar"]])
    accepted_px, missed = [], []
    for kid, k in used.items():
        acc, u, v, _ = z_test(b, k, X, z_abs=TRACK_DEFAULTS["zAbs"], z_rel=TRACK_DEFAULTS["zRel"])
        depth, conf = b.depth(k)
        for n, item in enumerate(EXPECTED["lidar"]):
            exp = {o["frameId"]: o["px"] for o in item["observations"]}
            if acc[n]:
                assert kid in exp, f"{kid} accepted a point the generator says it cannot see"
                accepted_px.append(float(np.hypot(u[n] - exp[kid][0], v[n] - exp[kid][1])))
            elif kid in exp:
                di = int(exp[kid][0] * 256 / 1920)
                dj = int(exp[kid][1] * 192 / 1440)
                if conf[dj, di] == 2:
                    missed.append((kid, n))
    assert len(accepted_px) > 150 and max(accepted_px) < THRESHOLD_PX
    assert len(missed) <= 0.01 * len(accepted_px), missed[:5]


def test_depth_back_projection_is_metric_and_on_the_surfaces(fixture_model):
    b, sel, _, _, _ = fixture_model
    pts, src, pix = sample_lidar_points(b, sel["used"], stride=8, max_depth=4.0)
    planes = [(1, -1.4), (1, 1.4), (0, -2.5), (0, 3.5), (2, -4.0), (2, 1.5)]
    d = np.min(np.stack([np.abs(pts[:, a] - c) for a, c in planes]), axis=0)
    assert len(pts) > 1000 and d.max() < 2e-4  # metres: float32 depth only, intrinsics scaled 256/1920, 192/1440


def test_tracks_are_consistent_exact_and_long_enough(room_model):
    b, _, st, model = room_model
    assert model_consistency_problems(model) == []
    assert st["points"] == len(model["points"]) > 5000 and min(len(p["track"]) for p in model["points"].values()) >= 2
    worst = 0.0
    for p in list(model["points"].values())[::25]:
        for iid, idx in p["track"]:
            R, t, K = pose_of(model, iid)
            u, v, z = project_colmap(R, t, K, p["xyz"])[0]
            x, y, _ = model["images"][iid]["points2d"][idx]
            worst = max(worst, float(np.hypot(u - x, v - y)))
            assert z > 0
    assert worst < 1e-6


def test_occluded_observations_are_rejected(room_model):
    """Independent truth: every accepted observation has a clear line of sight (ray cast against the room)."""
    b, rec, st, model = room_model
    eye = {image_id(b.keyframe(c["id"])): c["c"] for c in rec["cams"]}
    total = bad = 0
    for p in model["points"].values():
        for iid, _ in p["track"]:
            total += 1
            bad += not A.visible(rec["room"], eye[iid], np.array([p["xyz"]]), tol=0.03)[0]
    assert st["rejections"]["occluded"] > 1000          # the pillar and table hide plenty
    assert total > 50000 and bad / total < 0.002, (bad, total)


def test_low_confidence_depth_is_never_sampled_or_trusted(tmp_path):
    """Half of every depth map is wrong by +0.5 m but marked medium confidence: no point comes from it."""
    def corrupt(i, z, conf):
        z, conf = z.copy(), conf.copy()
        z[:, :128] += 0.5
        conf[:, :128] = 1
        return z, conf
    rec = A.build_bundle(tmp_path / "b", cams=A.loop_cameras(A.Room(), n=10), depth_edit=corrupt)
    b = load_bundle(tmp_path / "b")
    st = build_colmap_model(b, select_keyframes(b)["used"], tmp_path / "m")
    model = read_colmap_text_model(tmp_path / "m")
    room = rec["room"]
    xyz = np.array([p["xyz"] for p in model["points"].values()])
    on_plane = np.min(np.stack([np.abs(xyz[:, a] - c) for _, a, c, _ in room.planes()]), axis=0)
    boxes = np.zeros(len(xyz), dtype=bool)
    for lo, hi, _ in room.boxes.values():
        boxes |= np.all((xyz > np.array(lo) - 0.01) & (xyz < np.array(hi) + 0.01), axis=1)
    assert st["rejections"]["lowConfidence"] > 0
    assert np.all((on_plane < 0.01) | boxes)  # no point displaced by the wrong, low-confidence depth


def test_frames_without_depth_get_no_unverified_observations(tmp_path):
    A.build_bundle(tmp_path / "b", cams=A.loop_cameras(A.Room(), n=8), omit_depth=(3,))
    b = load_bundle(tmp_path / "b")
    st = build_colmap_model(b, select_keyframes(b)["used"], tmp_path / "m")
    model = read_colmap_text_model(tmp_path / "m")
    assert st["rejections"]["noDepth"] > 0 and st["observationsPerImage"]["kf_0003"] == 0
    assert model["images"][4]["name"] == "kf_0003.jpg"  # still an image for training (appearance), no fake depth


def test_model_build_is_deterministic(tmp_path, fixture_model):
    b, sel, out, _, _ = fixture_model
    build_colmap_model(b, sel["used"], tmp_path / "again")
    for name in ("cameras.txt", "images.txt", "points3D.txt"):
        assert (tmp_path / "again" / name).read_bytes() == (out / "sparse/0" / name).read_bytes()


@pytest.mark.skipif(shutil.which("colmap") is None, reason="COLMAP not installed")
def test_colmap_reads_the_model_and_agrees_on_reprojection(tmp_path, fixture_model):
    _, _, out, st, _ = fixture_model
    shutil.copytree(out / "sparse/0", tmp_path / "m")
    res = colmap_verify(tmp_path / "m")
    assert res["consistency"] == [] and res["modelConverter"] == "ok"
    a = res["modelAnalyzer"]
    assert a["Registered images"] == st["images"] and a["Points"] == st["points"]
    assert a["Observations"] == sum(st["observationsPerImage"].values())
    assert res["colmapReprojection"]["residuals"] == 2 * a["Observations"]
    assert res["colmapReprojection"]["initialCostPx"] < 1e-6   # COLMAP's own reprojection of our observations
    assert (tmp_path / "m/images.bin").exists()
