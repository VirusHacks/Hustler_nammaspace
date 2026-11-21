"""M4 bundle ingestion: classification (error / warning / omitted / info), corruption, missing artefacts, invalid
references, capture QA, keyframe selection and the `bundle-ingest` command."""

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

import tests.arkit_scene as A
from namma.bundle import BundleError, load_bundle, select_keyframes
from namma.cli import main

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "shared/fixtures/arkit/synthetic-zone-1"


def codes(b, severity):
    return sorted({f.code for f in b.by(severity)})


@pytest.fixture
def fixture_copy(tmp_path):
    dst = tmp_path / "bundle"
    shutil.copytree(FIXTURE, dst)
    return dst


@pytest.fixture(scope="module")
def scene_bundle(tmp_path_factory):
    out = tmp_path_factory.mktemp("scene") / "bundle"
    A.build_bundle(out, cams=A.loop_cameras(A.Room(), n=8), pois=[("table-front", "Table", 2)])
    return out


def edit_frames(bundle: Path, fn):
    recs = [json.loads(line) for line in (bundle / "frames.jsonl").read_text().splitlines()]
    fn(recs)
    (bundle / "frames.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    A.rewrite_manifest(bundle)


def test_fixture_is_classified_not_rejected():
    b = load_bundle(FIXTURE)
    assert b.errors == [] and b.synthetic
    assert codes(b, "omitted") == ["omitted"]
    assert {f.path for f in b.by("omitted")} == {"worldmap.arworldmap", "video.mov"}  # declared, never faked
    assert any(f.code == "synthetic" for f in b.by("info"))
    assert any(f.code == "tracking" and "kf_0004" in f.path for f in b.by("warning"))
    assert b.provenance["synthetic"] is True and len(b.provenance["manifestSha256"]) == 64


def test_raw_observations_and_source_associations_are_kept():
    b = load_bundle(FIXTURE)
    k = b.keyframe("kf_0002")
    assert k.record["intrinsics"] == list(k.K) and k.record["transform"][12:15] == list(k.center)
    recorded = [json.loads(line) for line in (FIXTURE / "markers.jsonl").read_text().splitlines()]
    assert b.markers == recorded and all(b.keyframe(m["frameId"]) for m in b.markers)  # as recorded, in order
    assert {p["keyframeId"] for p in b.pois} == {"kf_0000", "kf_0002"}


def test_selection_excludes_limited_tracking_and_unregistered_segments():
    b = load_bundle(FIXTURE)
    sel = select_keyframes(b)
    assert [k.id for k in sel["used"]] == ["kf_0000", "kf_0001", "kf_0002", "kf_0003"]
    assert sel["excluded"]["kf_0004"] == "tracking limited"
    assert "segment 1" in sel["excluded"]["kf_0005"] and "M6" in sel["excluded"]["kf_0005"]
    everything = select_keyframes(b, "all")
    assert [k.id for k in everything["used"]] == ["kf_0000", "kf_0001", "kf_0002", "kf_0003", "kf_0005"]
    assert everything["unregisteredSegments"] is True  # used, but reported as unregistered
    with pytest.raises(ValueError):
        select_keyframes(b, "merge")


def test_reference_segment_is_the_largest(tmp_path):
    A.build_bundle(tmp_path / "b", cams=A.loop_cameras(A.Room(), n=6), segments={0: 0, 1: 1, 2: 1, 3: 1, 4: 2, 5: 2})
    sel = select_keyframes(load_bundle(tmp_path / "b"))
    assert sel["referenceSegment"] == 1 and [k.id for k in sel["used"]] == ["kf_0001", "kf_0002", "kf_0003"]


@pytest.mark.parametrize("fault, code, path_part", [
    (lambda r: r[1].update(transform=[2.0] + r[1]["transform"][1:]), "pose", "kf_0001.transform"),
    (lambda r: r[2]["transform"].__setitem__(3, 0.5), "structure", "frames.jsonl:3:transform"),  # last row != 0 0 0 1
    (lambda r: r[0]["intrinsics"].__setitem__(2, 5000.0), "intrinsics", "kf_0000.intrinsics"),
])
def test_malformed_frames_are_errors(fixture_copy, fault, code, path_part):
    edit_frames(fixture_copy, fault)
    b = load_bundle(fixture_copy)
    assert any(f.code == code and path_part in f.path for f in b.errors), [str(f) for f in b.errors]
    with pytest.raises(BundleError, match=path_part.split(".")[0].split(":")[0]):
        raise BundleError(b)


def test_reflection_is_not_a_rotation(fixture_copy):
    def mirror(recs):
        t = recs[3]["transform"]
        recs[3]["transform"] = [-v for v in t[:4]] + t[4:]   # flip the camera x axis: det -1
    edit_frames(fixture_copy, mirror)
    assert any("reflection" in f.message for f in load_bundle(fixture_copy).errors)


def test_corruption_missing_files_and_invalid_references(fixture_copy):
    (fixture_copy / "depth/kf_0003.conf").unlink()
    p = fixture_copy / "keyframes/kf_0001.jpg"
    data = bytearray(p.read_bytes())
    data[500] ^= 0xFF
    p.write_bytes(bytes(data))
    pois = fixture_copy / "pois.jsonl"
    pois.write_text(pois.read_text().replace('"kf_0002"', '"kf_0099"'))
    A.rewrite_manifest(fixture_copy)  # keep only the reference fault for pois.jsonl, not a checksum fault
    p.write_bytes(bytes(data))
    b = load_bundle(fixture_copy)
    paths = [f.path for f in b.errors]
    assert "depth/kf_0003.conf" in paths                         # listed but missing
    assert any("keyframeId" in x for x in paths)                 # POI on an unknown keyframe
    assert all(f.severity == "error" for f in b.findings if f.code == "structure")


def test_malformed_log_and_poi_offset_are_errors(fixture_copy):
    log = fixture_copy / "capture_log.csv"
    log.write_text(log.read_text() + "not-a-time,keyframe,kf_0001,normal,\n1.0,two,columns\n")
    pois = fixture_copy / "pois.jsonl"
    rec = [json.loads(line) for line in pois.read_text().splitlines()]
    rec[0]["offsetCam"] = [0.0, 0.0, 0.0]
    pois.write_text("".join(json.dumps(r) + "\n" for r in rec))
    A.rewrite_manifest(fixture_copy)
    b = load_bundle(fixture_copy)
    msgs = [(f.code, f.message) for f in b.errors]
    assert ("log", "time 'not-a-time' is not a number") in msgs
    assert any(c == "log" and "columns" in m for c, m in msgs)
    assert any(c == "poi" for c, _ in msgs)


def test_missing_manifest_is_one_clear_error(tmp_path):
    (tmp_path / "x").mkdir()
    b = load_bundle(tmp_path / "x")
    assert [(f.path, f.message) for f in b.errors] == [("manifest.json", "not found")] and b.keyframes == []


def test_missing_depth_is_a_warning_and_nothing_is_fabricated(tmp_path):
    A.build_bundle(tmp_path / "b", cams=A.loop_cameras(A.Room(), n=5), omit_depth=(2,))
    b = load_bundle(tmp_path / "b")
    assert b.errors == []
    assert any(f.code == "depth-missing" and "kf_0002" in f.path for f in b.by("warning"))
    assert b.depth(b.keyframe("kf_0002")) is None
    gate = {g["id"]: g for g in b.qa["gates"]}["depthAvailability"]
    assert gate["measured"] == 0.8 and gate["passed"] is False  # 4 of 5 < 0.9 (P)


def test_undeclared_optional_artefacts_are_warnings(fixture_copy):
    m = json.loads((fixture_copy / "manifest.json").read_text())
    m["omitted"] = [o for o in m["omitted"] if o["path"] != "video.mov"]
    (fixture_copy / "manifest.json").write_text(json.dumps(m))
    b = load_bundle(fixture_copy)
    assert any(f.code == "undeclared" and f.path == "video.mov" for f in b.by("warning"))


def test_invalid_depth_values_are_kept_and_counted(tmp_path):
    def nan_half(i, z, conf):
        z = z.copy()
        z[:, :128] = np.nan
        return z, conf
    A.build_bundle(tmp_path / "b", cams=A.loop_cameras(A.Room(), n=4), depth_edit=nan_half)
    b = load_bundle(tmp_path / "b")
    d, _ = b.depth(b.keyframes[0])
    assert np.isnan(d[:, :128]).all() and np.isfinite(d[:, 128:]).all()   # NaN kept as ARKit wrote it
    assert b.errors == []


def test_qa_gates_are_measured_from_the_bundle(scene_bundle):
    b = load_bundle(scene_bundle)
    gates = {g["id"]: g for g in b.qa["gates"]}
    assert set(gates) == {"trackingNormal", "depthAvailability", "highConfidence", "keyframeGaps",
                          "markerObservations", "markerRevisit"}
    assert all(g["provisional"] for g in gates.values())
    assert gates["trackingNormal"]["measured"] == 1.0 and gates["depthAvailability"]["passed"]
    assert gates["markerObservations"]["passed"] is False      # no marker in this bundle: a warning, not an error
    assert any(f.code == "qa" and "markerObservations" in f.path for f in b.by("warning"))
    assert b.errors == []


def test_keyframe_gap_gate(tmp_path):
    A.build_bundle(tmp_path / "b", cams=A.loop_cameras(A.Room(), n=4), dt=6.0)
    g = {g["id"]: g for g in load_bundle(tmp_path / "b").qa["gates"]}["keyframeGaps"]
    assert g["measured"] == 6.0 and not g["passed"]


def test_tracking_share_from_the_log():
    b = load_bundle(FIXTURE)
    share = {g["id"]: g for g in b.qa["gates"]}["trackingNormal"]
    # session 1831.908..1837.541: limited from 1835.298 (kf_0004 - 0.01) to 1837.031 (kf_0005 - 0.01)
    assert share["measured"] == pytest.approx(1 - (1837.031333 - 1835.298333) / (1837.541333 - 1831.908333), abs=1e-3)


def test_ingest_command_exit_codes_and_report(tmp_path, fixture_copy, capsys):
    out = tmp_path / "ingest.json"
    assert main(["bundle-ingest", str(FIXTURE), "--out", str(out)]) == 0
    rep = json.loads(out.read_text())
    assert rep["synthetic"] and rep["selection"]["used"] == ["kf_0000", "kf_0001", "kf_0002", "kf_0003"]
    assert {f["severity"] for f in rep["findings"]} == {"warning", "omitted", "info"}
    edit_frames(fixture_copy, lambda r: r[0]["intrinsics"].__setitem__(3, -1.0))
    assert main(["bundle-ingest", str(fixture_copy)]) == 1
    assert "REJECTED" in capsys.readouterr().out


def test_swift_engine_bundle_shape_is_accepted(tmp_path):
    """The M3-A Swift writer's log rows (uptime-clock config rows, qa_gate, segment_start) parse cleanly."""
    shutil.copytree(FIXTURE, tmp_path / "b")
    log = tmp_path / "b/capture_log.csv"
    log.write_text(log.read_text() + '70388.656064,config,,,"qa: maxSpeed=1.0m/s(P) [t=uptime clock]"\n'
                   "1837.6,qa_gate,,normal,gate=marker passed=false measured=0 observation(s) limit=≥ 1 (P)\n"
                   "1837.7,qa_override,,normal,gate=marker reason=\"no marker in this corridor\"\n")
    A.rewrite_manifest(tmp_path / "b")
    b = load_bundle(tmp_path / "b")
    assert b.errors == []
    assert b.qa["appGates"] == [{"id": "marker", "passed": False, "detail": b.qa["appGates"][0]["detail"]}]
    assert b.qa["appOverrides"] and any(f.code == "qa-app" for f in b.by("warning"))


def test_final_pose_set_interface_for_later_refinement(tmp_path):
    """bundle-ingest --pose-set: the one way a refined pose set (M6 BA) enters. Validated; every stage then reads
    the final poses through final_keyframes, and keyframe-anchored POIs follow them."""
    from namma.bundle import final_keyframes
    from namma.pois import generated_pois
    b = load_bundle(FIXTURE)
    used = [k.id for k in select_keyframes(b)["used"]]
    shift = np.eye(4)
    shift[:3, 3] = [0.10, 0.0, -0.05]
    ps = {"source": "test-refinement", "transforms": {k: [float(v) for v in (shift @ b.keyframe(k).T).T.ravel()]
                                                      for k in used}}
    (tmp_path / "ps.json").write_text(json.dumps(ps))
    assert main(["bundle-ingest", str(FIXTURE), "--pose-set", str(tmp_path / "ps.json"),
                 "--out", str(tmp_path / "ingest.json")]) == 0
    ingest = json.loads((tmp_path / "ingest.json").read_text())
    assert ingest["poseSet"]["source"] == "test-refinement" and len(ingest["poseSet"]["sha256"]) == 64
    final = final_keyframes(b, ingest)
    np.testing.assert_allclose(final[0].center, b.keyframe(used[0]).center + [0.10, 0.0, -0.05], atol=1e-12)
    before, _ = generated_pois(b, used, np.eye(4))
    after, _ = generated_pois(b, used, np.eye(4), {k.id: k for k in final})
    np.testing.assert_allclose(np.array(after[0]["position"]) - before[0]["position"], [0.10, 0.0, -0.05], atol=1e-4)
    assert final_keyframes(b, json.loads(json.dumps({**ingest, "poseSet": {"source": "arkit"}})))[0].center.tolist() \
        == b.keyframe(used[0]).center.tolist()                                   # default: the ARKit poses
    bad = {"source": "x", "transforms": {used[0]: [2.0] + ps["transforms"][used[0]][1:], "kf_9999": ps["transforms"][used[1]]}}
    (tmp_path / "bad.json").write_text(json.dumps(bad))
    assert main(["bundle-ingest", str(FIXTURE), "--pose-set", str(tmp_path / "bad.json")]) == 1
