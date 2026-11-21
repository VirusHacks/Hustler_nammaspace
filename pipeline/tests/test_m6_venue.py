"""M6 multi-zone ingestion and registration on SYNTHETIC venues (tests/venue_scene.py: a 14 m hall, three zones
with known rigid transforms, shared markers, obstacles, cross-zone POIs). Known-answer registration and loop
closure, metric scale, seams, segment discontinuities, injected drift, and every rejection: missing markers, wrong
marker ids, disconnected zones, insufficient overlap, featureless geometry, scale mismatch and venue-level conflicts.
None of these numbers is a device measurement."""

import json
import math
import shutil

import numpy as np
import pytest

import tests.venue_scene as VS
from namma.bundle import final_keyframes, load_stage_input
from namma.conventions import matrix_from_column_major as M
from namma.refine import gate_triggers
from namma.venue import venue_ingest


def err(T, G):
    d = np.linalg.inv(G) @ T
    return float(np.linalg.norm(d[:3, 3])), math.degrees(math.acos(min(1.0, (np.trace(d[:3, :3]) - 1) / 2)))


def ingest(root, truth, **kw):
    return venue_ingest([root / z for z in truth["zones"]], "synthetic-hall", **kw)


@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    root = tmp_path_factory.mktemp("hall")
    truth = VS.build_venue(root, pois=VS.DEFAULT_POIS)
    ing, reg, findings = ingest(root, truth)
    return root, truth, ing, reg, findings


def test_known_answer_registration_of_three_zones_with_loop_closure(clean):
    _, truth, ing, reg, _ = clean
    assert [u["status"] for u in reg["units"].values()] == ["reference", "registered", "registered"]
    for u, G in truth["T_V_unit"].items():
        t, r = err(M(reg["units"][u]["transform"]), G)
        assert t < 0.005 and r < 0.05, (u, t, r)              # markers + ICP: millimetres on exact synthetic data
        t0, _ = err(M(reg["units"][u]["markerTransform"]), G)
        assert t0 < 1e-6                                        # exact markers alone give the exact answer
    assert len(reg["loops"]) == 1 and reg["loops"][0]["translationM"] < 1e-6  # 1-2-3-1 closes
    assert ing["selection"]["used"] and not ing["selection"]["unresolvedUnits"]


def test_metric_scale_and_gravity_are_preserved(clean):
    _, _, ing, reg, _ = clean
    for u, s in reg["units"].items():
        T = M(s["transform"])
        assert abs(np.linalg.det(T[:3, :3]) - 1) < 1e-12 and np.abs(T[:3, :3].T @ T[:3, :3] - np.eye(3)).max() < 1e-12
        assert abs(T[1, 1] - 1) < 1e-12                          # rotation about Y only: Y-up kept, no rescale
    for e in reg["edges"]:
        assert abs(e["scale"] - 1) < 1e-6 and e["tiltDeg"] < 1e-4
    for kid, t in ing["poseSet"]["transforms"].items():
        R = M(t)[:3, :3]
        assert abs(np.linalg.det(R) - 1) < 1e-9


def test_seam_residual_below_5_cm_and_overlap_actually_measured(clean):
    _, _, _, reg, _ = clean
    assert reg["signals"]["seamResidualM"] < 0.05 and reg["signals"]["seamsMeasured"] == 3
    assert reg["signals"]["markerResidualMedianM"] < 0.01
    for u, r in reg["icp"].items():
        assert r["accepted"] and r["overlapExtentM"] >= 3.0 and r["conditioning"]["minEigen"] >= 0.02
        assert r["overlap"], "overlap is measured from correspondences per neighbouring unit"
    assert gate_triggers(reg["signals"]["markerResidualMedianM"], None, reg["signals"]["seamResidualM"])["fired"] == []


def test_identifiers_are_namespaced_and_originals_preserved(clean):
    root, truth, ing, _, _ = clean
    b = load_stage_input("-", ing)
    ids = [k.id for k in b.keyframes]
    assert len(set(ids)) == len(ids) and ids[0] == "zone-1/kf_0000" and any(i.startswith("zone-3/") for i in ids)
    assert [k.index for k in b.keyframes] == list(range(len(ids)))           # venue-wide image ids
    k = b.keyframe("zone-2/kf_0003")
    raw = json.loads((root / "zone-2/frames.jsonl").read_text().splitlines()[3])
    assert k.record == raw and k.zone == "zone-2" and k.unit == "zone-2/s0"
    from namma.arkit_io import image_name
    assert image_name(k) == "zone-2__kf_0003.jpg"
    assert {m["origin"]["zone"] for m in b.markers} == {"zone-1", "zone-2", "zone-3"}
    cab = next(p for p in b.pois if p["id"] == "cabinet")
    assert cab["keyframeId"].startswith("zone-3/") and cab["origin"]["keyframeId"] == cab["keyframeId"].split("/")[1]
    # walked corridors never join two zones: consecutive keyframes of different zones have different segments
    used = final_keyframes(b, ing)
    for a, c in zip(used, used[1:]):
        if a.zone != c.zone:
            assert a.segment != c.segment


def test_final_poses_equal_the_true_camera_poses_in_V(clean):
    _, truth, ing, _, _ = clean
    b = load_stage_input("-", ing)
    worst = 0.0
    for z, rec in truth["zones"].items():
        for cam in rec["rec"]["cams"]:
            G = truth["T_V_H"] @ VS.mat(VS.A.transform(cam["c"], cam["right"], cam["up"], cam["fwd"]))
            T = M(ing["poseSet"]["transforms"][f"{z}/{cam['id']}"])
            worst = max(worst, float(np.linalg.norm(T[:3, 3] - G[:3, 3])))
    assert worst < 0.01
    assert len(final_keyframes(b, ing)) == len(ing["selection"]["used"])


def test_segment_discontinuity_is_registered_as_its_own_unit(tmp_path):
    truth = VS.build_venue(tmp_path, segment_jump=("zone-2", 9, 6.0, [0.35, 0.0, -0.25]))
    ing, reg, _ = ingest(tmp_path, truth)
    assert reg["units"]["zone-2/s1"]["status"] == "registered"
    t, r = err(M(reg["units"]["zone-2/s1"]["transform"]), truth["T_V_unit"]["zone-2/s1"])
    assert t < 0.01 and r < 0.1
    assert not any("zone-2/kf_0010" == k for k in ing["selection"]["excluded"])  # recovered, not excluded


def test_single_zone_segments_register_without_renaming(tmp_path):
    # marker D (seen at frame 7, segment 0) is looked at again from frame 10, after the discontinuity (SOP revisit)
    truth = VS.build_venue(tmp_path, zones={"zone-2": VS.ZONES["zone-2"]},
                           segment_jump=("zone-2", 9, 6.0, [0.35, 0.0, -0.25]), extra_obs=[("zone-2", "namma-marker-D", 10)])
    ing, reg, _ = venue_ingest([tmp_path / "zone-2"], "synthetic-hall")
    assert ing["namespaced"] is False and ing["selection"]["used"][0] == "kf_0000"
    assert reg["units"]["zone-2/s1"]["status"] == "registered"
    t, r = err(M(reg["units"]["zone-2/s1"]["transform"]), np.linalg.inv(truth["T_V_unit"]["zone-2/s0"]) @ truth["T_V_unit"]["zone-2/s1"])
    assert t < 0.01 and r < 0.1
    # the reference unit's poses are copied exactly as recorded (M4 bit for bit)
    frames = [json.loads(x) for x in (tmp_path / "zone-2/frames.jsonl").read_text().splitlines()]
    assert ing["poseSet"]["transforms"]["kf_0000"] == frames[0]["transform"]


def test_injected_15_cm_drift_activates_the_gate_and_clean_input_does_not(tmp_path, clean):
    truth = VS.build_venue(tmp_path, drift=("zone-2", 5, 0.15, 3))
    _, reg, _ = ingest(tmp_path, truth)
    sig = reg["signals"]
    fired = gate_triggers(sig["markerResidualMedianM"], None, sig["seamResidualM"])["fired"]
    assert "seamResidualM" in fired and sig["seamResidualM"] > 0.05, sig
    clean_sig = clean[3]["signals"]
    assert gate_triggers(clean_sig["markerResidualMedianM"], None, clean_sig["seamResidualM"])["fired"] == []


def test_zone_without_markers_stays_unresolved_and_out_of_the_reconstruction(tmp_path):
    truth = VS.build_venue(tmp_path, markers={"zone-3": []}, pois=VS.DEFAULT_POIS)
    ing, reg, findings = ingest(tmp_path, truth)
    st = reg["units"]["zone-3/s0"]
    assert st["status"] == "unresolved" and "no marker observation" in st["reason"]
    assert ing["selection"]["unresolvedUnits"] == ["zone-3/s0"]
    assert not any(k.startswith("zone-3/") for k in ing["selection"]["used"])
    assert all("UNRESOLVED" in v for k, v in ing["selection"]["excluded"].items() if k.startswith("zone-3/"))
    assert not any(k.startswith("zone-3/") for k in ing["poseSet"]["transforms"])
    assert any(f.code == "unresolved" for f in findings)


def test_disconnected_zone_is_unresolved(tmp_path):
    truth = VS.build_venue(tmp_path, markers={"zone-3": ["namma-marker-G"]})
    _, reg, _ = ingest(tmp_path, truth)
    assert reg["units"]["zone-3/s0"]["status"] == "unresolved"
    assert "shares no marker" in reg["units"]["zone-3/s0"]["reason"]


def test_a_wrong_marker_id_is_identified_and_dropped(tmp_path):
    # zone-3 logs the print of marker E as "namma-marker-A" (seen at the other end of the hall by zone-1)
    truth = VS.build_venue(tmp_path, wrong_ids={"zone-3": {"namma-marker-E": "namma-marker-A"}})
    _, reg, _ = ingest(tmp_path, truth)
    dropped = [e for e in reg["edges"] if e["droppedMarkers"]] + reg["rejectedEdges"]
    conflicts = reg["conflicts"]
    assert dropped or conflicts, "the inconsistent correspondence must be detected"
    assert reg["units"]["zone-3/s0"]["status"] == "registered"
    t, _ = err(M(reg["units"]["zone-3/s0"]["transform"]), truth["T_V_unit"]["zone-3/s0"])
    assert t < 0.01                                             # and the registration is still correct


def test_incorrect_correspondence_on_a_two_marker_seam_is_rejected(tmp_path):
    # zone-2 shares only B and C with zone-1 (no D); B is logged under C's id and vice versa
    zones = {"zone-1": VS.ZONES["zone-1"], "zone-2": VS.ZONES["zone-2"]}
    truth = VS.build_venue(tmp_path, zones=zones, markers={"zone-1": ["namma-marker-B", "namma-marker-C"],
                                                           "zone-2": ["namma-marker-B", "namma-marker-C"]},
                           wrong_ids={"zone-2": {"namma-marker-B": "namma-marker-C", "namma-marker-C": "namma-marker-B"}})
    _, reg, _ = ingest(tmp_path, truth)
    # B and C face each other across the hall, so the swap is an exact 180 deg turn: the markers alone cannot see
    # it (the pairwise fit is exact). The LiDAR does: the turned zone puts surfaces where zone-1 saw empty space.
    st = reg["units"]["zone-2/s0"]
    assert st["status"] == "unresolved" and "contradicts the marker registration" in st["reason"]
    assert reg["icp"]["zone-2/s0"]["freeSpace"]["share"] > 0.05


def test_correct_and_drifted_registrations_do_not_violate_free_space(clean):
    for u, r in clean[3]["icp"].items():
        assert r["freeSpace"]["share"] < 0.01 and r["freeSpace"]["checked"] > 1000


def test_scale_mismatch_is_rejected_not_corrected(tmp_path):
    truth = VS.build_venue(tmp_path, scale=("zone-3", 1.03))
    _, reg, _ = ingest(tmp_path, truth)
    rej = [e for e in reg["rejectedEdges"] if "zone-3/s0" in (e["a"], e["b"])]
    assert rej and all(any(p.startswith("scale") for p in e["problems"]) for e in rej)
    # the scale error is confirmed by a 3-marker constraint; the single-marker constraint (D) cannot measure scale
    # and must not let zone-3 in through the back door (D-M6A-R2 M6R2-3)
    assert reg["units"]["zone-3/s0"]["status"] == "unresolved" and "scale" in reg["units"]["zone-3/s0"]["reason"]
    for e in reg["edges"]:
        assert abs(e["scale"] - 1) <= 0.01
    for s_ in reg["units"].values():
        if "transform" in s_:
            assert abs(np.linalg.det(M(s_["transform"])[:3, :3]) - 1) < 1e-12


def test_insufficient_overlap_rejects_icp_and_keeps_the_marker_transform(tmp_path):
    zones = {"zone-1": ((-0.3, 2.2), 12.0), "zone-2": ((7.6, 10.4), -27.0)}
    truth = VS.build_venue(tmp_path, zones=zones, markers={"zone-1": ["namma-marker-A", "namma-marker-C"],
                                                           "zone-2": ["namma-marker-C", "namma-marker-E"]})
    _, reg, findings = ingest(tmp_path, truth)
    icp = reg["icp"]["zone-2/s0"]
    assert not icp["accepted"] and "insufficient overlap" in icp["reason"] and icp["overlapExtentM"] < 3.0
    assert reg["units"]["zone-2/s0"]["status"] == "registered" and reg["units"]["zone-2/s0"]["via"] == "markers only"
    assert any(f.code == "icp" for f in findings)


def test_featureless_overlap_is_ambiguous_for_icp(tmp_path):
    truth = VS.build_venue(tmp_path, boxes={})                 # an empty hall: walls, floor, ceiling only
    _, reg, _ = ingest(tmp_path, truth)
    rec = reg["icp"]["zone-2/s0"]
    assert not rec["accepted"] and "ambiguous geometry" in rec["reason"], rec.get("reason")
    assert rec["conditioning"]["weakest"] in ("x", "yaw")


def test_venue_level_errors_stop_before_anything_is_reconstructed(tmp_path, clean):
    root, truth, *_ = clean
    for z in ("zone-1", "zone-2"):
        shutil.copytree(root / z, tmp_path / z)
    m = json.loads((tmp_path / "zone-2/manifest.json").read_text())
    m["zone"] = "zone-1"                                         # duplicate zone id
    (tmp_path / "zone-2/manifest.json").write_text(json.dumps(m))
    ing, reg, f = venue_ingest([tmp_path / "zone-1", tmp_path / "zone-2"], "synthetic-hall")
    assert reg is None and any(x.code == "zone-id" for x in f)
    m["zone"], m["venue"] = "zone-2", "another-venue"
    (tmp_path / "zone-2/manifest.json").write_text(json.dumps(m))
    _, reg, f = venue_ingest([tmp_path / "zone-1", tmp_path / "zone-2"], "synthetic-hall")
    assert reg is None and any(x.code == "venue" and x.severity == "error" for x in f)
    _, reg, f = venue_ingest([tmp_path / "zone-1", tmp_path / "zone-1"], "synthetic-hall")
    assert reg is None and {"zone-id", "zone-duplicate"} <= {x.code for x in f}


def test_marker_size_and_poi_id_conflicts_are_errors(tmp_path, clean):
    root, *_ = clean
    for z in ("zone-1", "zone-2"):
        shutil.copytree(root / z, tmp_path / z)
    obs = [json.loads(x) for x in (tmp_path / "zone-2/markers.jsonl").read_text().splitlines()]
    obs[0]["size"] = [0.20, 0.20]
    (tmp_path / "zone-2/markers.jsonl").write_text("".join(json.dumps(o) + "\n" for o in obs))
    pois = [json.loads(x) for x in (tmp_path / "zone-2/pois.jsonl").read_text().splitlines()]
    pois[0]["id"] = "whiteboard"                                 # zone-1's POI id
    (tmp_path / "zone-2/pois.jsonl").write_text("".join(json.dumps(p) + "\n" for p in pois))
    VS.A.rewrite_manifest(tmp_path / "zone-2")
    _, reg, f = venue_ingest([tmp_path / "zone-1", tmp_path / "zone-2"], "synthetic-hall")
    assert reg is None and {"marker-size", "poi-id"} <= {x.code for x in f if x.severity == "error"}


def test_a_changed_bundle_is_refused_by_every_later_stage(tmp_path, clean):
    root, truth, ing, *_ = clean
    for z in truth["zones"]:
        shutil.copytree(root / z, tmp_path / z)
    moved = json.loads(json.dumps(ing))
    for z in moved["zones"]:
        z["bundle"] = str(tmp_path / z["zone"])
    assert load_stage_input("-", moved).keyframe("zone-3/kf_0000") is not None
    (tmp_path / "zone-3/manifest.json").write_text((tmp_path / "zone-3/manifest.json").read_text() + " ")
    with pytest.raises(ValueError, match="manifest changed"):
        load_stage_input("-", moved)


def test_gradual_drift_fires_the_supplemental_localised_trigger(tmp_path, clean):
    # 15 cm reached only at zone-2's last keyframe: the global seam p90 stays under 5 cm (M6-A finding); the worst run
    # of 3 consecutive keyframes does not (provisional supplemental trigger, D-M6A-R2 M6R2-7)
    truth = VS.build_venue(tmp_path, drift=("zone-2", 5, 0.15))
    _, reg, _ = ingest(tmp_path, truth)
    sig = reg["signals"]
    assert sig["seamResidualM"] < 0.05 < sig["localSeamResidualM"]
    assert gate_triggers(sig["markerResidualMedianM"], None, sig["seamResidualM"], local=sig["localSeamResidualM"])["fired"] == ["localSeamResidualM"]
    c = clean[3]["signals"]
    assert c["localSeamResidualM"] < 0.02 and gate_triggers(c["markerResidualMedianM"], None, c["seamResidualM"], local=c["localSeamResidualM"])["fired"] == []
