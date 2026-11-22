import numpy as np
import pytest

from namma.align import FloorError, compute_alignment, reference_height
from namma.capture import overhead_names
from namma.colmap_io import CameraPose, read_images_txt
from namma.ply_io import read_splats
from tests.synthetic import TO_COLMAP, colmap_run, to_colmap

# 100 handheld chest-height cameras (1.4 m ± 10 cm) plus 50 Loop C cameras held up at 1.95-2.15 m: a third overhead
OVERHEAD = list(np.linspace(1.95, 2.15, 50))


def align(tmp_path, overhead=frozenset(), extra=OVERHEAD):
    run = colmap_run(tmp_path, extra_heights=extra, jitter=0.1)
    s = read_splats(run["ply"])
    poses = read_images_txt(run["images"])
    marked = overhead_names(run["frames"]) if overhead == "marked" else frozenset()
    return compute_alignment(poses, s.xyz, s.opacity, cam_height_m=1.4, overhead=marked), poses


def naive_scale(poses):
    """The old rule: CAM_HEIGHT ÷ median height of every camera above the (known) floor."""
    heights = -np.array([p.center[1] for p in poses])  # COLMAP-like -Y up, floor at 0
    return 1.4 / np.median(heights)


def test_reference_height_ignores_a_second_cluster():
    h = np.r_[np.full(100, 1.4) + np.linspace(-0.1, 0.1, 100), OVERHEAD]
    ref, kept = reference_height(h, np.ones(len(h), bool))
    assert ref == pytest.approx(1.4, abs=0.01) and kept.sum() == 100


def test_overhead_frames_would_skew_the_old_median(tmp_path):
    _, poses = align(tmp_path)
    assert naive_scale(poses) / 2.0 < 0.97  # the old median sat ~3.5% high: the bug this phase fixes


def test_marked_loop_c_frames_do_not_shift_the_scale(tmp_path):
    a, _ = align(tmp_path, overhead="marked")
    assert a.scale == pytest.approx(2.0, rel=0.01)
    assert a.stats["overheadMarked"] == 50 and a.stats["camerasForHeight"] == a.stats["cameras"] - 50


def test_unmarked_loop_c_frames_are_dropped_as_height_outliers(tmp_path):
    a, _ = align(tmp_path)
    assert a.scale == pytest.approx(2.0, rel=0.01)
    assert a.stats["heightOutliersDropped"] == 50 and a.stats["floorCheck"] == "ok"


def table_top_world():
    """Cameras over a 4×3 m room whose floor was barely filmed; a dense 1 m² table top at 0.75 m."""
    rng = np.random.default_rng(7)
    sparse_floor = np.c_[rng.uniform(0, 4, 40), np.zeros(40), rng.uniform(0, 3, 40)]
    t = np.mgrid[1.5:2.5:0.02, 1:2:0.02].reshape(2, -1).T
    table = np.c_[t[:, 0], np.full(len(t), 0.75), t[:, 1]]
    xyz = to_colmap(np.vstack([sparse_floor, table]))
    poses = [CameraPose(f"{i:03d}.jpg", to_colmap(np.array([[x, 1.4, z]]))[0], TO_COLMAP @ [0, 1.0, 0],
                        TO_COLMAP @ [0, 0, -1.0]) for i, (x, z) in enumerate([(0.5, 0.5), (3.5, 0.5), (3.5, 2.5), (0.5, 2.5)] * 5)]
    return poses, xyz


def test_floor_check_stops_on_a_table_top():
    poses, xyz = table_top_world()
    with pytest.raises(FloorError, match="covers only"):
        compute_alignment(poses, xyz, np.full(len(xyz), 0.9), cam_height_m=1.4)
    a = compute_alignment(poses, xyz, np.full(len(xyz), 0.9), cam_height_m=1.4, check_floor=False)
    assert a.stats["floorCheck"].startswith("skipped")
