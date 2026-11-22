"""M4 metric consistency on a synthetic room of known size: tape measurements checked through the ARKit layout
(report only, never rescaled), and every spatial artefact placed with the one scene transform."""

import json

import numpy as np
import pytest

import tests.arkit_scene as A
from namma.align import apply_matrix
from namma.clean import scene_matrix
from namma.cli import main
from namma.colmap_io import read_images_txt

ROOM = A.Room()


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    """Phone looking around: frames alternate between level (walls to the ceiling) and pitched down (floor)."""
    root = tmp_path_factory.mktemp("metric")
    low, level = A.loop_cameras(ROOM, n=12, radius=1.3), A.loop_cameras(ROOM, n=12, radius=1.3, pitch=4.0)
    cams = [c for pair in zip(low, level) for c in pair]
    A.build_bundle(root / "b", cams=cams, pois=[("pillar-face", "Pillar", 9)])
    w, b = root / "w", str(root / "b")
    sc = w / "scene/scene.json"
    for argv in (["bundle-ingest", b, "--out", str(w / "ingest.json")],
                 ["colmap-model", b, "--ingest", str(w / "ingest.json"), "--dataset", str(w / "ds")],
                 ["fuse", b, "--ingest", str(w / "ingest.json"), "--out", str(w / "fused.ply")],
                 ["align-arkit", b, "--ingest", str(w / "ingest.json"), "--fused", str(w / "fused.ply"), "--scene",
                  str(sc), "--name", "metric"],
                 ["grid-arkit", b, "--ingest", str(w / "ingest.json"), "--fused", str(w / "fused.ply"), "--scene",
                  str(sc), "--out-png", str(w / "scene/grid.png")],
                 ["layout", "--fused", str(w / "fused.ply"), "--scene", str(sc), "--images",
                  str(w / "ds/sparse/0/images.txt"), "--out", str(w / "scene/layout.json")],
                 ["pois", b, "--ingest", str(w / "ingest.json"), "--scene", str(sc), "--out",
                  str(w / "scene/pois.json"), "--report", str(w / "pois_report.json")],
                 ["tour", "--images", str(w / "ds/sparse/0/images.txt"), "--scene", str(sc), "--out",
                  str(w / "scene/tour.json")]):
        assert main(argv) == 0, argv
    return root, w, sc


def to_scene(M, x, z, y=0.0):
    return apply_matrix(M, np.array([[x, y, z]]))[0]


def test_tape_measurements_through_the_arkit_layout_are_within_two_percent(run):
    root, w, sc = run
    M = scene_matrix(json.loads(sc.read_text()))
    a = to_scene(M, 0.2, -1.2)  # an open spot in V where both wall pairs were reconstructed (as an operator picks it)
    cap = {"version": 1, "scene": "metric", "date": "2026-11-30", "device": "SYNTHETIC", "orientation": "landscape",
           "cameraHeight": 1.4, "measurements": [
               {"id": "room-x", "description": "wall to wall along x (synthetic truth 5.00 m)", "metres": 5.0,
                "at": [round(float(a[0]), 3), round(float(a[2]), 3)], "axis": "x"},
               {"id": "room-z", "description": "wall to wall along z (synthetic truth 5.00 m)", "metres": 5.0,
                "at": [round(float(a[0]), 3), round(float(a[2]), 3)], "axis": "z"}]}
    (root / "capture.json").write_text(json.dumps(cap))
    before = sc.read_text()
    assert main(["verify-scale", "--scene", str(sc), "--capture", str(root / "capture.json"), "--correct", "0",
                 "--out", str(w / "scale.json")]) == 0
    res = json.loads((w / "scale.json").read_text())
    errs = {m["id"]: m["errorPct"] for m in res["measurements"]}
    assert set(errs) == {"room-x", "room-z"} and all(e is not None for e in errs.values()), res
    assert max(abs(e) for e in errs.values()) < 2.0          # Architecture 5.2 target (wall faces at 5 cm cells)
    assert res["applied"] is False and sc.read_text() == before  # ARKit scale is never corrected


def test_one_scene_transform_places_every_artefact(run):
    """Grid, POIs, tour and the splat matrix all use scene.json's single V -> scene matrix."""
    root, w, sc = run
    scene = json.loads(sc.read_text())
    M = scene_matrix(scene)
    from namma.bundle import load_bundle
    from namma.pois import capture_poi_world
    b = load_bundle(root / "b")
    p = b.pois[0]
    expect = apply_matrix(M, capture_poi_world(b.keyframe(p["keyframeId"]), p["offsetCam"])[None, :])[0]
    got = json.loads((w / "scene/pois.json").read_text())["pois"][0]["position"]
    np.testing.assert_allclose(got, expect, atol=1e-4)
    poses = read_images_txt(w / "ds/sparse/0/images.txt")
    first = apply_matrix(M, np.array([poses[0].center]))[0]
    tour = json.loads((w / "scene/tour.json").read_text())["points"]
    assert abs(first[0]) < 1e-6 and abs(first[2]) < 1e-6                     # spawn = first camera
    assert np.hypot(tour[0]["x"] - first[0], tour[0]["z"] - first[2]) < 0.5   # the tour starts at the walked path
    plo, phi, _ = ROOM.boxes["pillar"]
    centre = to_scene(M, (plo[0] + phi[0]) / 2, (plo[2] + phi[2]) / 2)
    from namma.grid import load_grid_png
    g = load_grid_png(scene["grid"], sc.parent / scene["grid"]["url"])
    assert not g.is_free(centre[0], centre[2])                                # the pillar, mapped with the same M
    assert scene["splat"]["matrix"] == [float(v) for v in M.T.ravel()]        # the splat would use this very matrix
