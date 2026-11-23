"""Synthetic 5x4 m room with a red box: a known-answer scene for viewer development."""

import json
from pathlib import Path

import numpy as np

from namma.align import eye_height, matrix_to_json, reference_height, yaw_from_forward
from namma.cli import COMMANDS
from namma.grid import build_grid, grid_meta, save_grid_png, write_grid_json
from namma.colmap_io import CameraPose
from namma.layout import build_layout
from namma.plan import plan_svg
from namma.ply_io import Splats, make_splats, write_splats
from namma.scene import update_scene
from namma.tour import build_tour, write_tour

STEP = 0.04
SPAWN = (1.0, 1.0)
BOX_CENTRE = (2.5, 2.0)  # x, z of the red box


def _plane(u_range, v_range, to_xyz) -> np.ndarray:
    u, v = np.meshgrid(np.arange(*u_range, STEP), np.arange(*v_range, STEP))
    return to_xyz(u.ravel(), v.ravel())


def demo_room() -> Splats:
    W, D, H = 5.0, 4.0, 2.6
    parts = [  # (points, rgb)
        (_plane((0, W), (0, D), lambda u, v: np.c_[u, 0 * u, v]), (0.55, 0.55, 0.55)),          # floor
        (_plane((0, W), (0, H), lambda u, v: np.c_[u, v, 0 * u]), (0.85, 0.80, 0.65)),          # z=0 wall
        (_plane((0, W), (0, H), lambda u, v: np.c_[u, v, 0 * u + D]), (0.60, 0.75, 0.85)),      # z=D wall
        (_plane((0, D), (0, H), lambda u, v: np.c_[0 * u, v, u]), (0.65, 0.85, 0.65)),          # x=0 wall
        (_plane((0, D), (0, H), lambda u, v: np.c_[0 * u + W, v, u]), (0.85, 0.65, 0.75)),      # x=W wall
        (_plane((2.0, 3.0), (1.5, 2.5), lambda u, v: np.c_[u, 0 * u + 0.75, v]), (0.8, 0.15, 0.1)),  # box top
    ]
    for x0, z0, x1, z1 in [(2.0, 1.5, 3.0, 1.5), (2.0, 2.5, 3.0, 2.5), (2.0, 1.5, 2.0, 2.5), (3.0, 1.5, 3.0, 2.5)]:
        length = np.hypot(x1 - x0, z1 - z0)
        side = _plane((0, length), (0, 0.75), lambda u, v, x0=x0, z0=z0, x1=x1, z1=z1, L=length:
                      np.c_[x0 + (x1 - x0) * u / L, v, z0 + (z1 - z0) * u / L])
        parts.append((side, (0.7, 0.12, 0.08)))
    xyz = np.vstack([p for p, _ in parts])
    rgb = np.vstack([np.tile(c, (len(p), 1)) for p, c in parts])
    return make_splats(xyz, rgb, opacity=0.98, scale_m=STEP * 0.6, sh_rest_count=0)


def demo_loop() -> list[CameraPose]:
    """A filmer walking a 1 m-inset loop around the room, facing the direction of travel."""
    corners = np.array([[1.0, 1.0], [4.0, 1.0], [4.0, 3.0], [1.0, 3.0], [1.0, 1.0]])
    poses = []
    for a, b in zip(corners[:-1], corners[1:]):
        d = (b - a) / np.linalg.norm(b - a)
        for t in np.arange(0, np.linalg.norm(b - a), 0.1):
            x, z = a + d * t
            poses.append(CameraPose(f"{len(poses):04d}.jpg", np.array([x, 1.4, z]), np.array([0.0, 1, 0]),
                                    np.array([d[0], 0.0, d[1]])))
    return poses


def spawn_yaw() -> float:
    """Face the red box from the spawn, so the first view shows the room rather than the wall behind it."""
    return yaw_from_forward(np.array([BOX_CENTRE[0] - SPAWN[0], 0.0, BOX_CENTRE[1] - SPAWN[1]]))


def write_demo_scene(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    splats = demo_room()
    write_splats(out_dir / "splat.ply", splats)
    grid = build_grid(splats.xyz, splats.opacity, np.array([SPAWN]))
    save_grid_png(grid, out_dir / "grid.png")
    write_grid_json(out_dir, grid_meta(grid))
    layout = build_layout(splats.xyz, splats.opacity, grid, cam_median=1.5)
    (out_dir / "layout.json").write_text(json.dumps(layout, indent=1))
    write_tour(out_dir / "tour.json", build_tour(demo_loop(), np.eye(4)))
    (out_dir / "plan.svg").write_text(plan_svg(layout, grid, "Demo room"))
    loop_heights = np.array([p.center[1] for p in demo_loop()])
    update_scene(out_dir / "scene.json", name="demo",
                 eyeHeight=eye_height(reference_height(loop_heights, np.ones(len(loop_heights), bool))[0]),
                 splat={"url": "splat.ply", "matrix": matrix_to_json(np.eye(4))},
                 grid=grid_meta(grid), layout={"url": "layout.json"}, tour={"url": "tour.json"}, plan={"url": "plan.svg"},
                 spawn={"x": SPAWN[0], "z": SPAWN[1], "yaw": spawn_yaw()})


def _add_arguments(p):
    p.add_argument("out_dir", type=Path)


def _run(args) -> int:
    write_demo_scene(args.out_dir)
    print(f"demo scene -> {args.out_dir}")
    return 0


COMMANDS.append(("demo-scene", _add_arguments, _run))
