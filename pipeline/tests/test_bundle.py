"""Synthetic ARKit zone bundle: valid as committed, tampering is caught, and the generator is deterministic."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from namma.bundle import validate_bundle
from namma.cli import main

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "shared/fixtures"
BUNDLE = FIXTURES / "arkit/synthetic-zone-1"


@pytest.fixture
def copy(tmp_path):
    dst = tmp_path / "bundle"
    shutil.copytree(BUNDLE, dst)
    return dst


def paths(problems):
    return [p.path for p in problems]


def test_committed_bundle_is_valid():
    assert validate_bundle(BUNDLE) == []


def test_bundle_contents_match_the_documented_layout():
    m = json.loads((BUNDLE / "manifest.json").read_text())
    assert m["synthetic"] is True and "synthetic" in m["device"]["model"]
    listed = {f["path"] for f in m["files"]}
    assert {"frames.jsonl", "markers.jsonl", "pois.jsonl", "mesh.ply", "capture_log.csv"} <= listed
    assert {p for p in listed if p.startswith("keyframes/")} == {f"keyframes/kf_{i:04d}.jpg" for i in range(6)}
    assert {o["path"] for o in m["omitted"]} == {"worldmap.arworldmap", "video.mov"}  # device-only, not faked
    frames = [json.loads(line) for line in (BUNDLE / "frames.jsonl").read_text().splitlines()]
    assert [f["tracking"] for f in frames].count("limited") == 1
    assert [f["segment"] for f in frames] == [0, 0, 0, 0, 0, 1]
    assert m["counts"] == {"keyframes": 6, "markerObservations": 5, "pois": 2, "segments": 2}
    conf = np.fromfile(BUNDLE / "depth/kf_0000.conf", dtype=np.uint8)
    assert set(np.unique(conf)) <= {0, 1, 2}
    depth = np.fromfile(BUNDLE / "depth/kf_0000.f32", dtype="<f4")
    assert depth.size == 256 * 192 and 0.5 < depth.min() and depth.max() < 8.0


def test_checksum_mismatch_is_caught(copy):
    p = copy / "keyframes/kf_0001.jpg"
    data = bytearray(p.read_bytes())
    data[1000] ^= 0xFF
    p.write_bytes(bytes(data))
    assert paths(validate_bundle(copy)) == ["keyframes/kf_0001.jpg"]


def test_missing_and_unlisted_files_are_caught(copy):
    (copy / "mesh.ply").unlink()
    (copy / "notes.txt").write_text("stray")
    assert sorted(paths(validate_bundle(copy))) == ["mesh.ply", "notes.txt"]


def _rewrite_manifest(copy, edit):
    m = json.loads((copy / "manifest.json").read_text())
    edit(m)
    (copy / "manifest.json").write_text(json.dumps(m))


def test_count_mismatch_is_caught(copy):
    _rewrite_manifest(copy, lambda m: m["counts"].update(pois=3))
    assert paths(validate_bundle(copy)) == ["manifest:counts.pois"]


def test_malformed_manifest_is_caught(copy):
    _rewrite_manifest(copy, lambda m: m.pop("synthetic"))
    assert paths(validate_bundle(copy)) == ["manifest:synthetic"]


def _rewrite_jsonl(copy, name, edit):
    import hashlib
    p = copy / name
    recs = [json.loads(line) for line in p.read_text().splitlines()]
    edit(recs)
    data = "".join(json.dumps(r) + "\n" for r in recs).encode()
    p.write_bytes(data)
    _rewrite_manifest(copy, lambda m: next(f for f in m["files"] if f["path"] == name).update(
        bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))


def test_poi_with_unknown_keyframe_is_caught(copy):
    _rewrite_jsonl(copy, "pois.jsonl", lambda r: r[0].update(keyframeId="kf_9999"))
    assert paths(validate_bundle(copy)) == ["pois.jsonl:1.keyframeId"]


def test_non_increasing_timestamps_are_caught(copy):
    _rewrite_jsonl(copy, "frames.jsonl", lambda r: r[3].update(t=r[2]["t"]))
    assert paths(validate_bundle(copy)) == ["frames.jsonl:kf_0003.t"]


def test_bad_frame_record_is_caught(copy):
    _rewrite_jsonl(copy, "frames.jsonl", lambda r: r[1].update(tracking="good"))
    assert paths(validate_bundle(copy)) == ["frames.jsonl:2:tracking"]


def test_bundle_check_cli(capsys):
    assert main(["bundle-check", str(BUNDLE)]) == 0
    assert "SYNTHETIC" in capsys.readouterr().out


def test_generator_is_deterministic(tmp_path):
    """Regenerating gives byte-identical data files; JPEGs decode to the same pixels (encoder-independent)."""
    subprocess.run([sys.executable, str(FIXTURES / "arkit/generate.py"), "--out", str(tmp_path)], check=True,
                   capture_output=True)
    new = tmp_path / "arkit/synthetic-zone-1"
    for p in sorted(BUNDLE.rglob("*")):
        if not p.is_file():
            continue
        q = new / p.relative_to(BUNDLE)
        if p.suffix == ".jpg":
            a = np.asarray(Image.open(p), dtype=np.int16)
            b = np.asarray(Image.open(q), dtype=np.int16)
            assert np.abs(a - b).mean() < 1.0, p.name
        elif p.name != "manifest.json":  # manifest embeds JPEG checksums; compared field by field below
            assert p.read_bytes() == q.read_bytes(), p.name
    a, b = (json.loads((d / "manifest.json").read_text()) for d in (BUNDLE, new))
    a_files = {f["path"]: f for f in a.pop("files") if not f["path"].endswith(".jpg")}
    b_files = {f["path"]: f for f in b.pop("files") if not f["path"].endswith(".jpg")}
    assert a == b and a_files == b_files
    assert (tmp_path / "reprojection/expected.json").read_text() == (FIXTURES / "reprojection/expected.json").read_text()


def _rewrite_file(copy, rel, data):
    import hashlib
    (copy / rel).write_bytes(data)
    _rewrite_manifest(copy, lambda m: next(f for f in m["files"] if f["path"] == rel).update(
        bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))


def test_confidence_values_outside_0_to_2_are_caught(copy):
    data = bytearray((copy / "depth/kf_0002.conf").read_bytes())
    data[500] = 3
    _rewrite_file(copy, "depth/kf_0002.conf", bytes(data))
    assert paths(validate_bundle(copy)) == ["frames.jsonl:kf_0002.confidence"]


def test_depth_length_must_match_declared_dimensions(copy):
    _rewrite_file(copy, "depth/kf_0003.f32", (copy / "depth/kf_0003.f32").read_bytes()[:-4])
    assert paths(validate_bundle(copy)) == ["frames.jsonl:kf_0003.depth"]
