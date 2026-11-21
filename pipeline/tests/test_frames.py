import shutil
import subprocess

import numpy as np
import pytest
import scipy.ndimage

from namma.frames import extract_frames, frame_manifest, select_sharpest, sharpness


def test_select_sharpest_picks_max_per_group():
    assert select_sharpest([1, 5, 2, 9, 3, 4, 7], group=3) == [1, 3, 6]


def test_blur_scores_lower():
    rng = np.random.default_rng(0)
    img = (rng.random((128, 128)) > 0.5).astype(float)
    assert sharpness(img) > sharpness(scipy.ndimage.gaussian_filter(img, 3))


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg missing")
def test_extract_frames_count(tmp_path):
    v = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=duration=2:size=320x240:rate=30", str(v)], check=True)
    assert extract_frames(v, tmp_path / "out", extract_fps=6, group=3, width=160) == 4
    assert sorted(p.name for p in (tmp_path / "out").iterdir())[0] == "frame_00001.jpg"


def test_manifest_marks_overhead_frames_by_video_time():
    m = frame_manifest([1, 3, 7, 11], extract_fps=6, group=3, overhead_segments=[[1.0, 1.5]])
    assert m["frames"]["frame_00003.jpg"] == {"t": 1.167, "overhead": True}
    assert [f["overhead"] for f in m["frames"].values()] == [False, False, True, False]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg missing")
def test_extract_frames_writes_manifest(tmp_path):
    import json
    v = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=duration=2:size=320x240:rate=30", str(v)], check=True)
    extract_frames(v, tmp_path / "out", extract_fps=6, group=3, width=160, overhead_segments=[[1.0, 2.0]],
                   manifest=tmp_path / "frames.json")
    frames = json.loads((tmp_path / "frames.json").read_text())["frames"]
    assert sorted(frames) == sorted(p.name for p in (tmp_path / "out").iterdir())
    assert any(f["overhead"] for f in frames.values()) and not all(f["overhead"] for f in frames.values())
