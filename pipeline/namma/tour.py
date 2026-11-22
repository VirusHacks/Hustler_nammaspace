"""Guided tour: the capture path, smoothed and evenly paced, as a ready-made walkthrough."""

import json
from pathlib import Path

import numpy as np
import scipy.ndimage

from namma.align import apply_matrix, yaw_from_forward
from namma.clean import scene_matrix
from namma.cli import COMMANDS
from namma.colmap_io import read_images_txt
from namma.scene import read_scene, update_scene

SPEED = 0.8  # m/s, an unhurried walk


def smooth(values, window: int) -> np.ndarray:
    """Moving average with point-reflected ends, so a path keeps its true start and end."""
    v = np.asarray(values, dtype=np.float64)
    if window <= 1 or len(v) < 3:
        return v.copy()
    half = min(window // 2, len(v) - 1)
    padded = np.concatenate([2 * v[0] - v[half:0:-1], v, 2 * v[-1] - v[-2:-half - 2:-1]], axis=0)
    out = scipy.ndimage.uniform_filter1d(padded, size=2 * half + 1, axis=0, mode="nearest")
    return out[half:half + len(v)]


def resample_by_arclength(values, step: float, n_pos: int | None = None) -> np.ndarray:
    """Linear resampling every `step` of path length (measured on the first n_pos columns); keeps both ends."""
    v = np.asarray(values, dtype=np.float64)
    pos = v[:, :n_pos] if n_pos else v
    d = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(pos, axis=0), axis=1))]
    if d[-1] < 1e-9:
        return v[:1].copy()
    s = np.arange(0.0, d[-1], step)
    if d[-1] - s[-1] > 1e-6:
        s = np.r_[s, d[-1]]
    return np.stack([np.interp(s, d, v[:, i]) for i in range(v.shape[1])], axis=1)


def build_tour(poses, M, eye_height=1.6, window=9, step=0.25, max_pitch=0.35, floor_at=None) -> list[dict]:
    """floor_at(x, z) -> floor height (M7 height field); None = flat floor at y = 0 (old behaviour)."""
    poses = sorted(poses, key=lambda p: p.name)  # capture order
    R = M[:3, :3] / np.linalg.norm(M[:3, 0])
    xz = apply_matrix(M, np.array([p.center for p in poses]))[:, [0, 2]]
    fwd = np.array([R @ p.forward for p in poses])
    fwd /= np.linalg.norm(fwd, axis=1, keepdims=True)
    yaw = np.unwrap([yaw_from_forward(f) for f in fwd])
    pitch = np.clip(np.arcsin(np.clip(fwd[:, 1], -1, 1)), -max_pitch, max_pitch)
    track = resample_by_arclength(smooth(np.c_[xz, yaw, pitch], window), step, n_pos=2)
    return [{"x": round(float(x), 3), "y": round(float(eye_height + (floor_at(x, z) if floor_at else 0.0)), 3) if floor_at
             else eye_height, "z": round(float(z), 3), "yaw": round(float(a), 3), "pitch": round(float(b), 3)}
            for x, z, a, b in track]


def floor_lookup(scene: dict, scene_dir: Path):
    """floor_at(x, z) from height.png: the cell's own floor when walkable, else the nearest walkable cell's (H-2)."""
    if not scene.get("height") or not scene.get("grid"):
        return None
    import scipy.ndimage
    from PIL import Image
    g, h = scene["grid"], scene["height"]
    walk = np.asarray(Image.open(scene_dir / g["url"])) > 127
    vals = np.asarray(Image.open(scene_dir / h["url"]), dtype=np.float64) * h["step"] + h["origin"]
    if not walk.any():
        return None
    _, (ir, ic) = scipy.ndimage.distance_transform_edt(~walk, return_indices=True)

    def floor_at(x, z):
        c = int(np.clip(np.floor((x - g["originX"]) / g["cellSize"]), 0, g["width"] - 1))
        r = int(np.clip(np.floor((z - g["originZ"]) / g["cellSize"]), 0, g["height"] - 1))
        return float(vals[ir[r, c], ic[r, c]])
    return floor_at


def write_tour(path: Path, points: list[dict]) -> None:
    Path(path).write_text(json.dumps({"version": 1, "speed": SPEED, "points": points}))


def _add_arguments(p):
    p.add_argument("--images", type=Path, required=True)
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True, help="tour.json, next to scene.json")


def _run(args) -> int:
    scene = read_scene(args.scene)
    points = build_tour(read_images_txt(args.images), scene_matrix(scene), eye_height=scene["eyeHeight"],
                        floor_at=floor_lookup(scene, args.scene.parent))
    write_tour(args.out, points)
    update_scene(args.scene, tour={"url": args.out.name})
    print(f"tour: {len(points)} points, {0.25 * (len(points) - 1):.0f} m -> {args.out}")
    return 0


COMMANDS.append(("tour", _add_arguments, _run))
