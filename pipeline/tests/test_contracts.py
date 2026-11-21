"""Shared contracts: schemas are valid, the shared cases agree, and every committed scene still validates."""

import json
from pathlib import Path

import jsonschema
import pytest

from namma.cli import main
from namma.contracts import (CONTRACTS, NAV_DEFAULTS, ContractError, check, decode_height, nav_params, schema,
                             validate, validate_scene_files)

REPO = Path(__file__).resolve().parents[2]
CASES = json.loads((REPO / "shared/fixtures/contracts/cases.json").read_text())["cases"]
SCENE_DIRS = sorted({p.parent for p in (REPO / "viewer/public/scenes").glob("*/scene.json")} |
                    {REPO / "test/sample/scene"})


@pytest.mark.parametrize("contract", sorted(CONTRACTS))
def test_schema_files_are_valid_json_schema(contract):
    s = schema(contract)
    jsonschema.validators.validator_for(s).check_schema(s)
    assert s["$schema"].endswith("2020-12/schema")


def test_every_contract_has_cases():
    assert {c["contract"] for c in CASES} == set(CONTRACTS)


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c['contract']}: {c['name']}")
def test_shared_contract_case(case):
    problems = validate(case["contract"], case["doc"])
    if case["valid"]:
        assert problems == []
    else:
        assert problems, "expected a problem"
        assert any(p.path.startswith(case["error"]) for p in problems), [str(p) for p in problems]


@pytest.mark.parametrize("scene_dir", SCENE_DIRS, ids=lambda d: str(d.relative_to(REPO)))
def test_committed_scenes_stay_valid(scene_dir):
    """Backward compatibility: every existing scene (Round 1 shape, no new keys) passes the version-1 contract."""
    scene = json.loads((scene_dir / "scene.json").read_text())
    assert scene["version"] == 1
    assert validate_scene_files(scene_dir) == []
    assert scene["grid"]["cellSize"] == 0.05  # existing scenes use 5 cm cells


def test_scene_files_check_catches_a_wrong_size_height_png(tmp_path):
    from PIL import Image
    src = REPO / "viewer/public/scenes/demo"
    scene = json.loads((src / "scene.json").read_text())
    for key in ("pois", "edits"):  # only grid.png is copied into tmp_path: test the height key alone
        scene.pop(key, None)
    Image.open(src / "grid.png").save(tmp_path / "grid.png")
    Image.new("L", (10, 10)).save(tmp_path / "height.png")
    scene["height"] = {"url": "height.png", "origin": 0.0, "step": 0.02}
    problems = validate_scene_files(tmp_path, scene)
    assert [p.path for p in problems] == ["height.url"] and "10x10" in problems[0].message


def test_scene_files_check_validates_pointed_json(tmp_path):
    src = REPO / "viewer/public/scenes/demo"
    scene = json.loads((src / "scene.json").read_text())
    scene.pop("edits", None)  # only grid.png and pois.json exist in tmp_path
    from PIL import Image
    Image.open(src / "grid.png").save(tmp_path / "grid.png")
    scene["pois"] = {"url": "pois.json"}
    (tmp_path / "pois.json").write_text(json.dumps({"version": 1, "pois": [{"id": "a", "label": "A", "position": [0, 0]}]}))
    assert [p.path for p in validate_scene_files(tmp_path, scene)] == ["pois:pois[0].position"]


def test_nan_is_rejected():
    assert validate("scene", {**json.loads((REPO / "test/sample/scene/scene.json").read_text()),
                              "eyeHeight": float("nan")})[0].path == "eyeHeight"


def test_check_raises_with_all_problems():
    with pytest.raises(ContractError, match="spawn"):
        check("scene", {"version": 1, "splat": {"url": "a", "matrix": [0] * 16}})


def test_nav_defaults_match_the_architecture():
    assert NAV_DEFAULTS == {"agentRadius": 0.25, "clearance": 0.30, "maxRise": 0.18, "riseWindow": 0.30}
    assert nav_params({"nav": {"clearance": 0.4}}) == {**NAV_DEFAULTS, "clearance": 0.4}
    assert nav_params({}) == NAV_DEFAULTS


def test_decode_height():
    meta = {"origin": -0.4, "step": 0.02}
    assert decode_height(0, meta) == -0.4
    assert decode_height(28, meta) == pytest.approx(0.16)
    assert decode_height(255, meta) == pytest.approx(4.7)
    for bad in (-1, 256, 1.5):
        with pytest.raises(ValueError):
            decode_height(bad, meta)


def test_contract_check_cli(tmp_path, capsys):
    assert main(["contract-check", "scene-dir", str(REPO / "viewer/public/scenes/demo")]) == 0
    bad = tmp_path / "edits.json"
    bad.write_text(json.dumps({"version": 1, "blockers": [{"rect": [1, 0, 0, 1]}]}))
    assert main(["contract-check", "edits", str(bad)]) == 1
    assert "blockers[0].rect" in capsys.readouterr().out


# --- M0.1: POI merge precedence and pinned grid bounds (docs/decisions/M0-CONTRACTS.md) --------------------------

from namma.contracts import grid_bounds_problems  # noqa: E402

MERGE = json.loads((REPO / "shared/fixtures/contracts/poi-merge.json").read_text())["scenarios"]
LINEAGE = json.loads((REPO / "shared/fixtures/contracts/grid-lineage.json").read_text())["cases"]


def reference_merge(generated: dict, manual: dict):
    """Independent statement of D-POI merge precedence, used only to check the fixture (pois.py is M4)."""
    errors = [f"generated:{p.path}" for p in validate("pois", generated)] + \
             [f"manual:{p.path}" for p in validate("pois-manual", manual)]
    if errors:
        return None, errors
    out = {p["id"]: dict(p) for p in generated["pois"]}
    order = [p["id"] for p in generated["pois"]]
    for i, m in enumerate(manual["pois"]):
        pid = m["id"]
        if m.get("deleted"):
            out.pop(pid, None)
            continue
        fields = {k: v for k, v in m.items() if k not in ("id", "deleted")}
        if pid in out:
            out[pid].update(fields)
        else:
            for need in ("label", "position"):
                if need not in m:
                    return None, [f"manual:pois[{i}].{need}"]
            out[pid] = {"id": pid, **fields}
            order.append(pid)
    return {"version": 1, "pois": [out[p] for p in order if p in out]}, []


@pytest.mark.parametrize("sc", MERGE, ids=lambda s: s["name"])
def test_poi_merge_fixture(sc):
    merged, errors = reference_merge(sc["generated"], sc["manual"])
    exp = sc["expected"]
    if exp["valid"]:
        assert errors == [] and merged == exp["merged"]
        assert validate("pois", merged) == []
    else:
        assert merged is None and any(e.startswith(exp["error"]) for e in errors), errors


def test_poi_merge_fixture_covers_the_approved_rules():
    names = {s["name"] for s in MERGE}
    assert {"override-fields", "delete", "delete-survives-rebuild", "add", "stable-ids-across-rebuild",
            "duplicate-manual-id", "duplicate-generated-id", "invalid-manual-record", "add-incomplete"} <= names


@pytest.mark.parametrize("case", LINEAGE, ids=lambda c: c["name"])
def test_grid_lineage(case):
    problems = grid_bounds_problems(case["previous"], case["current"])
    assert [p.path for p in problems] == case["errors"]
    assert (not problems) == case["compatible"]


def test_committed_scene_height_and_grid_bounds_are_self_consistent():
    for d in SCENE_DIRS:
        grid = json.loads((d / "scene.json").read_text())["grid"]
        assert grid_bounds_problems(grid, dict(grid)) == []
