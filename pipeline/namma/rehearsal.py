"""SYNTHETIC rehearsal stand-in for a trained splat (M9-A integration harness only).

`namma rehearsal-splat DATASET OUT_DIR --ingest ingest.json` writes OUT_DIR/raw.ply: one small, opaque Gaussian per
LiDAR point of the training dataset (sparse/0/points3D.txt, already in V with the keyframe colours). It is NOT a
trained splat and is never presented as one:

  * refused unless every input bundle of the ingest is synthetic (generated test data);
  * train_status says "SYNTHETIC rehearsal stand-in ... NOT trained";
  * raw.ply carries the header comment `namma-rehearsal-stand-in` (it survives the final_train reuse copy); the
    training quality gate turns it into a failing `trainedModel` check, so the package is gate-failed (and, with
    GATE_OVERRIDE, gate-overridden) and the release tool keeps it development-only (synthetic and gate-failed are
    refused in production, D-M5A-3 / M6R-6). No metrics are written.

It exists so the full Capture -> package -> static viewer -> native import chain can be exercised on a machine with no
GPU (and with Brush 0.3.0 failing on small synthetic datasets, M7-A).
"""

import json
from pathlib import Path

import numpy as np

from namma.cli import COMMANDS

SH_C0 = 0.28209479177387814
STAND_IN_COMMENT = "namma-rehearsal-stand-in"  # == scripts/train/gsplat_job.py STAND_IN_COMMENT


def stand_in_splat(points3d: Path, out: Path, scale: float = 0.012, opacity: float = 0.95) -> int:
    from plyfile import PlyData, PlyElement
    xyz, rgb = [], []
    for line in Path(points3d).read_text().splitlines():
        if line and not line.startswith("#"):
            p = line.split()
            xyz.append([float(p[1]), float(p[2]), float(p[3])])
            rgb.append([int(p[4]), int(p[5]), int(p[6])])
    if not xyz:
        raise ValueError(f"{points3d} has no points")
    xyz, rgb = np.array(xyz), np.array(rgb, dtype=np.float64) / 255.0
    names = ["x", "y", "z", "f_dc_0", "f_dc_1", "f_dc_2", "opacity", "scale_0", "scale_1", "scale_2",
             "rot_0", "rot_1", "rot_2", "rot_3"]
    a = np.zeros(len(xyz), dtype=[(n, "f4") for n in names])
    a["x"], a["y"], a["z"] = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    for i in range(3):
        a[f"f_dc_{i}"] = (rgb[:, i] - 0.5) / SH_C0
        a[f"scale_{i}"] = np.log(scale)
    a["opacity"] = np.log(opacity / (1 - opacity))
    a["rot_0"] = 1.0
    out.parent.mkdir(parents=True, exist_ok=True)
    PlyData([PlyElement.describe(a, "vertex")], text=False, comments=[STAND_IN_COMMENT]).write(str(out))
    return len(xyz)


def _args(p):
    p.add_argument("dataset", type=Path, help="training dataset (sparse/0/points3D.txt)")
    p.add_argument("out_dir", type=Path)
    p.add_argument("--ingest", type=Path, required=True, help="ingest.json: every bundle must be synthetic")


def _run(args) -> int:
    ing = json.loads(args.ingest.read_text())
    zones = ing.get("zones") or [{"provenance": ing.get("provenance", {})}]
    if not ing.get("synthetic") or not all(z.get("provenance", {}).get("synthetic") for z in zones):
        print("!! rehearsal-splat refused: the input is not synthetic. A stand-in splat is only for labelled synthetic "
              "rehearsals; real captures must be trained (TRAINER=gsplat-*|brush)")
        return 2
    n = stand_in_splat(args.dataset / "sparse" / "0" / "points3D.txt", args.out_dir / "raw.ply")
    print(f"rehearsal-splat: {n:,} point Gaussians from the dataset's LiDAR points -> {args.out_dir / 'raw.ply'} "
          "(SYNTHETIC stand-in, NOT trained)")
    return 0


COMMANDS.append(("rehearsal-splat", _args, _run))
