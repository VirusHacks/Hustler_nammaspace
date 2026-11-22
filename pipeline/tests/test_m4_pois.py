"""M4 POIs and rooms: keyframe-anchored placement and pose correction (POI-4), POI-3 merge precedence (shared
fixture), approach cells with the shared navigation semantics (checked against the shared nav fixtures),
reachability failures, view poses, room records and suggestions."""

import json
import math
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import tests.arkit_scene as A
from namma.bundle import load_bundle
from namma.cli import main
from namma.nav import NavGrid
from namma.pois import PoiMergeError, capture_poi_world, generated_pois, merge_pois, resolve_pois, view_pose
from namma.rooms import room_problems, suggest_rooms

REPO = Path(__file__).resolve().parents[2]
FIX = REPO / "shared/fixtures"
EXPECTED = json.loads((FIX / "reprojection/expected.json").read_text())
NAV = json.loads((FIX / "navigation/index.json").read_text())


def nav_fixture(name):
    fx = json.loads((FIX / f"navigation/{name}.json").read_text())
    png = np.asarray(Image.open(FIX / f"navigation/{fx['grid']['url']}"))
    return fx, NavGrid.from_meta(png > 127, fx["grid"], fx["params"])


# --- navigation semantics: the shared fixtures, so build-time approach cells match the viewer --------------------

def test_clearance_safety_and_approach_match_the_shared_fixture():
    fx, g = nav_fixture("clearance-values")
    for case in fx["cases"]:
        c, r = case["col"], case["row"]
        assert g.clearance[r, c] == pytest.approx(case["clearance"], abs=1e-12), case
        assert bool(g.safe[r, c]) == case["safe"] and bool(g.approach_ok[r, c]) == case["approachOk"], case


@pytest.mark.parametrize("name", [n for n in NAV["paths"]
                                  if not json.loads((FIX / f"navigation/{n}.json").read_text()).get("height")])
def test_reachability_matches_every_flat_shared_fixture(name):
    fx, g = nav_fixture(name)
    s, t = fx["start"], fx["goal"]
    reach = g.reachable_from(s["col"], s["row"])
    assert bool(reach[t["row"], t["col"]]) == fx["expected"]["reachable"]
    if fx["expected"]["reachable"]:
        assert all(reach[r, c] for c, r in fx["expected"]["path"])  # the A* path lies in the reachable set


# --- placement ------------------------------------------------------------------------------------------------------

def test_capture_pois_land_on_their_known_world_points():
    b = load_bundle(FIX / "arkit/synthetic-zone-1")
    for exp in EXPECTED["pois"]:
        p = next(x for x in b.pois if x["id"] == exp["id"])
        world = capture_poi_world(b.keyframe(p["keyframeId"]), p["offsetCam"])
        assert np.linalg.norm(world - np.array(exp["world"])) < 1e-5


def test_poi_follows_a_pose_correction(tmp_path):
    """POI-4: the world position is recomputed from the keyframe's final pose; correcting the pose moves the POI by
    exactly the rigid correction (nothing is converted after the fact)."""
    b = load_bundle(FIX / "arkit/synthetic-zone-1")
    p = b.pois[0]
    kf = b.keyframe(p["keyframeId"])
    before = capture_poi_world(kf, p["offsetCam"])
    corr = np.eye(4)
    corr[:3, :3] = [[math.cos(0.02), 0, math.sin(0.02)], [0, 1, 0], [-math.sin(0.02), 0, math.cos(0.02)]]
    corr[:3, 3] = [0.05, 0.0, -0.03]
    from dataclasses import replace
    after = capture_poi_world(replace(kf, T=corr @ kf.T), p["offsetCam"])
    np.testing.assert_allclose(after, corr[:3, :3] @ before + corr[:3, 3], atol=1e-12)


def test_pois_on_excluded_keyframes_are_not_placed():
    b = load_bundle(FIX / "arkit/synthetic-zone-1")
    pois, unplaced = generated_pois(b, ["kf_0002"], np.eye(4))
    assert [p["id"] for p in pois] == ["notice-board"] and pois[0]["source"] == "capture"
    assert unplaced[0]["id"] == "main-whiteboard" and "kf_0000 is not used" in unplaced[0]["reason"]


# --- merge precedence -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("s", json.loads((FIX / "contracts/poi-merge.json").read_text())["scenarios"],
                         ids=lambda s: s["name"])
def test_merge_matches_the_shared_fixture(s):
    if s["expected"]["valid"]:
        assert merge_pois(s["generated"], s["manual"]) == s["expected"]["merged"]
    else:
        with pytest.raises(PoiMergeError) as e:
            merge_pois(s["generated"], s["manual"])
        assert str(e.value).startswith(s["expected"]["error"]), str(e.value)


# --- approach, reachability, view ----------------------------------------------------------------------------------

def open_room_grid(blocked_box=None):
    free = np.zeros((60, 80), dtype=bool)
    free[5:55, 5:75] = True                       # 2.5 m x 3.5 m room of 5 cm cells, origin (0, 0)
    if blocked_box:
        r0, r1, c0, c1 = blocked_box
        free[r0:r1, c0:c1] = False
    return NavGrid(free, 0.0, 0.0, 0.05)


def test_approach_is_reachable_with_clearance_and_manual_target_wins():
    g = open_room_grid()
    merged = {"version": 1, "pois": [
        {"id": "wall-sign", "label": "Sign", "position": [0.26, 1.5, 1.0]},                  # on the west wall
        {"id": "desk", "label": "Desk", "position": [2.0, 0.8, 1.5], "approach": {"x": 3.0, "z": 2.0}}]}
    pois, rows = resolve_pois(merged, g, (1.0, 1.0), 1.5)
    a = pois["pois"][0]["approach"]
    c, r = g.cell_at(a["x"], a["z"])
    assert g.clearance[r, c] >= 0.30 - 1e-9 and rows[0]["reachable"]
    # wall cells end at column 4 (centre 0.225); clearance (c - 4) * 0.05 >= 0.30 first at column 10 (centre 0.525)
    assert a["x"] == pytest.approx(0.525, abs=1e-9) and a["z"] == pytest.approx(0.975, abs=1e-9)  # tie: lower index
    d = pois["pois"][1]["approach"]
    assert math.hypot(d["x"] - 3.0, d["z"] - 2.0) < 0.05                    # the manual approach target is kept


def test_view_pose_looks_at_the_poi():
    v = view_pose((1.0, 2.0), 1.5, (3.0, 1.0, 2.0))   # target due +x, 0.5 m below eye
    x, y, z, w = v["quaternion"]
    R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    look = R @ np.array([0.0, 0.0, -1.0])            # three.js cameras look down -Z
    expect = np.array([2.0, -0.5, 0.0]) / math.hypot(2.0, 0.5)
    np.testing.assert_allclose(look, expect, atol=1e-5)  # quaternion stored to 6 decimals
    steep = view_pose((0.0, 0.0), 1.5, (0.5, -3.0, 0.0))  # pitch clamped to the tour's 0.35 rad
    x, y, z, w = steep["quaternion"]
    assert math.asin(max(-1, min(1, 2 * (w * x - y * z)))) == pytest.approx(-0.35, abs=1e-6)


def test_sealed_poi_is_unreachable_and_fails():
    g = open_room_grid()
    free = g.walkable.copy()
    free[30:50, 50:70] = False
    free[34:46, 54:66] = True                         # a sealed closet: walkable but not reachable from the spawn
    g2 = NavGrid(free, 0.0, 0.0, 0.05)
    _, rows = resolve_pois({"version": 1, "pois": [{"id": "closet", "label": "Closet", "position": [3.0, 1.0, 2.0]},
                                                   {"id": "door", "label": "Door", "position": [1.0, 1.0, 1.0]}]},
                           g2, (1.0, 1.0), 1.5)
    assert [r["reachable"] for r in rows] == [True, True]  # the closet POI snaps to the nearest REACHABLE cell...
    assert math.hypot(rows[0]["approach"]["x"] - 3.0, rows[0]["approach"]["z"] - 2.0) > 0.5  # ...outside the closet
    blocked = np.zeros_like(free)
    blocked[34:46, 54:66] = True                       # now only the closet is walkable: no spawn component at all
    _, rows = resolve_pois({"version": 1, "pois": [{"id": "closet", "label": "Closet", "position": [3.0, 1.0, 2.0]}]},
                           NavGrid(blocked, 0.0, 0.0, 0.05), (1.0, 1.0), 1.5)
    assert rows[0]["reachable"] is False and "spawn" in rows[0]["reason"]


@pytest.fixture(scope="module")
def staged(tmp_path_factory):
    """A test-scene bundle run through ingest -> fuse -> align -> grid (the commands), ready for `namma pois`."""
    root = tmp_path_factory.mktemp("poi")
    A.build_bundle(root / "b", cams=A.loop_cameras(A.Room(), n=16, radius=1.3),
                   pois=[("table-edge", "Table edge", 3), ("pillar", "Pillar", 10)], tracking={6: "limited"})
    w = root / "w"
    assert main(["bundle-ingest", str(root / "b"), "--out", str(w / "ingest.json")]) == 0
    assert main(["fuse", str(root / "b"), "--ingest", str(w / "ingest.json"), "--out", str(w / "fused.ply")]) == 0
    scene = w / "scene/scene.json"
    assert main(["align-arkit", str(root / "b"), "--ingest", str(w / "ingest.json"), "--fused", str(w / "fused.ply"),
                 "--scene", str(scene), "--name", "t"]) == 0
    assert main(["grid-arkit", str(root / "b"), "--ingest", str(w / "ingest.json"), "--fused", str(w / "fused.ply"),
                 "--scene", str(scene), "--out-png", str(w / "scene/grid.png")]) == 0
    return root, w, scene


def test_pois_command_resolves_every_capture_poi(staged):
    root, w, scene = staged
    assert main(["pois", str(root / "b"), "--ingest", str(w / "ingest.json"), "--scene", str(scene),
                 "--out", str(w / "scene/pois.json"), "--report", str(w / "pois_report.json")]) == 0
    rep = json.loads((w / "pois_report.json").read_text())
    assert rep["ok"] and rep["reachable"] == rep["required"] == 2
    pois = json.loads((w / "scene/pois.json").read_text())["pois"]
    assert [p["id"] for p in pois] == ["table-edge", "pillar"] and all("approach" in p and "view" in p for p in pois)
    s = json.loads(scene.read_text())
    assert s["pois"] == {"url": "pois.json"}
    from namma.contracts import validate_scene_files
    assert validate_scene_files(scene.parent) == []


def test_manual_edits_take_precedence_and_deletions_persist(staged, tmp_path):
    root, w, scene = staged
    sd = tmp_path / "scene"
    shutil.copytree(scene.parent, sd)
    (sd / "pois.manual.json").write_text(json.dumps({"version": 1, "pois": [
        {"id": "pillar", "deleted": True},
        {"id": "table-edge", "label": "Big table", "aliases": ["desk"]},
        {"id": "entrance", "label": "Entrance", "position": [0.3, 1.0, 0.2], "category": "door"}]}))
    assert main(["pois", str(root / "b"), "--ingest", str(w / "ingest.json"), "--scene", str(sd / "scene.json"),
                 "--out", str(sd / "pois.json"), "--report", str(tmp_path / "r.json")]) == 0
    pois = {p["id"]: p for p in json.loads((sd / "pois.json").read_text())["pois"]}
    assert set(pois) == {"table-edge", "entrance"}                       # tombstone removes the capture POI
    assert pois["table-edge"]["label"] == "Big table" and pois["table-edge"]["keyframeId"] == "kf_0003"
    assert pois["entrance"].get("source") is None and "approach" in pois["entrance"]


def test_unplaced_or_unreachable_pois_fail_the_build(staged, tmp_path):
    root, w, scene = staged
    bundle = tmp_path / "b"
    shutil.copytree(root / "b", bundle)
    lines = [json.loads(x) for x in (bundle / "pois.jsonl").read_text().splitlines()]
    lines.append({**lines[0], "id": "on-limited", "keyframeId": "kf_0006"})   # anchored to a limited-tracking frame
    (bundle / "pois.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    m = json.loads((bundle / "manifest.json").read_text())
    m["counts"]["pois"] = len(lines)
    (bundle / "manifest.json").write_text(json.dumps(m))
    A.rewrite_manifest(bundle)
    sd = tmp_path / "scene"
    shutil.copytree(scene.parent, sd)
    assert main(["pois", str(bundle), "--ingest", str(w / "ingest.json"), "--scene", str(sd / "scene.json"),
                 "--out", str(sd / "pois.json"), "--report", str(tmp_path / "r.json")]) == 1
    rep = json.loads((tmp_path / "r.json").read_text())
    assert not rep["ok"] and rep["failed"] == ["on-limited"] and "tracking limited" in rep["unplaced"][0]["reason"]
    # M9-A: the documented operator recovery works: a tombstone, or an explicit manual position, resolves it
    for fix, kept in (({"id": "on-limited", "deleted": True}, False),
                      ({"id": "on-limited", "label": "Re-placed", "position": [0.3, 1.0, 0.2]}, True)):
        (sd / "pois.manual.json").write_text(json.dumps({"version": 1, "pois": [fix]}))
        assert main(["pois", str(bundle), "--ingest", str(w / "ingest.json"), "--scene", str(sd / "scene.json"),
                     "--out", str(sd / "pois.json"), "--report", str(tmp_path / "r1.json")]) == 0
        rep = json.loads((tmp_path / "r1.json").read_text())
        assert rep["ok"] and rep["unplaced"] == [] and rep["resolvedByManual"] == ["on-limited"]
        assert ("on-limited" in {p["id"] for p in json.loads((sd / "pois.json").read_text())["pois"]}) == kept
    (sd / "pois.manual.json").write_text(json.dumps({"version": 1, "pois": [{"id": "on-limited", "label": "No position"}]}))
    assert main(["pois", str(bundle), "--ingest", str(w / "ingest.json"), "--scene", str(sd / "scene.json"),
                 "--out", str(sd / "pois.json"), "--report", str(tmp_path / "r1.json")]) == 1   # a rename alone is not a fix
    (sd / "pois.manual.json").write_text(json.dumps({"version": 1, "pois": [
        {"id": "far", "label": "Outside", "position": [40.0, 1.0, 40.0]}]}))
    edits_free = np.zeros((10, 10), dtype=np.uint8)
    Image.fromarray(edits_free).save(sd / "grid.png")                       # nothing walkable
    Image.fromarray(edits_free).save(sd / "height.png")                     # M7: height.png matches the grid (G-3)
    s = json.loads((sd / "scene.json").read_text())
    s["grid"].update(width=10, height=10)
    (sd / "scene.json").write_text(json.dumps(s))
    assert main(["pois", str(root / "b"), "--ingest", str(w / "ingest.json"), "--scene", str(sd / "scene.json"),
                 "--out", str(sd / "pois.json"), "--report", str(tmp_path / "r2.json")]) == 1
    assert set(json.loads((tmp_path / "r2.json").read_text())["failed"]) == {"table-edge", "pillar", "far"}


# --- rooms ----------------------------------------------------------------------------------------------------------

def test_room_suggestions_split_at_doors():
    free = np.zeros((60, 140), dtype=bool)
    free[5:55, 5:65] = True                 # room A: 3 m x 2.5 m
    free[5:55, 75:135] = True               # room B
    free[27:33, 65:75] = True               # a 0.3 m wide, 0.5 m long door gap
    rooms = suggest_rooms(free, 0.0, 0.0, 0.05)
    assert len(rooms) == 2 and [r["id"] for r in rooms] == ["suggested-room-1", "suggested-room-2"]
    assert all(r["category"] == "room" and r["source"] == "suggested" and len(r["polygon"]) >= 4 for r in rooms)
    from namma.contracts import polygon_problem
    assert all(polygon_problem(r["polygon"]) is None for r in rooms)
    xs = sorted(r["position"][0] for r in rooms)
    assert xs[0] < 3.25 < xs[1]             # one label anchor in each room


def test_room_records_follow_the_region_rules():
    ok = {"version": 1, "pois": [{"id": "hall", "label": "Hall", "category": "room", "position": [1, 0, 1],
                                  "polygon": [[0, 0], [2, 0], [2, 2], [0, 2]]}]}
    assert room_problems(ok) == []
    bad = {"version": 1, "pois": [{"id": "sign", "label": "Sign", "category": "board", "position": [1, 0, 1],
                                   "polygon": [[0, 0], [2, 2], [2, 0], [0, 2]]}]}
    msgs = room_problems(bad)
    assert any("rooms and zones only" in m for m in msgs) and any("intersect" in m or "simple" in m for m in msgs)
