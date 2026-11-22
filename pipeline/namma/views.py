"""Photo-vs-twin comparison views: real capture frames with the exact camera pose and FOV to re-render them."""

from pathlib import Path

import numpy as np
from PIL import Image

from namma.align import apply_matrix
from namma.clean import scene_matrix
from namma.cli import COMMANDS
from namma.colmap_io import read_images_txt
from namma.scene import read_scene, update_scene

TWO_FOCAL = {"PINHOLE", "OPENCV", "FULL_OPENCV", "OPENCV_FISHEYE", "FOV", "THIN_PRISM_FISHEYE"}


def read_cameras_txt(path: Path) -> dict[int, dict]:
    cams = {}
    for line in Path(path).read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split()
        cams[int(f[0])] = {"model": f[1], "width": int(f[2]), "height": int(f[3]), "params": [float(v) for v in f[4:]]}
    return cams


def fov_y_deg(camera: dict) -> float:
    fy = camera["params"][1] if camera["model"] in TWO_FOCAL else camera["params"][0]
    return float(np.degrees(2 * np.arctan(camera["height"] / (2 * fy))))


def farthest_point_indices(points, k: int) -> list[int]:
    """Greedy farthest-point sampling from index 0: views spread over the whole space."""
    pts = np.asarray(points, dtype=np.float64)
    chosen = [0]
    d = np.linalg.norm(pts - pts[0], axis=1)
    while len(chosen) < min(k, len(pts)):
        i = int(np.argmax(d))
        chosen.append(i)
        d = np.minimum(d, np.linalg.norm(pts - pts[i], axis=1))
    return chosen


def _quat_xyzw(m: np.ndarray) -> list[float]:
    t = np.trace(m)
    if t > 0:
        s = 2 * np.sqrt(t + 1)
        q = [(m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, 0.25 * s]
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = 2 * np.sqrt(1 + m[0, 0] - m[1, 1] - m[2, 2])
        q = [0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s, (m[2, 1] - m[1, 2]) / s]
    elif m[1, 1] > m[2, 2]:
        s = 2 * np.sqrt(1 + m[1, 1] - m[0, 0] - m[2, 2])
        q = [(m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s, (m[0, 2] - m[2, 0]) / s]
    else:
        s = 2 * np.sqrt(1 + m[2, 2] - m[0, 0] - m[1, 1])
        q = [(m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s, (m[1, 0] - m[0, 1]) / s]
    q = np.array(q)
    return [float(v) for v in q / np.linalg.norm(q)]


def three_camera_quaternion(r_cam_to_world: np.ndarray, A: np.ndarray) -> list[float]:
    """three.js camera orientation (x, y, z, w): its axes are COLMAP's (x, −y, −z), carried into the world by A."""
    return _quat_xyzw(A @ r_cam_to_world @ np.diag([1.0, -1.0, -1.0]))


def _add_arguments(p):
    p.add_argument("--images", type=Path, required=True, help="COLMAP images.txt")
    p.add_argument("--cameras", type=Path, required=True, help="COLMAP cameras.txt (same model as the images)")
    p.add_argument("--image-dir", type=Path, required=True)
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True, help="scene folder; photos go to <out-dir>/views/")
    p.add_argument("--count", type=int, default=6)


def _run(args) -> int:
    M = scene_matrix(read_scene(args.scene))
    A = M[:3, :3] / np.linalg.norm(M[:3, 0])
    poses = sorted(read_images_txt(args.images), key=lambda p: p.name)
    cams = read_cameras_txt(args.cameras)
    world = apply_matrix(M, np.array([p.center for p in poses]))
    # Prefer level shots (camera up within 25° of world up): sideways-held frames make confusing comparisons.
    level = [i for i, p in enumerate(poses) if (A @ p.rotation @ np.array([0.0, -1.0, 0.0]))[1] > np.cos(np.radians(25))]
    candidates = level if len(level) >= args.count else list(range(len(poses)))
    (args.out_dir / "views").mkdir(parents=True, exist_ok=True)
    views = []
    for n, j in enumerate(farthest_point_indices(world[candidates], args.count), start=1):
        i = candidates[j]
        pose, cam = poses[i], cams[poses[i].camera_id]
        rel = f"views/view_{n:02d}.jpg"
        photo = Image.open(args.image_dir / pose.name).convert("RGB")
        photo.thumbnail((1280, 1280))
        photo.save(args.out_dir / rel, quality=85)
        views.append({"image": rel, "position": [round(float(v), 4) for v in world[i]],
                      "quaternion": [round(v, 6) for v in three_camera_quaternion(pose.rotation, A)],
                      "fovY": round(fov_y_deg(cam), 3), "aspect": round(cam["width"] / cam["height"], 6)})
    update_scene(args.scene, views=views)
    print(f"views: {len(views)} photo/twin pairs -> {args.out_dir / 'views'}")
    return 0


COMMANDS.append(("views", _add_arguments, _run))
