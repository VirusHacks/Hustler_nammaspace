import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("pipeline_entry", REPO / "pipeline.py")
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)


def command(*argv):
    return entry.build_command(entry.build_parser().parse_args(list(argv)))


def test_video_and_out_map_to_the_script(tmp_path):
    cmd, env = command("--video", "data/home/video.mov", "--out", str(tmp_path / "home"), "--from", "verify",
                       "--scale-correct", "yes", "--cam-height", "1.35")
    assert cmd[-2:] == [str((Path.cwd() / "data/home/video.mov").resolve()), "home"]
    assert cmd[1].endswith("scripts/reconstruct.sh")
    assert env == {"OUT": str(tmp_path / "home"), "FROM": "verify", "SCALE_CORRECT": "1", "CAM_HEIGHT": "1.35"}


def test_dataset_runs_without_video():
    cmd, env = command("--dataset", "colmap", "--name", "test")
    assert cmd[-2:] == ["-", "test"] and env["DATASET"].endswith("colmap")


def test_needs_exactly_one_input():
    with pytest.raises(SystemExit, match="exactly one"):
        command("--out", "x")


def test_steps_match_the_script():
    script = (REPO / "scripts/reconstruct.sh").read_text()
    assert f'ALL_STEPS="{" ".join(entry.STEPS)}"' in script


def test_help_and_check_run_with_plain_python():
    out = subprocess.run([sys.executable, str(REPO / "pipeline.py"), "--help"], capture_output=True, text=True)
    assert out.returncode == 0 and "--video" in out.stdout
    assert command("--check")[0][-1] == "--check"


def test_frame_sampling_options_for_short_clips():
    _, env = command("--video", "v.mp4", "--name", "sample", "--frame-fps", "10", "--frame-group", "2")
    assert env["FRAME_FPS"] == "10" and env["FRAME_GROUP"] == "2"
