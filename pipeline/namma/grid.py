"""2D walkability grid from world-frame splats. White = walkable, black = blocked."""

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import scipy.ndimage
import scipy.spatial
from PIL import Image

from namma.align import apply_matrix
from namma.capture import load_capture, optional_path, overhead_names
from namma.clean import scene_matrix
from namma.cli import COMMANDS
from namma.colmap_io import read_images_txt
from namma.ply_io import read_splats
from namma.scene import read_scene, update_scene


@dataclass
class Grid:
    free: np.ndarray  # bool (H, W): rows along z, cols along x
    origin_x: float
    origin_z: float
    cell: float
    stats: dict = field(default_factory=dict)

    def cell_of(self, x: float, z: float) -> tuple[int, int]:
        return int(np.floor((z - self.origin_z) / self.cell)), int(np.floor((x - self.origin_x) / self.cell))

    def is_free(self, x: float, z: float) -> bool:
        r, c = self.cell_of(x, z)
        h, w = self.free.shape
        return 0 <= r < h and 0 <= c < w and bool(self.free[r, c])


def _counts(xz: np.ndarray, origin: np.ndarray, cell: float, shape: tuple[int, int]) -> np.ndarray:
    cols = np.floor((xz[:, 0] - origin[0]) / cell).astype(int)
    rows = np.floor((xz[:, 1] - origin[1]) / cell).astype(int)
    ok = (rows >= 0) & (rows < shape[0]) & (cols >= 0) & (cols < shape[1])
    out = np.zeros(shape, dtype=np.int32)
    np.add.at(out, (rows[ok], cols[ok]), 1)
    return out


def _paint_footprints(xz, radius, origin, cell, shape, max_radius=0.4) -> np.ndarray:
    """Mark every cell within each splat's footprint radius (grouped by radius, one dilation per group)."""
    k = np.clip(np.round(radius / cell), 0, round(max_radius / cell)).astype(int)
    out = np.zeros(shape, dtype=bool)
    for kk in np.unique(k):
        centres = _counts(xz[k == kk], origin, cell, shape) >= 1
        if kk == 0:
            out |= centres
            continue
        yy, xx = np.mgrid[-kk:kk + 1, -kk:kk + 1]
        out |= scipy.ndimage.binary_dilation(centres, structure=xx ** 2 + yy ** 2 <= kk ** 2)
    return out


def _disk(r: int) -> np.ndarray:
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    return xx ** 2 + yy ** 2 <= r ** 2


def rasterize_blockers(blockers, origin, cell, shape) -> np.ndarray:
    """Cells under manual blockers from capture.json: rects [x0, z0, x1, z1], or lines [[x, z], [x, z]] with a width."""
    h, w = shape
    rr, cc = np.mgrid[0:h, 0:w]
    x, z = origin[0] + (cc + 0.5) * cell, origin[1] + (rr + 0.5) * cell
    out = np.zeros(shape, dtype=bool)
    for b in blockers or []:
        if "rect" in b:
            x0, z0, x1, z1 = b["rect"]
            out |= (x >= x0 - cell / 2) & (x <= x1 + cell / 2) & (z >= z0 - cell / 2) & (z <= z1 + cell / 2)
        else:
            (ax, az), (bx, bz) = b["line"]
            half = max(b.get("width", 0.1), cell) / 2
            dx, dz = bx - ax, bz - az
            t = np.clip(((x - ax) * dx + (z - az) * dz) / max(dx * dx + dz * dz, 1e-12), 0, 1)
            out |= np.hypot(x - (ax + t * dx), z - (az + t * dz)) <= half + cell / 2
    return out


def build_grid(xyz_world, opacity, seeds_xz, cell=0.05, min_hits=3, obstacle_band=(0.15, 1.8),
               floor_band=0.08, seed_radius=0.25, min_opacity=0.3, pad=0.5, floor_radius=None,
               blockers=(), walker_radius=0.25, min_island=1.0, island_seed_share=0.1) -> Grid:
    """floor_radius: optional per-splat footprint radius (m). Real floors are a few large splats.

    blockers: manual walls from capture.json (glass, mirrors). walker_radius: the viewer's collision circle;
    only floor a walker of that size can reach from the camera path is kept, so gaps narrower than the walker
    (leaks through wall gaps, slivers behind furniture) don't join or add areas. min_island: reachable areas
    smaller than this (m²) are dropped unless they hold the most seeds or island_seed_share of them (a stray
    camera off the main floor no longer keeps its own island).
    """
    keep = opacity >= min_opacity
    pts = xyz_world[keep]
    seeds_xz = np.asarray(seeds_xz, dtype=np.float64).reshape(-1, 2)
    on_floor = np.abs(pts[:, 1]) <= floor_band
    extent = np.vstack([pts[on_floor][:, [0, 2]], seeds_xz])
    origin = extent.min(axis=0) - pad
    w, h = np.ceil((extent.max(axis=0) + pad - origin) / cell).astype(int)
    shape = (int(h), int(w))

    band = (pts[:, 1] >= obstacle_band[0]) & (pts[:, 1] <= obstacle_band[1])
    obstacle = _counts(pts[band][:, [0, 2]], origin, cell, shape) >= min_hits
    obstacle = scipy.ndimage.binary_closing(obstacle)  # seal 1-cell gaps in walls and furniture
    blocked = rasterize_blockers(blockers, origin, cell, shape)
    obstacle |= blocked
    if floor_radius is None:
        floor = _counts(pts[on_floor][:, [0, 2]], origin, cell, shape) >= 1
    else:
        radius = np.asarray(floor_radius, dtype=np.float64)[keep]
        floor = _paint_footprints(pts[on_floor][:, [0, 2]], radius[on_floor], origin, cell, shape)
    free = scipy.ndimage.binary_closing(floor & ~obstacle) & ~obstacle

    # The capture path was physically walked: force it free (floaters cluster near cameras).
    rr, cc = np.mgrid[0:shape[0], 0:shape[1]]
    centers_x, centers_z = origin[0] + (cc + 0.5) * cell, origin[1] + (rr + 0.5) * cell
    seed_cells = np.zeros(shape, dtype=bool)
    for sx, sz in seeds_xz:
        seed_cells |= (centers_x - sx) ** 2 + (centers_z - sz) ** 2 <= seed_radius ** 2
    seed_cells &= ~blocked  # a person's blocker wins over the camera path
    free |= seed_cells

    # Walker-sized reach: where a walker_radius circle fits (erosion), connected to the camera path, grown back.
    out_of_reach = 0
    r = int(round(walker_radius / cell))
    if r >= 1:
        disk = _disk(r)
        fits = scipy.ndimage.binary_erosion(free, structure=disk)
        fit_labels, _ = scipy.ndimage.label(fits)
        touched = scipy.ndimage.binary_dilation(seed_cells, structure=disk) & fits
        reach = np.isin(fit_labels, np.setdiff1d(np.unique(fit_labels[touched]), [0]))
        reachable = (free & scipy.ndimage.binary_dilation(reach, structure=disk)) | seed_cells
        pre_labels, _ = scipy.ndimage.label(free)  # what plain connectivity to the path would have kept
        connected = np.isin(pre_labels, np.setdiff1d(np.unique(pre_labels[seed_cells]), [0]))
        out_of_reach = int((connected & ~reachable).sum())
        free = reachable

    labels, _ = scipy.ndimage.label(free)
    reachable = np.setdiff1d(np.unique(labels[seed_cells]), [0])
    sr, sc = (np.floor((seeds_xz[:, ::-1] - origin[::-1]) / cell).astype(int).T if len(seeds_xz)
              else (np.empty(0, int), np.empty(0, int)))
    ok = (sr >= 0) & (sr < shape[0]) & (sc >= 0) & (sc < shape[1])
    seeds_in = {lab: int(np.sum(labels[sr[ok], sc[ok]] == lab)) for lab in reachable}
    main = max(reachable, key=lambda lab: (seeds_in[lab], np.sum(labels == lab)), default=None)
    keep, dropped, dropped_area = [], 0, 0.0
    for lab in reachable:
        area = float(np.sum(labels == lab)) * cell ** 2
        if lab == main or area >= min_island or seeds_in[lab] >= island_seed_share * len(seeds_xz):
            keep.append(lab)
        else:
            dropped, dropped_area = dropped + 1, dropped_area + area
    free = np.isin(labels, keep)
    stats = {"cellSize": cell, "walkableM2": round(float(free.sum()) * cell ** 2, 2), "areas": len(keep),
             "islandsRemoved": dropped, "islandsRemovedM2": round(dropped_area, 2),
             "outOfReachM2": round(out_of_reach * cell ** 2, 2), "blockers": len(blockers or []),
             "blockedCells": int(blocked.sum())}
    return Grid(free=free, origin_x=float(origin[0]), origin_z=float(origin[1]), cell=cell, stats=stats)


def gap_warnings(grid: Grid, cams_xz, far=3.0, neck_width=0.6, path_clearance=0.5, min_neck_area=0.15) -> dict:
    """Walkable spots that may be a missed wall (glass, mirror, plain white wall gives few splats):
    'far' = more than `far` m from every camera position (nobody went there, or it's a mirror world);
    'narrow' = necks under neck_width wide, away from the camera path, leading somewhere (leaks through a wall)."""
    h, w = grid.free.shape
    rr, cc = np.nonzero(grid.free)
    centres = np.c_[grid.origin_x + (cc + 0.5) * grid.cell, grid.origin_z + (rr + 0.5) * grid.cell]
    dist = np.full((h, w), np.inf)
    if len(cams_xz) and len(centres):
        dist[rr, cc] = scipy.spatial.cKDTree(np.asarray(cams_xz)).query(centres)[0]
    far_mask = grid.free & (dist > far)
    r = max(1, int(round(neck_width / (2 * grid.cell))))
    narrow = grid.free & ~scipy.ndimage.binary_opening(grid.free, structure=_disk(r)) & (dist > path_clearance)
    labels, n = scipy.ndimage.label(narrow)
    sizes = scipy.ndimage.sum(narrow, labels, index=np.arange(1, n + 1)) * grid.cell ** 2
    narrow = np.isin(labels, np.arange(1, n + 1)[sizes >= min_neck_area])
    c2 = grid.cell ** 2
    return {"far": far_mask, "narrow": narrow,
            "stats": {"farFromCamerasM2": round(float(far_mask.sum()) * c2, 2),
                      "narrowNecksM2": round(float(narrow.sum()) * c2, 2),
                      "narrowNecks": int(len(np.unique(labels[narrow]))), "farThresholdM": far,
                      "neckWidthM": neck_width}}


def render_gaps(grid: Grid, gaps: dict, cams_xz) -> Image.Image:
    """White = walkable, orange = far from every camera, red = narrow neck off the path, blue = camera path."""
    img = np.full(grid.free.shape + (3,), 30, dtype=np.uint8)
    img[grid.free] = (255, 255, 255)
    img[gaps["far"]] = (245, 159, 0)
    img[gaps["narrow"]] = (229, 72, 77)
    h, w = grid.free.shape
    for x, z in np.asarray(cams_xz).reshape(-1, 2):
        r, c = grid.cell_of(x, z)
        if 0 <= r < h and 0 <= c < w:
            img[r, c] = (47, 125, 225)
    return Image.fromarray(img, mode="RGB")


def save_grid_png(grid: Grid, path: Path) -> None:
    Image.fromarray(grid.free.astype(np.uint8) * 255, mode="L").save(path)


def load_grid_png(meta: dict, png: Path) -> Grid:
    """Read a (possibly hand-edited) grid PNG back; >127 = walkable."""
    arr = np.asarray(Image.open(png).convert("L"))
    return Grid(free=arr > 127, origin_x=float(meta["originX"]), origin_z=float(meta["originZ"]),
                cell=float(meta["cellSize"]))


GRID_JSON_FRAME = ("three.js world: Y-up, metres, floor at y = 0. Cell (col, row) covers x from originX + col*cellSize, "
                   "z from originZ + row*cellSize; its centre is at x = originX + (col + 0.5)*cellSize, "
                   "z = originZ + (row + 0.5)*cellSize.")


def grid_to_json(grid: Grid) -> dict:
    """The occupancy grid as JSON. grid.png stays the editable source of truth; this is derived from it.

    Encoding "rle-rowmajor": cells in row-major order (row 0 = smallest z, col 0 = smallest x), as run lengths that
    alternate blocked, walkable, blocked, … starting with blocked (the first run may be 0). Sum of runs = width*height.
    """
    flat = grid.free.ravel().astype(np.int8)
    change = np.flatnonzero(np.diff(flat)) + 1
    bounds = np.r_[0, change, flat.size]
    runs = np.diff(bounds).tolist()
    if flat.size and flat[0] == 1:
        runs = [0] + runs
    h, w = grid.free.shape
    return {"version": 1, "frame": GRID_JSON_FRAME, "cellSize": grid.cell, "originX": grid.origin_x,
            "originZ": grid.origin_z, "width": int(w), "height": int(h), "walkableCells": int(grid.free.sum()),
            "encoding": "rle-rowmajor", "runs": runs}


def grid_from_json(obj: dict) -> Grid:
    values = np.repeat(np.arange(len(obj["runs"])) % 2 == 1, obj["runs"])
    return Grid(free=values.reshape(obj["height"], obj["width"]), origin_x=obj["originX"], origin_z=obj["originZ"],
                cell=obj["cellSize"])


def write_grid_json(scene_dir: Path, meta: dict) -> Path:
    """grid.json next to grid.png, regenerated from the PNG (run again after hand-editing the PNG)."""
    out = Path(scene_dir) / "grid.json"
    out.write_text(json.dumps(grid_to_json(load_grid_png(meta, Path(scene_dir) / meta["url"]))))
    return out


def grid_meta(grid: Grid, url: str = "grid.png") -> dict:
    h, w = grid.free.shape
    return {"url": url, "cellSize": grid.cell, "originX": grid.origin_x, "originZ": grid.origin_z,
            "width": int(w), "height": int(h)}


def _add_arguments(p):
    p.add_argument("--ply", type=Path, required=True, help="cleaned splat PLY (COLMAP frame)")
    p.add_argument("--scene", type=Path, required=True)
    seeds = p.add_mutually_exclusive_group(required=True)
    seeds.add_argument("--images", type=Path, help="COLMAP images.txt: camera path seeds the walkable area")
    seeds.add_argument("--spawn", help="X,Z world seed when no camera path exists")
    p.add_argument("--out-png", type=Path, required=True)
    p.add_argument("--cell", type=float, default=0.05)
    p.add_argument("--min-opacity", type=float, default=0.3, help="splats at or above this opacity count as "
                   "floor and obstacles (0.1 for MCMC-trained splats)")
    p.add_argument("--capture", type=optional_path, help="capture.json (manual blockers)")
    p.add_argument("--frames", type=optional_path, help="frames.json: Loop C cameras don't seed the walkable area")
    p.add_argument("--stats", type=optional_path, help="write grid statistics and gap warnings (JSON)")
    p.add_argument("--gaps", type=optional_path, help="write gaps.png: walkable spots that may be a missed wall")


def _run(args) -> int:
    M = scene_matrix(read_scene(args.scene))
    splats = read_splats(args.ply)
    if args.images:
        # Loop C cameras were held at arm's length over furniture: they don't prove the floor under them is free.
        overhead = overhead_names(args.frames)
        poses = [p for p in read_images_txt(args.images) if p.name not in overhead]
        seeds = apply_matrix(M, np.array([p.center for p in poses]))[:, [0, 2]]
    else:
        seeds = np.array([[float(v) for v in args.spawn.split(",")]])
    scale = float(np.linalg.norm(M[:3, 0]))
    footprint = 2.0 * splats.max_scale * scale  # 2σ radius in metres
    blockers = load_capture(args.capture)[0].get("blockers", []) if args.capture else []
    grid = build_grid(apply_matrix(M, splats.xyz), splats.opacity, seeds, cell=args.cell, floor_radius=footprint,
                      blockers=blockers, min_opacity=args.min_opacity)
    save_grid_png(grid, args.out_png)
    write_grid_json(args.out_png.parent, grid_meta(grid, url=args.out_png.name))
    gaps = gap_warnings(grid, seeds)
    st = {**grid.stats, "gaps": gaps["stats"]}
    print(f"walkable {st['walkableM2']} m² in {st['areas']} area(s); removed {st['islandsRemoved']} islands "
          f"({st['islandsRemovedM2']} m²), {st['outOfReachM2']} m² out of a walker's reach, "
          f"{st['blockers']} manual blockers; "
          f"check: {gaps['stats']['farFromCamerasM2']} m² far from the cameras, "
          f"{gaps['stats']['narrowNecks']} narrow necks off the path")
    if args.stats:
        args.stats.write_text(json.dumps(st, indent=1))
    if args.gaps:
        render_gaps(grid, gaps, seeds).save(args.gaps)
    update_scene(args.scene, grid=grid_meta(grid, url=args.out_png.name))
    print(f"grid {grid.free.shape[1]}x{grid.free.shape[0]} cells, {grid.free.mean():.0%} walkable -> {args.out_png}")
    return 0


COMMANDS.append(("grid", _add_arguments, _run))


def _json_args(p):
    p.add_argument("--scene", type=Path, required=True, help="scene.json; grid.json is written next to its grid.png")


def _json_run(args) -> int:
    out = write_grid_json(args.scene.parent, read_scene(args.scene)["grid"])
    print(f"wrote {out}")
    return 0


COMMANDS.append(("grid-json", _json_args, _json_run))


# --- M4: grid from fused LiDAR geometry (Architecture 5.3 steps 4-6, D-GRID, D-HEIGHT) -----------------------------
#
# Walkable = measured floor (an upward-facing fused surface at floor height) whose 0.15-1.8 m band was seen EMPTY by
# actual LiDAR rays, or the physically walked camera path; minus fused obstacles in that band (they always win),
# minus splat obstacles where LiDAR never measured the band, minus edits.json blockers, plus edits.json clears.
# Gaps up to 0.3 m are filled. Unknown (never measured, never walked) stays blocked (Invariant 3).
# grid.png keeps its meaning exactly; the bounding box can be pinned to a previous version's (D-GRID).

# seedRadius (P): half-width of the walked corridor around the camera path. It must exceed the 0.25 m agent radius
# (NAV-4 is strict), else a corridor the operator walked would be untraversable; 0.35 m ~ a person carrying a phone.
ARKIT_GRID = {"cell": 0.05, "floorBand": 0.05, "obstacleBand": (0.15, 1.8), "minHits": 3, "seedRadius": 0.35,
              "gapFill": 0.30, "pad": 0.5, "rayStride": 4, "splatMinHits": 3, "splatMinOpacity": 0.3,
              "maxWalkedStep": 2.0}  # (P) consecutive keyframes of one segment closer than this: the path between
                                     # them was walked (a longer jump is not trusted)
FLOOR_NORMAL_COS = float(np.cos(np.radians(25)))


def pinned_or_extent(pinned: dict | None, xz: np.ndarray, cell: float, pad: float) -> tuple[np.ndarray, tuple[int, int], bool]:
    """Grid origin and shape: exactly the pinned grid block (D-GRID G-1/G-2) or the extent + pad, snapped to cells."""
    if pinned:
        return (np.array([float(pinned["originX"]), float(pinned["originZ"])]),
                (int(pinned["height"]), int(pinned["width"])), True)
    lo = np.floor((xz.min(axis=0) - pad) / cell) * cell
    w, h = np.ceil((xz.max(axis=0) + pad - lo) / cell).astype(int)
    return lo, (int(h), int(w)), False


def ray_free_samples(bundle, keyframes, M: np.ndarray, *, stride: int, band, step: float, margin: float):
    """Scene-frame (x, z) of points that LiDAR rays passed through inside the height band, before their hit.

    High-confidence depth only, up to 4 m. Each ray from the camera to its hit is sampled every `step` metres and
    stops `margin` short of the hit, so the measured surface itself is never called free.
    """
    from namma.conventions import (HIGH_CONFIDENCE, MAX_DEPTH_M, MIN_DEPTH_M, depth_intrinsics,
                                   opencv_camera_to_world, pixel_centres)
    out = []
    w, h = bundle.depth_size
    for kf in keyframes:
        dc = bundle.depth(kf)
        if dc is None:
            continue
        depth, conf = dc
        jj, ii = np.mgrid[stride // 2:h:stride, stride // 2:w:stride]
        ii, jj = ii.ravel(), jj.ravel()
        z = depth[jj, ii]
        ok = np.isfinite(z) & (conf[jj, ii] == HIGH_CONFIDENCE) & (z > MIN_DEPTH_M) & (z <= MAX_DEPTH_M)
        if not ok.any():
            continue
        Kd = depth_intrinsics(kf.K, (kf.width, kf.height), (w, h))
        u, v = pixel_centres(ii[ok], jj[ok])
        cam = np.c_[(u - Kd[2]) / Kd[0] * z[ok], (v - Kd[3]) / Kd[1] * z[ok], z[ok]]
        C = M @ opencv_camera_to_world(kf.T)
        hits = cam @ C[:3, :3].T + C[:3, 3]
        origin = C[:3, 3]
        d = hits - origin
        length = np.linalg.norm(d, axis=1)
        ts = np.arange(step, float(length.max()), step)
        frac = ts[None, :] / length[:, None]
        keep = (ts[None, :] < (length - margin)[:, None])
        pts = origin + frac[..., None] * d[:, None, :]
        sel = keep & (pts[..., 1] >= band[0]) & (pts[..., 1] <= band[1])
        out.append(pts[sel][:, [0, 2]])
    return np.vstack(out) if out else np.empty((0, 2))


def ray_free_points(bundle, keyframes, M: np.ndarray, *, stride: int, y_range, step: float, margin: float,
                    voxel: float = 0.05) -> np.ndarray:
    """Like ray_free_samples, but scene-frame (x, y, z) of the free samples within an absolute height range (the 2.5D
    grid judges them against each cell's own floor), thinned to one point per voxel."""
    from namma.conventions import (HIGH_CONFIDENCE, MAX_DEPTH_M, MIN_DEPTH_M, depth_intrinsics,
                                   opencv_camera_to_world, pixel_centres)
    out = []
    w, h = bundle.depth_size
    for kf in keyframes:
        dc = bundle.depth(kf)
        if dc is None:
            continue
        depth, conf = dc
        jj, ii = np.mgrid[stride // 2:h:stride, stride // 2:w:stride]
        ii, jj = ii.ravel(), jj.ravel()
        z = depth[jj, ii]
        ok = np.isfinite(z) & (conf[jj, ii] == HIGH_CONFIDENCE) & (z > MIN_DEPTH_M) & (z <= MAX_DEPTH_M)
        if not ok.any():
            continue
        Kd = depth_intrinsics(kf.K, (kf.width, kf.height), (w, h))
        u, v = pixel_centres(ii[ok], jj[ok])
        cam = np.c_[(u - Kd[2]) / Kd[0] * z[ok], (v - Kd[3]) / Kd[1] * z[ok], z[ok]]
        C = M @ opencv_camera_to_world(kf.T)
        hits = cam @ C[:3, :3].T + C[:3, 3]
        origin = C[:3, 3]
        d = hits - origin
        length = np.linalg.norm(d, axis=1)
        ts = np.arange(step, float(length.max()), step)
        frac = ts[None, :] / length[:, None]
        keep = (ts[None, :] < (length - margin)[:, None])
        pts = origin + frac[..., None] * d[:, None, :]
        sel = keep & (pts[..., 1] >= y_range[0]) & (pts[..., 1] <= y_range[1])
        q = pts[sel]
        if len(q):
            _, first = np.unique(np.floor(q / voxel).astype(np.int64), axis=0, return_index=True)
            out.append(q[first])
    if not out:
        return np.empty((0, 3))
    q = np.vstack(out)
    _, first = np.unique(np.floor(q / voxel).astype(np.int64), axis=0, return_index=True)
    return q[np.sort(first)]


def walked_segments(centres_xz, segments, max_step: float) -> list[dict]:
    """Corridor lines between consecutive keyframes of the same segment (the phone was carried along them)."""
    out = []
    for (a, sa), (b, sb) in zip(zip(centres_xz, segments), list(zip(centres_xz, segments))[1:]):
        if sa == sb and float(np.hypot(*(np.asarray(b) - np.asarray(a)))) <= max_step:
            out.append({"line": [[float(a[0]), float(a[1])], [float(b[0]), float(b[1])]]})
    return out


def build_grid_arkit(fused_xyz, fused_normals, free_xz, seeds_xz, *, edits=None, pinned=None, splat_xyz=None,
                     splat_opacity=None, walked=(), **options) -> Grid:
    """All inputs in the scene frame (already mapped by the one scene matrix). See the section comment above.

    seeds_xz: camera positions (walked); walked: corridor lines between them (`walked_segments`)."""
    o = {**ARKIT_GRID, **options}
    cell = o["cell"]
    xyz = np.asarray(fused_xyz, dtype=np.float64)
    nrm = np.asarray(fused_normals, dtype=np.float64)
    seeds_xz = np.asarray(seeds_xz, dtype=np.float64).reshape(-1, 2)
    floor_pts = (np.abs(xyz[:, 1]) <= o["floorBand"]) & (nrm[:, 1] >= FLOOR_NORMAL_COS)
    origin, shape, was_pinned = pinned_or_extent(pinned, np.vstack([xyz[floor_pts][:, [0, 2]], seeds_xz]), cell, o["pad"])
    band = (xyz[:, 1] >= o["obstacleBand"][0]) & (xyz[:, 1] <= o["obstacleBand"][1])
    floor = _counts(xyz[floor_pts][:, [0, 2]], origin, cell, shape) >= 1
    obstacle = scipy.ndimage.binary_closing(_counts(xyz[band][:, [0, 2]], origin, cell, shape) >= o["minHits"])
    seen_free = _counts(np.asarray(free_xz).reshape(-1, 2), origin, cell, shape) >= 1
    unmeasured = ~seen_free & ~obstacle
    splat_blocked = np.zeros(shape, dtype=bool)
    if splat_xyz is not None and len(splat_xyz):
        s = np.asarray(splat_xyz, dtype=np.float64)
        sb = (s[:, 1] >= o["obstacleBand"][0]) & (s[:, 1] <= o["obstacleBand"][1]) & \
             (np.asarray(splat_opacity) >= o["splatMinOpacity"])
        splat_blocked = (_counts(s[sb][:, [0, 2]], origin, cell, shape) >= o["splatMinHits"]) & unmeasured
    rr, cc = np.mgrid[0:shape[0], 0:shape[1]]
    cx, cz = origin[0] + (cc + 0.5) * cell, origin[1] + (rr + 0.5) * cell
    seed_cells = np.zeros(shape, dtype=bool)
    for sx, sz in seeds_xz:
        seed_cells |= (cx - sx) ** 2 + (cz - sz) ** 2 <= o["seedRadius"] ** 2
    if walked:
        seed_cells |= rasterize_blockers([{**w, "width": 2 * o["seedRadius"]} for w in walked], origin, cell, shape)
    edits = edits or {}
    blocked = rasterize_blockers(edits.get("blockers", []), origin, cell, shape)
    cleared = rasterize_blockers([{"rect": c["rect"]} for c in edits.get("clears", [])], origin, cell, shape)
    hard = obstacle | splat_blocked
    free = ((floor & seen_free) | seed_cells) & ~hard
    k = int(round(o["gapFill"] / 2 / cell))
    if k >= 1:  # fill gaps up to gapFill wide, never across an obstacle
        free = scipy.ndimage.binary_closing(free, structure=_disk(k)) & ~hard
    free = (free | cleared) & ~blocked
    seeds_kept = seed_cells & free
    # Walker-sized reach from the walked path, then drop stray islands (same rules as the video path's build_grid).
    r = int(round(0.25 / cell))
    disk = _disk(r)
    fits = scipy.ndimage.binary_erosion(free, structure=disk)
    lab, _ = scipy.ndimage.label(fits)
    touched = scipy.ndimage.binary_dilation(seeds_kept, structure=disk) & fits
    reach = np.isin(lab, np.setdiff1d(np.unique(lab[touched]), [0]))
    reachable = (free & scipy.ndimage.binary_dilation(reach, structure=disk)) | seeds_kept | (cleared & free)
    out_of_reach = int((free & ~reachable).sum())
    labels, _ = scipy.ndimage.label(reachable)
    keep = np.setdiff1d(np.unique(labels[seeds_kept | (cleared & reachable)]), [0])
    final = np.isin(labels, keep)
    c2 = cell ** 2
    xz_all = xyz[:, [0, 2]]
    outside = int(((xz_all[:, 0] < origin[0]) | (xz_all[:, 1] < origin[1]) |
                   (xz_all[:, 0] >= origin[0] + shape[1] * cell) | (xz_all[:, 1] >= origin[1] + shape[0] * cell)).sum())
    stats = {"cellSize": cell, "source": "fused LiDAR (TSDF)", "walkableM2": round(float(final.sum()) * c2, 2),
             "areas": int(len(keep)), "floorMeasuredM2": round(float(floor.sum()) * c2, 2),
             "bandSeenFreeM2": round(float(seen_free.sum()) * c2, 2),
             "obstacleM2": round(float(obstacle.sum()) * c2, 2),
             "unknownBlockedM2": round(float((~floor & ~seed_cells & ~obstacle).sum()) * c2, 2),
             "floorWithoutFreeBandM2": round(float((floor & ~seen_free & ~obstacle & ~seed_cells).sum()) * c2, 2),
             "splatEvidence": "used" if splat_xyz is not None else "unavailable (no trained splat)",
             "splatBlockedM2": round(float(splat_blocked.sum()) * c2, 4), "splatBlockedCells": int(splat_blocked.sum()),
             "obstacleCells": int(obstacle.sum()),
             "outOfReachM2": round(out_of_reach * c2, 2), "seedCells": int(seed_cells.sum()),
             "walkedSegments": len(walked),
             "blockers": len(edits.get("blockers", [])), "clears": len(edits.get("clears", [])),
             "stairAreas": len(edits.get("stairs", [])), "pinned": was_pinned,
             "fusedPointsOutsideGrid": outside, "options": {k2: v for k2, v in o.items()}}
    return Grid(free=final, origin_x=float(origin[0]), origin_z=float(origin[1]), cell=cell, stats=stats)


def floor_field(fused_xyz, fused_normals, grid: Grid, band: float = 0.30) -> np.ndarray:
    """Per-cell floor height (scene y, metres; NaN where no floor was measured): median of upward-facing fused
    surface points within `band` of y = 0 in each cell. The height-field interface for M7 (D-HEIGHT H-7)."""
    xyz = np.asarray(fused_xyz, dtype=np.float64)
    up = (np.asarray(fused_normals)[:, 1] >= FLOOR_NORMAL_COS) & (np.abs(xyz[:, 1]) <= band)
    h, w = grid.free.shape
    cols = np.floor((xyz[up, 0] - grid.origin_x) / grid.cell).astype(int)
    rows = np.floor((xyz[up, 2] - grid.origin_z) / grid.cell).astype(int)
    ok = (rows >= 0) & (rows < h) & (cols >= 0) & (cols < w)
    out = np.full((h, w), np.nan)
    if ok.any():
        idx = rows[ok] * w + cols[ok]
        ys = xyz[up, 1][ok]
        order = np.argsort(idx, kind="stable")
        idx, ys = idx[order], ys[order]
        starts = np.r_[0, np.flatnonzero(np.diff(idx)) + 1]
        for s, e in zip(starts, np.r_[starts[1:], len(idx)]):
            out.flat[idx[s]] = float(np.median(ys[s:e]))
    return out


def encode_height(heights: np.ndarray, step: float = 0.02) -> tuple[np.ndarray, dict]:
    """height.png values (D-HEIGHT H-1: h = origin + value * step) for a floor field; cells without a measured
    floor get the origin (H-2: no sentinel, heights only count where grid.png is walkable)."""
    finite = np.isfinite(heights)
    origin = float(np.floor(np.nanmin(heights) / step) * step) if finite.any() else 0.0
    values = np.where(finite, np.round((np.nan_to_num(heights, nan=origin) - origin) / step), 0)
    if values.max(initial=0) > 255:
        raise ValueError(f"floor heights span {(values.max()) * step:.2f} m, more than 255 steps of {step} m")
    return values.astype(np.uint8), {"origin": round(origin, 6), "step": step}


def _arkit_args(p):
    p.add_argument("bundle", type=Path)
    p.add_argument("--ingest", type=Path, required=True)
    p.add_argument("--fused", type=Path, required=True, help="fused.ply (V)")
    p.add_argument("--scene", type=Path, required=True, help="scene.json with the scene matrix (align-arkit)")
    p.add_argument("--out-png", type=Path, required=True)
    p.add_argument("--edits", type=optional_path, help="edits.json (blockers, clears, stairs)")
    p.add_argument("--pinned", type=optional_path, help="previous version's scene.json: keep its grid block exactly")
    p.add_argument("--splat", type=optional_path, help="trained splat PLY (V): obstacle evidence where LiDAR is "
                   "unmeasured")
    p.add_argument("--min-opacity", type=float, default=ARKIT_GRID["splatMinOpacity"])
    p.add_argument("--stats", type=optional_path)
    p.add_argument("--height-out", type=optional_path, help="also write the floor field as height.png + JSON here "
                   "(M7 interface; NOT referenced from scene.json in M4)")


def _arkit_run(args) -> int:
    from namma.bundle import final_keyframes, load_stage_input, pose_set_id
    from namma.contracts import validate
    from namma.fuse import read_fused
    M = scene_matrix(read_scene(args.scene))
    ingest = json.loads(args.ingest.read_text())
    b = load_stage_input(args.bundle, ingest)
    used = final_keyframes(b, ingest)  # the FINAL pose set (ARKit unless registered / refined)
    xyz, normals = read_fused(args.fused)
    xyz_s, n_s = apply_matrix(M, xyz), normals @ M[:3, :3].T
    from namma.grid25d import GRID25, GridError, build_grid_25d, encode_values
    cams = apply_matrix(M, np.array([k.center for k in used]))
    up = (n_s[:, 1] >= FLOOR_NORMAL_COS) & (xyz_s[:, 1] <= cams[:, 1].max() - GRID25["floorBelowCameraM"])
    ylo = float(xyz_s[up, 1].min()) if up.any() else 0.0
    yhi = float(xyz_s[up, 1].max()) if up.any() else 0.0
    free_xyz = ray_free_points(b, used, M, stride=ARKIT_GRID["rayStride"],
                               y_range=(ylo + GRID25["obstacleBand"][0], yhi + GRID25["obstacleBand"][1]),
                               step=ARKIT_GRID["cell"] / 2, margin=0.10)
    walked = walked_segments(cams[:, [0, 2]], [k.segment for k in used], ARKIT_GRID["maxWalkedStep"])
    edits = json.loads(args.edits.read_text()) if args.edits and args.edits.exists() else None
    if edits:
        problems = validate("edits", edits)
        if problems:
            print("!! edits.json is invalid: " + "; ".join(map(str, problems)))
            return 1
    pinned = read_scene(args.pinned).get("grid") if args.pinned and args.pinned.exists() else None
    sx = so = None
    if args.splat and args.splat.exists():
        s = read_splats(args.splat)
        sx, so = apply_matrix(M, s.xyz), s.opacity
    try:
        grid, walk_h, hmeta = build_grid_25d(xyz_s, n_s, free_xyz, cams, edits=edits, pinned=pinned, splat_xyz=sx,
                                             splat_opacity=so, walked=walked, splatMinOpacity=args.min_opacity)
    except GridError as e:
        print(f"!! grid-arkit: {e}")
        return 1
    save_grid_png(grid, args.out_png)
    write_grid_json(args.out_png.parent, grid_meta(grid, url=args.out_png.name))
    st = dict(grid.stats)
    st["poseSetId"] = pose_set_id(ingest)
    if pinned:
        from namma.contracts import grid_bounds_problems
        st["boundsProblems"] = [str(p) for p in grid_bounds_problems(pinned, grid_meta(grid, url=args.out_png.name))]
    # M7: height.png is active (D-HEIGHT H-1/H-7): next to grid.png, referenced from scene.json `height`
    values = encode_values(walk_h, hmeta)
    hpath = args.out_png.parent / "height.png"
    Image.fromarray(values, mode="L").save(hpath)
    if args.height_out:  # work-folder copy (M4 interface, kept)
        args.height_out.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(values, mode="L").save(args.height_out)
        args.height_out.with_suffix(".json").write_text(json.dumps({**hmeta, "url": "height.png"}))
    st["heightField"] = {"written": str(hpath), **hmeta}
    if args.stats:
        args.stats.write_text(json.dumps(st, indent=1))
    from namma.contracts import NAV_DEFAULTS
    from namma.scene import update_optional
    update_scene(args.scene, grid=grid_meta(grid, url=args.out_png.name))
    extra = {"edits": {"url": args.edits.name}} if args.edits and args.edits.exists() else {}
    # the viewer and the app read stair areas (and the edits the grid applied) through scene.json `edits`
    update_optional(args.scene, height={"url": "height.png", "origin": hmeta["origin"], "step": hmeta["step"]},
                    nav={k: NAV_DEFAULTS[k] for k in ("agentRadius", "clearance", "maxRise", "riseWindow")}, **extra)
    rng = st["heightRangeM"]
    print(f"grid-arkit: {grid.free.shape[1]}x{grid.free.shape[0]} cells{' (pinned)' if pinned else ''}, walkable "
          f"{st['walkableM2']} m² in {st['areas']} area(s), floor heights {rng[0] if rng else 'n/a'}..{rng[1] if rng else 'n/a'} m "
          f"(height.png origin {hmeta['origin']}, step {hmeta['step']}); obstacles {st['obstacleM2']} m², splat evidence "
          f"{st['splatEvidence']} -> {args.out_png}")
    return 0


COMMANDS.append(("grid-arkit", _arkit_args, _arkit_run))
