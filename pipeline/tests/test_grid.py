import json

import numpy as np
from PIL import Image

from namma.cli import main
from namma.grid import build_grid, grid_meta, save_grid_png


def room():
    """4x3 m room, walls 2.5 m high, a table top at 0.75 m over x∈[1.5,2.5], z∈[1,2]."""
    f = np.mgrid[0:4:0.025, 0:3:0.025].reshape(2, -1).T
    floor = np.c_[f[:, 0], np.zeros(len(f)), f[:, 1]]
    ys = np.arange(0, 2.5, 0.05)
    walls = [np.c_[np.full(ys.size * 60, x), np.repeat(ys, 60), np.tile(np.linspace(0, 3, 60), ys.size)]
             for x in (0, 4)]
    walls += [np.c_[np.tile(np.linspace(0, 4, 80), ys.size), np.repeat(ys, 80), np.full(ys.size * 80, z)]
              for z in (0, 3)]
    t = np.mgrid[1.5:2.5:0.025, 1:2:0.025].reshape(2, -1).T
    table = np.c_[t[:, 0], np.full(len(t), 0.75), t[:, 1]]
    return np.vstack([floor, *walls, table])


def test_room_walkability():
    xyz = room()
    g = build_grid(xyz, np.full(len(xyz), 0.9), seeds_xz=np.array([[0.5, 0.5], [3.5, 2.5]]))
    assert g.is_free(0.5, 0.5) and g.is_free(3.5, 2.5) and g.is_free(1.0, 1.5)
    assert not g.is_free(2.0, 1.5)    # table
    assert not g.is_free(0.0, 1.5)    # wall
    assert not g.is_free(-5.0, -5.0)  # out of bounds


def test_unreachable_floor_is_blocked():
    patch = np.mgrid[10:11:0.025, 0:1:0.025].reshape(2, -1).T
    island = np.c_[patch[:, 0], np.zeros(len(patch)), patch[:, 1]]
    xyz = np.vstack([room(), island])
    g = build_grid(xyz, np.full(len(xyz), 0.9), seeds_xz=np.array([[0.5, 0.5]]))
    assert not g.is_free(10.5, 0.5)


def test_seed_overrides_floaters():
    xyz = np.vstack([room(), [[0.5, 1.0, 0.5]] * 10])  # floater cluster on the walked path
    g = build_grid(xyz, np.full(len(xyz), 0.9), seeds_xz=np.array([[0.5, 0.5]]))
    assert g.is_free(0.5, 0.5)


def test_png_roundtrip(tmp_path):
    g = build_grid(room(), np.full(len(room()), 0.9), seeds_xz=np.array([[0.5, 0.5]]))
    save_grid_png(g, tmp_path / "g.png")
    im = Image.open(tmp_path / "g.png")
    assert im.mode == "L" and im.size == (g.free.shape[1], g.free.shape[0])
    r, c = g.cell_of(0.5, 0.5)
    assert im.getpixel((c, r)) == 255
    m = grid_meta(g)
    assert set(m) == {"url", "cellSize", "originX", "originZ", "width", "height"}


def test_demo_scene(tmp_path):
    assert main(["demo-scene", str(tmp_path)]) == 0
    s = json.loads((tmp_path / "scene.json").read_text())
    assert s["splat"]["matrix"] == [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    assert s["eyeHeight"] == 1.4  # the demo filmer's camera height
    assert (tmp_path / "grid.png").exists() and (tmp_path / "splat.ply").exists()


def test_floor_footprints_fill_sparse_floor():
    """Real floors are a few large splats: paint each one's footprint, not just its centre."""
    walls_and_table = room()[np.abs(room()[:, 1]) > 0.01]
    c = np.mgrid[0.15:4:0.3, 0.15:3:0.3].reshape(2, -1).T
    sparse_floor = np.c_[c[:, 0], np.zeros(len(c)), c[:, 1]]
    xyz = np.vstack([walls_and_table, sparse_floor])
    radius = np.r_[np.zeros(len(walls_and_table)), np.full(len(sparse_floor), 0.25)]
    g = build_grid(xyz, np.full(len(xyz), 0.9), seeds_xz=np.array([[0.5, 0.5]]), floor_radius=radius)
    assert g.is_free(1.0, 2.5) and g.is_free(3.3, 0.6)
    assert not g.is_free(2.0, 1.5)  # table still blocks
    assert not g.is_free(0.0, 1.5)  # wall still blocks


# --- Phase 2: islands, leaks, blockers, gap warnings ------------------------------------------------------------
from namma.grid import gap_warnings, rasterize_blockers  # noqa: E402


def two_rooms(gap=0.0):
    """Floor 0–7 × 0–3 m split by a wall at x = 3.5, with an optional gap (m) in it at z ≈ 1.5."""
    f = np.mgrid[0:7:0.025, 0:3:0.025].reshape(2, -1).T
    floor = np.c_[f[:, 0], np.zeros(len(f)), f[:, 1]]
    ys = np.arange(0, 2.5, 0.05)
    zs = np.arange(0, 3, 0.02)
    zs = zs[np.abs(zs - 1.5) > gap / 2] if gap else zs
    wall = np.c_[np.full(ys.size * zs.size, 3.5), np.repeat(ys, zs.size), np.tile(zs, ys.size)]
    return np.vstack([floor, wall])


def walk(xyz, seeds, **kw):
    return build_grid(xyz, np.full(len(xyz), 0.9), seeds_xz=np.array(seeds), **kw)


def test_stray_camera_off_the_floor_keeps_no_island():
    xyz = room()
    seeds = [[0.5 + 0.1 * i, 0.5] for i in range(20)] + [[10.0, 10.0]]  # one camera far off the floor (IKEA)
    g = walk(xyz, seeds)
    assert g.is_free(0.5, 0.5) and not g.is_free(10.0, 10.0)
    assert g.stats["islandsRemoved"] == 1 and g.stats["areas"] == 1


def test_a_gap_narrower_than_the_walker_does_not_join_rooms():
    leaky = walk(two_rooms(gap=0.2), [[1.0, 1.0]])   # 20 cm gap: a 50 cm walker can't pass
    assert leaky.is_free(1.0, 1.0) and not leaky.is_free(5.0, 1.5)
    door = walk(two_rooms(gap=0.9), [[1.0, 1.0]])    # a real 90 cm doorway still joins them
    assert door.is_free(5.0, 1.5)
    assert leaky.stats["outOfReachM2"] > 8 > door.stats["outOfReachM2"]  # room 2 was only reachable via the leak


def test_manual_blockers_close_a_doorway():
    door = two_rooms(gap=0.9)
    line = walk(door, [[1.0, 1.0]], blockers=[{"line": [[3.5, 1.0], [3.5, 2.0]], "width": 0.1}])
    rect = walk(door, [[1.0, 1.0]], blockers=[{"rect": [3.45, 1.0, 3.55, 2.0]}])
    for g in (line, rect):
        assert g.is_free(1.0, 1.0) and not g.is_free(3.5, 1.5) and not g.is_free(5.0, 1.5)
        assert g.stats["blockers"] == 1 and g.stats["blockedCells"] > 0


def test_blocker_wins_over_the_camera_path():
    g = walk(room(), [[0.5, 0.5], [2.0, 2.8]], blockers=[{"rect": [1.8, 2.6, 2.2, 3.0]}])
    assert not g.is_free(2.0, 2.8)


def test_rasterize_blockers_line_width():
    mask = rasterize_blockers([{"line": [[0.0, 0.5], [0.5, 0.5]], "width": 0.1}], np.array([0.0, 0.0]), 0.05, (20, 20))
    assert mask[10, 5] and mask[9, 5] and not mask[13, 5] and not mask[10, 19]


def test_gap_warnings_flag_floor_nobody_went_near():
    xyz = two_rooms(gap=0.9)
    g = walk(xyz, [[1.0, 1.5], [3.5, 1.5], [4.0, 1.5]])  # walked through the door, barely into room 2
    gaps = gap_warnings(g, np.array([[1.0, 1.5], [3.5, 1.5], [4.0, 1.5]]), far=2.5)
    r, c = g.cell_of(6.8, 0.2)
    assert gaps["far"][r, c] and not gaps["far"][g.cell_of(1.0, 1.0)]
    assert gaps["stats"]["farFromCamerasM2"] > 1.0


def test_grid_cli_writes_stats_and_gap_overlay(tmp_path):
    from tests.synthetic import colmap_run, write_capture
    run = colmap_run(tmp_path)
    scene = tmp_path / "scene.json"
    assert main(["align", "--images", str(run["images"]), "--ply", str(run["ply"]), "--scene", str(scene),
                 "--cam-height", "1.4"]) == 0
    cap = write_capture(tmp_path / "capture.json", blockers=[{"rect": [1.0, 1.0, 1.5, 1.5]}])
    assert main(["grid", "--ply", str(run["ply"]), "--scene", str(scene), "--images", str(run["images"]),
                 "--capture", str(cap), "--frames", str(run["frames"]), "--out-png", str(tmp_path / "grid.png"),
                 "--stats", str(tmp_path / "grid.json"), "--gaps", str(tmp_path / "gaps.png")]) == 0
    st = json.loads((tmp_path / "grid.json").read_text())
    assert st["blockers"] == 1 and st["walkableM2"] > 10 and "gaps" in st
    assert (tmp_path / "gaps.png").exists()


# --- grid.json (occupancy grid as JSON, derived from the PNG) ----------------------------------------------------
from pathlib import Path  # noqa: E402

from namma.grid import grid_from_json, grid_to_json, load_grid_png  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def test_grid_json_round_trips_and_starts_with_blocked():
    g = walk(room(), [[0.5, 0.5]])
    j = grid_to_json(g)
    assert sum(j["runs"]) == j["width"] * j["height"] and j["walkableCells"] == int(g.free.sum())
    assert (grid_from_json(j).free == g.free).all()
    g.free[0, 0] = True  # starts walkable: first run is 0 blocked cells
    assert grid_to_json(g)["runs"][0] == 0 and (grid_from_json(grid_to_json(g)).free == g.free).all()


def test_grid_json_cli_follows_a_hand_edited_png(tmp_path):
    assert main(["demo-scene", str(tmp_path)]) == 0
    meta = json.loads((tmp_path / "scene.json").read_text())["grid"]
    png = load_grid_png(meta, tmp_path / "grid.png")
    png.free[40:45, :] = False  # paint a black band, as a person would in an image editor
    save_grid_png(png, tmp_path / "grid.png")
    assert main(["grid-json", "--scene", str(tmp_path / "scene.json")]) == 0
    assert (grid_from_json(json.loads((tmp_path / "grid.json").read_text())).free == png.free).all()


def test_published_scenes_grid_json_matches_png():
    scenes = json.loads((REPO / "viewer/public/scenes/index.json").read_text())["scenes"]
    for s in scenes:
        dirs = [REPO / "scenes" / v["path"] for v in s["versions"]] if "versions" in s else [
            REPO / "viewer/public/scenes" / s["name"]]
        for d in dirs:
            meta = json.loads((d / "scene.json").read_text())["grid"]
            j = json.loads((d / "grid.json").read_text())
            assert (grid_from_json(j).free == load_grid_png(meta, d / meta["url"]).free).all(), d
            keys = ("cellSize", "originX", "originZ", "width", "height")
            assert [j[k] for k in keys] == [meta[k] for k in keys], d
