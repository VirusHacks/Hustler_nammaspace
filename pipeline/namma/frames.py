"""Frames for reconstruction.

Tier 3 (unchanged): extract frames from a phone video, keeping the sharpest frame of each small group.
ARKit bundles (M4): load the keyframes of a capture bundle (`Keyframe`) with their per-frame intrinsics, camera ->
world pose, tracking state, segment and depth references, and check their timestamps.
"""

import json
import math
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import scipy.ndimage
from PIL import Image

from namma.capture import in_segments, load_capture, optional_path
from namma.cli import COMMANDS
from namma.conventions import matrix_from_column_major


@dataclass(frozen=True)
class Keyframe:
    """One frames.jsonl record, kept as recorded (raw observation) plus parsed numbers."""
    id: str
    index: int                  # position in frames.jsonl
    t: float                    # ARFrame.timestamp, seconds
    image: str                  # bundle-relative paths
    depth: str | None
    confidence: str | None
    width: int
    height: int
    K: tuple                    # (fx, fy, cx, cy), this frame's image intrinsics
    T: np.ndarray               # 4x4 ARKit camera -> ARKit world (ARKit camera axes)
    tracking: str               # normal | limited | notAvailable
    reason: str | None
    segment: int
    record: dict                # the raw frames.jsonl record
    # M6 multi-zone input (namma.venue): the zone the keyframe was captured in and its registration unit. None for a
    # bundle read on its own (every M4 path), so single-bundle behaviour is unchanged.
    zone: str | None = None
    unit: str | None = None

    @property
    def center(self) -> np.ndarray:
        return self.T[:3, 3]

    @property
    def forward(self) -> np.ndarray:
        """Viewing direction in the ARKit world (the camera looks down its -Z)."""
        return -self.T[:3, 2]


def bundle_keyframes(records: list[dict]) -> list[Keyframe]:
    """frames.jsonl records (already schema-checked) -> Keyframes in file order."""
    out = []
    for i, r in enumerate(records):
        out.append(Keyframe(id=r["id"], index=i, t=float(r["t"]), image=r["image"], depth=r.get("depth"),
                            confidence=r.get("confidence"), width=int(r["width"]), height=int(r["height"]),
                            K=tuple(float(v) for v in r["intrinsics"]), T=matrix_from_column_major(r["transform"]),
                            tracking=r["tracking"], reason=r.get("trackingReason"), segment=int(r["segment"]),
                            record=r))
    return out


def keyframe_time_problems(keyframes: list[Keyframe]) -> list[tuple[str, str]]:
    """(keyframe id, problem) for non-finite or non-increasing timestamps (D-CAP CAP-4: strictly increasing)."""
    out = []
    for a, b in zip([None] + keyframes[:-1], keyframes):
        if not math.isfinite(b.t):
            out.append((b.id, "timestamp is not a finite number"))
        elif a is not None and math.isfinite(a.t) and not b.t > a.t:
            out.append((b.id, f"timestamp {b.t} does not increase after {a.id} ({a.t})"))
    return out


def sharpness(gray: np.ndarray) -> float:
    """Variance of the Laplacian: higher means sharper."""
    return float(scipy.ndimage.laplace(gray.astype(np.float64)).var())


def select_sharpest(scores: list[float], group: int) -> list[int]:
    return [start + int(np.argmax(scores[start:start + group])) for start in range(0, len(scores), group)]


def frame_manifest(kept: list[int], extract_fps: float, group: int, overhead_segments=None) -> dict:
    """Name, video time and Loop C flag of every kept frame (ffmpeg's fps filter emits frame k at t = k / fps)."""
    frames = {}
    for i, idx in enumerate(kept, start=1):
        t = idx / extract_fps
        frames[f"frame_{i:05d}.jpg"] = {"t": round(t, 3), "overhead": in_segments(t, overhead_segments)}
    return {"extractFps": extract_fps, "group": group, "frames": frames}


def extract_frames(video: Path, out_dir: Path, extract_fps: float = 6, group: int = 3, width: int = 1600,
                   overhead_segments=None, manifest: Path | None = None) -> int:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(video),
                        "-vf", f"fps={extract_fps},scale={width}:-2", "-q:v", "2",
                        f"{tmp}/%06d.jpg"], check=True)
        frames = sorted(Path(tmp).glob("*.jpg"))
        scores = [sharpness(np.asarray(Image.open(f).convert("L"))) for f in frames]
        keep = select_sharpest(scores, group)
        for i, idx in enumerate(keep, start=1):
            shutil.copy(frames[idx], out_dir / f"frame_{i:05d}.jpg")
    if manifest:
        m = frame_manifest(keep, extract_fps, group, overhead_segments)
        Path(manifest).write_text(json.dumps(m, indent=1))
        n_over = sum(f["overhead"] for f in m["frames"].values())
        print(f"manifest: {n_over} of {len(keep)} frames marked overhead (Loop C) -> {manifest}")
    return len(keep)


def _add_arguments(p):
    p.add_argument("video", type=Path)
    p.add_argument("out_dir", type=Path)
    p.add_argument("--extract-fps", type=float, default=6)
    p.add_argument("--group", type=int, default=3)
    p.add_argument("--width", type=int, default=1600)
    p.add_argument("--capture", type=optional_path, help="capture.json: its overheadSegments mark Loop C frames")
    p.add_argument("--manifest", type=optional_path, help="write frames.json (video time + Loop C flag per frame)")


def _run(args) -> int:
    segments = load_capture(args.capture)[0].get("overheadSegments", []) if args.capture else []
    n = extract_frames(args.video, args.out_dir, args.extract_fps, args.group, args.width, segments, args.manifest)
    print(f"kept {n} frames -> {args.out_dir}")
    return 0


COMMANDS.append(("frames", _add_arguments, _run))
