import numpy as np

from namma.cli import main
from namma.grid import Grid
from namma.ply_io import make_splats, write_splats
from namma.report import floor_holes, parse_timings, ply_vertex_count, render_coverage


def ring():
    free = np.ones((7, 7), bool)
    free[3, 3] = False
    return free


def test_parse_timings_last_run_wins():
    assert parse_timings("a 1\nb 2\na 5\n") == {"a": 5, "b": 2}


def test_unexplained_floor_hole_is_found():
    assert floor_holes(ring(), np.zeros((7, 7), bool))[3, 3]


def test_furniture_is_not_a_hole():
    obstacle = np.zeros((7, 7), bool)
    obstacle[3, 3] = True
    assert floor_holes(ring(), obstacle).sum() == 0


def test_coverage_colours():
    g = Grid(free=ring(), origin_x=0.0, origin_z=0.0, cell=0.05)
    holes = floor_holes(g.free, np.zeros((7, 7), bool))
    im = render_coverage(g, np.zeros((7, 7), bool), holes, np.empty((0, 2)))
    assert im.size == (7, 7)
    assert im.getpixel((3, 3)) == (229, 72, 77)   # red hole
    assert im.getpixel((0, 0)) == (255, 255, 255)  # walkable


def test_ply_vertex_count_reads_only_the_header(tmp_path):
    write_splats(tmp_path / "s.ply", make_splats(np.zeros((42, 3)), np.zeros((42, 3))))
    assert ply_vertex_count(tmp_path / "s.ply") == 42


def test_report_cli_summarises_a_run(tmp_path):
    scene_dir, work = tmp_path / "scene", tmp_path / "work"
    main(["demo-scene", str(scene_dir)])
    (work / "images").mkdir(parents=True)
    for i in range(3):
        (work / "images" / f"frame_{i:05d}.jpg").write_bytes(b"x")
    (work / "timings.txt").write_text("frames 3\ntrain 60\n")
    s = make_splats(np.zeros((10, 3)), np.zeros((10, 3)))
    write_splats(work / "raw.ply", s)
    write_splats(work / "clean.ply", s, mask=np.arange(10) < 7)
    assert main(["report", "--work", str(work), "--scene-dir", str(scene_dir), "--out", str(work / "report.md")]) == 0
    text = (work / "report.md").read_text()
    for needle in ("Registered", "Gaussians", "10 → 7", "Walkable", "train"):
        assert needle in text
    assert (scene_dir / "coverage.png").exists()


def test_layout_obstacles_cover_walls_and_rotated_objects():
    from namma.report import layout_obstacles
    g = Grid(free=np.ones((40, 40), bool), origin_x=0.0, origin_z=0.0, cell=0.05)
    layout = {"walls": [{"rect": [0.0, 0.0, 2.0, 0.1]}],
              "objects": [{"center": [1.0, 1.0], "size": [0.8, 0.2], "yaw": np.pi / 2}]}  # long axis along z
    m = layout_obstacles(g, layout)
    assert m[g.cell_of(1.0, 0.05)] and not m[g.cell_of(1.0, 0.5)]
    assert m[g.cell_of(1.0, 1.35)] and not m[g.cell_of(1.35, 1.0)]


def test_cleanup_section_counts_each_filter(tmp_path):
    import json

    from namma.report import cleanup_section
    (tmp_path / "clean.json").write_text(json.dumps({
        "raw": 1000, "final": 700, "bounds": {"mode": "auto (camera path + COLMAP points)"},
        "removed": {"opacity": 100, "bounds": 150, "oversized": 0, "needles": 30, "floaters": 20}}))
    text = "\n".join(cleanup_section(tmp_path))
    assert "| needles (long thin streaks) | 30 | 3.0% | 720 |" in text and "**700**" in text
    assert "outside the bounds" not in text  # 15 % is fine; > 30 % warns


def test_grid_section_flags_gaps(tmp_path):
    import json

    from namma.report import grid_section
    (tmp_path / "grid.json").write_text(json.dumps({
        "cellSize": 0.05, "walkableM2": 42.0, "areas": 1, "islandsRemoved": 2, "islandsRemovedM2": 0.4,
        "outOfReachM2": 1.2, "blockers": 1, "blockedCells": 30,
        "gaps": {"farFromCamerasM2": 3.5, "narrowNecksM2": 0.2, "narrowNecks": 1, "farThresholdM": 3.0,
                 "neckWidthM": 0.6}}))
    text = "\n".join(grid_section(tmp_path))
    assert "| Stray islands removed | 2 (0.4 m²) |" in text and "3.5 m²" in text and "Fixing the walkable map" in text
