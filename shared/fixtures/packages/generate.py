"""Tiny scene-package fixture made by the real packager (M5-A): a cross-language check that the app's ZIP reader,
verifier and POI merge accept exactly what pipeline/namma/package.py writes. SYNTHETIC TEST DATA: the "splat" files
are a few bytes of text, nothing here is a reconstruction, and the package is labelled synthetic in its provenance.

    uv run --project pipeline python shared/fixtures/packages/generate.py

Writes tiny-room/v1/ (folder) and scene-tiny-room-v1.zip next to this file. Deterministic (fixed zip times).
"""
import json
import shutil
import tempfile
from pathlib import Path

from namma.package import make_package

HERE = Path(__file__).resolve().parent

SCENE = {"version": 1, "units": "meters", "name": "tiny-room",
         "splat": {"url": "splat.spz", "mobileUrl": "splat-mobile.spz",
                   "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]},
         "spawn": {"x": 0.0, "z": 0.0, "yaw": 0.0}, "pois": {"url": "pois.json"}}
POIS = {"version": 1, "pois": [
    {"id": "front-desk", "label": "Front desk", "position": [1.0, 1.0, -2.0], "category": "desk", "source": "capture"},
    {"id": "old-sign", "label": "Old sign", "position": [0.0, 1.5, -1.0], "source": "capture"}]}
MANUAL = {"version": 1, "pois": [{"id": "old-sign", "deleted": True},
                                 {"id": "exit-door", "label": "Exit door", "position": [2.0, 1.0, 0.5], "source": "manual"}]}
PROVENANCE = {"input": {"type": "synthetic-test-fixture", "synthetic": True},
              "note": "shared/fixtures/packages: SYNTHETIC test package for the app's ZIP import and verification tests"}


def main():
    for p in (HERE / "tiny-room", HERE / "scene-tiny-room-v1.zip"):
        if p.is_dir():
            for f in p.rglob("*"):
                f.chmod(0o644) if f.is_file() else f.chmod(0o755)
            shutil.rmtree(p)
        elif p.exists():
            p.chmod(0o644)
            p.unlink()
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp) / "staging"
        staging.mkdir()
        (staging / "scene.json").write_text(json.dumps(SCENE, indent=1))
        (staging / "splat.spz").write_bytes(b"SYNTHETIC desktop splat placeholder (not a reconstruction)\n")
        (staging / "splat-mobile.spz").write_bytes(b"SYNTHETIC mobile splat placeholder\n")
        (staging / "pois.json").write_text(json.dumps(POIS, indent=1))
        (staging / "pois.manual.json").write_text(json.dumps(MANUAL, indent=1))
        (staging / "views").mkdir()
        (staging / "views" / "note.txt").write_text("nested file: checks sub-folders in the archive\n")
        root = Path(tmp) / "scenes"
        dst, info = make_package(staging, root, "tiny-room", provenance=PROVENANCE)
        shutil.copytree(dst, HERE / "tiny-room" / "v1")
        shutil.copy2(root / "scene-tiny-room-v1.zip", HERE / "scene-tiny-room-v1.zip")
    print(f"tiny-room v1: content {info['contentHash']}, {len(info['files'])} files")


if __name__ == "__main__":
    main()
