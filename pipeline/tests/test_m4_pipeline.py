"""M4 orchestration and packaging: `reconstruct.sh --bundle` stages (resumable, provenance, FROM, BLOCKED without a
trainer), the versioned scene package (integrity, immutability, determinism, budgets), the training-job interface
and quality gate, the ARKit report, and the unchanged video entry points."""

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import zipfile
from pathlib import Path

import pytest

import tests.arkit_scene as A
from namma.contracts import validate_scene_files
from namma.package import (MAX_FILE_BYTES, PackageError, make_package, next_version, package_files, preflight,
                           verify_package)
from namma.provenance import record, stale_reasons

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/reconstruct.sh"
SAMPLE = REPO / "test/sample/scene"
spec = importlib.util.spec_from_file_location("gsplat_job", REPO / "scripts/train/gsplat_job.py")
job = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job)


def run_bundle(bundle, work, scenes, **env):
    e = {**os.environ, "WORK": str(work), "SCENES_ROOT": str(scenes), **{k: str(v) for k, v in env.items()}}
    return subprocess.run(["bash", str(SCRIPT), "--bundle", str(bundle), "venue-t"], cwd=REPO, env=e,
                          capture_output=True, text=True, timeout=600)


@pytest.fixture(scope="module")
def e2e(tmp_path_factory):
    root = tmp_path_factory.mktemp("e2e")
    A.build_bundle(root / "bundle", cams=A.loop_cameras(A.Room(), n=12, radius=1.3),
                   pois=[("table-edge", "Table edge", 3)])
    first = run_bundle(root / "bundle", root / "work", root / "scenes")
    return root, first


def stage_lines(out: str) -> dict:
    res = {}
    for line in out.splitlines():
        if line.startswith("== "):
            res[line[3:].strip()] = "ran"
        elif line.startswith("-- ") and ": done earlier" in line:
            res[line[3:].split(":")[0]] = "skipped"
    return res


def test_bundle_run_builds_everything_but_the_splat_and_reports_blocked(e2e):
    root, first = e2e
    assert first.returncode == 3, first.stdout[-3000:] + first.stderr[-3000:]
    w, staging = root / "work", root / "work/scene"
    for f in ("ingest.json", "colmap.json", "colmap_verify.json", "fused.ply", "align.json", "grid.json",
              "pois_report.json", "rooms.suggested.json", "report.md", "provenance.jsonl", "dataset/sparse/0/points3D.txt",
              "height/height.png", "train_status.txt"):
        assert (w / f).exists(), f
    for f in ("scene.json", "grid.png", "grid.json", "pois.json", "layout.json", "plan.svg", "tour.json", "report.md"):
        assert (staging / f).exists(), f
    assert validate_scene_files(staging) == []                       # the shared contract checker
    assert not (staging / "splat.spz").exists() and not (root / "scenes/venue-t").exists()  # nothing substituted
    assert (w / "train_status.txt").read_text().startswith("BLOCKED")
    assert "BLOCKED:" in first.stdout and "no package was made" in first.stdout
    scene = json.loads((staging / "scene.json").read_text())
    assert scene["version"] == 1 and scene["scale"] == {"metresPerUnit": 1.0, "source": "arkit", "tapeFactor": 1.0}
    # nothing unmeasured is written (a single unit has no seam, no tape, no trained splat); M7 activates `height`
    # (D-HEIGHT H-7, M4A-7 ruling M6R-3), which M4 kept in the work folder only
    assert "quality" not in scene and "ar" not in scene
    assert scene["height"]["url"] == "height.png" and scene["height"]["step"] == 0.02 and (staging / "height.png").exists()
    assert json.loads((w / "pois_report.json").read_text())["ok"]


def test_rerun_skips_unchanged_stages_and_still_reports_blocked(e2e):
    root, _ = e2e
    again = run_bundle(root / "bundle", root / "work", root / "scenes")
    assert again.returncode == 3
    st = stage_lines(again.stdout)
    # M6 (D-M6A-R2 M6R2-4): a single zone runs the same 25 venue stages as a multi-zone venue (was 20 in M4)
    venue_steps = next(ln for ln in SCRIPT.read_text().splitlines() if ln.startswith("VENUE_STEPS=")).split('"')[1].split()
    assert set(st.values()) == {"skipped"} and list(st) == venue_steps and len(st) == 25


def test_changed_input_reruns_its_stage_and_everything_after(e2e):
    root, _ = e2e
    staging = root / "work/scene"
    (staging / "edits.json").write_text(json.dumps({"version": 1, "blockers": [{"rect": [5.0, 5.0, 5.2, 5.2]}]}))
    res = run_bundle(root / "bundle", root / "work", root / "scenes")
    st = stage_lines(res.stdout)
    order = res.stdout
    assert st["fuse"] == "skipped" and st["align"] == "skipped" and st["grid"] == "ran" and st["report"] == "ran"
    # M6 corrections: every artefact depending on the grid and height field is rebuilt with it
    assert all(st[s] == "ran" for s in ("pois", "rooms", "layout", "tour", "plan", "views", "package" if "package" in st else "report"))
    assert "input" in res.stderr and "edits.json" in res.stderr       # the reason is printed
    assert json.loads((root / "work/grid.json").read_text())["blockers"] == 1
    assert order.index("== grid") < order.index("== pois")


def test_from_stage_forces_that_stage_onwards(e2e):
    root, _ = e2e
    res = run_bundle(root / "bundle", root / "work", root / "scenes", FROM="pois")
    st = stage_lines(res.stdout)
    assert st["grid"] == "skipped" and st["pois"] == "ran" and st["package"] == "ran"
    bad = run_bundle(root / "bundle", root / "work", root / "scenes", FROM="frames")
    assert bad.returncode == 2 and "not a bundle stage" in bad.stdout


def test_multi_zone_arguments_are_validated(tmp_path):
    # Superseded in M6-A: M4 refused several bundles ("multi-zone registration is M6"); the M6-A brief makes
    # --bundle accept several zones. Every zone argument must still be a capture bundle, and nothing runs otherwise.
    res = subprocess.run(["bash", str(SCRIPT), "--bundle", "a", "b", "c"], cwd=REPO, capture_output=True, text=True)
    assert res.returncode == 1 and "a has no manifest.json" in res.stdout and "== ingest" not in res.stdout
    res = subprocess.run(["bash", str(SCRIPT), "--bundle", "venue-only"], cwd=REPO, capture_output=True, text=True)
    assert res.returncode == 2 and "usage" in res.stdout


def test_report_is_honest_about_synthetic_input_and_missing_measurements(e2e):
    root, _ = e2e
    text = (root / "work/report.md").read_text()
    assert "SYNTHETIC INPUT" in text and "none is a sensor or accuracy measurement" in text
    for phrase in ("Tape error: **not measured**", "PSNR / SSIM / LPIPS: **unavailable**", "BLOCKED",
                   "PSNR vs the COLMAP-only reconstruction", "every physical accuracy figure"):
        assert phrase in text, phrase
    assert "1 of 1 required POIs reachable" in text


def test_provenance_detects_changed_inputs_config_and_lost_outputs(tmp_path):
    a, out = tmp_path / "a.txt", tmp_path / "out.txt"
    a.write_text("1")
    out.write_text("x")
    assert stale_reasons(tmp_path, "s", [a], {}) == ["never recorded"]
    record(tmp_path, "s", [a], [out], {"K": "1"})
    assert stale_reasons(tmp_path, "s", [a], {"K": "1"}) == []
    assert stale_reasons(tmp_path, "s", [a], {"K": "2"}) == ["configuration changed"]
    a.write_text("2")
    assert stale_reasons(tmp_path, "s", [a], {"K": "1"}) == [f"input {a} changed"]
    out.unlink()
    assert f"output {out} is gone" in stale_reasons(tmp_path, "s", [a], {"K": "1"})


# --- package --------------------------------------------------------------------------------------------------------

@pytest.fixture
def staging(tmp_path):
    """A copy of the committed sample scene (real files from M0; packaged here only to test the packager)."""
    dst = tmp_path / "staging"
    shutil.copytree(SAMPLE, dst)
    return dst


def test_package_is_versioned_checksummed_immutable_and_deterministic(staging, tmp_path):
    root = tmp_path / "scenes"
    v1, info = make_package(staging, root, "sample", provenance={"input": "test"})
    assert v1 == root / "sample/v1" and next_version(root / "sample") == 2
    assert verify_package(v1) == []
    assert {e["path"] for e in info["files"]} == set(package_files(staging))
    assert "splat.ply" in {e["path"] for e in info["files"]}           # whatever scene.json references
    assert not os.access(v1 / "scene.json", os.W_OK)                   # read-only files
    with zipfile.ZipFile(root / "scene-sample-v1.zip") as z:
        assert sorted(z.namelist()) == sorted(package_files(staging) + ["build.json"])
    v2, info2 = make_package(staging, root, "sample", provenance={"input": "test"})
    assert v2.name == "v2" and info2["contentHash"] == info["contentHash"]    # same inputs, same content hash
    assert {e["sha256"] for e in info2["files"]} == {e["sha256"] for e in info["files"]}


def test_tampering_is_detected(staging, tmp_path):
    v1, _ = make_package(staging, tmp_path / "scenes", "sample")
    p = v1 / "tour.json"
    p.chmod(p.stat().st_mode | stat.S_IWUSR)
    p.write_text(p.read_text() + " ")
    (v1 / "extra.txt").write_text("x")
    problems = verify_package(v1)
    assert "tour.json: does not match build.json" in problems and "extra.txt: present but not in build.json" in problems


def test_package_refuses_missing_splat_unreachable_pois_and_budget_breaks(staging, tmp_path):
    (staging / "splat.ply").unlink()
    with pytest.raises(PackageError) as e:
        make_package(staging, tmp_path / "scenes", "sample")
    assert e.value.blocked and any("no trained splat" in p for p in e.value.problems)
    assert not (tmp_path / "scenes/sample/v1").exists()
    shutil.copy2(SAMPLE / "splat.ply", staging / "splat.ply")
    work = tmp_path / "work"
    work.mkdir()
    (work / "pois_report.json").write_text(json.dumps({"ok": False, "failed": ["far-door"]}))
    assert any("far-door" in p for p in preflight(staging, work))
    with open(staging / "plan.svg", "r+b") as f:                       # sparse file over the 100 MB hosting limit
        f.truncate(MAX_FILE_BYTES + 1)
    assert any("plan.svg" in p and "100 MB" in p for p in preflight(staging, None))


# --- training job interface -----------------------------------------------------------------------------------------

def test_video_profile_flags_are_exactly_the_existing_kernel_flags():
    kernel = (REPO / "scripts/train/kaggle/train_gsplat.py").read_text()
    assert ('common = (f"mcmc --disable-viewer --disable-video --data-dir {data} --data-factor 1 '
            '--no-normalize-world-space "') in kernel
    video = " ".join(job.trainer_args("video", "D", 30000, "full", "R/full"))
    assert video == ("mcmc --disable-viewer --disable-video --data-dir D --data-factor 1 --no-normalize-world-space "
                     "--max-steps 30000 --eval-steps 300 30000 --save-steps 30000 --save-ply --ply-steps 300 30000 "
                     "--test-every 100000 --result-dir R/full")


def test_arkit_profile_has_the_approved_configuration():
    a = job.trainer_args("arkit", "D", 30000, "eval", "R/eval")
    for flag in ("mcmc", "--depth-loss", "--pose-opt", "--app-opt", "--no-normalize-world-space"):
        assert flag in a
    assert a[a.index("--test-every") + 1] == "8" and "--normalize-world-space" not in a


def test_prepare_validates_the_dataset_and_local_run_is_blocked_without_cuda(tmp_path, e2e):
    root, _ = e2e
    ds = root / "work/dataset"
    j = job.prepare(ds, "arkit", 7000, tmp_path / "job")
    assert j["profile"] == "arkit" and len(j["datasetFingerprint"]) == 64 and j["steps"] == 7000
    assert job.dataset_problems(tmp_path, "arkit")  # an empty folder is refused
    if not job.has_cuda():
        assert job.main(["run", str(tmp_path / "job/job.json"), "--provider", "local"]) == job.BLOCKED
        assert job.main(["run", str(tmp_path / "job/job.json"), "--provider", "runpod"]) == job.BLOCKED


def test_quality_gate_never_assumes_a_pass(tmp_path):
    assert job.quality_gate(tmp_path)["status"] == "not-measurable"
    (tmp_path / "metrics.json").write_text(json.dumps({"heldout": {"psnr": 24.0}}))
    prev = tmp_path / "prev"
    prev.mkdir()
    (prev / "metrics.json").write_text(json.dumps({"heldout": {"psnr": 25.5}}))
    res = job.quality_gate(tmp_path, prev)
    assert res["status"] == "failed" and res["failed"] == ["psnrVsPreview"]       # 24.0 < 25.5 - 1
    (prev / "metrics.json").write_text(json.dumps({"heldout": {"psnr": 24.8}}))
    assert job.quality_gate(tmp_path, prev)["status"] == "passed"


def test_gate_detects_divergence_and_counts_splats():
    good = [1.0 / (1 + i / 50) for i in range(400)]
    bad = good[:300] + [good[299] * (1 + 0.05 * i) for i in range(100)]
    assert job.diverging(good, 1.5)[0] is False and job.diverging(bad, 1.5)[0] is True
    assert job.diverging([0.5] * 30 + [float("nan")], 1.5)[0] is True
    assert job.diverging([0.5] * 5, 1.5)[0] is None
    assert job.losses_from_log("12%|  loss=0.123| sh degree=1\r13%| loss=0.120| sh") == [0.123, 0.120]


def test_pose_delta_summary_matches_hand_rotations():
    import math
    a = math.radians(2.0)
    six = [math.cos(a) - 1, math.sin(a), 0.0, -math.sin(a), math.cos(a) - 1, 0.0]  # 2° about z, as a 6D delta
    s = job.pose_delta_summary([[0.01, 0.0, 0.0] + six, [0.0] * 9])
    assert s["images"] == 2 and s["translationM"]["max"] == pytest.approx(0.01)
    assert s["rotationDeg"]["max"] == pytest.approx(2.0, abs=1e-9) and s["rotationDeg"]["median"] in (0.0, 2.0)


# --- the video path and old scenes are untouched --------------------------------------------------------------------

def test_video_entry_points_are_unchanged():
    text = SCRIPT.read_text()
    assert 'ALL_STEPS="frames features mapper undistort txt train check_frame align clean grid layout verify tour plan ' \
           'views spz spz_mobile"' in text
    spec2 = importlib.util.spec_from_file_location("pipeline_entry", REPO / "pipeline.py")
    entry = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(entry)
    cmd, env = entry.build_command(entry.build_parser().parse_args(["--video", "v.mov", "--out", "/tmp/x"]))
    assert cmd[2:] == [str((Path.cwd() / "v.mov").resolve()), "x"] and "TRAINER" not in env
    cmd, env = entry.build_command(entry.build_parser().parse_args(["--bundle", "b", "--venue", "campus", "--trainer",
                                                                    "brush", "--from", "grid"]))
    assert cmd[2] == "--bundle" and cmd[-1] == "campus" and env == {"TRAINER": "brush", "FROM": "grid"}
    with pytest.raises(SystemExit, match="not a video step"):
        entry.build_command(entry.build_parser().parse_args(["--video", "v.mov", "--out", "x", "--from", "ingest"]))
    assert f'BUNDLE_STEPS="{" ".join(entry.BUNDLE_STEPS)}"' in text


def test_committed_scenes_still_pass_the_scene_checks():
    scenes = [p.parent for p in (REPO / "viewer/public/scenes").glob("*/scene.json")] + [SAMPLE]
    scenes += [p.parent for p in (REPO / "scenes").glob("*/v*/scene.json")]
    assert len(scenes) >= 3
    for d in scenes:
        assert validate_scene_files(d) == [], d


def test_scene_optional_keys_are_the_architecture_ones_only(tmp_path):
    from namma.contracts import ContractError
    from namma.scene import update_optional
    shutil.copytree(SAMPLE, tmp_path / "s")
    p = tmp_path / "s/scene.json"
    s = update_optional(p, quality={"psnr": 31.2, "tapeErrPct": 0.8})
    assert s["version"] == 1 and s["quality"]["psnr"] == 31.2
    assert "quality" not in update_optional(p, remove=("quality",))
    with pytest.raises(ValueError, match="not an optional"):
        update_optional(p, version=2)
    with pytest.raises(ContractError):
        update_optional(p, quality={"psnr": "high"})
    assert json.loads(p.read_text())["version"] == 1
