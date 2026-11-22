import json

import numpy as np
import pytest

from namma.cli import main
from namma.verify import verify, wall_span
from tests.synthetic import colmap_run, write_capture

WALLS = [{"rect": [-0.05, 0, 0.0, 4]}, {"rect": [5.0, 0, 5.05, 4]}, {"rect": [0, -0.05, 5, 0.0]}]


def test_wall_span_between_faces():
    assert wall_span(WALLS, [2.0, 1.0], "x", cell=0.05) == pytest.approx(5.05)
    assert wall_span(WALLS, [2.0, 5.0], "x", cell=0.05) is None   # beyond the walls' extent: open on both sides
    assert wall_span(WALLS, [2.0, 1.0], "z", cell=0.05) is None   # no wall on the far z side
    assert wall_span(WALLS, [-0.02, 1.0], "x", cell=0.05) is None  # standing in a wall


def test_verify_reports_errors_and_unlocated():
    ms = [{"id": "a", "description": "d", "metres": 5.0, "at": [2, 1], "axis": "x"},
          {"id": "b", "description": "d", "metres": 3.0}]
    r = verify(ms, WALLS, cell=0.05)
    assert r["measurements"][0]["errorPct"] == pytest.approx(1.0) and r["measurements"][1]["model"] is None
    assert r["located"] == 1 and r["factor"] == pytest.approx(5.0 / 5.05, rel=1e-4)


def pipeline(tmp_path, cap):
    """align → clean → grid → layout → verify-scale on the synthetic demo-room run, like reconstruct.sh."""
    run = colmap_run(tmp_path)
    scene_dir = tmp_path / "scene"
    scene_dir.mkdir(exist_ok=True)
    scene = scene_dir / "scene.json"
    images = str(run["images"])

    def downstream():
        assert main(["clean", "--ply", str(run["ply"]), "--scene", str(scene), "--images", images,
                     "--out", str(tmp_path / "clean.ply")]) == 0
        assert main(["grid", "--ply", str(tmp_path / "clean.ply"), "--scene", str(scene), "--images", images,
                     "--out-png", str(scene_dir / "grid.png")]) == 0
        assert main(["layout", "--ply", str(tmp_path / "clean.ply"), "--scene", str(scene), "--images", images,
                     "--out", str(scene_dir / "layout.json")]) == 0

    assert main(["align", "--images", images, "--ply", str(run["ply"]), "--scene", str(scene),
                 "--capture", str(cap)]) == 0
    downstream()
    return scene, downstream


def verify_cli(tmp_path, scene, cap, correct):
    out = tmp_path / "scale.json"
    assert main(["verify-scale", "--scene", str(scene), "--capture", str(cap), "--out", str(out),
                 "--correct", correct]) == 0
    return json.loads(out.read_text())


def errors(result):
    return [m["errorPct"] for m in result["measurements"]]


def test_correct_camera_height_verifies_within_2_percent(tmp_path):
    cap = write_capture(tmp_path / "capture.json")
    scene, _ = pipeline(tmp_path, cap)
    r = verify_cli(tmp_path, scene, cap, "")
    assert r["located"] == 2 and not r["applied"]
    assert max(map(abs, errors(r))) < 2.0


def test_wrong_camera_height_is_detected_and_corrected(tmp_path):
    cap = write_capture(tmp_path / "capture.json", cameraHeight=1.54)  # measured 10 % too high
    scene, downstream = pipeline(tmp_path, cap)
    before = verify_cli(tmp_path, scene, cap, "1")
    assert all(e == pytest.approx(10, abs=2.5) for e in errors(before)) and before["applied"]
    s = json.loads(scene.read_text())
    assert s["scale"]["source"] == "tape" and s["scale"]["tapeFactor"] == pytest.approx(1 / 1.1, rel=0.02)
    assert s["eyeHeight"] == pytest.approx(1.4, abs=0.02)  # 1.54 m filming height was really 1.4 m
    downstream()  # reconstruct.sh re-runs clean, grid and layout after a correction
    after = verify_cli(tmp_path, scene, cap, "0")
    assert not after["applied"] and max(map(abs, errors(after))) < 2.0
    M = np.array(s["splat"]["matrix"]).reshape(4, 4).T
    assert np.linalg.norm(M[:3, 0]) == pytest.approx(2.0, rel=0.02)  # back to the true 2 m per model unit


def test_no_capture_means_report_only(tmp_path):
    out = tmp_path / "scale.json"
    assert main(["verify-scale", "--scene", str(tmp_path / "s.json"), "--capture", "", "--out", str(out)]) == 0
    assert json.loads(out.read_text())["located"] == 0


def test_report_shows_the_scale_table(tmp_path):
    cap = write_capture(tmp_path / "capture.json", cameraHeight=1.54)
    scene, downstream = pipeline(tmp_path, cap)
    work = tmp_path / "work"
    work.mkdir()
    verify_cli(tmp_path, scene, cap, "1")
    downstream()
    main(["verify-scale", "--scene", str(scene), "--capture", str(cap), "--out", str(work / "scale.json"),
          "--correct", "0"])
    assert main(["report", "--work", str(work), "--scene-dir", str(scene.parent), "--out", str(work / "r.md")]) == 0
    text = (work / "r.md").read_text()
    assert "## Scale" in text and "corrected ×0.909" in text and "(before correction +10.0 %)" in text
