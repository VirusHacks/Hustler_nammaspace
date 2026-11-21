"""Fail loudly on the two silent killers: split COLMAP models and a trainer that re-frames its output."""

import struct
import sys
from pathlib import Path

import numpy as np
import scipy.spatial

from namma.cli import COMMANDS
from namma.colmap_io import read_points3d_txt
from namma.ply_io import read_splats


class ColmapError(RuntimeError):
    pass


def count_registered(images_bin: Path) -> int:
    with open(images_bin, "rb") as f:
        return struct.unpack("<Q", f.read(8))[0]


def choose_model(sparse_root: Path, n_images: int, min_fraction=0.8) -> tuple[Path, float]:
    models = [d for d in sorted(Path(sparse_root).iterdir()) if (d / "images.bin").exists()] \
        if Path(sparse_root).exists() else []
    best = max(models, key=lambda d: count_registered(d / "images.bin"), default=None)
    frac = count_registered(best / "images.bin") / n_images if best else 0.0
    if frac < min_fraction:
        raise ColmapError(f"COLMAP registered {frac:.0%} of {n_images} frames in its best model "
                          f"({len(models)} models total)")
    return best, frac


def _spread(p: np.ndarray) -> tuple[np.ndarray, float]:
    c = p.mean(axis=0)
    return c, float(np.percentile(np.linalg.norm(p - c, axis=1), 90))


def frame_matches(splat_xyz: np.ndarray, points3d: np.ndarray, tol=0.05, on_tol=0.01, min_share=0.2,
                  max_points=20000) -> bool:
    """Same frame = COLMAP's points have splats on them (median distance < on_tol·spread), and a fair share of the
    splats sit near COLMAP's points (≥ min_share within tol·spread), so the splat isn't shifted, shrunk or inflated.

    Centroids and overall spreads are not compared: splats legitimately reach far past the sparse points (deep
    background in forward-glide captures, scenery through windows, the low-opacity splats MCMC training leaves drifting).
    """
    _, e_p = _spread(points3d)
    on_points, _ = scipy.spatial.cKDTree(splat_xyz).query(points3d)
    if len(splat_xyz) > max_points:
        splat_xyz = splat_xyz[np.random.default_rng(0).choice(len(splat_xyz), max_points, replace=False)]
    near, _ = scipy.spatial.cKDTree(points3d).query(splat_xyz)
    return bool(np.median(on_points) < on_tol * e_p and np.mean(near < tol * e_p) >= min_share)


def _colmap_args(p):
    p.add_argument("sparse_root", type=Path)
    p.add_argument("--images", type=Path, required=True, help="frame directory (for the total count)")


def _colmap_run(args) -> int:
    n = sum(1 for f in args.images.iterdir() if f.suffix.lower() in {".jpg", ".jpeg", ".png"})
    try:
        path, frac = choose_model(args.sparse_root, n)
    except ColmapError as e:
        print(f"check-colmap FAILED: {e}", file=sys.stderr)
        return 1
    print(f"check-colmap ok: {frac:.0%} of {n} frames registered", file=sys.stderr)
    print(path)
    return 0


def _frame_args(p):
    p.add_argument("--ply", type=Path, required=True)
    p.add_argument("--points3d", type=Path, required=True)


def _frame_run(args) -> int:
    splats = read_splats(args.ply)
    # > 0.1, not > 0.5: MCMC training (gsplat) leaves most of the surface as semi-transparent splats
    if frame_matches(splats.xyz[splats.opacity > 0.1], read_points3d_txt(args.points3d)):
        print("check-frame ok: splat is in the COLMAP frame")
        return 0
    print("check-frame FAILED: the trainer re-centred or re-scaled its output. "
          "Train with OpenSplat instead (see docs/TOOLS.md, never pass --center).", file=sys.stderr)
    return 1


COMMANDS.append(("check-colmap", _colmap_args, _colmap_run))
COMMANDS.append(("check-frame", _frame_args, _frame_run))
