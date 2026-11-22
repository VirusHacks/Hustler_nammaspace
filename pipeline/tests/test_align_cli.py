import json

import numpy as np
import pytest

from namma.cli import main
from tests.synthetic import colmap_run, write_capture


def run_align(tmp_path, *extra):
    run = colmap_run(tmp_path)
    scene = tmp_path / "scene.json"
    code = main(["align", "--images", str(run["images"]), "--ply", str(run["ply"]), "--scene", str(scene), *extra])
    return code, json.loads(scene.read_text())


def scale(scene):
    return float(np.linalg.norm(np.array(scene["splat"]["matrix"]).reshape(4, 4)[0, :3]))


def test_camera_height_from_capture_json(tmp_path, capsys):
    cap = write_capture(tmp_path / "capture.json")
    code, scene = run_align(tmp_path, "--capture", str(cap), "--cam-height", "")
    assert code == 0 and scale(scene) == pytest.approx(2.0, rel=0.02)
    assert f"from {cap}" in capsys.readouterr().out


def test_cam_height_overrides_capture_json(tmp_path, capsys):
    cap = write_capture(tmp_path / "capture.json", cameraHeight=1.2)
    code, scene = run_align(tmp_path, "--capture", str(cap), "--cam-height", "1.4")
    assert code == 0 and scale(scene) == pytest.approx(2.0, rel=0.02)
    assert "overrides capture.json" in capsys.readouterr().out


def test_no_camera_height_at_all_is_an_error(tmp_path):
    with pytest.raises(SystemExit, match="CAM_HEIGHT"):
        run_align(tmp_path, "--capture", "", "--cam-height", "")


@pytest.mark.parametrize("height, eye", [(1.4, 1.4), (1.0, 1.2), (1.9, 1.7)])
def test_eye_height_follows_the_filming_height(tmp_path, height, eye):
    code, scene = run_align(tmp_path, "--cam-height", str(height))
    assert code == 0 and scene["eyeHeight"] == eye and scene["scale"]["cameraHeight"] == height
