"""M4 alignment (align_arkit) and the LiDAR grid: one metric yaw+translation scene transform shared by every artefact,
floor and spawn conventions, unknown = blocked, obstacles, edits, pinned bounds, splat evidence, height interface."""

import json

import numpy as np
import pytest
from PIL import Image

import tests.arkit_scene as A
from namma.align import FloorError, align_arkit, apply_matrix, rotation_about_y, wall_yaw
from namma.bundle import load_bundle, select_keyframes
from namma.cli import main
from namma.contracts import decode_height, grid_bounds_problems
from namma.fuse import fuse, write_fused
from namma.grid import build_grid_arkit, encode_height, floor_field, grid_meta, ray_free_samples, walked_segments

ROOM = A.Room()


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("ag")
    rec = A.build_bundle(root / "b", cams=A.loop_cameras(ROOM, n=20, radius=1.3), pois=[("pillar-face", "Pillar", 12)])
    b = load_bundle(root / "b")
    used = select_keyframes(b)["used"]
    mesh, _ = fuse(b, used)
    xyz, n = np.asarray(mesh.vertices), np.asarray(mesh.vertex_normals)
    a = align_arkit(xyz, n, [k.center for k in used], used[0].forward)
    M = a.matrix
    free = ray_free_samples(b, used, M, stride=4, band=(0.15, 1.8), step=0.025, margin=0.10)
    seeds = apply_matrix(M, np.array([k.center for k in used]))[:, [0, 2]]
    walked = walked_segments(seeds, [k.segment for k in used], 2.0)
    args = (apply_matrix(M, xyz), n @ M[:3, :3].T, free, seeds)
    return dict(root=root, rec=rec, b=b, used=used, xyz=xyz, n=n, a=a, M=M, args=args, walked=walked,
                grid=build_grid_arkit(*args, walked=walked))


def cell_value(grid, x, z):
    return grid.is_free(x, z)


def scene_xz(M, x, z, y=ROOM.floor):
    return apply_matrix(M, np.array([[x, y, z]]))[0, [0, 2]]


def test_alignment_is_metric_yaw_and_translation_only(built):
    a, M, used = built["a"], built["M"], built["used"]
    np.testing.assert_allclose(M[1, :3], [0, 1, 0], atol=1e-12)         # +Y stays gravity up
    np.testing.assert_allclose(M[:3, :3] @ M[:3, :3].T, np.eye(3), atol=1e-12)  # rotation, scale exactly 1
    assert a.scale == 1.0 and np.isclose(np.linalg.det(M[:3, :3]), 1.0)
    assert a.stats["floorYInV"] == pytest.approx(ROOM.floor, abs=0.002)
    first = apply_matrix(M, used[0].center[None, :])[0]
    assert abs(first[0]) < 1e-9 and abs(first[2]) < 1e-9                # spawn under the first camera
    assert first[1] == pytest.approx(-ROOM.floor, abs=0.002)             # camera height above the floor
    assert abs(a.stats["yawDeg"]) < 0.5 and a.stats["floorTiltDeg"] < 0.05  # axis-aligned synthetic room


def test_yaw_squares_a_rotated_room(built):
    R = rotation_about_y(np.radians(20.0))      # the same room turned by -20° (rotation_about_y(a) maps a onto +x)
    yaw, strength = wall_yaw(built["n"] @ R.T)
    assert strength > 0.5 and np.degrees(yaw) == pytest.approx(-20.0, abs=0.5)
    np.testing.assert_allclose(rotation_about_y(yaw) @ R, np.eye(3), atol=0.01)  # the yaw squares it back


def test_no_floor_is_an_error(built):
    with pytest.raises(FloorError):
        walls_only = np.abs(built["n"][:, 1]) < 0.5
        align_arkit(built["xyz"][walls_only], built["n"][walls_only], [k.center for k in built["used"]],
                    built["used"][0].forward)


def test_unknown_space_is_blocked(built):
    g, M = built["grid"], built["M"]
    for x, z in [(ROOM.x0 - 0.3, -0.5), (ROOM.x1 + 0.3, -0.5), (0.5, ROOM.z0 - 0.3), (0.5, ROOM.z1 + 0.4)]:
        assert not cell_value(g, *scene_xz(M, x, z))                    # beyond the walls: never measured
    assert g.stats["unknownBlockedM2"] > 0
    assert not g.free[0].any() and not g.free[-1].any() and not g.free[:, 0].any() and not g.free[:, -1].any()


def test_obstacles_block_and_low_steps_do_not(built):
    g, M = built["grid"], built["M"]
    lo, hi, _ = ROOM.boxes["table"]
    assert not cell_value(g, *scene_xz(M, (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2))   # 0.75 m table
    plo, phi, _ = ROOM.boxes["pillar"]
    assert not cell_value(g, *scene_xz(M, (plo[0] + phi[0]) / 2, (plo[2] + phi[2]) / 2))  # full-height pillar
    # The 8 cm step: below the 0.15 m obstacle band, so never an obstacle; but its top is not floor either while
    # the floor band is +-5 cm (M4 flat floor, P): unknown, hence blocked. Raised floors walk with M7's height field.
    slo, shi, _ = ROOM.boxes["step"]
    xs, zs = np.meshgrid(np.linspace(slo[0] + 0.15, shi[0] - 0.15, 5), np.linspace(slo[2] + 0.15, shi[2] - 0.15, 5))
    pts = [scene_xz(M, x, z) for x, z in zip(xs.ravel(), zs.ravel())]
    assert not any(g.is_free(*p) for p in pts)
    xyz_s, n_s, free, seeds = built["args"]
    top = (xyz_s[:, 1] > 0.05) & (xyz_s[:, 1] < 0.12)
    assert top.sum() > 100 and not (xyz_s[top, 1] >= 0.15).any()                       # nothing in the band
    wide = build_grid_arkit(*built["args"], walked=built["walked"], floorBand=0.10)
    assert any(wide.is_free(*p) for p in pts) and wide.stats["obstacleCells"] == g.stats["obstacleCells"]


def test_edits_blockers_and_clears(built):
    M, args, walked = built["M"], built["args"], built["walked"]
    lo, hi, _ = ROOM.boxes["table"]
    c = scene_xz(M, (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2)
    open_spot = scene_xz(M, 0.5, -0.5)
    edits = {"version": 1, "clears": [{"rect": [c[0] - 0.3, c[1] - 0.3, c[0] + 0.3, c[1] + 0.3]}],
             "blockers": [{"rect": [open_spot[0] - 0.2, open_spot[1] - 0.2, open_spot[0] + 0.2, open_spot[1] + 0.2]}]}
    g = build_grid_arkit(*args, walked=walked, edits=edits)
    assert built["grid"].is_free(*open_spot) and not g.is_free(*open_spot)   # blocker wins over measured floor
    assert g.is_free(*c)                                                      # clear rect: people/bags captured
    both = {"version": 1, "clears": edits["clears"], "blockers": [{"rect": edits["clears"][0]["rect"]}]}
    assert not build_grid_arkit(*args, walked=walked, edits=both).is_free(*c)  # blocker over clear: blocked
    assert g.stats["blockers"] == 1 and g.stats["clears"] == 1


def test_pinned_bounds_are_kept_exactly(built):
    meta = grid_meta(built["grid"])
    pinned = {**meta, "originX": meta["originX"] - 0.5, "width": meta["width"] + 20}
    g = build_grid_arkit(*built["args"], walked=built["walked"], pinned=pinned)
    assert grid_bounds_problems(pinned, grid_meta(g)) == [] and g.stats["pinned"] is True
    small = {**meta, "width": meta["width"] // 2}
    gs = build_grid_arkit(*built["args"], walked=built["walked"], pinned=small)
    assert gs.free.shape == (meta["height"], meta["width"] // 2) and gs.stats["fusedPointsOutsideGrid"] > 0


def test_splat_evidence_only_where_lidar_is_unmeasured():
    """A walked cell whose height band LiDAR never measured is blocked by splat obstacles; a cell whose band LiDAR
    rays saw empty ignores splat floaters (LiDAR wins); no splat at all = evidence 'unavailable'."""
    xs, zs = np.meshgrid(np.arange(0, 3, 0.02), np.arange(0, 3, 0.02))
    floor = np.c_[xs.ravel(), np.zeros(xs.size), zs.ravel()]
    normals = np.tile([0.0, 1.0, 0.0], (len(floor), 1))
    fx, fz = np.meshgrid(np.arange(1.6, 3.0, 0.02), np.arange(0, 3, 0.02))
    seen_free = np.c_[fx.ravel(), fz.ravel()]                    # rays crossed the band only where x > 1.6
    seeds = np.array([[0.5, 1.5], [2.5, 1.5]])
    walked = [{"line": [[0.5, 1.5], [2.5, 1.5]]}]
    splats = np.array([[0.9, 1.0, 1.5]] * 5 + [[2.2, 1.0, 1.5]] * 5)
    base = build_grid_arkit(floor, normals, seen_free, seeds, walked=walked)
    g = build_grid_arkit(floor, normals, seen_free, seeds, walked=walked, splat_xyz=splats, splat_opacity=np.ones(10))
    assert base.is_free(0.9, 1.5) and base.is_free(2.2, 1.5) and base.stats["splatEvidence"].startswith("unavailable")
    assert not g.is_free(0.9, 1.5) and g.stats["splatBlockedCells"] == 1   # unmeasured band + splat obstacle
    assert g.is_free(2.2, 1.5)                                              # LiDAR saw it empty: floaters ignored
    faint = build_grid_arkit(floor, normals, seen_free, seeds, walked=walked, splat_xyz=splats,
                             splat_opacity=np.full(10, 0.1))
    assert faint.is_free(0.9, 1.5)                                          # below splatMinOpacity: not evidence


def test_walked_corridor_only_between_close_keyframes():
    w = walked_segments(np.array([[0, 0], [1, 0], [4, 0], [4.5, 0]]), [0, 0, 0, 1], 2.0)
    assert w == [{"line": [[0.0, 0.0], [1.0, 0.0]]}]  # 3 m jump not trusted; segment change never joined


def test_height_field_interface_round_trips(built):
    g, M = built["grid"], built["M"]
    h = floor_field(apply_matrix(M, built["xyz"]), built["n"] @ M[:3, :3].T, g)
    measured = np.isfinite(h)
    assert measured.sum() > 500 and np.nanmax(np.abs(h)) < 0.12           # floor ~0, the 8 cm step on top
    values, meta = encode_height(h)
    assert values.dtype == np.uint8 and values.shape == g.free.shape and meta["step"] == 0.02
    r, c = np.argwhere(measured)[0]
    assert abs(decode_height(int(values[r, c]), meta) - h[r, c]) <= 0.01  # H-1 decode (shared contract helper)
    slo, shi, _ = ROOM.boxes["step"]
    sx, sz = scene_xz(M, (slo[0] + shi[0]) / 2, (slo[2] + shi[2]) / 2)
    rr, cc = g.cell_of(sx, sz)
    if np.isfinite(h[rr, cc]):
        assert decode_height(int(values[rr, cc]), meta) == pytest.approx(0.08, abs=0.02)


def test_grid_command_uses_the_scene_matrix_and_writes_contract_files(built, tmp_path):
    root = built["root"]
    sel = select_keyframes(built["b"])
    ingest = tmp_path / "ingest.json"
    ingest.write_text(json.dumps({"selection": {"used": [k.id for k in sel["used"]]}}))
    mesh, _ = fuse(built["b"], sel["used"])
    write_fused(mesh, tmp_path / "fused.ply")
    scene = tmp_path / "scene/scene.json"
    assert main(["align-arkit", str(root / "b"), "--ingest", str(ingest), "--fused", str(tmp_path / "fused.ply"),
                 "--scene", str(scene), "--name", "t", "--stats", str(tmp_path / "align.json")]) == 0
    assert main(["grid-arkit", str(root / "b"), "--ingest", str(ingest), "--fused", str(tmp_path / "fused.ply"),
                 "--scene", str(scene), "--out-png", str(tmp_path / "scene/grid.png"),
                 "--stats", str(tmp_path / "grid.json"), "--height-out", str(tmp_path / "h/height.png")]) == 0
    s = json.loads(scene.read_text())
    # M7 activates height (D-HEIGHT H-7; M4 kept it in the work folder): height.png next to grid.png, same size
    assert s["version"] == 1 and s["scale"]["source"] == "arkit" and s["height"]["url"] == "height.png"
    assert Image.open(tmp_path / "scene/height.png").size == (s["grid"]["width"], s["grid"]["height"])
    im = Image.open(tmp_path / "scene/grid.png")
    assert im.mode == "L" and im.size == (s["grid"]["width"], s["grid"]["height"])
    assert set(np.unique(np.asarray(im))) <= {0, 255} and (tmp_path / "scene/grid.json").exists()
    from namma.contracts import validate_scene_files
    assert validate_scene_files(tmp_path / "scene") == []


def test_align_arkit_spawn_override(built, tmp_path, capsys):
    ingest = tmp_path / "ingest.json"
    used = built["used"]
    ingest.write_text(json.dumps({"selection": {"used": [keyframe.id for keyframe in used]}}))
    mesh, _ = fuse(built["b"], used)
    fused = tmp_path / "fused.ply"
    write_fused(mesh, fused)
    scene, stats = tmp_path / "scene.json", tmp_path / "align.json"
    command = ["align-arkit", str(built["root"] / "b"), "--ingest", str(ingest), "--fused", str(fused),
               "--scene", str(scene), "--name", "test", "--stats", str(stats)]

    assert main(command + ["--spawn", "0.175,-1.925"]) == 0
    aligned = json.loads(scene.read_text())
    assert aligned["spawn"] == pytest.approx({**built["a"].spawn, "x": 0.175, "z": -1.925})
    assert json.loads(stats.read_text())["spawnOverride"] == {"x": 0.175, "z": -1.925}

    assert main(command + ["--spawn", "0.175,-1.925,-32.9"]) == 0
    rotated = json.loads(scene.read_text())
    assert rotated["spawn"] == pytest.approx({**aligned["spawn"], "yaw": np.radians(-32.9)})
    assert rotated["splat"] == aligned["splat"]
    assert json.loads(stats.read_text())["spawnOverride"] == {"x": 0.175, "z": -1.925, "yawDeg": -32.9}

    for invalid in ("1", "a,2", "1,2,nan"):
        assert main(command + ["--spawn", invalid]) == 2
        assert "--spawn needs finite" in capsys.readouterr().err
        assert json.loads(scene.read_text()) == rotated
