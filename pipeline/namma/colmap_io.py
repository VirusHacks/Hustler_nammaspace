"""Read COLMAP text models (images.txt, points3D.txt). Format: https://colmap.github.io/format.html"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class CameraPose:
    """Camera in world frame: optical centre plus unit up/forward vectors."""
    name: str
    center: np.ndarray
    up: np.ndarray
    forward: np.ndarray
    rotation: np.ndarray | None = None  # camera -> world (COLMAP camera axes: x right, y down, z forward)
    camera_id: int = 1


def quat_to_rotmat(qw: float, qx: float, qy: float, qz: float) -> np.ndarray:
    q = np.array([qw, qx, qy, qz], dtype=np.float64)
    w, x, y, z = q / np.linalg.norm(q)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
    ])


def read_images_txt(path: Path) -> list[CameraPose]:
    # Lines come in pairs (pose, 2D points); the points line may be empty, so never skip blanks.
    lines = [ln.rstrip("\n") for ln in Path(path).read_text().splitlines() if not ln.startswith("#")]
    poses = []
    for pose_line in lines[0::2]:
        if not pose_line.strip():
            continue
        f = pose_line.split()
        qw, qx, qy, qz, tx, ty, tz = map(float, f[1:8])
        rt = quat_to_rotmat(qw, qx, qy, qz).T  # camera -> world
        poses.append(CameraPose(
            name=f[9],
            center=-rt @ np.array([tx, ty, tz]),
            up=rt @ np.array([0.0, -1.0, 0.0]),
            forward=rt @ np.array([0.0, 0.0, 1.0]),
            rotation=rt,
            camera_id=int(f[8]),
        ))
    return sorted(poses, key=lambda p: p.name)


def read_points3d_txt(path: Path) -> np.ndarray:
    rows = [ln.split()[1:4] for ln in Path(path).read_text().splitlines()
            if ln.strip() and not ln.startswith("#")]
    return np.array(rows, dtype=np.float64).reshape(-1, 3)
