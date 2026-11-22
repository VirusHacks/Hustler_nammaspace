"""Structural outline of the space (ceiling, walls, objects) from world-frame splats plus the grid."""

import json
from pathlib import Path

import numpy as np
import scipy.ndimage

from namma.align import apply_matrix, reference_height
from namma.capture import load_capture, optional_path, overhead_names
from namma.clean import scene_matrix
from namma.cli import COMMANDS
from namma.colmap_io import read_images_txt
from namma.grid import Grid, load_grid_png, rasterize_blockers
from namma.ply_io import read_splats
from namma.scene import read_scene, update_scene

WALL_MIN = 1.9  # obstacles reaching this high are walls; lower ones are objects


def _r3(v) -> float:
    return round(float(v), 3)


def estimate_ceiling_height(heights: np.ndarray, cam_median: float, n_bins: int = 200) -> float:
    """Highest dense band of splat heights above the cameras (mirror of the floor rule)."""
    h = heights[heights > cam_median]
    if h.size == 0:
        return float(heights.max())
    hi = float(h.max())
    if hi <= cam_median:
        return hi
    counts, edges = np.histogram(h, bins=n_bins, range=(cam_median, hi))
    last = int(np.nonzero(counts >= 0.3 * counts.max())[0][-1])
    return float((edges[last] + edges[last + 1]) / 2)


def cell_heights(xyz_world, opacity, grid: Grid, ceiling, band_min=0.15, ceiling_margin=0.3, min_hits=3,
                 min_opacity=0.3, q=95) -> np.ndarray:
    """Per-cell q-th percentile height of opaque splats between the floor band and just under the ceiling."""
    pts = xyz_world[opacity >= min_opacity]
    pts = pts[(pts[:, 1] >= band_min) & (pts[:, 1] <= ceiling - ceiling_margin)]
    h, w = grid.free.shape
    cols = np.floor((pts[:, 0] - grid.origin_x) / grid.cell).astype(int)
    rows = np.floor((pts[:, 2] - grid.origin_z) / grid.cell).astype(int)
    ok = (rows >= 0) & (rows < h) & (cols >= 0) & (cols < w)
    idx, ys = rows[ok] * w + cols[ok], pts[ok, 1]
    out = np.full(h * w, np.nan)
    if idx.size:
        order = np.lexsort((ys, idx))  # by cell, then by height
        idx, ys = idx[order], ys[order]
        cells, start, count = np.unique(idx, return_index=True, return_counts=True)
        keep = count >= min_hits
        rank = start + np.floor(q / 100 * (count - 1)).astype(int)  # nearest-rank percentile
        out[cells[keep]] = ys[rank[keep]]
    return out.reshape(h, w)


def merge_rectangles(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Greedy exact cover of True cells by axis-aligned rectangles (row0, col0, row1, col1), end-exclusive."""
    h, w = mask.shape
    used = np.zeros_like(mask, dtype=bool)
    rects = []
    for r in range(h):
        for c in range(w):
            if not mask[r, c] or used[r, c]:
                continue
            c1 = c
            while c1 < w and mask[r, c1] and not used[r, c1]:
                c1 += 1
            r1 = r + 1
            while r1 < h and mask[r1, c:c1].all() and not used[r1, c:c1].any():
                r1 += 1
            used[r:r1, c:c1] = True
            rects.append((r, c, r1, c1))
    return rects


def _min_area_box(pts: np.ndarray, cell: float):
    """Oriented box over cell centres: best of the principal axis and 5° steps (avoids PCA ties on squares)."""
    centered = pts - pts.mean(axis=0)
    angles = list(np.deg2rad(np.arange(0, 90, 5)))
    if len(pts) > 2:
        _, vecs = np.linalg.eigh(np.cov(centered.T))
        angles.insert(0, float(np.arctan2(vecs[1, -1], vecs[0, -1])))
    best = None
    for a in angles:
        u, v = np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])
        pu, pv = centered @ u, centered @ v
        size_u, size_v = np.ptp(pu) + cell, np.ptp(pv) + cell
        if best is None or size_u * size_v < best[0] - 1e-9:
            mid = pts.mean(axis=0) + u * (pu.max() + pu.min()) / 2 + v * (pv.max() + pv.min()) / 2
            best = (size_u * size_v, a, size_u, size_v, mid)
    _, a, size_u, size_v, mid = best
    if size_u < size_v:
        a, size_u, size_v = a + np.pi / 2, size_v, size_u
    return mid, size_u, size_v, a


def _yaw(angle_xz: float) -> float:
    """three.js yaw (rotation about +Y) that turns local +X onto direction (cos a, sin a) in x/z; in (-π/2, π/2]."""
    yaw = np.arctan2(-np.sin(angle_xz), np.cos(angle_xz))
    yaw = (yaw + np.pi / 2) % np.pi - np.pi / 2
    return float(np.pi / 2 if np.isclose(yaw, -np.pi / 2) else yaw)


def object_boxes(mask: np.ndarray, heights: np.ndarray, grid: Grid, min_area: float = 0.05) -> list[dict]:
    labels, _ = scipy.ndimage.label(mask, structure=np.ones((3, 3)))
    boxes = []
    for i, sl in enumerate(scipy.ndimage.find_objects(labels), start=1):
        rr, cc = np.nonzero(labels[sl] == i)
        rr, cc = rr + sl[0].start, cc + sl[1].start
        if len(rr) * grid.cell ** 2 < min_area:
            continue
        pts = np.c_[grid.origin_x + (cc + 0.5) * grid.cell, grid.origin_z + (rr + 0.5) * grid.cell]
        mid, width, depth, angle = _min_area_box(pts, grid.cell)
        boxes.append({"id": f"o{len(boxes) + 1}", "center": [_r3(mid[0]), _r3(mid[1])],
                      "size": [_r3(width), _r3(depth)], "yaw": _r3(_yaw(angle)),
                      "height": _r3(np.nanpercentile(heights[rr, cc], 95)), "label": None})
    return boxes


def build_layout(xyz_world, opacity, grid: Grid, cam_median: float, wall_min: float = WALL_MIN, blockers=(),
                 min_opacity=0.3) -> dict:
    """blockers: manual walls from capture.json (glass, mirrors) become full-height walls too."""
    ceiling = estimate_ceiling_height(xyz_world[opacity >= min_opacity, 1], cam_median)
    heights = cell_heights(xyz_world, opacity, grid, ceiling, min_opacity=min_opacity)
    obstacle = ~grid.free & ~np.isnan(heights)
    blocked = rasterize_blockers(blockers, np.array([grid.origin_x, grid.origin_z]), grid.cell, grid.free.shape)
    walls = []
    for r0, c0, r1, c1 in merge_rectangles((obstacle & (heights >= wall_min)) | blocked):
        rect = [grid.origin_x + c0 * grid.cell, grid.origin_z + r0 * grid.cell,
                grid.origin_x + c1 * grid.cell, grid.origin_z + r1 * grid.cell]
        walls.append({"id": f"w{len(walls) + 1}", "rect": [_r3(v) for v in rect], "height": _r3(ceiling)})
    objects = object_boxes(obstacle & (heights < wall_min) & ~blocked, heights, grid)
    return {"version": 1, "ceilingHeight": _r3(ceiling), "walls": walls, "objects": objects}


def _add_arguments(p):
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--ply", type=Path, help="cleaned splat PLY (COLMAP frame)")
    src.add_argument("--fused", type=Path, help="fused.ply from `namma fuse` (ARKit bundles): LiDAR geometry, all solid")
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--images", type=Path, help="COLMAP images.txt (median camera height); default 1.5 m")
    p.add_argument("--out", type=Path, required=True, help="layout.json, next to scene.json")
    p.add_argument("--frames", type=optional_path, help="frames.json: Loop C frames are left out of the camera height")
    p.add_argument("--capture", type=optional_path, help="capture.json: manual blockers become walls")
    p.add_argument("--min-opacity", type=float, default=0.3, help="splats at or above this opacity are solid "
                   "(0.1 for MCMC-trained splats)")


def _run(args) -> int:
    scene = read_scene(args.scene)
    M = scene_matrix(scene)
    grid = load_grid_png(scene["grid"], args.scene.parent / scene["grid"]["url"])
    if args.fused:
        from namma.fuse import read_fused
        xyz = read_fused(args.fused)[0]
        opacity = np.ones(len(xyz))
    else:
        splats = read_splats(args.ply)
        xyz, opacity = splats.xyz, splats.opacity
    cam_median = 1.5
    if args.images:
        poses = read_images_txt(args.images)
        cams = apply_matrix(M, np.array([p.center for p in poses]))
        overhead = overhead_names(args.frames)
        cam_median = reference_height(cams[:, 1], np.array([p.name not in overhead for p in poses]))[0]
    blockers = load_capture(args.capture)[0].get("blockers", []) if args.capture else []
    layout = build_layout(apply_matrix(M, xyz), opacity, grid, cam_median, blockers=blockers,
                          min_opacity=args.min_opacity)
    args.out.write_text(json.dumps(layout, indent=1))
    update_scene(args.scene, layout={"url": args.out.name})
    print(f"layout: ceiling {layout['ceilingHeight']} m, {len(layout['walls'])} wall rects, "
          f"{len(layout['objects'])} objects -> {args.out}")
    return 0


COMMANDS.append(("layout", _add_arguments, _run))
