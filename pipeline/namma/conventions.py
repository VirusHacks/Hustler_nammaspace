"""ARKit conventions shared by every bundle stage (Architecture v1.1 section 5.1, docs/decisions/M0-CONTRACTS.md D-CAP).

Every stage that turns bundle data into geometry (arkit_io, fuse, grid, pois) goes through this module, so a
convention is decided in exactly one place. Tags follow the decision record:

  [A] Architecture requirement        [N] approved implementation detail
  [P] PROVISIONAL until verified on a device in M2-B (CAP-P1, CAP-P2, CAP-P3). Not redefined here; if M2-B
      contradicts one, the work stops and goes to the orchestrator (D-CAP-P).

Frames
  ARKit world    right-handed, +Y up (gravity), metres, origin = session start                         [A]
  ARKit camera   +X right, +Y up, looks down -Z; frames.jsonl `transform` = camera -> world, col-major [A/N]
  OpenCV/COLMAP  +X right, +Y down, looks down +Z; R_cv = R_arkit . diag(1, -1, -1)                    [A]
Pixels
  Intrinsics [fx, fy, cx, cy] per frame, image pixels, pixel-CORNER origin: pixel (i, j) centre at
  (i + 0.5, j + 0.5) (COLMAP convention)                                                              [P] CAP-P3
  Depth intrinsics = image intrinsics x (depth size / image size)                                      [P] CAP-P3
Depth
  float32 little-endian metres (z-depth), uint8 confidence 0/1/2; ARKit invalid values (NaN) kept      [N] CAP-2
  Fusion and LiDAR tracks use HIGH confidence (2) only, up to 4 m                                      [A] 5.3
Markers
  Corners TL, TR, BR, BL = marker (-w/2,0,-h/2), (+w/2,0,-h/2), (+w/2,0,+h/2), (-w/2,0,+h/2)          [P] CAP-P1
  Axes +x = image right, +z = image down, +y = out of the print                                       [P] CAP-P2
"""

import numpy as np

ARKIT_TO_CV = np.diag([1.0, -1.0, -1.0])           # [A] ARKit camera axes <-> OpenCV camera axes (self-inverse)
PIXEL_CENTRE = 0.5                                  # [P] CAP-P3: pixel (i, j) centre at (i + 0.5, j + 0.5)
HIGH_CONFIDENCE = 2                                 # [A] ARConfidenceLevel.high: the only depth fused or tracked
MAX_DEPTH_M = 4.0                                   # [A] 5.3: fusion range
MIN_DEPTH_M = 0.1                                   # [N] below the LiDAR's working range: never trusted
TSDF_VOXEL_M = 0.02                                 # [A] 5.3

PROVISIONAL = {
    "CAP-P1": "marker corner order TL, TR, BR, BL in marker-local x-z",
    "CAP-P2": "marker axes +x image right, +z image down, +y out of the print",
    "CAP-P3": "pixel-corner intrinsics origin; depth intrinsics = image intrinsics scaled to the depth map",
}


def matrix_from_column_major(values) -> np.ndarray:
    """16 column-major numbers (simd_float4x4 / three.js order) -> 4x4 array."""
    a = np.asarray(values, dtype=np.float64)
    if a.shape != (16,):
        raise ValueError(f"expected 16 numbers, got {a.shape}")
    return a.reshape(4, 4).T


def column_major(M: np.ndarray) -> list[float]:
    return [float(v) for v in np.asarray(M, dtype=np.float64).T.ravel()]


def depth_intrinsics(intrinsics, image_size, depth_size) -> tuple[float, float, float, float]:
    """[P] CAP-P3: image [fx, fy, cx, cy] scaled to the depth map (pixel-corner origin, so a plain scale is exact)."""
    fx, fy, cx, cy = intrinsics
    sx, sy = depth_size[0] / image_size[0], depth_size[1] / image_size[1]
    return fx * sx, fy * sy, cx * sx, cy * sy


def pixel_centres(i, j):
    """Continuous image coordinates of integer pixel indices (pixel-corner origin) [P] CAP-P3."""
    return np.asarray(i, dtype=np.float64) + PIXEL_CENTRE, np.asarray(j, dtype=np.float64) + PIXEL_CENTRE


def pixel_index(u, v):
    """Integer pixel containing continuous image coordinates (u, v) (pixel-corner origin) [P] CAP-P3."""
    return np.floor(np.asarray(u, dtype=np.float64)).astype(np.int64), np.floor(np.asarray(v, dtype=np.float64)).astype(np.int64)


def opencv_camera_to_world(transform) -> np.ndarray:
    """4x4 camera -> world with OpenCV camera axes, from an ARKit camera -> world transform (16 or 4x4)."""
    T = matrix_from_column_major(transform) if np.asarray(transform).shape == (16,) else np.asarray(transform, float)
    out = np.array(T, dtype=np.float64)
    out[:3, :3] = T[:3, :3] @ ARKIT_TO_CV
    return out


def world_to_opencv_camera(transform) -> np.ndarray:
    """4x4 world -> camera (OpenCV axes): COLMAP's images.txt pose and Open3D's extrinsic."""
    C = opencv_camera_to_world(transform)
    R, t = C[:3, :3], C[:3, 3]
    out = np.eye(4)
    out[:3, :3] = R.T
    out[:3, 3] = -R.T @ t
    return out


def marker_corners_local(size) -> np.ndarray:
    """[P] CAP-P1/CAP-P2: TL, TR, BR, BL in marker coordinates."""
    w, h = size
    return np.array([[-w / 2, 0, -h / 2], [w / 2, 0, -h / 2], [w / 2, 0, h / 2], [-w / 2, 0, h / 2]], dtype=np.float64)


def marker_corners_world(world_from_marker, size) -> np.ndarray:
    T = matrix_from_column_major(world_from_marker)
    return marker_corners_local(size) @ T[:3, :3].T + T[:3, 3]


def rigid_problems(T: np.ndarray, tol: float = 1e-3) -> list[str]:
    """Why a 4x4 is not a proper rigid transform (finite, orthonormal rotation, det +1, last row 0 0 0 1)."""
    T = np.asarray(T, dtype=np.float64)
    if T.shape != (4, 4) or not np.isfinite(T).all():
        return ["not a finite 4x4 matrix"]
    out = []
    R = T[:3, :3]
    if np.abs(R.T @ R - np.eye(3)).max() > tol:
        out.append(f"rotation is not orthonormal (max |RᵀR − I| = {np.abs(R.T @ R - np.eye(3)).max():.2e})")
    elif np.linalg.det(R) < 0:
        out.append("rotation is a reflection (det < 0)")
    if np.abs(T[3] - [0, 0, 0, 1]).max() > 1e-9:
        out.append(f"last row is {T[3].tolist()}, expected [0, 0, 0, 1]")
    return out
