"""Drop floaters and out-of-room splats. The PLY stays in COLMAP frame; only rows are removed.

Filters run in order and each splat is counted under the first one that removes it:
  1. opacity      nearly transparent (< 0.05)
  2. bounds       outside the space: x/z box around the capture, y between just under the floor and the ceiling
  3. oversized    longest axis over 1 m (blurry sky-boxes)
  4. needles      long thin streaks: longest axis > 0.15 m and > 20 × the middle axis (flat discs are kept)
  5. floaters     lonely splats in the walking air (0.3–2.0 m up, over the walked area): < 3 neighbours within
                  max(10 cm, 3 × the splat's own size)
"""

import json
from pathlib import Path

import numpy as np
import scipy.spatial
from PIL import Image

from namma.align import apply_matrix
from namma.capture import load_capture, optional_path
from namma.cli import COMMANDS
from namma.colmap_io import read_images_txt, read_points3d_txt
from namma.ply_io import read_splats, write_splats
from namma.scene import read_scene


def clean_mask(xyz_world, opacity, max_scale_m, cam_xz, *, min_opacity=0.05, margin=3.0,
               y_min=-0.3, y_max=3.5, max_scale=1.0) -> np.ndarray:
    """The original base filters with a fixed margin around the camera path (kept for CLEAN_MARGIN=<metres>)."""
    lo, hi = cam_xz.min(axis=0) - margin, cam_xz.max(axis=0) + margin
    x, y, z = xyz_world.T
    return ((opacity >= min_opacity)
            & (x >= lo[0]) & (x <= hi[0]) & (z >= lo[1]) & (z <= hi[1])
            & (y >= y_min) & (y <= y_max)
            & (max_scale_m <= max_scale))


def bounds(cam_xz, points_world=None, margin="auto") -> dict:
    """The x/z box and y range kept. 'auto' fits the space the cameras actually saw: the union of the camera box
    + 1 m and the 0.5–99.5 % extent of COLMAP's sparse points + 0.5 m, with the ceiling taken from those points.
    A number is the original fixed margin around the camera box (y up to 3.5 m). 'off' keeps everything (for the
    viewer's copy, --visual-out)."""
    if margin == "off":
        return {"mode": "off (everything kept)", "lo": None, "hi": None, "yMax": None}
    if margin != "auto" or points_world is None or len(points_world) < 20:
        m = 3.0 if margin == "auto" else float(margin)
        lo, hi = cam_xz.min(axis=0) - m, cam_xz.max(axis=0) + m
        return {"mode": f"camera box ± {m:g} m", "lo": lo.tolist(), "hi": hi.tolist(), "yMax": 3.5}
    p_lo = np.percentile(points_world[:, [0, 2]], 0.5, axis=0) - 0.5
    p_hi = np.percentile(points_world[:, [0, 2]], 99.5, axis=0) + 0.5
    lo = np.minimum(cam_xz.min(axis=0) - 1.0, p_lo)
    hi = np.maximum(cam_xz.max(axis=0) + 1.0, p_hi)
    y_max = max(3.5, float(np.percentile(points_world[:, 1], 99.5)) + 0.3)
    return {"mode": "auto (camera path + COLMAP points)", "lo": lo.tolist(), "hi": hi.tolist(), "yMax": y_max}


def needle_mask(scales_m: np.ndarray, ratio: float = 20.0, min_length: float = 0.15) -> np.ndarray:
    """Long thin streaks: longest axis over min_length and over ratio × the middle axis.

    The middle axis, not the shortest: real surfaces are flat discs (two long axes, one tiny) and must stay.
    ratio <= 0 disables the filter.
    """
    if ratio <= 0:
        return np.zeros(len(scales_m), dtype=bool)
    s = np.sort(scales_m, axis=1)
    return (s[:, 2] > min_length) & (s[:, 2] > ratio * s[:, 1])


def floater_mask(xyz_world, candidates, walked_lo, walked_hi, max_scale_m=None, band=(0.3, 2.0), radius=0.1,
                 min_neighbours=3):
    """Lonely splats in the air people walk through: inside the walked x/z box, within the height band, with fewer
    than min_neighbours other splats within max(radius, 3 × own size). Real thin things (chair legs, table edges)
    are many close splats, and plain surfaces are a few big ones whose search radius grows with their size, so
    both have neighbours. min_neighbours <= 0 disables the filter."""
    out = np.zeros(len(xyz_world), dtype=bool)
    if min_neighbours <= 0 or not candidates.any():
        return out
    x, y, z = xyz_world.T
    air = (candidates & (y >= band[0]) & (y <= band[1]) & (x >= walked_lo[0]) & (x <= walked_hi[0])
           & (z >= walked_lo[1]) & (z <= walked_hi[1]))
    if not air.any():
        return out
    tree = scipy.spatial.cKDTree(xyz_world[candidates])
    r = radius if max_scale_m is None else np.maximum(radius, 3 * np.asarray(max_scale_m)[air])
    neighbours = tree.query_ball_point(xyz_world[air], r=r, return_length=True) - 1  # minus itself
    out[air] = neighbours < min_neighbours
    return out


def clean_filters(xyz_world, opacity, scales_m, cam_xz, box: dict, *, min_opacity=0.05, max_scale=1.0,
                  needle_ratio=20.0, needle_min=0.15, floater_radius=0.1, floater_neighbours=3) -> dict:
    """Ordered {filter name: mask of splats it removed}; a splat is counted by the first filter that removes it."""
    x, y, z = xyz_world.T
    if box["lo"] is None:
        outside = np.zeros(len(xyz_world), dtype=bool)
    else:
        lo, hi = np.array(box["lo"]), np.array(box["hi"])
        outside = ~((x >= lo[0]) & (x <= hi[0]) & (z >= lo[1]) & (z <= hi[1]) & (y >= -0.3) & (y <= box["yMax"]))
    steps = {
        "opacity": opacity < min_opacity,
        "bounds": outside,
        "oversized": scales_m.max(axis=1) > max_scale,
        "needles": needle_mask(scales_m, needle_ratio, needle_min),
    }
    removed = {}
    alive = np.ones(len(xyz_world), dtype=bool)
    for name, mask in steps.items():
        removed[name] = mask & alive
        alive &= ~mask
    walked_lo, walked_hi = cam_xz.min(axis=0) - 0.5, cam_xz.max(axis=0) + 0.5
    removed["floaters"] = floater_mask(xyz_world, alive, walked_lo, walked_hi, scales_m.max(axis=1),
                                       radius=floater_radius, min_neighbours=floater_neighbours)
    return removed


def render_filters(xyz_world, keep, removed: dict, cam_xz, cell=0.05, max_px=1600) -> Image.Image:
    """Top view (x/z) and side view (x/y): kept splats grey, needles red, floaters orange, cameras blue."""
    pts = xyz_world[keep]
    lo = np.percentile(pts, 1, axis=0) - 0.5
    hi = np.percentile(pts, 99, axis=0) + 0.5
    cell = max(cell, float((hi - lo)[[0, 2]].max()) / max_px)
    panels = []
    for axes in ([0, 2], [0, 1]):
        w, h = np.ceil((hi[axes] - lo[axes]) / cell).astype(int) + 1
        img = np.full((h, w, 3), 20, dtype=np.uint8)

        def cells(p):
            c = np.floor((p[:, axes] - lo[axes]) / cell).astype(int)
            ok = (c[:, 0] >= 0) & (c[:, 0] < w) & (c[:, 1] >= 0) & (c[:, 1] < h)
            return c[ok]

        c = cells(pts)
        density = np.zeros((h, w))
        np.add.at(density, (c[:, 1], c[:, 0]), 1)
        grey = (np.log1p(density) / max(np.log1p(density).max(), 1e-9) * 200).astype(np.uint8)
        img[density > 0] = np.stack([grey] * 3, axis=-1)[density > 0]
        for name, colour in (("needles", (229, 72, 77)), ("floaters", (245, 159, 0))):
            c = cells(xyz_world[removed[name]])
            img[c[:, 1], c[:, 0]] = colour
        if axes == [0, 2]:
            cam = np.c_[cam_xz[:, 0], np.zeros(len(cam_xz)), cam_xz[:, 1]]
            c = cells(cam)
            img[c[:, 1], c[:, 0]] = (47, 125, 225)
        else:
            img = img[::-1]  # y up
        panels.append(img)
    width = max(p.shape[1] for p in panels)
    gap = np.full((8, width, 3), 255, dtype=np.uint8)
    padded = [np.pad(p, ((0, 0), (0, width - p.shape[1]), (0, 0)), constant_values=255) for p in panels]
    return Image.fromarray(np.vstack([padded[0], gap, padded[1]]), mode="RGB")


def scene_matrix(scene: dict) -> np.ndarray:
    return np.array(scene["splat"]["matrix"], dtype=np.float64).reshape(4, 4).T  # from column-major


def _margin(s: str):
    return s if s in ("", "auto") else float(s)


def _add_arguments(p):
    p.add_argument("--ply", type=Path, required=True)
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--images", type=Path, required=True, help="COLMAP images.txt (camera path bounds)")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--points3d", type=optional_path, help="COLMAP points3D.txt: lets the 'auto' margin fit the scene")
    p.add_argument("--capture", type=optional_path, help="capture.json (cleanMargin)")
    p.add_argument("--margin", type=_margin, default="",
                   help="'auto' (default) or metres kept beyond the camera path box (overrides capture.json)")
    p.add_argument("--needle-ratio", type=float, default=20.0, help="0 disables the needle filter")
    p.add_argument("--needle-min", type=float, default=0.15, help="needles must be longer than this (m)")
    p.add_argument("--floater-radius", type=float, default=0.1, help="neighbourhood radius (m) for the floater filter")
    p.add_argument("--floater-neighbours", type=int, default=3, help="0 disables the floater filter")
    p.add_argument("--visual-out", type=optional_path, help="also write the viewer's splat with the bounds filter "
                   "skipped: views through windows and reflections in a glossy floor, which splats model as geometry "
                   "outside the room, stay (grid and layout keep using --out)")
    p.add_argument("--stats", type=optional_path, help="write per-filter counts (JSON) for the report")
    p.add_argument("--removed", type=optional_path, help="write the removed splats as a PLY, to inspect them")
    p.add_argument("--overlay", type=optional_path, help="write filters.png: where needles and floaters were removed")


def _run(args) -> int:
    scene = read_scene(args.scene)
    M = scene_matrix(scene)
    scale = float(np.linalg.norm(M[:3, 0]))
    margin = args.margin
    if margin == "":
        margin = load_capture(args.capture)[0].get("cleanMargin", "auto") if args.capture else "auto"
    splats = read_splats(args.ply)
    xyz = apply_matrix(M, splats.xyz)
    cams = apply_matrix(M, np.array([p.center for p in read_images_txt(args.images)]))[:, [0, 2]]
    points = apply_matrix(M, read_points3d_txt(args.points3d)) if args.points3d and args.points3d.exists() else None
    box = bounds(cams, points, margin)
    removed = clean_filters(xyz, splats.opacity, splats.scales * scale, cams, box, needle_ratio=args.needle_ratio,
                            needle_min=args.needle_min, floater_radius=args.floater_radius,
                            floater_neighbours=args.floater_neighbours)
    keep = ~np.any(list(removed.values()), axis=0)
    write_splats(args.out, splats, keep)
    if args.visual_out:
        visual = clean_filters(xyz, splats.opacity, splats.scales * scale, cams, bounds(cams, margin="off"),
                               needle_ratio=args.needle_ratio, needle_min=args.needle_min,
                               floater_radius=args.floater_radius, floater_neighbours=args.floater_neighbours)
        visual_keep = ~np.any(list(visual.values()), axis=0)
        write_splats(args.visual_out, splats, visual_keep)
        print(f"  viewer copy keeps what lies outside the bounds: {int(visual_keep.sum())} splats -> {args.visual_out}")
    n = len(splats)
    counts = {name: int(m.sum()) for name, m in removed.items()}
    print(f"kept {int(keep.sum())}/{n} splats -> {args.out}  (bounds: {box['mode']}; removed "
          + ", ".join(f"{k} {v}" for k, v in counts.items()) + ")")
    if counts["bounds"] > 0.3 * n:
        print(f"  warning: {counts['bounds'] / n:.0%} of splats were outside the bounds; if walls or rooms are missing, "
              "raise cleanMargin in capture.json (or CLEAN_MARGIN)")
    if args.stats:
        args.stats.write_text(json.dumps({"raw": n, "final": int(keep.sum()), "removed": counts, "bounds": box,
                                          "needleRatio": args.needle_ratio, "needleMin": args.needle_min,
                                          "floaterRadius": args.floater_radius,
                                          "floaterNeighbours": args.floater_neighbours,
                                          "visual": int(visual_keep.sum()) if args.visual_out else None}, indent=1))
    if args.removed:
        write_splats(args.removed, splats, ~keep)
    if args.overlay:
        render_filters(xyz, keep, removed, cams).save(args.overlay)
    return 0


COMMANDS.append(("clean", _add_arguments, _run))
