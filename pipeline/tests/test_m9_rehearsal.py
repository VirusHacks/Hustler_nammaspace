"""M9-A: the SYNTHETIC rehearsal stand-in splat is only ever made from labelled synthetic input."""
import json

from plyfile import PlyData

from namma.cli import main


def _dataset(tmp_path):
    d = tmp_path / "ds" / "sparse" / "0"
    d.mkdir(parents=True)
    (d / "points3D.txt").write_text("# id x y z r g b err\n1 0.5 1.0 -2.0 255 0 0 0\n2 1.5 0.2 -1.0 0 128 255 0\n")
    return tmp_path / "ds"


def test_real_capture_is_refused(tmp_path):
    ds = _dataset(tmp_path)
    for ingest in ({"synthetic": False, "provenance": {"synthetic": False}},
                   {"synthetic": True, "zones": [{"provenance": {"synthetic": True}}, {"provenance": {"synthetic": False}}]},
                   {"provenance": {"synthetic": True}}):
        (tmp_path / "ingest.json").write_text(json.dumps(ingest))
        assert main(["rehearsal-splat", str(ds), str(tmp_path / "out"), "--ingest", str(tmp_path / "ingest.json")]) == 2
        assert not (tmp_path / "out" / "raw.ply").exists()


def test_synthetic_input_gives_one_point_gaussian_per_lidar_point(tmp_path):
    ds = _dataset(tmp_path)
    (tmp_path / "ingest.json").write_text(json.dumps({"synthetic": True, "zones": [{"provenance": {"synthetic": True}}]}))
    assert main(["rehearsal-splat", str(ds), str(tmp_path / "out"), "--ingest", str(tmp_path / "ingest.json")]) == 0
    v = PlyData.read(str(tmp_path / "out" / "raw.ply"))["vertex"]
    assert len(v) == 2 and abs(v["x"][0] - 0.5) < 1e-6 and v["f_dc_0"][0] > 0 > v["f_dc_0"][1]


def test_the_quality_gate_fails_a_stand_in_even_after_it_is_copied(tmp_path):
    import importlib.util
    import shutil
    from pathlib import Path
    repo = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("gsplat_job_m9", repo / "scripts/train/gsplat_job.py")
    G = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(G)
    from namma import rehearsal
    assert rehearsal.STAND_IN_COMMENT == G.STAND_IN_COMMENT
    ds = _dataset(tmp_path)
    (tmp_path / "ingest.json").write_text(json.dumps({"synthetic": True, "zones": [{"provenance": {"synthetic": True}}]}))
    assert main(["rehearsal-splat", str(ds), str(tmp_path / "train"), "--ingest", str(tmp_path / "ingest.json")]) == 0
    (tmp_path / "final").mkdir()
    shutil.copy2(tmp_path / "train" / "raw.ply", tmp_path / "final" / "raw.ply")   # final_train reuse
    for d in ("train", "final"):
        res = G.quality_gate(tmp_path / d, gate={"minSplats": 1})
        assert res["status"] == "failed" and "trainedModel" in res["failed"]
    # an ordinary PLY of the same size is unaffected: the existing gate semantics are unchanged
    v = PlyData.read(str(tmp_path / "train" / "raw.ply"))
    PlyData(v.elements, text=False).write(str(tmp_path / "final" / "raw.ply"))
    assert G.quality_gate(tmp_path / "final", gate={"minSplats": 1})["status"] == "passed"
