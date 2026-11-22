import numpy as np

from namma.clean import clean_mask


def test_clean_mask_drops_noise():
    xyz = np.array([[0, 1, 0], [0, 1, 0], [20, 1, 0], [0, -1, 0], [0, 1, 0.]])
    op = np.array([0.9, 0.01, 0.9, 0.9, 0.9])
    sc = np.array([0.02, 0.02, 0.02, 0.02, 3.0])
    cam_xz = np.array([[0, 0], [1, 1.]])
    assert clean_mask(xyz, op, sc, cam_xz).tolist() == [True, False, False, False, False]


def test_clean_margin_keeps_far_walls_when_widened():
    xyz = np.array([[0, 1, 0], [6, 1, 0.]])  # a wall 6 m from a straight capture path
    op, sc, cam_xz = np.full(2, 0.9), np.full(2, 0.02), np.array([[0, 0], [1, 0.]])
    assert clean_mask(xyz, op, sc, cam_xz).tolist() == [True, False]
    assert clean_mask(xyz, op, sc, cam_xz, margin=10).tolist() == [True, True]


def test_clean_cli_accepts_margin():
    from namma.cli import build_parser
    args = build_parser().parse_args(["clean", "--ply", "a", "--scene", "b", "--images", "c", "--out", "d", "--margin", "10"])
    assert args.margin == 10.0


# --- Phase 2 filters -------------------------------------------------------------------------------------------
import json  # noqa: E402

from namma.clean import bounds, clean_filters, floater_mask, needle_mask  # noqa: E402
from namma.cli import main  # noqa: E402
from namma.ply_io import read_splats, write_splats  # noqa: E402
from tests.synthetic import colmap_run  # noqa: E402


def test_needles_go_flat_discs_and_small_slivers_stay():
    scales = np.array([[0.30, 0.010, 0.005],   # needle: long, thin both ways
                       [0.30, 0.250, 0.001],   # flat disc on a wall: two long axes
                       [0.10, 0.004, 0.003],   # thin but short (an edge detail)
                       [0.40, 0.030, 0.020]])  # elongated but not 20:1
    assert needle_mask(scales).tolist() == [True, False, False, False]
    assert not needle_mask(scales, ratio=0).any()


def leg_table_and_floaters():
    leg = np.c_[np.full(40, 1.0), np.linspace(0.0, 0.6, 40), np.full(40, 1.0)]       # chair leg, 1.5 cm apart
    edge = np.c_[np.linspace(1.5, 2.5, 60), np.full(60, 0.75), np.full(60, 2.0)]      # table edge
    lonely = np.array([[2.0, 1.2, 1.0], [3.0, 1.6, 1.5], [1.5, 0.5, 2.5]])           # floaters in the air
    far = np.array([[9.0, 1.2, 9.0]])                                                # lonely, but not over the walk
    return np.vstack([leg, edge, lonely, far]), len(leg) + len(edge)


def test_floaters_go_chair_legs_and_table_edges_stay():
    xyz, n_real = leg_table_and_floaters()
    gone = floater_mask(xyz, np.ones(len(xyz), bool), walked_lo=np.array([0, 0]), walked_hi=np.array([4, 3]))
    assert not gone[:n_real].any()
    assert gone[n_real:n_real + 3].all() and not gone[-1]
    assert not floater_mask(xyz, np.ones(len(xyz), bool), np.array([0, 0]), np.array([4, 3]), min_neighbours=0).any()


def test_auto_bounds_keep_walls_far_from_a_short_path():
    """IMPROVEMENTS C4: a 1 m camera path in an 8 m hall lost 64 % of its splats to the fixed 3 m margin."""
    cam_xz = np.array([[0, 0], [1, 0.]])
    hall = np.c_[np.linspace(-1, 8, 500), np.full(500, 1.0), np.linspace(-2, 2, 500)]  # what COLMAP saw
    far_wall = np.array([[7.8, 1.0, 0.0]])
    auto, fixed = bounds(cam_xz, hall, "auto"), bounds(cam_xz, hall, 3)
    assert auto["hi"][0] >= 7.8 > fixed["hi"][0]
    assert fixed["mode"] == "camera box ± 3 m" and bounds(cam_xz, None, "auto")["hi"][0] == 4.0
    removed = clean_filters(far_wall, np.full(1, 0.9), np.full((1, 3), 0.02), cam_xz, auto)
    assert not any(m.any() for m in removed.values())


def test_bounds_off_keeps_window_views_and_floor_reflections():
    """Splats model a view through a window as geometry far outside the room, a glossy floor's reflection as
    geometry under it. 'off' keeps both; the other filters still run."""
    cam_xz = np.array([[0, 0], [1, 1.]])
    xyz = np.array([[0.5, 1, 0.5], [40, 2, 0.5], [0.5, -1.2, 0.5], [0.5, 1, 0.5]])
    op, scales = np.array([0.9, 0.9, 0.9, 0.01]), np.full((4, 3), 0.02)
    box = bounds(cam_xz, None, "off")
    removed = clean_filters(xyz, op, scales, cam_xz, box)
    assert box["mode"].startswith("off") and not removed["bounds"].any()
    assert removed["opacity"].tolist() == [False, False, False, True]
    assert clean_filters(xyz, op, scales, cam_xz, bounds(cam_xz, None, 3))["bounds"].tolist() == [False, True, True, False]


def test_each_splat_is_counted_once_by_the_first_filter():
    xyz = np.array([[0, 1, 0], [50, 1, 0], [0.5, 1, 0]])
    scales = np.array([[0.3, 0.01, 0.01]] * 3)  # all needles
    op = np.array([0.01, 0.9, 0.9])
    removed = clean_filters(xyz, op, scales, np.array([[0, 0], [1, 1.]]), bounds(np.array([[0, 0], [1, 1.]]), None, 3))
    assert [int(m.sum()) for m in removed.values()] == [1, 1, 0, 1, 0]


def test_clean_cli_counts_writes_removed_ply_and_overlay(tmp_path):
    run = colmap_run(tmp_path)
    scene = tmp_path / "scene.json"
    assert main(["align", "--images", str(run["images"]), "--ply", str(run["ply"]), "--scene", str(scene),
                 "--cam-height", "1.4"]) == 0
    s = read_splats(run["ply"])  # add 2 needles and 3 floaters (model units: 0.5 per metre, -Y up)
    extra = s.vertex[:5].copy()
    extra["x"], extra["y"], extra["z"] = np.array([[1.2, -0.6, -1.0], [1.5, -0.6, -1.2], [1.0, -0.7, -1.5],
                                                   [1.8, -0.8, -1.3], [1.3, -0.5, -0.8]]).T.astype(np.float32)
    extra["scale_0"][:2] = np.log(0.3)  # 0.6 m long, 2.4 cm wide: 25:1
    s.vertex = np.concatenate([s.vertex, extra])
    write_splats(tmp_path / "noisy.ply", s)
    out = {k: tmp_path / f"{k}" for k in ("clean.ply", "clean.json", "removed.ply", "filters.png", "visual.ply")}
    assert main(["clean", "--ply", str(tmp_path / "noisy.ply"), "--scene", str(scene), "--images", str(run["images"]),
                 "--points3d", str(run["points3d"]), "--out", str(out["clean.ply"]), "--stats", str(out["clean.json"]),
                 "--removed", str(out["removed.ply"]), "--overlay", str(out["filters.png"]),
                 "--visual-out", str(out["visual.ply"])]) == 0
    st = json.loads(out["clean.json"].read_text())
    assert st["removed"]["needles"] == 2 and st["removed"]["floaters"] == 3 and st["raw"] == len(s)
    assert len(read_splats(out["removed.ply"])) == st["raw"] - st["final"] == len(s) - len(read_splats(out["clean.ply"]))
    assert out["filters.png"].stat().st_size > 0
    assert st["visual"] == len(read_splats(out["visual.ply"])) >= st["final"]  # the viewer's copy skips only bounds


def test_plain_surfaces_made_of_few_big_splats_are_not_floaters():
    g = np.mgrid[1.5:2.4:0.15, 1.0:1.9:0.15].reshape(2, -1).T  # a plain table top: 36 splats of σ 8 cm, 15 cm apart
    table = np.c_[g[:, 0], np.full(len(g), 0.75), g[:, 1]]
    lonely = np.array([[3.0, 1.2, 1.0]])
    xyz = np.vstack([table, lonely])
    sizes = np.r_[np.full(len(table), 0.08), 0.08]
    gone = floater_mask(xyz, np.ones(len(xyz), bool), np.array([0, 0]), np.array([4, 3]), max_scale_m=sizes)
    assert not gone[:-1].any() and gone[-1]
    assert floater_mask(xyz, np.ones(len(xyz), bool), np.array([0, 0]), np.array([4, 3]))[:-1].all()  # fixed 10 cm would eat it
