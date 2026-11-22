"""Open3D TSDF fusion of LiDAR depth -> fused.ply, the only metric geometry (Architecture 5.3 step 3, 6.2 `fuse.py`).

Inputs are each keyframe's own depth, confidence, intrinsics and FINAL pose (today: the ARKit poses; after an M6 BA
gate fires, the BA poses). Nothing is converted between frames after the fact: the mesh is in V, the zone's ARKit
world, and later stages map it to the scene with the one scene matrix.

  voxel 2 cm [A] · depth up to 4 m [A] · HIGH-confidence depth only [A] · metres, no rescaling
  truncation 8 cm = 4 voxels (P) · ARKit invalid depth (NaN, <= 0) is never integrated
  Pixel convention: Open3D's voxel-block integration finds a voxel's depth pixel by truncating its projected image
  coordinate, so pixel i covers [i, i + 1): the same pixel-corner origin as our intrinsics (CAP-P3, provisional), and
  the depth intrinsics pass unchanged. Established on the synthetic room (known planes): floor bias +0.1 mm with the
  intrinsics unchanged, -5.6 mm with a -0.5 px principal-point shift (tests/test_m4_fuse.py keeps that check).
The ARKit mesh (mesh.ply) is NOT used: it stays a hint (Architecture 3, 5.1).
"""

import json
from pathlib import Path

import numpy as np

from namma.cli import COMMANDS
from namma.conventions import (HIGH_CONFIDENCE, MAX_DEPTH_M, MIN_DEPTH_M, TSDF_VOXEL_M, depth_intrinsics,
                               world_to_opencv_camera)

SDF_TRUNC_M = 0.08  # (P) 4 voxels


def fusion_depth(depth: np.ndarray, conf: np.ndarray, max_depth: float = MAX_DEPTH_M) -> np.ndarray:
    """Depth to integrate (float32 metres): 0 wherever it must not count (not high confidence, invalid, out of range)."""
    d = np.asarray(depth, dtype=np.float64)
    ok = np.isfinite(d) & (conf == HIGH_CONFIDENCE) & (d > MIN_DEPTH_M) & (d <= max_depth)
    return np.where(ok, d, 0.0).astype(np.float32)


def _colour(bundle, kf, size) -> np.ndarray:
    from PIL import Image
    with Image.open(bundle.root / kf.image) as im:
        return np.ascontiguousarray(np.asarray(im.convert("RGB").resize(size, Image.Resampling.BOX), dtype=np.uint8))


def fuse(bundle, keyframes, *, voxel: float = TSDF_VOXEL_M, sdf_trunc: float = SDF_TRUNC_M,
         max_depth: float = MAX_DEPTH_M):
    """Integrate every keyframe's high-confidence depth; returns (open3d legacy TriangleMesh, statistics).

    Uses Open3D's sparse voxel-block TSDF (open3d.t VoxelBlockGrid, CPU). The legacy ScalableTSDFVolume in
    Open3D 0.20 integrates nothing on this platform (verified: a dense UniformTSDFVolume fed the same RGB-D frames
    and extrinsics does), and a dense volume does not scale to a venue at 2 cm, hence the voxel-block grid.
    """
    import open3d as o3d
    import open3d.core as o3c

    dev = o3c.Device("CPU:0")
    vbg = o3d.t.geometry.VoxelBlockGrid(
        attr_names=("tsdf", "weight", "color"), attr_dtypes=(o3c.float32, o3c.float32, o3c.float32),
        attr_channels=((1), (1), (3)), voxel_size=voxel, block_resolution=16, block_count=50000, device=dev)
    trunc_mult = sdf_trunc / voxel
    w, h = bundle.depth_size
    used, skipped, pixels = [], {}, 0
    for kf in keyframes:
        dc = bundle.depth(kf)
        if dc is None:
            skipped[kf.id] = "no depth"
            continue
        d = fusion_depth(*dc, max_depth=max_depth)
        n = int((d > 0).sum())
        if n == 0:
            skipped[kf.id] = "no high-confidence depth in range"
            continue
        fx, fy, cx, cy = depth_intrinsics(kf.K, (kf.width, kf.height), (w, h))  # [P] CAP-P3, see module docstring
        K = o3c.Tensor([[fx, 0.0, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]], o3c.float64)
        E = o3c.Tensor(world_to_opencv_camera(kf.T), o3c.float64)
        depth = o3d.t.geometry.Image(o3c.Tensor(np.ascontiguousarray(d[..., None])))
        color = o3d.t.geometry.Image(o3c.Tensor(_colour(bundle, kf, (w, h)).astype(np.float32) / 255.0))
        blocks = vbg.compute_unique_block_coordinates(depth, K, E, depth_scale=1.0, depth_max=max_depth,
                                                      trunc_voxel_multiplier=trunc_mult)
        vbg.integrate(blocks, depth, color, K, K, E, depth_scale=1.0, depth_max=max_depth,
                      trunc_voxel_multiplier=trunc_mult)
        used.append(kf.id)
        pixels += n
    mesh = vbg.extract_triangle_mesh(weight_threshold=0.5).to_legacy() if used else o3d.geometry.TriangleMesh()
    mesh.compute_vertex_normals()
    v = np.asarray(mesh.vertices)
    stats = {"method": "Open3D VoxelBlockGrid TSDF (CPU)", "voxel": voxel, "sdfTrunc": sdf_trunc,
             "maxDepth": max_depth, "confidence": "high (2) only", "frames": used, "skipped": skipped,
             "pixelsIntegrated": pixels, "vertices": int(len(v)), "triangles": int(len(mesh.triangles)),
             "boundsMin": [round(float(x), 4) for x in v.min(axis=0)] if len(v) else None,
             "boundsMax": [round(float(x), 4) for x in v.max(axis=0)] if len(v) else None}
    return mesh, stats


def write_fused(mesh, path: Path) -> None:
    import open3d as o3d
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    if not o3d.io.write_triangle_mesh(str(path), mesh, write_ascii=False, compressed=False):
        raise OSError(f"could not write {path}")


def read_fused(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """fused.ply vertices and unit normals (V, metres)."""
    import open3d as o3d
    mesh = o3d.io.read_triangle_mesh(str(path))
    if not mesh.has_vertex_normals():
        mesh.compute_vertex_normals()
    xyz = np.asarray(mesh.vertices, dtype=np.float64)
    nrm = np.asarray(mesh.vertex_normals, dtype=np.float64)
    # Open3D's voxel-block grid extracts vertices in a run-dependent order (parallel hash map, seen on the M6 venues);
    # a canonical order makes every later sum (floor, wall yaw, grid) bit-reproducible.
    order = np.lexsort((nrm[:, 2], nrm[:, 1], nrm[:, 0], xyz[:, 2], xyz[:, 1], xyz[:, 0]))
    return xyz[order], nrm[order]


def _args(p):
    p.add_argument("bundle", type=Path)
    p.add_argument("--ingest", type=Path, required=True, help="ingest.json from `namma bundle-ingest` (keyframes used)")
    p.add_argument("--out", type=Path, required=True, help="fused.ply")
    p.add_argument("--stats", type=Path, help="write fusion statistics (JSON)")


def _run(args) -> int:
    from namma.bundle import final_keyframes, load_stage_input, pose_set_id
    ingest = json.loads(args.ingest.read_text())
    b = load_stage_input(args.bundle, ingest)  # checksums were verified by the ingest stage
    kfs = final_keyframes(b, ingest)  # the FINAL pose set (ARKit unless registered / refined)
    mesh, st = fuse(b, kfs)
    st["poseSetId"] = pose_set_id(ingest)
    if st["vertices"] == 0:
        print(f"!! fusion produced no geometry ({len(st['frames'])} frames integrated): no high-confidence depth")
        return 1
    write_fused(mesh, args.out)
    if args.stats:
        args.stats.write_text(json.dumps(st, indent=1))
    print(f"fused {len(st['frames'])} keyframes ({st['pixelsIntegrated']:,} high-confidence depth pixels) -> "
          f"{st['vertices']:,} vertices, {st['triangles']:,} triangles -> {args.out}")
    return 0


COMMANDS.append(("fuse", _args, _run))
