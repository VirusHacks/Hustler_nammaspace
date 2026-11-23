"""M6 orchestration: `reconstruct.sh --bundle zone-1 zone-2 zone-3 VENUE` on SYNTHETIC venues. Real COLMAP refinement
in parallel with (blocked) training, the drift gate, final pose selection, rebuilding every pose-dependent artefact
when the pose set changes, pose-set consistency at packaging, cross-zone POI reachability, the T+90 timeout, and an
interrupted run resumed to the same result. No GPU training runs here (TRAINER=none: BLOCKED, exit 3)."""

import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path

import numpy as np
import pytest

import tests.venue_scene as VS
from namma.package import venue_coverage

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/reconstruct.sh"
DEPENDENT = ("fuse", "align", "grid", "pois", "rooms", "layout", "tour", "plan", "views", "report")


def run(zones, work, scenes, **env):
    e = {**os.environ, "WORK": str(work), "SCENES_ROOT": str(scenes), **{k: str(v) for k, v in env.items()}}
    if "EVENT_T0" not in env:
        e.pop("EVENT_T0", None)
    return subprocess.run(["bash", str(SCRIPT), "--bundle", *map(str, zones), "synthetic-hall"], cwd=REPO, env=e,
                          capture_output=True, text=True, timeout=1200)


def stages(out: str) -> dict:
    res = {}
    for line in out.splitlines():
        if line.startswith("== "):
            res[line[3:].strip()] = "ran"
        elif line.startswith("-- ") and ": done earlier" in line:
            res[line[3:].split(":")[0]] = "skipped"
    return res


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load(p):
    return json.loads(Path(p).read_text())


@pytest.fixture(scope="module")
def venue(tmp_path_factory):
    root = tmp_path_factory.mktemp("m6e2e")
    truth = VS.build_venue(root / "bundles", pois=VS.DEFAULT_POIS)
    zones = [root / "bundles" / z for z in truth["zones"]]
    first = run(zones, root / "work", root / "scenes")
    return root, truth, zones, first


def test_venue_run_builds_everything_from_three_zones_and_reports_blocked(venue):
    root, _, _, first = venue
    assert first.returncode == 3, first.stdout[-4000:] + first.stderr[-2000:]
    st = stages(first.stdout)
    assert list(st) == ("ingest colmap colmap_check refine train train_gate drift_gate final_colmap final_train "
                        "final_gate fuse align grid pois rooms layout verify tour plan views clean spz spz_mobile report "
                        "package").split()
    w = root / "work"
    ing = load(w / "ingest.json")
    assert ing["kind"] == "venue" and [z["zone"] for z in ing["zones"]] == ["zone-1", "zone-2", "zone-3"]
    assert all(u["status"] in ("reference", "registered") for u in ing["units"].values())
    assert (w / "dataset-final/sparse/0/images.txt").exists() and "zone-3__kf_0000.jpg" in (w / "dataset-final/sparse/0/images.txt").read_text()
    assert not (root / "scenes/synthetic-hall").exists()            # no splat, no package: nothing substituted
    assert "BLOCKED:" in first.stdout


def test_refinement_ran_real_colmap_and_its_capabilities_are_recorded(venue):
    w = venue[0] / "work"
    ref = load(w / "refine/refinement.json")
    # E-M6A-1 resolved (D-M6A-R2 M6R2-6): the CLI bundle_adjuster has no prior term; the BA step runs through
    # PyCOLMAP's create_pose_prior_bundle_adjuster with one genuine position prior per image
    assert ref["method"] == "colmap-prior-ba" and ref["constrained"] is True and ref["capabilities"]["version"]
    assert ref["capabilities"]["triangulatorFixesPoses"] and ref["capabilities"]["spatialMatcher"]
    assert ref["capabilities"]["priorConstrainedBundleAdjustment"] is True and ref["capabilities"]["pycolmapPriorBundleAdjuster"]
    assert "CLI bundle_adjuster has NO pose-prior term" in ref["capabilities"]["summary"]
    ba = ref["stats"]["bundleAdjustment"]
    assert ba["priors"] == ref["stats"]["images"] == ba["priorResidualBlocks"] == 47 and ba["priorStdM"] == 0.05
    assert abs(ref["stats"]["sim3"]["scale"] - 1) <= 0.01                        # metric: the priors fix the gauge
    assert ref["status"] in ("ok", "rejected")
    assert [c["command"] for c in ref["log"]][:6] == ["feature_extractor", "spatial_matcher", "point_triangulator",
                                                      "pycolmap.create_pose_prior_bundle_adjuster", "model_aligner",
                                                      "model_converter"]
    gate = load(w / "drift_gate.json")
    d = gate["decision"]
    assert d["status"] in ("not-fired", "incomplete", "fired-rejected", "fired-refined", "fired-fallback")
    if d["final"] != "refined":
        assert gate["finalPoseSet"] == gate["registeredPoseSet"] == load(w / "ingest.json")["poseSet"]["id"]
    assert d["gate"]["signals"]["seamResidualM"] < 0.05


def test_cross_zone_pois_are_reachable_through_the_navigation_engine(venue):
    root = venue[0]
    rep = load(root / "work/pois_report.json")
    assert rep["ok"] and rep["reachable"] == 3 and rep["required"] == 3
    pois = {p["id"]: p for p in load(root / "work/scene/pois.json")["pois"]}
    assert {p["zone"] for p in pois.values()} == {"zone-1", "zone-2", "zone-3"}
    # the spawn is in zone-1; the cabinet is in zone-3, 10 m down the hall: the route crosses both seams
    scene = load(root / "work/scene/scene.json")
    sx, sz = scene["spawn"]["x"], scene["spawn"]["z"]
    a = pois["cabinet"]["approach"]
    assert np.hypot(a["x"] - sx, a["z"] - sz) > 8.0
    from namma.contracts import nav_params
    from namma.grid import load_grid_png
    from namma.nav import NavGrid
    g = load_grid_png(scene["grid"], root / "work/scene" / scene["grid"]["url"])
    nav = NavGrid(g.free, g.origin_x, g.origin_z, g.cell, nav_params(scene))
    start = nav.start_cell(sx, sz)
    reach = nav.reachable_from(*start)
    c, r_ = nav.cell_at(a["x"], a["z"])
    assert start is not None and reach[r_, c]


def test_pose_sets_are_consistent_and_tampering_is_refused(venue):
    root = venue[0]
    w = root / "work"
    cons = load(w / "pose_consistency.json")
    assert cons["ok"] and set(cons["artefacts"]) >= {"dataset", "fusion", "alignment", "grid", "pois"}
    final_id = load(w / "final.json")["poseSet"]["id"]
    assert all(v == final_id for k, v in cons["artefacts"].items() if k != "splat")
    f = w / "grid.json"
    keep = f.read_text()
    try:
        f.write_text(json.dumps({**json.loads(keep), "poseSetId": "arkit-registered-0000000000000000"}))
        r = subprocess.run(["uv", "run", "--quiet", "--project", "pipeline", "namma", "poses-check", "--work", str(w),
                            "--final", str(w / "final.json"), "--dataset-stats", str(w / "colmap.json")],
                           cwd=REPO, capture_output=True, text=True)
        assert r.returncode == 1 and "grid" in r.stdout and "INCONSISTENT" in r.stdout
    finally:
        f.write_text(keep)


def test_report_scene_and_coverage_describe_the_venue(venue):
    root = venue[0]
    w = root / "work"
    text = (w / "report.md").read_text()
    for s in ("## Venue zones", "## Registration into V", "## Drift gate and refinement", "## Pose-set consistency",
              "SYNTHETIC INPUT", "PRIOR-CONSTRAINED"):
        assert s in text, s
    scene = load(w / "scene/scene.json")
    assert scene["version"] == 1 and 0 <= scene["quality"]["seamResidualM"] < 0.05
    # M9A-1: markers are packaged for marker-first relocalisation; no zones/world maps (none is genuine)
    assert scene["ar"] == {"markers": "ar/markers.json"}
    packaged = load(w / "scene" / "ar" / "markers.json")
    assert {m["id"] for m in packaged["markers"]} == set(VS.MARKERS) and not list((w / "scene" / "ar").glob("*.arworldmap"))
    ar = load(w / "ar.json")
    assert [z["zone"] for z in ar["zones"]] == ["zone-1", "zone-2", "zone-3"]
    assert all(z["worldMap"] is None and len(z["worldFromArkit"]) == 16 for z in ar["zones"])
    assert {m["id"] for m in ar["markers"]} == set(VS.MARKERS) and packaged["markers"] == ar["markers"]
    assert packaged["poseSet"] == ar["poseSet"] == load(w / "final.json")["poseSet"]["id"]
    cov = venue_coverage(load(w / "final.json"), w / "scene")
    assert cov["complete"] and cov["unresolvedUnits"] == [] and cov["poisPublished"] == 3


def test_rerun_skips_every_stage(venue):
    root, _, zones, _ = venue
    again = run(zones, root / "work", root / "scenes")
    assert again.returncode == 3
    st = stages(again.stdout)
    assert set(st.values()) == {"skipped"} and len(st) == 25


# --- an accepted refinement changes the final pose set: everything pose-dependent is rebuilt ----------------------

def true_poses(truth) -> dict:
    out = {}
    for z, rec in truth["zones"].items():
        for cam in rec["rec"]["cams"]:
            G = truth["T_V_H"] @ VS.mat(VS.A.transform(cam["c"], cam["right"], cam["up"], cam["fwd"]))
            out[f"{z}/{cam['id']}"] = VS.col(G)
    return {"source": "ground-truth", "note": "SYNTHETIC ground-truth camera poses in V from the test generator: an "
            "imported pose set standing in for a successful refinement; NOT a COLMAP result", "transforms": out}


def test_drift_fires_the_gate_and_an_accepted_refinement_rebuilds_every_dependent_artefact(tmp_path):
    truth = VS.build_venue(tmp_path / "bundles", pois=VS.DEFAULT_POIS, drift=("zone-2", 5, 0.15, 3))
    zones = [tmp_path / "bundles" / z for z in truth["zones"]]
    w = tmp_path / "work"
    r1 = run(zones, w, tmp_path / "scenes", REFINE="off")
    assert r1.returncode == 3, r1.stdout[-3000:]
    g1 = load(w / "drift_gate.json")["decision"]
    assert g1["fired"] is True and "seamResidualM" in g1["gate"]["fired"] and g1["status"] == "fired-fallback"
    assert g1["final"] == "arkit-registered"                         # no refinement: the registered poses ship
    before = {k: sha(w / "scene" / k) for k in ("pois.json", "grid.png", "layout.json", "tour.json", "scene.json")}
    id1 = load(w / "final.json")["poseSet"]["id"]
    gt = tmp_path / "gt.json"
    gt.write_text(json.dumps(true_poses(truth)))
    r2 = run(zones, w, tmp_path / "scenes", REFINE="colmap", REFINE_POSES=gt)
    assert r2.returncode == 3, r2.stdout[-3000:]
    st = stages(r2.stdout)
    assert st["ingest"] == "skipped" and st["colmap"] == "skipped" and st["refine"] == "ran"
    for s in ("drift_gate", "final_colmap", "final_train", *DEPENDENT):
        assert st[s] == "ran", s
    gate = load(w / "drift_gate.json")
    d = gate["decision"]
    assert d["status"] == "fired-refined" and gate["refinement"]["method"] == "imported"
    assert gate["after"]["seamResidualM"] < 0.05 < gate["before"]["seamResidualM"]
    final = load(w / "final.json")
    assert final["poseSet"]["id"].startswith("refined-") and final["poseSet"]["id"] != id1
    assert final["poseSet"]["parent"] == load(w / "ingest.json")["poseSet"]["id"]
    cons = load(w / "pose_consistency.json")
    assert cons["ok"] and cons["poseSet"] == final["poseSet"]["id"]
    for k in ("colmap.json", "fuse.json", "align.json", "grid.json", "pois_report.json"):
        assert load(w / k)["poseSetId"] == final["poseSet"]["id"], k
    after = {k: sha(w / "scene" / k) for k in before}
    assert after["pois.json"] != before["pois.json"] and after["tour.json"] != before["tour.json"]
    assert "imported" in (w / "report.md").read_text()


# --- T+90 hard stop ---------------------------------------------------------------------------------------------------

def test_refinement_timeout_falls_back_to_the_registered_poses_and_is_not_a_pass(tmp_path, venue):
    _, _, zones, _ = venue
    real = subprocess.run(["which", "colmap"], capture_output=True, text=True).stdout.strip()
    stub = tmp_path / "slow-colmap"
    stub.write_text(f"#!/bin/sh\nfor a in \"$@\"; do [ \"$a\" = -h ] && exec {real} \"$@\"; done\n"
                    "[ \"$1\" = help ] && exec " + real + " \"$@\"\nsleep 120\n")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    import time
    w = tmp_path / "work"
    t0 = time.time()
    r = run(zones, w, tmp_path / "scenes", COLMAP=stub, REFINE_DEADLINE_MIN="0.15", EVENT_T0=f"{time.time():.3f}",
            UNTIL="drift_gate")
    assert r.returncode == 4, r.stdout[-3000:]
    assert time.time() - t0 < 300
    ref = load(w / "refine/refinement.json")
    assert ref["status"] == "timeout"
    d = load(w / "drift_gate.json")["decision"]
    assert d["status"] == "timeout" and d["fired"] is None and d["final"] == "arkit-registered"
    assert "INCOMPLETE" in d["reason"]
    assert load(w / "final.json")["poseSet"]["id"] == load(w / "ingest.json")["poseSet"]["id"]
    assert load(w / "event.json")["source"] == "EVENT_T0"


# --- interrupted and resumed --------------------------------------------------------------------------------------------

def test_an_interrupted_run_resumes_to_the_same_result(tmp_path, venue):
    _, _, zones, _ = venue
    full = run(zones, tmp_path / "full", tmp_path / "s1", REFINE="off")
    assert full.returncode == 3
    part = run(zones, tmp_path / "part", tmp_path / "s2", REFINE="off", UNTIL="grid")
    assert part.returncode == 4 and "stopped after grid" in part.stdout
    assert not (tmp_path / "part/pois_report.json").exists()
    rest = run(zones, tmp_path / "part", tmp_path / "s2", REFINE="off")
    assert rest.returncode == 3
    st = stages(rest.stdout)
    assert st["grid"] == "skipped" and st["pois"] == "ran" and st["ingest"] == "skipped"
    for f in ("scene/scene.json", "scene/grid.png", "scene/pois.json", "scene/layout.json", "scene/tour.json",
              "scene/plan.svg", "colmap.json", "align.json"):
        assert sha(tmp_path / "full" / f) == sha(tmp_path / "part" / f), f
    # Open3D's voxel-block TSDF emits vertices in a run-dependent order: the same geometry, compared as a set
    from namma.fuse import read_fused
    a, _ = read_fused(tmp_path / "full/fused.ply")
    b, _ = read_fused(tmp_path / "part/fused.ply")
    assert a.shape == b.shape
    assert np.abs(a[np.lexsort(a.T[::-1])] - b[np.lexsort(b.T[::-1])]).max() < 1e-6
    assert load(tmp_path / "full/final.json")["poseSet"]["id"] == load(tmp_path / "part/final.json")["poseSet"]["id"]
