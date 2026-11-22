import json

import numpy as np
import pytest

from namma.cli import main
from namma.colmap_io import CameraPose
from namma.tour import build_tour


def forward_from_yaw(yaw, pitch=0.0):
    return np.array([-np.sin(yaw) * np.cos(pitch), np.sin(pitch), -np.cos(yaw) * np.cos(pitch)])


def line_poses(n=31, length=3.0, noise=0.0, yaws=None, pitch=0.0, seed=0):
    rng = np.random.default_rng(seed)
    xs = np.linspace(0, length, n)
    yaws = np.full(n, -np.pi / 2) if yaws is None else yaws
    return [CameraPose(f"{i:03d}.jpg", np.array([x, 1.4, 0.0]) + np.r_[rng.normal(0, noise), 0, rng.normal(0, noise)],
                       np.array([0.0, 1, 0]), forward_from_yaw(yaws[i], pitch)) for i, x in enumerate(xs)]


def test_tour_points_are_evenly_spaced():
    pts = build_tour(line_poses(noise=0.01), np.eye(4))
    xz = np.array([[p["x"], p["z"]] for p in pts])
    gaps = np.linalg.norm(np.diff(xz, axis=0), axis=1)
    assert np.all(np.abs(gaps[:-1] - 0.25) < 0.02)
    assert np.linalg.norm(xz[0]) < 0.1


def test_tour_yaw_is_continuous_across_wrap():
    yaws = np.linspace(2.6, 2.6 + 1.2, 31)  # crosses +π
    wrapped = (yaws + np.pi) % (2 * np.pi) - np.pi
    pts = build_tour(line_poses(yaws=wrapped), np.eye(4))
    assert np.max(np.abs(np.diff([p["yaw"] for p in pts]))) < 0.5


def test_tour_height_and_pitch_limits():
    pts = build_tour(line_poses(pitch=np.deg2rad(60)), np.eye(4), eye_height=1.6)
    assert all(p["y"] == 1.6 for p in pts)
    assert max(abs(p["pitch"]) for p in pts) <= 0.35 + 1e-9


def test_demo_scene_has_tour(tmp_path):
    assert main(["demo-scene", str(tmp_path)]) == 0
    assert json.loads((tmp_path / "scene.json").read_text())["tour"] == {"url": "tour.json"}
    tour = json.loads((tmp_path / "tour.json").read_text())
    assert tour["speed"] == pytest.approx(0.8) and len(tour["points"]) >= 10
