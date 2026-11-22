import json

import numpy as np
import pytest
from PIL import Image

from namma.cli import main
from namma.colmap_io import read_images_txt
from namma.scene import update_scene
from namma.views import farthest_point_indices, fov_y_deg, read_cameras_txt, three_camera_quaternion


def test_fov_from_focal():
    assert fov_y_deg({"model": "PINHOLE", "width": 1600, "height": 800, "params": [500, 400, 800, 400]}) == pytest.approx(90)
    assert fov_y_deg({"model": "SIMPLE_PINHOLE", "width": 1600, "height": 800, "params": [400, 800, 400]}) == pytest.approx(90)


def test_farthest_points_spread_out():
    pts = np.c_[np.arange(11.0), np.zeros(11), np.zeros(11)]
    assert set(farthest_point_indices(pts, 3)) == {0, 10, 5}


def test_identity_camera_is_flipped_about_x():
    q = np.array(three_camera_quaternion(np.eye(3), np.eye(3)))
    assert np.allclose(np.abs(q), [1, 0, 0, 0], atol=1e-9)


def test_camera_looking_along_world_x():
    r_c2w = np.array([[0, 0, 1], [0, -1, 0], [1, 0, 0.]]).T  # columns: right=+Z, down=−Y, forward=+X
    x, y, z, w = three_camera_quaternion(r_c2w, np.eye(3))
    # three.js camera looks down its local −Z: rotate (0, 0, −1) by the quaternion
    v = np.array([0, 0, -1.0])
    u = np.array([x, y, z])
    fwd = v + 2 * np.cross(u, np.cross(u, v) + w * v)
    assert np.allclose(fwd, [1, 0, 0], atol=1e-9)


def test_views_cli_writes_photos_and_scene_entries(tmp_path):
    imgs = tmp_path / "images"
    imgs.mkdir()
    lines = ["# images"]
    for i in range(3):
        Image.new("RGB", (1600, 900), (40 * i, 80, 120)).save(imgs / f"f{i}.jpg")
        lines += [f"{i + 1} 1 0 0 0 {-i} 0 0 1 f{i}.jpg", ""]
    (tmp_path / "images.txt").write_text("\n".join(lines) + "\n")
    (tmp_path / "cameras.txt").write_text("1 PINHOLE 1600 900 1000 1000 800 450\n")
    scene = tmp_path / "scene" / "scene.json"
    update_scene(scene, splat={"url": "splat.spz", "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]})
    assert main(["views", "--images", str(tmp_path / "images.txt"), "--cameras", str(tmp_path / "cameras.txt"),
                 "--image-dir", str(imgs), "--scene", str(scene), "--out-dir", str(scene.parent), "--count", "2"]) == 0
    views = json.loads(scene.read_text())["views"]
    assert len(views) == 2 and views[0]["image"] == "views/view_01.jpg"
    assert max(Image.open(scene.parent / views[0]["image"]).size) <= 1280
    assert views[0]["fovY"] == pytest.approx(2 * np.degrees(np.arctan(900 / 2000)), abs=0.01)
    assert views[0]["aspect"] == pytest.approx(1600 / 900)


def test_cameras_txt_and_pose_rotation(tmp_path):
    (tmp_path / "cameras.txt").write_text("# c\n2 SIMPLE_RADIAL 640 480 500 320 240 0.01\n")
    assert read_cameras_txt(tmp_path / "cameras.txt")[2]["params"] == [500, 320, 240, 0.01]
    (tmp_path / "images.txt").write_text("1 1 0 0 0 0 0 0 2 a.jpg\n\n")
    pose = read_images_txt(tmp_path / "images.txt")[0]
    assert pose.camera_id == 2 and np.allclose(pose.rotation, np.eye(3))


def test_views_prefer_level_shots(tmp_path):
    """A camera held sideways (rolled 90°) is a confusing comparison; pick level shots when there are enough."""
    imgs = tmp_path / "images"
    imgs.mkdir()
    roll = "0.7071068 0 0 0.7071068"  # 90° about the optical axis
    rows = [f"1 1 0 0 0 0 0 0 1 a.jpg", f"2 {roll} -5 0 0 1 b.jpg", f"3 1 0 0 0 -2 0 0 1 c.jpg"]
    for name in "abc":
        Image.new("RGB", (320, 180)).save(imgs / f"{name}.jpg")
    (tmp_path / "images.txt").write_text("\n\n".join(rows) + "\n\n")
    (tmp_path / "cameras.txt").write_text("1 PINHOLE 320 180 200 200 160 90\n")
    scene = tmp_path / "s" / "scene.json"
    update_scene(scene, splat={"url": "x", "matrix": [1, 0, 0, 0, 0, -1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1]})  # COLMAP y-down → y-up
    main(["views", "--images", str(tmp_path / "images.txt"), "--cameras", str(tmp_path / "cameras.txt"),
          "--image-dir", str(imgs), "--scene", str(scene), "--out-dir", str(scene.parent), "--count", "2"])
    xs = sorted(v["position"][0] for v in json.loads(scene.read_text())["views"])
    assert xs == [0.0, 2.0]  # the rolled camera at x = 5 is skipped although it is the farthest
