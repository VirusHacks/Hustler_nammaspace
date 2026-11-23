"""M5-A static scene distribution: scenes/index.json contract, publish, rollback, corruption, lineage, dist checks.

Packages here are made by the real packager from the committed sample scene (M0 files). Provenance dicts are written
by the tests to exercise the release rules; none of them is a reconstruction and nothing here is ever published.
"""

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from namma.package import MAX_FILE_BYTES, PackageError, coverage, make_package, verify_package
from namma.release import (EDITOR_API, ReleaseError, ResolveError, content_hash_of, index_problems, lineage_problems,
                           load_index, package_problems, production_view, publish, resolve, rollback,
                           validate_release, write_index_atomic)

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "test/sample/scene"
FIXTURE = json.loads((REPO / "shared/fixtures/contracts/scene-index.json").read_text())
LEGACY_INDEX = {"default": "demo", "scenes": [{"name": "demo", "title": "Demo", "synthetic": True}]}

# Provenance a production release needs: a real capture, a passed gate without override, complete coverage.
GOOD = {"input": {"type": "arkit-bundle", "synthetic": False}, "qualityGate": {"status": "passed", "failed": [],
        "override": None}, "training": "trained: test", "coverage": {"complete": True, "keyframesTotal": 10,
        "keyframesUsed": 10, "excludedSegments": [], "poisRecorded": 1, "poisPublished": 1, "excludedPois": [],
        "qaGatesFailed": []}}


def provenance(**changes) -> dict:
    p = json.loads(json.dumps(GOOD))
    for k, v in changes.items():
        p[k] = v
    return p


@pytest.fixture
def staging(tmp_path):
    """Sample scene + a mobile splat, POIs and report: the artefacts a production package needs."""
    d = tmp_path / "staging"
    shutil.copytree(SAMPLE, d)
    shutil.copy2(d / "splat.ply", d / "splat-mobile.ply")
    s = json.loads((d / "scene.json").read_text())
    s["splat"]["mobileUrl"] = "splat-mobile.ply"
    s["pois"] = {"url": "pois.json"}
    (d / "scene.json").write_text(json.dumps(s))
    (d / "pois.json").write_text(json.dumps({"version": 1, "pois": [{"id": "desk", "label": "Desk",
                                                                      "position": [1.0, 0.0, 1.0]}]}))
    (d / "report.md").write_text("# test report\n")
    return d


@pytest.fixture
def site(tmp_path):
    """An index (legacy demo entry) + scenes root + legacy root with demo/scene.json."""
    legacy = tmp_path / "public_scenes"
    (legacy / "demo").mkdir(parents=True)
    (legacy / "demo/scene.json").write_text("{}")
    index = legacy / "index.json"
    index.write_text(json.dumps(LEGACY_INDEX))
    return index, tmp_path / "scenes", legacy


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file()}


# --- shared contract fixture --------------------------------------------------------------------------------------

@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda c: c["name"])
def test_index_contract_cases(case):
    assert sorted({code for code, _ in index_problems(case["index"])}) == case["problems"]


@pytest.mark.parametrize("case", FIXTURE["views"], ids=lambda c: c["name"])
def test_production_view_cases(case):
    view, dropped, err = production_view(case["index"])
    assert (view, dropped, err) == (case["production"], case["dropped"], case.get("error"))


def test_resolve_cases():
    index = next(c for c in FIXTURE["cases"] if c["name"] == "versioned")["index"]
    for r in FIXTURE["resolve"]:
        q = r["query"]
        try:
            got = resolve(index, q.get("scene"), q.get("v"))
        except ResolveError as e:
            got = {"error": e.code}
        assert got == r["expect"], q


def test_committed_index_validates_the_round_2_bedroom():
    index = load_index(REPO / "viewer/public/scenes/index.json")
    assert index["default"] == "bedroom"
    assert {s["name"] for s in index["scenes"]} == {"bedroom"}
    assert resolve(index)["path"] == "bedroom/v5/"
    assert validate_release(REPO / "viewer/public/scenes/index.json", REPO / "scenes",
                            legacy_root=REPO / "viewer/public/scenes")[0] == []


# --- publish ----------------------------------------------------------------------------------------------------------

def test_synthetic_or_overridden_packages_are_development_only_and_labelled(staging, site):
    index, root, legacy = site
    v1, info = make_package(staging, root, "campus", provenance=provenance(
        input={"synthetic": True}, qualityGate={"status": "failed", "failed": ["splatCount"],
                                                "override": {"reason": "test"}}))
    before = index.read_bytes()
    with pytest.raises(ReleaseError) as e:
        publish(index, root, "campus", 1, "production", legacy_root=legacy)
    assert "synthetic" in str(e.value) and "gate-failed" in str(e.value) and "gate-overridden" in str(e.value)
    assert index.read_bytes() == before                                # refused: index unchanged
    rec = publish(index, root, "campus", 1, "development", legacy_root=legacy)
    assert rec["channel"] == "development" and rec["labels"] == ["synthetic", "gate-failed", "gate-overridden"]
    assert rec["contentHash"] == info["contentHash"] == content_hash_of(info)
    view, dropped, err = production_view(load_index(index))
    assert dropped == ["campus"] and err is None and "campus" not in {s["name"] for s in view["scenes"]}


def test_missing_provenance_is_never_treated_as_a_real_capture(staging, site):
    index, root, legacy = site
    make_package(staging, root, "campus")                              # no provenance at all
    with pytest.raises(ReleaseError) as e:
        publish(index, root, "campus", 1, "production", legacy_root=legacy)
    assert "synthetic" in str(e.value) and "gate-unknown" in str(e.value)


def test_production_release_activates_and_keeps_previous_versions(staging, site):
    index, root, legacy = site
    make_package(staging, root, "campus", provenance=GOOD)
    rec = publish(index, root, "campus", 1, legacy_root=legacy, title="Campus")
    assert rec["channel"] == "production" and rec["labels"] == [] and rec["path"] == "campus/v1/"
    make_package(staging, root, "campus", provenance=GOOD)
    publish(index, root, "campus", 2, legacy_root=legacy)
    e = next(s for s in load_index(index)["scenes"] if s["name"] == "campus")
    assert e["active"] == 2 and [v["version"] for v in e["versions"]] == [1, 2] and e["title"] == "Campus"
    assert [h["action"] for h in e["history"]] == ["publish", "publish"]
    assert resolve(load_index(index), "campus")["path"] == "campus/v2/"
    assert resolve(load_index(index), "campus", "1")["path"] == "campus/v1/"
    with pytest.raises(ReleaseError, match="already published"):
        publish(index, root, "campus", 2, legacy_root=legacy)
    assert validate_release(index, root, legacy_root=legacy) == ([], [])


def test_partial_capture_needs_an_explicit_acknowledgement_and_stays_labelled(staging, site):
    index, root, legacy = site
    partial = {**GOOD["coverage"], "complete": False, "excludedSegments": [1], "keyframesUsed": 4, "keyframesTotal": 6}
    make_package(staging, root, "campus", provenance=provenance(coverage=partial))
    with pytest.raises(ReleaseError) as e:
        publish(index, root, "campus", 1, legacy_root=legacy)
    assert "not a complete capture" in str(e.value) and "segments [1] excluded" in str(e.value)
    assert "4 of 6 keyframes" in str(e.value)
    rec = publish(index, root, "campus", 1, accept_partial="only zone 1 needed for the demo", legacy_root=legacy)
    assert rec["labels"] == ["partial"] and rec["partialAck"] == "only zone 1 needed for the demo"
    assert rec["coverage"]["excludedSegments"] == [1] and rec["coverage"]["complete"] is False


def test_coverage_unknown_counts_as_partial(staging, site):
    index, root, legacy = site
    p = provenance()
    del p["coverage"]
    make_package(staging, root, "campus", provenance=p)
    with pytest.raises(ReleaseError, match="coverage unknown"):
        publish(index, root, "campus", 1, legacy_root=legacy)


def test_incomplete_corrupt_or_over_budget_packages_are_refused(staging, site):
    index, root, legacy = site
    v1, _ = make_package(staging, root, "campus", provenance=GOOD)
    target = v1 / "tour.json"
    target.chmod(target.stat().st_mode | stat.S_IWUSR)
    target.write_text("{}")                                            # corrupt
    (v1 / "splat-mobile.ply").chmod(0o644)
    (v1 / "splat-mobile.ply").unlink()                                 # missing required file
    v1.chmod(0o755)
    problems = package_problems(v1, "campus", 1, production=True)
    assert "tour.json: does not match build.json" in problems
    assert "splat-mobile.ply: listed in build.json but missing" in problems
    with pytest.raises(ReleaseError):
        publish(index, root, "campus", 1, legacy_root=legacy)
    assert json.loads(index.read_text()) == LEGACY_INDEX
    # budgets are re-checked from build.json at release time, not only by the packager
    b = json.loads((v1 / "build.json").read_text())
    b["files"][0]["bytes"] = MAX_FILE_BYTES
    assert any("< 100 MB" in p for p in package_problems_from(b, v1))
    b = json.loads((v1 / "build.json").read_text())
    for e in b["files"]:
        if e["path"] == "splat-mobile.ply":
            e["bytes"] = 15_000_001
    assert any("<= 15 MB" in p for p in package_problems_from(b, v1))


def package_problems_from(build: dict, version_dir: Path) -> list[str]:
    """package_problems on a copy whose build.json is replaced (sizes only)."""
    d = version_dir.parent / "budget-check" / "v1"
    if d.parent.exists():
        shutil.rmtree(d.parent)
    shutil.copytree(version_dir, d)
    (d / "build.json").chmod(0o644)
    (d / "build.json").write_text(json.dumps(build))
    return package_problems(d, "campus", 1, production=True)


def test_production_requires_mobile_splat_grid_and_pois(site, tmp_path):
    index, root, legacy = site
    plain = tmp_path / "plain"
    shutil.copytree(SAMPLE, plain)                                     # no mobile splat, no POIs, no report
    make_package(plain, root, "campus", provenance=GOOD)
    with pytest.raises(ReleaseError) as e:
        publish(index, root, "campus", 1, legacy_root=legacy)
    msg = str(e.value)
    assert "mobile splat" in msg and "scene.json pois" in msg and "report.md" in msg
    assert publish(index, root, "campus", 1, "development", legacy_root=legacy)["channel"] == "development"


def test_venue_ids_and_legacy_name_collisions(staging, site):
    index, root, legacy = site
    with pytest.raises(PackageError, match="slug"):
        make_package(staging, root, "Campus_HQ", provenance=GOOD)
    (legacy / "campus").mkdir()
    make_package(staging, root, "campus", provenance=GOOD)
    with pytest.raises(ReleaseError, match="legacy scene folder"):
        publish(index, root, "campus", 1, legacy_root=legacy)


# --- rollback ---------------------------------------------------------------------------------------------------------

def test_rollback_moves_only_the_pointer_and_never_mutates_packages(staging, site):
    index, root, legacy = site
    for n in (1, 2, 3):
        make_package(staging, root, "campus", provenance=GOOD)
        publish(index, root, "campus", n, legacy_root=legacy)
    before = snapshot(root)
    assert rollback(index, root, "campus", reason="v3 bad lighting") == 2
    assert rollback(index, root, "campus", to=1) == 1
    assert snapshot(root) == before                                    # bytes and mtimes unchanged
    e = next(s for s in load_index(index)["scenes"] if s["name"] == "campus")
    assert e["active"] == 1 and [v["version"] for v in e["versions"]] == [1, 2, 3]
    assert [(h["action"], h.get("from"), h.get("to")) for h in e["history"][-2:]] == [("rollback", 3, 2),
                                                                                       ("rollback", 2, 1)]
    assert e["history"][-2]["reason"] == "v3 bad lighting"
    with pytest.raises(ReleaseError, match="no earlier version"):
        rollback(index, root, "campus")
    with pytest.raises(ReleaseError, match="not listed"):
        rollback(index, root, "campus", to=7)
    assert rollback(index, root, "campus", to=3) == 3                  # roll forward again
    for p in (root / "campus/v2").rglob("*"):
        if p.is_file() and p.name == "tour.json":
            p.chmod(0o644)
            p.write_text("{}")
    before_index = index.read_bytes()
    with pytest.raises(ReleaseError, match="cannot roll back to v2"):
        rollback(index, root, "campus", to=2)                          # never onto a damaged package
    assert index.read_bytes() == before_index


# --- atomic index writes ---------------------------------------------------------------------------------------------

def test_index_writes_are_validated_atomic_and_locked(site):
    index, _, _ = site
    before = index.read_bytes()
    with pytest.raises(ReleaseError):
        write_index_atomic(index, {"default": "missing", "scenes": [{"name": "demo"}]})
    assert index.read_bytes() == before
    lock = index.with_name("index.json.lock")
    lock.write_text("123")
    with pytest.raises(ReleaseError, match="another release"):
        write_index_atomic(index, LEGACY_INDEX)
    lock.unlink()
    write_index_atomic(index, {**LEGACY_INDEX, "default": "demo"})
    assert not lock.exists() and not list(index.parent.glob(".index.json.*.tmp"))


# --- lineage (D-GRID G-5) --------------------------------------------------------------------------------------------

def test_grid_pinning_is_per_lineage(staging, tmp_path):
    root = tmp_path / "scenes"
    _, i1 = make_package(staging, root, "campus", provenance=GOOD)
    _, i2 = make_package(staging, root, "campus", provenance=GOOD)
    assert i1["lineage"] == {"id": "campus/L1", "parent": None, "gridPinned": False}
    assert i2["lineage"] == {"id": "campus/L1", "parent": 1, "gridPinned": True}
    s = json.loads((staging / "scene.json").read_text())
    s["grid"]["originX"] += 0.05
    (staging / "scene.json").write_text(json.dumps(s))
    with pytest.raises(PackageError) as e:
        make_package(staging, root, "campus", provenance=GOOD)       # different box in the same lineage
    assert "grid.originX" in str(e.value) and "--new-lineage" in str(e.value)
    assert not (root / "campus/v3").exists()
    _, i3 = make_package(staging, root, "campus", provenance=GOOD, new_lineage=True)
    assert i3["lineage"] == {"id": "campus/L2", "parent": None, "gridPinned": False}
    _, i4 = make_package(staging, root, "campus", provenance=GOOD)
    assert i4["lineage"] == {"id": "campus/L2", "parent": 3, "gridPinned": True}
    entry = {"name": "campus", "versions": [{"version": n, "path": f"campus/v{n}/", "lineage": lid}
                                            for n, lid in ((1, "campus/L1"), (2, "campus/L1"), (3, "campus/L2"))]}
    assert lineage_problems(root, entry) == []
    entry["versions"][2]["lineage"] = "campus/L1"                      # mislabelled: same lineage, other box
    assert any("grid.originX" in p for p in lineage_problems(root, entry))


def test_reconstruct_sh_new_lineage_turns_pinning_off():
    text = (REPO / "scripts/reconstruct.sh").read_text()
    assert '[[ $NEW_LINEAGE == 1 ]] && PINNED=""' in text and "--new-lineage" in text


# --- coverage record (M4A-1 reference-segment policy, approved until M6) ----------------------------------------------

def test_coverage_reports_excluded_frames_segments_and_pois(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "pois.jsonl").write_text('{"id": "door"}\n{"id": "desk"}\n')
    work = tmp_path / "work"
    (work / "scene").mkdir(parents=True)
    (work / "scene/pois.json").write_text(json.dumps({"version": 1, "pois": [{"id": "door"}]}))
    (work / "ingest.json").write_text(json.dumps({
        "provenance": {"bundle": str(bundle)}, "counts": {"keyframes": 6, "pois": 2},
        "qa": {"gates": [{"id": "tracking", "passed": False}, {"id": "depth", "passed": True}]},
        "selection": {"policy": "reference", "referenceSegment": 0, "used": ["kf_0000", "kf_0001"],
                      "excluded": {"kf_0004": "tracking limited",
                                   "kf_0005": "segment 1 is not registered to reference segment 0 (M6)"},
                      "segmentsUsed": [0], "unregisteredSegments": False}}))
    c = coverage(work)
    assert c["complete"] is False and c["excludedSegments"] == [1] and c["excludedPois"] == ["desk"]
    assert c["keyframesUsed"] == 2 and c["keyframesTotal"] == 6 and c["qaGatesFailed"] == ["tracking"]
    assert c["excludedKeyframes"]["kf_0004"] == "tracking limited"
    (work / "scene/pois.json").write_text(json.dumps({"version": 1, "pois": [{"id": "door"}, {"id": "desk"}]}))
    sel = json.loads((work / "ingest.json").read_text())
    sel["selection"]["excluded"] = {"kf_0004": "tracking limited"}   # limited frames alone: still complete
    (work / "ingest.json").write_text(json.dumps(sel))
    assert coverage(work)["complete"] is True
    shutil.rmtree(bundle)                                              # bundle gone: POIs unknown, never complete
    c = coverage(work)
    assert c["excludedPois"] is None and c["complete"] is False


# --- built site ---------------------------------------------------------------------------------------------------

def make_dist(tmp_path: Path, index_path: Path, root: Path, include=("campus/v1",)) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text('<script type="module" src="./assets/index-x.js"></script>')
    (dist / "assets/index-x.js").write_text("console.log(1)")
    (dist / "scenes/demo").mkdir(parents=True)
    (dist / "scenes/demo/scene.json").write_text("{}")
    view, _, _ = production_view(load_index(index_path))
    (dist / "scenes/index.json").write_text(json.dumps(view))
    for rel in include:
        shutil.copytree(root / rel, dist / "scenes" / rel)
    return dist


def test_dist_validation(staging, site, tmp_path):
    index, root, legacy = site
    make_package(staging, root, "campus", provenance=GOOD)
    publish(index, root, "campus", 1, legacy_root=legacy)
    make_package(staging, root, "campus", provenance=provenance(input={"synthetic": True}))
    publish(index, root, "campus", 2, "development", activate=False, legacy_root=legacy)
    dist = make_dist(tmp_path, index, root)
    problems, notes = validate_release(index, root, dist=dist, legacy_root=legacy)
    assert problems == [] and "not deployed in production: campus/v2" in notes
    shutil.copytree(root / "campus/v2", dist / "scenes/campus/v2")    # a development package leaks into the site
    (dist / "assets/index-x.js").write_text(f"fetch('{EDITOR_API}/save')")
    (dist / "index.html").write_text('<script src="/assets/index-x.js"></script>')
    problems, _ = validate_release(index, root, dist=dist, legacy_root=legacy)
    joined = "\n".join(problems)
    assert "campus/v2/ is deployed but not in the deployed index" in joined
    assert "development editor API" in joined and "root-absolute" in joined
    assert "differs from the expected deployed index" not in joined


def test_cli_release_cycle(staging, site):
    index, root, legacy = site
    make_package(staging, root, "campus", provenance=GOOD)
    make_package(staging, root, "campus", provenance=GOOD)
    base = ["uv", "run", "--quiet", "--project", str(REPO / "pipeline"), "namma", "release"]
    common = ["--index", str(index), "--scenes-root", str(root), "--legacy-root", str(legacy)]

    def run(*args):
        return subprocess.run(base + list(args[:1]) + common + list(args[1:]), capture_output=True, text=True)
    assert run("publish", "--venue", "campus", "--version", "1").returncode == 0
    r = run("publish", "--venue", "campus", "--version", "2")
    assert r.returncode == 0 and "-> active" in r.stdout
    r = run("rollback", "--venue", "campus")
    assert r.returncode == 0 and "v1" in r.stdout
    r = run("status")
    assert "*v1" in r.stdout and " v2" in r.stdout
    assert run("validate").returncode == 0
    r = run("publish", "--venue", "campus", "--version", "9")
    assert r.returncode == 1 and "refused (index unchanged)" in r.stdout
    assert verify_package(root / "campus/v1") == [] and os.access(root / "campus/v1/scene.json", os.R_OK)
