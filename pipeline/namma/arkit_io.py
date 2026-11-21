"""ARKit bundle -> COLMAP text model in the venue frame V = the zone's ARKit world (Architecture 5.1, 6.2 `arkit_io`).

Conventions live in namma.conventions (single place; CAP-P1/P2/P3 stay provisional there):
  ARKit world   right-handed, +Y up, metres, origin = session start
  ARKit camera  +X right, +Y up, looks down -Z (frames.jsonl `transform` = camera -> world, column-major)
  COLMAP/OpenCV +X right, +Y down, looks down +Z
  R_cv = R_arkit . diag(1, -1, -1), then inverted to world -> camera for images.txt.
Images stay in native landscape orientation; intrinsics are per frame (one PINHOLE camera per frame); depth
intrinsics are the image intrinsics scaled to the depth map size (256 x 192). Pixel coordinates use COLMAP's
pixel-corner origin (pixel (i, j) centre at (i + 0.5, j + 0.5)).

M0: the conversions and `write_colmap_text_model` (poses only).
M4: `build_colmap_model`, the training dataset: per-frame cameras, ARKit poses (metric, never re-estimated: no SfM
runs on ARKit input), and LiDAR points with z-tested tracks. A point is back-projected from one keyframe's
high-confidence depth through that frame's own pose and scaled intrinsics; it is added to another keyframe's track
only if it projects inside that image AND that keyframe's own high-confidence depth at the projected pixel agrees
with the point's predicted depth (z-test), and so do the 2x2 depth pixels around the projection (no depth edge).
Anything else (outside the frame, behind the camera, no depth there, low confidence, occluded, disoccluded, at a
depth edge) is rejected and counted by reason.
"""

import json
import os
import shutil
from pathlib import Path

import numpy as np

from namma.conventions import (ARKIT_TO_CV, HIGH_CONFIDENCE, MAX_DEPTH_M, MIN_DEPTH_M, PROVISIONAL,  # noqa: F401
                               depth_intrinsics, matrix_from_column_major, opencv_camera_to_world, pixel_centres,
                               pixel_index, world_to_opencv_camera)


def arkit_to_colmap(transform) -> tuple[np.ndarray, np.ndarray]:
    """ARKit camera->world transform -> COLMAP world->camera (R_cw, t_cw)."""
    T = matrix_from_column_major(transform) if np.asarray(transform).shape == (16,) else np.asarray(transform, float)
    R_cv = T[:3, :3] @ ARKIT_TO_CV   # camera (OpenCV axes) -> world
    C = T[:3, 3]
    R_cw = R_cv.T
    return R_cw, -R_cw @ C


def rotmat_to_qvec(R: np.ndarray) -> np.ndarray:
    """Rotation matrix -> unit quaternion (w, x, y, z) with w >= 0, COLMAP's order."""
    R = np.asarray(R, dtype=np.float64)
    K = np.array([
        [R[0, 0] - R[1, 1] - R[2, 2], R[1, 0] + R[0, 1], R[2, 0] + R[0, 2], R[2, 1] - R[1, 2]],
        [R[1, 0] + R[0, 1], R[1, 1] - R[0, 0] - R[2, 2], R[2, 1] + R[1, 2], R[0, 2] - R[2, 0]],
        [R[2, 0] + R[0, 2], R[2, 1] + R[1, 2], R[2, 2] - R[0, 0] - R[1, 1], R[1, 0] - R[0, 1]],
        [R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1], R[0, 0] + R[1, 1] + R[2, 2]],
    ]) / 3.0
    w, v = np.linalg.eigh(K)
    x, y, z, qw = v[:, np.argmax(w)]
    q = np.array([qw, x, y, z])
    return -q if q[0] < 0 else q


def read_depth(path: Path, width: int, height: int) -> np.ndarray:
    """Raw little-endian float32 z-depth (metres), row-major."""
    return np.fromfile(path, dtype="<f4").reshape(height, width).astype(np.float64)


def read_confidence(path: Path, width: int, height: int) -> np.ndarray:
    return np.fromfile(path, dtype=np.uint8).reshape(height, width)


def unproject_depth(depth: np.ndarray, K_depth, pixels) -> np.ndarray:
    """Depth pixels [(i, j), ...] -> points in ARKit camera coordinates (x right, y up, z back), metres."""
    fx, fy, cx, cy = K_depth
    ij = np.asarray(pixels, dtype=np.int64).reshape(-1, 2)
    z = depth[ij[:, 1], ij[:, 0]]
    u, v = pixel_centres(ij[:, 0], ij[:, 1])  # [P] CAP-P3 pixel-corner origin
    x_cv = (u - cx) / fx * z
    y_cv = (v - cy) / fy * z
    return np.c_[x_cv, y_cv, z] @ ARKIT_TO_CV  # OpenCV -> ARKit camera axes (diag is its own inverse)


def camera_to_world(transform, points_cam) -> np.ndarray:
    """ARKit camera coordinates -> ARKit world through the frame's camera->world transform."""
    T = matrix_from_column_major(transform)
    p = np.asarray(points_cam, dtype=np.float64).reshape(-1, 3)
    return p @ T[:3, :3].T + T[:3, 3]


def write_colmap_text_model(frames: list[dict], out_dir: Path) -> dict[str, int]:
    """cameras.txt (one PINHOLE camera per frame), images.txt (empty 2D-point lines), empty points3D.txt.

    Returns {frame id: image id}. Image NAME is the frame's image path relative to the bundle.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cams = ["# Camera list with one line of data per camera:", "#   CAMERA_ID, MODEL, WIDTH, HEIGHT, PARAMS[]"]
    imgs = ["# Image list with two lines of data per image:",
            "#   IMAGE_ID, QW, QX, QY, QZ, TX, TY, TZ, CAMERA_ID, NAME", "#   POINTS2D[] as (X, Y, POINT3D_ID)"]
    ids = {}
    for n, f in enumerate(frames, start=1):
        fx, fy, cx, cy = f["intrinsics"]
        cams.append(f"{n} PINHOLE {f['width']} {f['height']} {fx!r} {fy!r} {cx!r} {cy!r}")
        R_cw, t = arkit_to_colmap(f["transform"])
        q = rotmat_to_qvec(R_cw)
        imgs.append(f"{n} {' '.join(repr(float(v)) for v in q)} {' '.join(repr(float(v)) for v in t)} {n} {f['image']}")
        imgs.append("")
        ids[f["id"]] = n
    (out / "cameras.txt").write_text("\n".join(cams) + "\n")
    (out / "images.txt").write_text("\n".join(imgs) + "\n")
    (out / "points3D.txt").write_text("# 3D point list (LiDAR points with z-tested tracks: M4)\n")
    return ids


def project_colmap(R_cw: np.ndarray, t_cw: np.ndarray, params, points_world) -> np.ndarray:
    """PINHOLE projection of world points through a COLMAP pose; returns (N, 3) of u, v, depth."""
    fx, fy, cx, cy = params
    p = np.asarray(points_world, dtype=np.float64).reshape(-1, 3) @ np.asarray(R_cw).T + np.asarray(t_cw)
    return np.c_[fx * p[:, 0] / p[:, 2] + cx, fy * p[:, 1] / p[:, 2] + cy, p[:, 2]]


# --- M4: training dataset with LiDAR points and z-tested tracks ---------------------------------------------------

TRACK_DEFAULTS = {
    "stride": 4,            # (P) sample every 4th depth pixel in both directions
    "voxel": 0.02,          # (P) one LiDAR point per 2 cm voxel (first sample in keyframe order wins)
    "zAbs": 0.05,           # (P) z-test: |predicted - measured| <= max(zAbs, zRel * measured depth)
    "zRel": 0.03,
    "minTrack": 2,          # (P) a point must be confirmed by at least this many keyframes (incl. its own)
    "maxDepth": MAX_DEPTH_M,  # [A] 5.3 range, high confidence only
}


def image_name(kf) -> str:
    """Flat image name in the dataset's images/ folder (stable: the keyframe's own file name). Keyframes of a
    multi-zone venue (namma.venue) are prefixed with their zone, so zone-1 and zone-2 `kf_0000.jpg` never collide."""
    name = Path(kf.image).name
    return f"{kf.zone}__{name}" if getattr(kf, "zone", None) else name


def image_id(kf) -> int:
    """Stable COLMAP image / camera id: position in frames.jsonl + 1 (independent of which keyframes are used). For a
    multi-zone venue the position is venue-wide: zones in input order, each zone's frames.jsonl order (namma.venue)."""
    return kf.index + 1


def sample_lidar_points(bundle, keyframes, *, stride: int, max_depth: float):
    """High-confidence depth samples of every keyframe -> world points (V) with their source keyframe and pixel."""
    pts, src, pix = [], [], []
    w, h = bundle.depth_size
    for n, kf in enumerate(keyframes):
        dc = bundle.depth(kf)
        if dc is None:
            continue
        depth, conf = dc
        jj, ii = np.mgrid[stride // 2:h:stride, stride // 2:w:stride]
        ii, jj = ii.ravel(), jj.ravel()
        z = depth[jj, ii]
        ok = np.isfinite(z) & (conf[jj, ii] == HIGH_CONFIDENCE) & (z > MIN_DEPTH_M) & (z <= max_depth)
        if not ok.any():
            continue
        Kd = depth_intrinsics(kf.K, (kf.width, kf.height), (w, h))
        u, v = pixel_centres(ii[ok], jj[ok])
        cam = np.c_[(u - Kd[2]) / Kd[0] * z[ok], (v - Kd[3]) / Kd[1] * z[ok], z[ok]]  # OpenCV camera axes
        C = opencv_camera_to_world(kf.T)
        pts.append(cam @ C[:3, :3].T + C[:3, 3])
        src.append(np.full(int(ok.sum()), n))
        pix.append(np.c_[ii[ok], jj[ok]])
    if not pts:
        return np.empty((0, 3)), np.empty(0, int), np.empty((0, 2), int)
    return np.vstack(pts), np.concatenate(src), np.vstack(pix)


def voxel_first(points: np.ndarray, voxel: float) -> np.ndarray:
    """Indices of the first point (in input order) in each occupied voxel, in input order (deterministic)."""
    if not len(points):
        return np.empty(0, int)
    keys = np.floor(points / voxel).astype(np.int64)
    _, first = np.unique(keys, axis=0, return_index=True)
    return np.sort(first)


def z_test(bundle, kf, points: np.ndarray, *, z_abs: float, z_rel: float, depth_cache=None):
    """Observation of world points in one keyframe: (accepted mask, u, v, reason counts).

    Accepted = inside the image, in front of the camera, and the keyframe's own high-confidence depth at the
    projected depth pixel agrees with the predicted depth, and so do its 2x2 neighbours (no depth edge). Reasons:
    outside, behind, noDepth, lowConfidence, occluded (measured nearer: something is in front), disoccluded (measured
    farther: the point is not there), depthEdge (agrees at the pixel but not across the 2x2 neighbourhood).
    """
    W = world_to_opencv_camera(kf.T)
    pc = points @ W[:3, :3].T + W[:3, 3]
    z = pc[:, 2]
    fx, fy, cx, cy = kf.K
    with np.errstate(divide="ignore", invalid="ignore"):
        u, v = fx * pc[:, 0] / z + cx, fy * pc[:, 1] / z + cy
    behind = ~(z > MIN_DEPTH_M)
    inside = ~behind & (u >= 0) & (u < kf.width) & (v >= 0) & (v < kf.height)
    reasons = {"behind": int(behind.sum()), "outside": int((~behind & ~inside).sum())}
    accepted = np.zeros(len(points), dtype=bool)
    dc = depth_cache.get(kf.id) if depth_cache is not None else bundle.depth(kf)
    if dc is None:
        reasons["noDepth"] = int(inside.sum())
        return accepted, u, v, reasons
    depth, conf = dc
    dw, dh = bundle.depth_size
    sx, sy = dw / kf.width, dh / kf.height  # [P] CAP-P3: depth pixel = image coordinate x (depth / image size)
    ud, vd = np.where(inside, u, 0) * sx, np.where(inside, v, 0) * sy
    di, dj = pixel_index(ud, vd)
    di, dj = np.clip(di, 0, dw - 1), np.clip(dj, 0, dh - 1)
    zm = depth[dj, di]
    high = inside & np.isfinite(zm) & (conf[dj, di] == HIGH_CONFIDENCE)
    reasons["lowConfidence"] = int((inside & ~high).sum())
    tol = np.maximum(z_abs, z_rel * np.where(np.isfinite(zm), zm, 0))
    diff = z - zm
    agrees = high & (np.abs(diff) <= tol)
    # Depth edges: the 2x2 depth pixels around the projection must agree too. At a silhouette one coarse depth pixel
    # straddles the occluder and the background, so the nearest pixel alone can vouch for a hidden point.
    i0, j0 = pixel_index(ud - 0.5, vd - 0.5)  # [P] CAP-P3: neighbours of the pixel-corner position
    edge = np.zeros(len(points), dtype=bool)
    for a in (0, 1):
        for c in (0, 1):
            ii, jj = np.clip(i0 + a, 0, dw - 1), np.clip(j0 + c, 0, dh - 1)
            zn = depth[jj, ii]
            edge |= ~(np.isfinite(zn) & (conf[jj, ii] == HIGH_CONFIDENCE) & (np.abs(z - zn) <= tol))
    accepted = agrees & ~edge
    reasons["occluded"] = int((high & (diff > tol)).sum())
    reasons["disoccluded"] = int((high & (diff < -tol)).sum())
    reasons["depthEdge"] = int((agrees & edge).sum())
    return accepted, u, v, reasons


def _rgb_at(bundle, kf, u, v) -> np.ndarray:
    from PIL import Image
    with Image.open(bundle.root / kf.image) as im:
        a = np.asarray(im.convert("RGB"))
    i, j = pixel_index(u, v)
    return a[np.clip(j, 0, a.shape[0] - 1), np.clip(i, 0, a.shape[1] - 1)]


def build_colmap_model(bundle, keyframes, out_dir: Path, images_dir: Path | None = None, **options) -> dict:
    """COLMAP text model (cameras.txt, images.txt with POINTS2D, points3D.txt) for `keyframes`, in V.

    images_dir: also place each keyframe's JPEG there under its flat name (hard link, else copy), so out_dir's parent
    is a training dataset (images/ + sparse/0/). Returns statistics and the configuration for provenance.
    """
    cfg = {**TRACK_DEFAULTS, **options}
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    kfs = list(keyframes)
    names = [image_name(k) for k in kfs]
    if len(set(names)) != len(names):
        raise ValueError("keyframe image names are not unique")
    pts, src, _ = sample_lidar_points(bundle, kfs, stride=cfg["stride"], max_depth=cfg["maxDepth"])
    n_samples = len(pts)
    keep = voxel_first(pts, cfg["voxel"])
    pts, src = pts[keep], src[keep]
    cache = {k.id: bundle.depth(k) for k in kfs}
    obs = []  # per keyframe: (accepted mask, u, v)
    reasons_total: dict[str, int] = {}
    for k in kfs:
        acc, u, v, reasons = z_test(bundle, k, pts, z_abs=cfg["zAbs"], z_rel=cfg["zRel"], depth_cache=cache)
        obs.append((acc, u, v))
        for key, n in reasons.items():
            reasons_total[key] = reasons_total.get(key, 0) + n
    n_pts = len(pts)
    counts = np.sum([a for a, _, _ in obs], axis=0) if obs and n_pts else np.zeros(n_pts, int)
    own = np.array([obs[s][0][i] for i, s in enumerate(src)], dtype=bool) if n_pts else np.zeros(0, bool)
    good = (counts >= cfg["minTrack"]) & own
    order = np.flatnonzero(good)
    pid = {int(i): n + 1 for n, i in enumerate(order)}  # stable point ids in sample order
    colours = np.zeros((n_pts, 3), dtype=np.uint8)
    for n, k in enumerate(kfs):
        sel = good & (src == n)
        if sel.any():
            colours[sel] = _rgb_at(bundle, k, obs[n][1][sel], obs[n][2][sel])
    tracks: dict[int, list[tuple[int, int]]] = {p: [] for p in pid.values()}
    cams = ["# Camera list with one line of data per camera:", "#   CAMERA_ID, MODEL, WIDTH, HEIGHT, PARAMS[]",
            f"# Number of cameras: {len(kfs)}"]
    imgs = ["# Image list with two lines of data per image:", "#   IMAGE_ID, QW, QX, QY, QZ, TX, TY, TZ, CAMERA_ID, NAME",
            "#   POINTS2D[] as (X, Y, POINT3D_ID)", f"# Number of images: {len(kfs)}"]
    per_image = []
    for n, k in enumerate(kfs):
        iid = image_id(k)
        fx, fy, cx, cy = k.K
        cams.append(f"{iid} PINHOLE {k.width} {k.height} {float(fx)!r} {float(fy)!r} {float(cx)!r} {float(cy)!r}")
        R_cw, t = arkit_to_colmap(k.T)
        q = rotmat_to_qvec(R_cw)
        acc, u, v = obs[n]
        idx = [i for i in order if acc[i]]
        p2d = []
        for j, i in enumerate(idx):
            tracks[pid[int(i)]].append((iid, j))
            p2d.append(f"{float(u[i])!r} {float(v[i])!r} {pid[int(i)]}")
        imgs.append(f"{iid} {' '.join(repr(float(x)) for x in q)} {' '.join(repr(float(x)) for x in t)} {iid} "
                    f"{names[n]}")
        imgs.append(" ".join(p2d))
        per_image.append(len(idx))
    lens = [len(t) for t in tracks.values()]
    p3d = ["# 3D point list with one line of data per point:",
           "#   POINT3D_ID, X, Y, Z, R, G, B, ERROR, TRACK[] as (IMAGE_ID, POINT2D_IDX)",
           "# LiDAR points (ARKit high-confidence depth), z-tested tracks; ERROR = 0 (observations are exact "
           "projections of the metric point)",
           f"# Number of points: {len(tracks)}, mean track length: {np.mean(lens) if lens else 0:.3f}"]
    for i in order:
        p = pid[int(i)]
        X, c = pts[i], colours[i]
        p3d.append(f"{p} {float(X[0])!r} {float(X[1])!r} {float(X[2])!r} {int(c[0])} {int(c[1])} {int(c[2])} 0.0 "
                   + " ".join(f"{a} {b}" for a, b in tracks[p]))
    (out / "cameras.txt").write_text("\n".join(cams) + "\n")
    (out / "images.txt").write_text("\n".join(imgs) + "\n")
    (out / "points3D.txt").write_text("\n".join(p3d) + "\n")
    if images_dir is not None:
        images_dir = Path(images_dir)
        images_dir.mkdir(parents=True, exist_ok=True)
        for k, name in zip(kfs, names):
            dst = images_dir / name
            if dst.exists():
                dst.unlink()
            try:
                os.link(bundle.root / k.image, dst)
            except OSError:
                shutil.copy2(bundle.root / k.image, dst)
    return {"config": cfg, "images": len(kfs), "imageIds": {k.id: image_id(k) for k in kfs},
            "samples": int(n_samples), "afterVoxel": int(n_pts), "points": int(good.sum()),
            "rejectedShortTrack": int((~good).sum()),
            "trackLength": {"mean": round(float(np.mean(lens)), 3) if lens else 0.0, "max": max(lens, default=0),
                            "histogram": {str(n): int(lens.count(n)) for n in sorted(set(lens))}},
            "observationsPerImage": dict(zip([k.id for k in kfs], per_image)),
            "rejections": reasons_total, "provisional": PROVISIONAL}


def read_colmap_text_model(model_dir: Path) -> dict:
    """Parse cameras/images/points3D.txt (enough to check a model: ids, poses, POINTS2D, tracks)."""
    d = Path(model_dir)
    cams = {}
    for line in (d / "cameras.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            p = line.split()
            cams[int(p[0])] = {"model": p[1], "width": int(p[2]), "height": int(p[3]), "params": [float(x) for x in p[4:]]}
    images = {}
    lines = [ln for ln in (d / "images.txt").read_text().splitlines() if not ln.startswith("#")]
    for head, pts in zip(lines[0::2], lines[1::2]):
        p = head.split()
        xs = pts.split()
        images[int(p[0])] = {"q": [float(x) for x in p[1:5]], "t": [float(x) for x in p[5:8]], "camera": int(p[8]),
                             "name": p[9], "points2d": [(float(xs[i]), float(xs[i + 1]), int(xs[i + 2]))
                                                       for i in range(0, len(xs), 3)]}
    points = {}
    for line in (d / "points3D.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            p = line.split()
            tr = [int(x) for x in p[8:]]
            points[int(p[0])] = {"xyz": [float(x) for x in p[1:4]], "rgb": [int(x) for x in p[4:7]],
                                 "error": float(p[7]), "track": list(zip(tr[0::2], tr[1::2]))}
    return {"cameras": cams, "images": images, "points": points}


def model_consistency_problems(model: dict) -> list[str]:
    """Cross-reference checks COLMAP's reader relies on: every track entry points at a POINTS2D slot naming it."""
    out = []
    for pid, p in model["points"].items():
        for iid, idx in p["track"]:
            img = model["images"].get(iid)
            if img is None:
                out.append(f"point {pid}: unknown image {iid}")
            elif idx >= len(img["points2d"]) or img["points2d"][idx][2] != pid:
                out.append(f"point {pid}: image {iid} POINTS2D[{idx}] does not reference it")
    for iid, img in model["images"].items():
        if img["camera"] not in model["cameras"]:
            out.append(f"image {iid}: unknown camera {img['camera']}")
        for j, (_, _, pid) in enumerate(img["points2d"]):
            if pid != -1 and (iid, j) not in set(model["points"].get(pid, {"track": []})["track"]):
                out.append(f"image {iid} POINTS2D[{j}] -> point {pid}, whose track does not list it")
    return out


# --- CLI: build the dataset, verify it with COLMAP's own tools -----------------------------------------------------

def colmap_verify(model_dir: Path, colmap: str = "colmap") -> dict:
    """Check a text model with COLMAP itself: model_converter (TXT -> BIN, written next to the text files so trainers
    can read either), model_analyzer, and the reprojection cost COLMAP computes for our observations (a
    bundle_adjuster run on a scratch copy that may move only the 3D points; poses and intrinsics stay fixed and the
    ARKit poses are never touched). Our own cross-reference check runs too."""
    import re
    import subprocess
    import tempfile
    d = Path(model_dir)
    res = {"model": str(d), "consistency": model_consistency_problems(read_colmap_text_model(d))}
    if shutil.which(colmap) is None:
        res["colmap"] = "BLOCKED: colmap not installed"
        return res
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "bin").mkdir()
        conv = subprocess.run([colmap, "model_converter", "--input_path", str(d), "--output_path", str(tmp / "bin"),
                               "--output_type", "BIN"], capture_output=True, text=True)
        res["modelConverter"] = "ok" if conv.returncode == 0 else conv.stderr[-500:]
        if conv.returncode:
            return res
        an = subprocess.run([colmap, "model_analyzer", "--path", str(tmp / "bin")], capture_output=True, text=True)
        stats = {}
        for key in ("Cameras", "Registered images", "Points", "Observations", "Mean track length"):
            m = re.search(rf"\] {key}: ([0-9.]+)", an.stderr + an.stdout)
            if m:
                stats[key] = float(m.group(1))
        res["modelAnalyzer"] = stats
        (tmp / "ba").mkdir()
        ba = subprocess.run([colmap, "bundle_adjuster", "--input_path", str(tmp / "bin"), "--output_path",
                             str(tmp / "ba"), "--BundleAdjustment.refine_focal_length", "0",
                             "--BundleAdjustment.refine_principal_point", "0",
                             "--BundleAdjustment.refine_extra_params", "0",
                             "--BundleAdjustment.refine_rig_from_world", "0",
                             "--BundleAdjustment.refine_sensor_from_rig", "0",
                             "--BundleAdjustment.refine_points3D", "1",
                             "--BundleAdjustmentCeres.max_num_iterations", "1"], capture_output=True, text=True)
        out = ba.stderr + ba.stdout
        m = re.search(r"Initial cost\s*:\s*([0-9.eE+-]+|inf|nan)", out)
        r = re.search(r"Residuals\s*:\s*([0-9]+)", out)
        res["colmapReprojection"] = {"initialCostPx": float(m.group(1)) if m else None,
                                     "residuals": int(r.group(1)) if r else None,
                                     "meaning": "COLMAP's RMS reprojection error of the stored observations "
                                                "through the stored poses and intrinsics"}
        for f in (tmp / "bin").iterdir():
            shutil.copy2(f, d / f.name)
    return res


def _model_args(p):
    p.add_argument("bundle", type=Path)
    p.add_argument("--ingest", type=Path, required=True, help="ingest.json (keyframes used)")
    p.add_argument("--dataset", type=Path, required=True, help="training dataset folder (images/ + sparse/0/)")
    p.add_argument("--stats", type=Path)
    p.add_argument("--stride", type=int, default=TRACK_DEFAULTS["stride"])


def _model_run(args) -> int:
    from namma.bundle import final_keyframes, load_stage_input, pose_set_id
    ingest = json.loads(args.ingest.read_text())
    b = load_stage_input(args.bundle, ingest)  # one zone bundle, or every zone of a venue (M6)
    used = final_keyframes(b, ingest)  # the FINAL pose set (ARKit unless registered / refined)
    if args.dataset.exists():
        shutil.rmtree(args.dataset)
    st = build_colmap_model(b, used, args.dataset / "sparse" / "0", images_dir=args.dataset / "images",
                            stride=args.stride)
    st["synthetic"] = b.synthetic
    st["poseSetId"] = pose_set_id(ingest)
    if args.stats:
        args.stats.write_text(json.dumps(st, indent=1))
    print(f"colmap-model: {st['images']} images (one PINHOLE camera each, ARKit poses), {st['points']:,} LiDAR points "
          f"with z-tested tracks (mean length {st['trackLength']['mean']}) from {st['samples']:,} samples -> "
          f"{args.dataset}")
    if st["points"] == 0:
        print("!! no LiDAR point passed the z-test in two keyframes: depth supervision has nothing to use")
        return 1
    return 0


def _verify_args(p):
    p.add_argument("model", type=Path, help="sparse/0 folder with cameras/images/points3D.txt")
    p.add_argument("--out", type=Path)
    p.add_argument("--max-cost", type=float, default=1.0, help="fail above this COLMAP reprojection cost (px)")


def _verify_run(args) -> int:
    res = colmap_verify(args.model)
    if args.out:
        args.out.write_text(json.dumps(res, indent=1))
    cost = (res.get("colmapReprojection") or {}).get("initialCostPx")
    print(f"colmap-verify: consistency problems {len(res['consistency'])}; converter {res.get('modelConverter', res.get('colmap'))}; "
          f"analyzer {res.get('modelAnalyzer')}; COLMAP reprojection cost {cost} px")
    bad = res["consistency"] or res.get("modelConverter", "ok") != "ok" or (cost is not None and not cost <= args.max_cost)
    return 1 if bad else (3 if "colmap" in res else 0)


def _register():
    from namma.cli import COMMANDS
    COMMANDS.append(("colmap-model", _model_args, _model_run))
    COMMANDS.append(("colmap-verify", _verify_args, _verify_run))


_register()
