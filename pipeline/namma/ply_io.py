"""Read and write 3D Gaussian Splatting PLY files (graphdeco-inria layout)."""

from pathlib import Path

import numpy as np
from plyfile import PlyData, PlyElement

SH_C0 = 0.28209479177387814


class Splats:
    """A 3DGS vertex table. `vertex` keeps every PLY property in file order."""

    def __init__(self, vertex: np.ndarray):
        self.vertex = vertex

    def __len__(self) -> int:
        return len(self.vertex)

    @property
    def xyz(self) -> np.ndarray:
        v = self.vertex
        return np.stack([v["x"], v["y"], v["z"]], axis=1).astype(np.float64)

    @property
    def opacity(self) -> np.ndarray:
        return 1.0 / (1.0 + np.exp(-self.vertex["opacity"].astype(np.float64)))

    @property
    def scales(self) -> np.ndarray:
        """(N, 3) axis lengths (σ) in model units, in file order."""
        v = self.vertex
        return np.exp(np.stack([v["scale_0"], v["scale_1"], v["scale_2"]], axis=1).astype(np.float64))

    @property
    def max_scale(self) -> np.ndarray:
        return self.scales.max(axis=1)


def read_splats(path: Path) -> Splats:
    ply = PlyData.read(str(path))
    return Splats(np.asarray(ply["vertex"].data))


def write_splats(path: Path, splats: Splats, mask: np.ndarray | None = None) -> None:
    vertex = splats.vertex if mask is None else splats.vertex[mask]
    PlyData([PlyElement.describe(vertex, "vertex")], byte_order="<").write(str(path))


def make_splats(xyz, colors_rgb01, opacity=0.95, scale_m=0.02, sh_rest_count=45) -> Splats:
    """Build valid isotropic splats, e.g. for synthetic test scenes."""
    xyz = np.asarray(xyz, dtype=np.float32).reshape(-1, 3)
    rgb = np.broadcast_to(np.asarray(colors_rgb01, dtype=np.float32), xyz.shape)
    names = (["x", "y", "z", "nx", "ny", "nz", "f_dc_0", "f_dc_1", "f_dc_2"]
             + [f"f_rest_{i}" for i in range(sh_rest_count)]
             + ["opacity", "scale_0", "scale_1", "scale_2", "rot_0", "rot_1", "rot_2", "rot_3"])
    vertex = np.zeros(len(xyz), dtype=[(n, "f4") for n in names])
    vertex["x"], vertex["y"], vertex["z"] = xyz.T
    dc = (rgb - 0.5) / SH_C0
    vertex["f_dc_0"], vertex["f_dc_1"], vertex["f_dc_2"] = dc.T
    vertex["opacity"] = np.log(opacity / (1.0 - opacity))
    for i in range(3):
        vertex[f"scale_{i}"] = np.log(scale_m)
    vertex["rot_0"] = 1.0
    return Splats(vertex)
