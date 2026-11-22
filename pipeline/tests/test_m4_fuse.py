"""M4 TSDF fusion (Open3D): metric geometry against known synthetic surfaces, confidence and invalid-depth handling,
the pixel convention, determinism."""

from pathlib import Path

import numpy as np
import pytest

import tests.arkit_scene as A
from namma.bundle import load_bundle, select_keyframes
from namma.fuse import fuse, fusion_depth, read_fused, write_fused

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "shared/fixtures/arkit/synthetic-zone-1"


def surface_distance(room: A.Room, p: np.ndarray) -> np.ndarray:
    d = [np.abs(p[:, a] - c) for _, a, c, _ in room.planes()]
    for lo, hi, _ in room.boxes.values():
        lo, hi = np.array(lo), np.array(hi)
        outside = np.linalg.norm(np.maximum(np.maximum(lo - p, p - hi), 0), axis=1)
        inside = np.all((p > lo) & (p < hi), axis=1)
        d.append(np.where(inside, np.min(np.minimum(p - lo, hi - p), axis=1), outside))
    return np.min(np.stack(d), axis=0)


@pytest.fixture(scope="module")
def room_fused(tmp_path_factory):
    root = tmp_path_factory.mktemp("fuse")
    rec = A.build_bundle(root / "b", cams=A.loop_cameras(A.Room(), n=16))
    b = load_bundle(root / "b")
    mesh, st = fuse(b, select_keyframes(b)["used"])
    write_fused(mesh, root / "fused.ply")
    xyz, n = read_fused(root / "fused.ply")
    return b, rec, st, xyz, n, root


def test_fused_surfaces_lie_on_the_true_geometry(room_fused):
    _, rec, st, xyz, _, _ = room_fused
    d = surface_distance(rec["room"], xyz)
    assert st["vertices"] == len(xyz) > 50000
    assert np.median(d) < 0.003 and np.percentile(d, 95) < 0.01 and np.percentile(d, 99) < 0.02
    assert st["voxel"] == 0.02 and st["maxDepth"] == 4.0 and st["confidence"].startswith("high")


def test_metric_spans_are_preserved(room_fused):
    """Wall-to-wall and table-height distances measured on the fused mesh equal the synthetic room (no rescaling)."""
    _, rec, _, xyz, n, _ = room_fused
    room = rec["room"]
    wall_x0 = xyz[(np.abs(n[:, 0]) > 0.9) & (np.abs(xyz[:, 0] - room.x0) < 0.05), 0]
    wall_x1 = xyz[(np.abs(n[:, 0]) > 0.9) & (np.abs(xyz[:, 0] - room.x1) < 0.05), 0]
    assert np.median(wall_x1) - np.median(wall_x0) == pytest.approx(room.x1 - room.x0, abs=0.01)  # 5.00 m
    lo, hi, _ = room.boxes["table"]
    top = xyz[(n[:, 1] > 0.9) & (xyz[:, 0] > lo[0] + 0.1) & (xyz[:, 0] < hi[0] - 0.1) &
              (xyz[:, 2] > lo[2] + 0.1) & (xyz[:, 2] < hi[2] - 0.1) & (xyz[:, 1] > room.floor + 0.3)]
    floor = xyz[(n[:, 1] > 0.9) & (np.abs(xyz[:, 1] - room.floor) < 0.05), 1]
    assert len(top) > 100 and np.median(top[:, 1]) - np.median(floor) == pytest.approx(0.75, abs=0.01)


def test_fusion_mask_keeps_only_high_confidence_valid_depth():
    depth = np.array([[1.0, np.nan, 5.0, 0.05], [2.0, 2.0, -1.0, 3.9]])
    conf = np.array([[2, 2, 2, 2], [1, 2, 2, 2]], dtype=np.uint8)
    np.testing.assert_array_equal(fusion_depth(depth, conf), np.array([[1.0, 0, 0, 0], [0, 2.0, 0, 3.9]], np.float32))


def test_wrong_low_confidence_depth_does_not_move_the_surface(tmp_path):
    def corrupt(level):
        def edit(i, z, conf):
            z, conf = z.copy(), conf.copy()
            z[:, :96] += 0.4
            conf[:, :96] = level
            return z, conf
        return edit
    errors = {}
    for level in (1, 2):
        rec = A.build_bundle(tmp_path / f"b{level}", cams=A.loop_cameras(A.Room(), n=10), depth_edit=corrupt(level))
        b = load_bundle(tmp_path / f"b{level}")
        mesh, _ = fuse(b, select_keyframes(b)["used"])
        errors[level] = float(np.percentile(surface_distance(rec["room"], np.asarray(mesh.vertices)), 95))
    assert errors[1] < 0.01          # medium confidence: ignored, geometry unaffected
    assert errors[2] > 0.05          # the same error marked high confidence would corrupt it (the mask matters)


def test_nan_depth_and_frames_without_depth(tmp_path):
    def holes(i, z, conf):
        z = z.copy()
        z[::7, ::5] = np.nan
        return z, conf
    A.build_bundle(tmp_path / "b", cams=A.loop_cameras(A.Room(), n=8), depth_edit=holes, omit_depth=(2,))
    b = load_bundle(tmp_path / "b")
    mesh, st = fuse(b, select_keyframes(b)["used"])
    v = np.asarray(mesh.vertices)
    assert np.isfinite(v).all() and len(v) > 10000
    assert st["skipped"] == {"kf_0002": "no depth"} and len(st["frames"]) == 7


def test_open3d_pixel_convention_is_pixel_corner(tmp_path):
    """The shared fixture's floor (y = -1.40 exactly) comes out unbiased with the intrinsics passed unchanged; a
    -0.5 px principal-point shift (integer-centre convention) would bias it by about -5.6 mm (fuse.py docstring)."""
    b = load_bundle(FIXTURE)
    mesh, _ = fuse(b, select_keyframes(b)["used"])
    v, n = np.asarray(mesh.vertices), np.asarray(mesh.vertex_normals)
    floor = v[(np.abs(v[:, 1] + 1.4) < 0.03) & (n[:, 1] > 0.9), 1]
    assert len(floor) > 5000 and abs(float(np.mean(floor)) + 1.4) < 0.0015


def test_fusion_is_deterministic(room_fused, tmp_path):
    b, _, st, xyz, _, _ = room_fused
    mesh, st2 = fuse(b, select_keyframes(b)["used"])
    v2 = np.asarray(mesh.vertices)
    assert st2["vertices"] == st["vertices"]
    np.testing.assert_allclose(np.sort(np.round(v2, 5), axis=0), np.sort(np.round(xyz, 5), axis=0), atol=1e-5)
