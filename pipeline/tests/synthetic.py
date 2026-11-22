"""A known-answer 'COLMAP run' of the demo room: up is -Y and the model is at half metric scale, like real SfM output."""

import json
from pathlib import Path

import numpy as np

from namma.demo import demo_loop, demo_room
from namma.ply_io import Splats, write_splats

K = 0.5                               # model units per metre
TO_COLMAP = np.diag([1.0, -1.0, -1.0])  # 180° about x: metric Y-up → COLMAP-like -Y up


def to_colmap(xyz_m: np.ndarray, k: float = K) -> np.ndarray:
    return (np.asarray(xyz_m, dtype=np.float64) @ TO_COLMAP.T) * k


def write_images_txt(path: Path, centers_colmap: np.ndarray, names: list[str]) -> None:
    """Level cameras (identity rotation: camera y-down = model +Y = down) at the given centres."""
    lines = ["# synthetic"]
    for i, (c, name) in enumerate(zip(centers_colmap, names), start=1):
        t = -np.asarray(c)  # t = -R·C with R = I
        lines += [f"{i} 1 0 0 0 {t[0]} {t[1]} {t[2]} 1 {name}", ""]
    Path(path).write_text("\n".join(lines) + "\n")


def colmap_run(tmp: Path, extra_heights: list[float] | None = None, k: float = K, jitter: float = 0.0) -> dict[str, Path]:
    """Demo room splats + the demo camera loop at 1.4 m (± jitter, like a handheld phone), plus optional extra
    cameras at other heights (metres)."""
    room = demo_room()
    vertex = room.vertex.copy()
    xyz = to_colmap(room.xyz, k)
    vertex["x"], vertex["y"], vertex["z"] = xyz.T.astype(np.float32)
    vertex["scale_0"] += np.float32(np.log(k))
    vertex["scale_1"] += np.float32(np.log(k))
    vertex["scale_2"] += np.float32(np.log(k))
    write_splats(tmp / "raw.ply", Splats(vertex))
    loop = demo_loop()
    bob = jitter * np.sin(np.arange(len(loop)) * 2.399)  # deterministic, spread over ±jitter
    centers = [p.center + np.array([0.0, b, 0.0]) for p, b in zip(loop, bob)]
    names = [f"frame_{i:05d}.jpg" for i in range(1, len(centers) + 1)]
    extra = []
    for j, h in enumerate(extra_heights or []):
        x, _, z = centers[(3 * j) % len(centers)]
        extra.append(np.array([x, h, z]))
    all_centers = np.array(centers + extra)
    all_names = names + [f"frame_{i:05d}.jpg" for i in range(len(names) + 1, len(names) + len(extra) + 1)]
    write_images_txt(tmp / "images.txt", to_colmap(all_centers, k), all_names)
    pts = room.xyz[::7]
    (tmp / "points3D.txt").write_text("\n".join(f"{i} {x} {y} {z} 128 128 128 0" for i, (x, y, z)
                                                in enumerate(to_colmap(pts, k), start=1)) + "\n")
    manifest = {"extractFps": 6, "group": 3, "frames": {n: {"t": i / 2, "overhead": i > len(names)}
                                                        for i, n in enumerate(all_names, start=1)}}
    (tmp / "frames.json").write_text(json.dumps(manifest))
    return {"ply": tmp / "raw.ply", "images": tmp / "images.txt", "points3d": tmp / "points3D.txt",
            "frames": tmp / "frames.json"}


def write_capture(path: Path, **overrides) -> Path:
    """World frame after alignment = demo coordinates shifted so the first camera (demo x=1, z=1) is the origin."""
    cap = {"version": 1, "scene": "synthetic", "date": "2026-11-01", "device": "test", "orientation": "landscape",
           "cameraHeight": 1.4,
           "measurements": [
               {"id": "length", "description": "x=0 wall to x=5 wall", "metres": 5.0, "at": [1.0, -0.3], "axis": "x"},
               {"id": "width", "description": "z=0 wall to z=4 wall", "metres": 4.0, "at": [0.0, 1.0], "axis": "z"}]}
    cap.update(overrides)
    Path(path).write_text(json.dumps(cap))
    return Path(path)
