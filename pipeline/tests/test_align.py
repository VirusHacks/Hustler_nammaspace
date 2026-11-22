import json

import numpy as np
import pytest

from namma.align import (apply_matrix, compute_alignment, estimate_floor_height, matrix_to_json,
                         rotation_to_y_up, yaw_from_forward)
from namma.colmap_io import CameraPose
from namma.scene import read_scene, update_scene


@pytest.mark.parametrize("up", [(0, -1, 0), (1, 0, 0), (0, 0, 1), (0.1, 0.9, 0.1), (0, 1, 0)])
def test_rotation_to_y_up(up):
    u = np.array(up, float) / np.linalg.norm(up)
    R = rotation_to_y_up(u)
    np.testing.assert_allclose(R @ u, [0, 1, 0], atol=1e-9)
    np.testing.assert_allclose(R @ R.T, np.eye(3), atol=1e-9)
    assert np.linalg.det(R) == pytest.approx(1.0)


def test_floor_is_lowest_dense_band():
    rng = np.random.default_rng(1)
    h = np.concatenate([rng.normal(0.0, 0.005, 5000),   # floor
                        rng.normal(0.75, 0.005, 3000),  # table top
                        rng.uniform(-1.0, -0.1, 50)])   # floaters below the floor
    assert estimate_floor_height(h, cam_median=1.4) == pytest.approx(0.0, abs=0.03)


def synthetic_colmap_world(model_units_per_m=0.5):
    """A world where up is -Y (like COLMAP) and the model is at half metric scale."""
    k = model_units_per_m
    centers = [np.array([x, -1.4, z]) * k for x, z in [(1, 1), (2, 1), (2, 2), (1, 2)]]
    poses = [CameraPose(f"{i}.jpg", c, np.array([0., -1, 0]), np.array([0., 0, -1]))
             for i, c in enumerate(centers)]
    g = np.mgrid[0:3:0.05, 0:3:0.05].reshape(2, -1).T
    floor = np.c_[g[:, 0], np.zeros(len(g)), g[:, 1]] * k
    return poses, floor


def test_alignment_metric_and_floor():
    poses, floor = synthetic_colmap_world()
    a = compute_alignment(poses, floor, np.full(len(floor), 0.9), cam_height_m=1.4)
    assert a.scale == pytest.approx(2.0, rel=0.02)
    np.testing.assert_allclose(apply_matrix(a.matrix, floor)[:, 1], 0, atol=0.03)
    cams = apply_matrix(a.matrix, np.array([p.center for p in poses]))
    np.testing.assert_allclose(cams[:, 1], 1.4, atol=0.03)
    np.testing.assert_allclose(cams[0, [0, 2]], [0, 0], atol=1e-6)  # origin at first camera


def test_matrix_json_is_column_major():
    M = np.eye(4)
    M[:3, 3] = [1, 2, 3]
    assert matrix_to_json(M)[12:15] == [1, 2, 3]


def test_yaw_convention():
    assert yaw_from_forward(np.array([0, 0, -1.])) == pytest.approx(0)
    assert yaw_from_forward(np.array([-1, 0, 0.])) == pytest.approx(np.pi / 2)


def test_update_scene_creates_defaults_and_merges(tmp_path):
    p = tmp_path / "scene.json"
    update_scene(p, name="home")
    update_scene(p, spawn={"x": 0, "z": 0, "yaw": 0})
    s = read_scene(p)
    assert s == {"version": 1, "units": "meters", "eyeHeight": 1.6, "name": "home",
                 "spawn": {"x": 0, "z": 0, "yaw": 0}}
    assert json.loads(p.read_text()) == s


def test_floor_is_peak_of_thick_band_not_its_lower_edge():
    rng = np.random.default_rng(3)
    h = np.concatenate([rng.normal(0.0, 0.04, 6000),     # real floors are ~±4 cm thick in splats
                        rng.normal(0.75, 0.01, 3000),
                        rng.uniform(-1.0, -0.2, 50)])
    assert estimate_floor_height(h, cam_median=1.4) == pytest.approx(0.0, abs=0.02)


def test_floor_plane_corrects_tilted_camera_up():
    """Camera 'up' is only roughly gravity; the floor plane must end up level across the whole space."""
    rng = np.random.default_rng(4)
    tilt = np.deg2rad(3.0)
    cam_up = np.array([np.sin(tilt), -np.cos(tilt), 0.0])  # cameras consistently tilted 3°
    k = 0.5  # model units per metre; the true floor normal is -Y
    centers = [np.array([x, -1.4, z]) * k for x, z in [(1, 1), (5, 1), (9, 2), (5, 3)]]
    poses = [CameraPose(f"{i}.jpg", c, cam_up, np.array([0., 0, -1])) for i, c in enumerate(centers)]
    g = rng.uniform([0, 0], [10, 4], size=(20000, 2))
    floor = np.c_[g[:, 0], rng.normal(0, 0.003, len(g)), g[:, 1]] * k
    a = compute_alignment(poses, floor, np.full(len(floor), 0.9), cam_height_m=1.4)
    assert np.abs(apply_matrix(a.matrix, floor)[:, 1]).max() < 0.05  # uncorrected: ±0.26 m over 10 m
    assert a.scale == pytest.approx(2.0, rel=0.03)


def test_walls_are_turned_axis_aligned():
    """A 6×3 m room captured at 25° must come out square to the axes (clean plans, few wall rects)."""
    rng = np.random.default_rng(5)
    a = np.deg2rad(25)
    rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    k = 0.5
    local = rng.uniform([0, 0], [6, 3], size=(20000, 2))
    xz = local @ rot.T
    floor = np.c_[xz[:, 0], np.zeros(len(xz)), xz[:, 1]] * k
    cam_xz = np.array([[1, 1], [5, 1], [5, 2], [1, 2.]]) @ rot.T
    poses = [CameraPose(f"{i}.jpg", np.array([x, -1.4, z]) * k, np.array([0., -1, 0]), np.array([0., 0, -1]))
             for i, (x, z) in enumerate(cam_xz)]
    al = compute_alignment(poses, floor, np.full(len(floor), 0.9), cam_height_m=1.4)
    w = apply_matrix(al.matrix, floor)
    assert np.ptp(w[:, 0]) * np.ptp(w[:, 2]) < 19.0  # 18 m² when square to the axes; ~35 m² at 25°
