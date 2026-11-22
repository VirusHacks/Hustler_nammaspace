"""Map the COLMAP frame to the viewer world: Y-up, metres, floor at y=0, origin under the first camera."""

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from namma.capture import camera_height, optional_float, optional_path, overhead_names
from namma.cli import COMMANDS
from namma.colmap_io import CameraPose, read_images_txt
from namma.ply_io import read_splats
from namma.scene import update_scene

Y_UP = np.array([0.0, 1.0, 0.0])
EYE_RANGE = (1.2, 1.7)  # metres: viewer eye height stays plausible even for odd capture heights


def eye_height(camera_height_m: float) -> float:
    """Viewer eye height = the height the phone filmed from, so nothing unfilmed (furniture tops) is in view."""
    return round(float(np.clip(camera_height_m, *EYE_RANGE)), 3)


@dataclass
class Alignment:
    matrix: np.ndarray  # 4x4, COLMAP -> world
    scale: float
    spawn: dict
    stats: dict = field(default_factory=dict)


class FloorError(RuntimeError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def rotation_to_y_up(up: np.ndarray) -> np.ndarray:
    u = np.asarray(up, dtype=np.float64)
    u = u / np.linalg.norm(u)
    axis = np.cross(u, Y_UP)
    s, c = np.linalg.norm(axis), float(u @ Y_UP)
    if s < 1e-12:
        return np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])  # pi about +X when antiparallel
    k = axis / s
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + s * K + (1 - c) * (K @ K)


def estimate_up(poses: list[CameraPose]) -> np.ndarray:
    m = np.mean([p.up for p in poses], axis=0)
    return m / np.linalg.norm(m)


def estimate_floor_height(heights: np.ndarray, cam_median: float, n_bins: int = 200) -> float:
    """Peak of the lowest dense band of splat heights below the cameras (scale-free)."""
    h = heights[heights < cam_median]
    lo = float(np.percentile(h, 0.5))
    if lo >= cam_median:
        return lo
    counts, edges = np.histogram(h, bins=n_bins, range=(lo, cam_median))
    smooth = np.convolve(counts, np.ones(3) / 3, mode="same")
    i = int(np.argmax(smooth >= 0.3 * smooth.max()))
    while i + 1 < n_bins and smooth[i + 1] >= smooth[i]:  # climb from the band's lower edge to its peak
        i += 1
    return float((edges[i] + edges[i + 1]) / 2)


def apply_matrix(M: np.ndarray, xyz: np.ndarray) -> np.ndarray:
    return xyz @ M[:3, :3].T + M[:3, 3]


def matrix_to_json(M: np.ndarray) -> list[float]:
    return [float(v) for v in M.T.ravel()]  # column-major, three.js Matrix4.fromArray order


def yaw_from_forward(fwd_world: np.ndarray) -> float:
    return float(np.arctan2(-fwd_world[0], -fwd_world[2]))


def floor_plane_normal(points: np.ndarray, floor: float, band: float) -> np.ndarray | None:
    """Least-squares plane y = a·x + b·z + c through near-floor points, refit on inliers; unit normal or None."""
    plane = np.array([0.0, 0.0, floor])
    for width in (band, band / 3):
        pred = points[:, 0] * plane[0] + points[:, 2] * plane[1] + plane[2]
        sel = np.abs(points[:, 1] - pred) < width
        if sel.sum() < 200:
            return None
        A = np.c_[points[sel, 0], points[sel, 2], np.ones(int(sel.sum()))]
        plane, *_ = np.linalg.lstsq(A, points[sel, 1], rcond=None)
    n = np.array([-plane[0], 1.0, -plane[1]])
    return n / np.linalg.norm(n)


def manhattan_yaw(xz: np.ndarray, step_deg: float = 1.0, max_points: int = 20000) -> float:
    """Angle (rad, from +x toward +z) of the floor footprint's min-area bounding box (1–99 % extents)."""
    if len(xz) > max_points:
        xz = xz[np.random.default_rng(0).choice(len(xz), max_points, replace=False)]
    c = xz - xz.mean(axis=0)
    best = (np.inf, 0.0)
    for a in np.deg2rad(np.arange(0, 90, step_deg)):
        pu = c @ np.array([np.cos(a), np.sin(a)])
        pv = c @ np.array([-np.sin(a), np.cos(a)])
        area = np.subtract(*np.percentile(pu, [99, 1])) * np.subtract(*np.percentile(pv, [99, 1]))
        if area < best[0]:
            best = (area, float(a))
    return best[1]


def rotation_about_y(a: float) -> np.ndarray:
    """Turns the x/z direction (cos a, sin a) onto +x."""
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])


def reference_height(heights: np.ndarray, use: np.ndarray, width_frac: float = 0.25) -> tuple[float, np.ndarray]:
    """Median camera height above the floor over the main (densest) height cluster of the `use` cameras.

    Loop C frames that weren't marked, people crouching or reaching up: anything outside a window of
    width_frac × median height around the densest cluster is left out. Returns (height, mask of cameras used).
    """
    h = np.asarray(heights, dtype=np.float64)
    use = np.asarray(use, dtype=bool)
    if not use.any():
        use = np.ones(len(h), dtype=bool)
    width = width_frac * max(float(np.median(h[use])), 1e-9)
    s = np.sort(h[use])
    ends = np.searchsorted(s, s + width, side="right")
    i = int(np.argmax(ends - np.arange(len(s))))
    kept = use & (h >= s[i]) & (h <= s[i] + width)
    return float(np.median(h[kept])), kept


def floor_problems(cam_heights, floor_xz, cam_xz, unit, min_above=0.95, min_cover=0.25) -> tuple[list[str], dict]:
    """Sanity of a detected floor (scale-free; `unit` = reference camera height above it).

    The floor must sit clearly below almost every camera, and be a large plane under the walked area:
    a table top or a rug island covers little of the area around the camera path.
    """
    above = float(np.mean(np.asarray(cam_heights) > 0.25 * unit))
    cell = 0.25 * unit
    lo = cam_xz.min(axis=0) - 0.5 * unit
    shape = np.maximum(np.ceil((cam_xz.max(axis=0) + 0.5 * unit - lo) / cell).astype(int), 1)
    idx = np.floor((np.asarray(floor_xz).reshape(-1, 2) - lo) / cell).astype(int)
    ok = (idx >= 0).all(axis=1) & (idx < shape).all(axis=1)
    covered = np.zeros(shape, dtype=bool)
    covered[idx[ok, 0], idx[ok, 1]] = True
    cover = float(covered.mean())
    problems = []
    if above < min_above:
        problems.append(f"only {above:.0%} of the cameras are clearly above the detected floor (expected ≥ {min_above:.0%})")
    if cover < min_cover:
        problems.append(f"the detected floor covers only {cover:.0%} of the area around the camera path "
                        f"(expected ≥ {min_cover:.0%}): it may be a table top or a rug, or the floor was barely filmed")
    return problems, {"camerasAboveFloor": round(above, 3), "floorCoverage": round(cover, 3)}


def compute_alignment(poses, splat_xyz, splat_opacity, cam_height_m, max_tilt_deg=10.0, overhead=frozenset(),
                      check_floor=True, min_opacity=0.5) -> Alignment:
    """overhead: names of Loop C frames (camera above the head), left out of gravity and height statistics.

    min_opacity: splats more opaque than this find the floor (MCMC-trained splats need ~0.1: their floors are
    semi-transparent layers).
    """
    poses = sorted(poses, key=lambda p: p.name)
    centers = np.array([p.center for p in poses])
    chest = np.array([p.name not in overhead for p in poses])
    if not chest.any():
        chest[:] = True
    opaque = splat_xyz[splat_opacity > min_opacity]
    R = rotation_to_y_up(estimate_up([p for p, c in zip(poses, chest) if c]))  # camera 'up' is only roughly gravity...
    for refine in (True, False):
        cams, splats = centers @ R.T, opaque @ R.T
        floor = estimate_floor_height(splats[:, 1], float(np.median(cams[chest, 1])))
        ref, kept = reference_height(cams[:, 1] - floor, chest)
        if not refine:
            break
        n = floor_plane_normal(splats, floor, band=0.3 * ref)  # ...so level the floor plane
        if n is None or np.degrees(np.arccos(np.clip(n[1], -1, 1))) > max_tilt_deg:
            break
        R = rotation_to_y_up(n) @ R
    near_floor = np.abs(splats[:, 1] - floor) < 0.1 * ref
    problems, floor_stats = floor_problems(cams[:, 1] - floor, splats[near_floor][:, [0, 2]], cams[chest][:, [0, 2]], ref)
    if problems and check_floor:
        raise FloorError(problems)
    if near_floor.sum() >= 200:  # square the walls to the axes: clean plans, minimap and wall rects
        R = rotation_about_y(manhattan_yaw(splats[near_floor][:, [0, 2]])) @ R
        cams = centers @ R.T
    s = cam_height_m / ref
    origin = np.array([cams[0, 0], floor, cams[0, 2]])
    M = np.eye(4)
    M[:3, :3] = s * R
    M[:3, 3] = -s * origin
    spawn = {"x": 0.0, "z": 0.0, "yaw": yaw_from_forward(R @ poses[0].forward)}
    stats = {"cameras": len(poses), "overheadMarked": int((~chest).sum()) if not chest.all() else 0,
             "heightOutliersDropped": int((chest & ~kept).sum()), "camerasForHeight": int(kept.sum()),
             "floorCheck": "ok" if not problems else "skipped: " + "; ".join(problems), **floor_stats}
    return Alignment(matrix=M, scale=float(s), spawn=spawn, stats=stats)


def _add_arguments(p):
    p.add_argument("--images", type=Path, help="COLMAP images.txt")
    p.add_argument("--ply", type=Path, help="trained splat PLY (COLMAP frame)")
    p.add_argument("--cam-height", type=optional_float, help="phone height above floor while filming, metres "
                   "(overrides capture.json)")
    p.add_argument("--capture", type=optional_path, help="capture.json (cameraHeight)")
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--splat-url", default="splat.spz")
    p.add_argument("--name", default="home")
    p.add_argument("--frames", type=optional_path, help="frames.json: Loop C frames are left out of height stats")
    p.add_argument("--skip-floor-check", action="store_true", help="continue even if the detected floor looks wrong")
    p.add_argument("--min-opacity", type=float, default=0.5, help="splats above this opacity find the floor "
                   "(0.1 for MCMC-trained splats)")
    p.add_argument("--stats", type=optional_path, help="write alignment statistics (JSON) for the report")
    p.add_argument("--identity", action="store_true", help="splat is already in world frame (manual fallback)")
    p.add_argument("--spawn", help="X,Z spawn for --identity")


def _run(args) -> int:
    if args.identity:
        x, z = (float(v) for v in (args.spawn or "0,0").split(","))
        M, spawn, cam_height = np.eye(4), {"x": x, "z": z, "yaw": 0.0}, None
    else:
        if not (args.images and args.ply):
            raise SystemExit("align needs --images, --ply and --cam-height or --capture (or --identity)")
        cam_height, source = camera_height(args.cam_height, args.capture)
        print(f"camera height {cam_height} m (from {source})")
        splats = read_splats(args.ply)
        try:
            a = compute_alignment(read_images_txt(args.images), splats.xyz, splats.opacity, cam_height,
                                  overhead=overhead_names(args.frames), check_floor=not args.skip_floor_check,
                                  min_opacity=args.min_opacity)
        except FloorError as e:
            print("align FAILED: the detected floor doesn't look like the real floor:", file=sys.stderr)
            for p in e.problems:
                print(f"  - {p}", file=sys.stderr)
            print("  Check the capture covered the floor (SOP Loop C). If the floor is right after all, rerun with "
                  "FLOOR_CHECK=0 (align --skip-floor-check).", file=sys.stderr)
            return 1
        M, spawn = a.matrix, a.spawn
        st = a.stats
        print(f"scale {a.scale:.4f} m/unit · height from {st['camerasForHeight']} of {st['cameras']} cameras "
              f"({st['overheadMarked']} Loop C frames left out, {st['heightOutliersDropped']} height outliers dropped) · "
              f"floor check {st['floorCheck']}")
        if args.stats:
            args.stats.write_text(json.dumps({**st, "scale": a.scale, "cameraHeight": cam_height,
                                              "cameraHeightSource": source}, indent=1))
    scale = {"metresPerUnit": float(np.linalg.norm(M[:3, 0])), "source": "identity" if args.identity
             else "cameraHeight", "tapeFactor": 1.0}
    extra = {}
    if cam_height is not None:
        scale["cameraHeight"] = cam_height  # median filming height in metres (scale is set from it)
        extra["eyeHeight"] = eye_height(cam_height)
        print(f"eye height {extra['eyeHeight']} m (camera height {cam_height} m, clamped to {EYE_RANGE[0]}–{EYE_RANGE[1]} m)")
    update_scene(args.scene, name=args.name, splat={"url": args.splat_url, "matrix": matrix_to_json(M)}, spawn=spawn,
                 scale=scale, **extra)
    print(f"wrote {args.scene}")
    return 0


COMMANDS.append(("align", _add_arguments, _run))


# --- M4: ARKit alignment (Architecture 5.1, 6.2 `align_arkit()`); the camera-height path above is untouched ---------

UP_NORMAL_COS = np.cos(np.radians(25))  # (P) a fused surface counts as horizontal, facing up, within 25° of +Y


def floor_from_geometry(xyz, normals, cam_y_median: float) -> tuple[float, np.ndarray]:
    """Lowest supported horizontal surface below the cameras (5.3 step 4): (floor y in V, mask of floor points).

    Upward-facing fused surface points below the median camera height are histogrammed; the floor is the peak of
    the lowest dense band (`estimate_floor_height`, shared with the video path), refined to the median of the
    points within 3 cm of it. ARKit's world is gravity-aligned, so the floor is never re-levelled here: its tilt is
    only measured and reported.
    """
    up = (normals[:, 1] >= UP_NORMAL_COS) & (xyz[:, 1] < cam_y_median)
    if up.sum() < 50:
        raise FloorError([f"only {int(up.sum())} upward-facing fused surface points below the cameras: the floor "
                          "was not measured (point the phone at the floor while walking, SOP)"])
    peak = estimate_floor_height(xyz[up, 1], cam_y_median)
    near = up & (np.abs(xyz[:, 1] - peak) < 0.03)
    return float(np.median(xyz[near, 1])), near


def floor_tilt_deg(points: np.ndarray) -> float | None:
    """Tilt of the least-squares plane through floor points against gravity (degrees), for the report."""
    if len(points) < 50:
        return None
    A = np.c_[points[:, 0], points[:, 2], np.ones(len(points))]
    (a, b, _), *_ = np.linalg.lstsq(A, points[:, 1], rcond=None)
    return float(np.degrees(np.arctan(np.hypot(a, b))))


def wall_yaw(normals: np.ndarray, min_points: int = 200, min_strength: float = 0.3) -> tuple[float | None, float]:
    """Dominant wall direction (rad, from +x toward +z, in (-45°, 45°]) from fused vertical-surface normals.

    Each near-vertical normal votes with angle 4θ (walls 90° apart agree); returns (yaw or None, strength 0-1).
    Robust to a partly captured floor, unlike a footprint bounding box.
    """
    n = np.asarray(normals, dtype=np.float64)
    side = np.abs(n[:, 1]) < 0.3
    if side.sum() < min_points:
        return None, 0.0
    th = np.arctan2(n[side, 2], n[side, 0])
    w = np.hypot(n[side, 0], n[side, 2])
    c, s_ = float(np.sum(w * np.cos(4 * th))), float(np.sum(w * np.sin(4 * th)))
    strength = float(np.hypot(c, s_) / w.sum())
    if strength < min_strength:
        return None, strength
    return float(np.arctan2(s_, c) / 4), strength  # in (-45°, 45°]: the smallest rotation that squares the walls


def align_arkit(fused_xyz, fused_normals, cam_centers, first_forward, check_floor: bool = True) -> Alignment:
    """V (the reference zone's ARKit world) -> scene world: yaw + translation only, scale exactly 1.

    Y stays gravity up (ARKit). The floor (lowest supported surface) moves to y = 0; the first used camera's
    position moves to x = z = 0; the yaw squares the walls to the axes (dominant fused wall normal; the floor
    footprint's `manhattan_yaw`, shared with the video path, only when too few wall surfaces were measured). Spawn = (0, 0) facing the first camera's direction. Every spatial artefact (splat, fused geometry,
    grid, POIs, views, tour) is mapped with this one matrix: nothing is aligned independently.
    """
    xyz = np.asarray(fused_xyz, dtype=np.float64)
    cams = np.asarray(cam_centers, dtype=np.float64).reshape(-1, 3)
    floor, near = floor_from_geometry(xyz, np.asarray(fused_normals, dtype=np.float64), float(np.median(cams[:, 1])))
    heights = cams[:, 1] - floor
    ref = float(np.median(heights))
    problems, floor_stats = floor_problems(heights, xyz[near][:, [0, 2]], cams[:, [0, 2]], ref)
    if problems and check_floor:
        raise FloorError(problems)
    yaw, strength = wall_yaw(fused_normals)
    yaw_source = f"wall normals (strength {strength:.2f})"
    if yaw is None:
        yaw, yaw_source = (manhattan_yaw(xyz[near][:, [0, 2]]), "floor footprint") if near.sum() >= 200 else (0.0, "none")
    R = rotation_about_y(yaw)
    origin = np.array([cams[0, 0], floor, cams[0, 2]])
    M = np.eye(4)
    M[:3, :3] = R
    M[:3, 3] = -R @ origin
    spawn = {"x": 0.0, "z": 0.0, "yaw": yaw_from_forward(R @ np.asarray(first_forward, dtype=np.float64))}
    tilt = floor_tilt_deg(xyz[near])
    stats = {"method": "arkit", "floorYInV": round(floor, 4), "floorPoints": int(near.sum()),
             "floorTiltDeg": round(tilt, 3) if tilt is not None else None, "yawDeg": round(float(np.degrees(yaw)), 3), "yawSource": yaw_source,
             "cameras": len(cams), "cameraHeightMedian": round(ref, 4), "scale": 1.0,
             "floorCheck": "ok" if not problems else "skipped: " + "; ".join(problems), **floor_stats}
    return Alignment(matrix=M, scale=1.0, spawn=spawn, stats=stats)


def _arkit_args(p):
    p.add_argument("bundle", type=Path)
    p.add_argument("--ingest", type=Path, required=True, help="ingest.json (keyframes used)")
    p.add_argument("--fused", type=Path, required=True, help="fused.ply (V)")
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--splat-url", default="splat.spz")
    p.add_argument("--stats", type=optional_path)
    p.add_argument("--skip-floor-check", action="store_true")
    p.add_argument("--spawn", help="X,Z[,YAW_DEG] scene-frame start position overriding the first camera position "
                                   "(captures that begin outside the space, e.g. in a doorway)")


def _arkit_run(args) -> int:
    from namma.bundle import final_keyframes, load_stage_input, pose_set_id
    from namma.fuse import read_fused
    spawn = None
    if args.spawn is not None:
        try:
            spawn = [float(part) for part in args.spawn.split(",")]
        except ValueError:
            spawn = []
        if len(spawn) not in (2, 3) or not np.isfinite(spawn).all():
            print("align-arkit: --spawn needs finite X,Z or X,Z,YAW_DEG", file=sys.stderr)
            return 2
    ingest = json.loads(args.ingest.read_text())
    b = load_stage_input(args.bundle, ingest)
    used = final_keyframes(b, ingest)  # the FINAL pose set (ARKit unless registered / refined)
    xyz, normals = read_fused(args.fused)
    try:
        a = align_arkit(xyz, normals, [k.center for k in used], used[0].forward, check_floor=not args.skip_floor_check)
    except FloorError as e:
        print("align-arkit FAILED: the floor could not be found in the fused LiDAR geometry:", file=sys.stderr)
        for p in e.problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    st = a.stats
    if spawn is not None:
        x, z = spawn[:2]
        a.spawn.update(x=x, z=z)
        st["spawnOverride"] = {"x": x, "z": z}
        if len(spawn) == 3:
            a.spawn["yaw"] = float(np.radians(spawn[2]))
            st["spawnOverride"]["yawDeg"] = spawn[2]
    eye = eye_height(st["cameraHeightMedian"])
    scale = {"metresPerUnit": 1.0, "source": "arkit", "tapeFactor": 1.0}
    update_scene(args.scene, name=args.name, splat={"url": args.splat_url, "matrix": matrix_to_json(a.matrix)},
                 spawn=a.spawn, scale=scale, eyeHeight=eye)
    if args.stats:
        args.stats.write_text(json.dumps({**st, "eyeHeight": eye, "matrix": matrix_to_json(a.matrix),
                                          "poseSetId": pose_set_id(ingest)}, indent=1))
    print(f"align-arkit: floor at y = {st['floorYInV']} m in V (tilt {st['floorTiltDeg']}°), yaw {st['yawDeg']}°, "
          f"scale 1 (metric), eye height {eye} m (camera {st['cameraHeightMedian']} m) -> {args.scene}")
    return 0


COMMANDS.append(("align-arkit", _arkit_args, _arkit_run))
