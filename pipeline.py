#!/usr/bin/env python3
"""Namma Space: phone video in, walkable 3D scene out.

    python3 pipeline.py --video data/home/video.mov --out viewer/public/scenes/home
    python3 pipeline.py --bundle data/campus/zone-1 --venue campus --trainer gsplat-kaggle   # ARKit zone bundle (M4)
    python3 pipeline.py --check

A thin front end to scripts/reconstruct.sh, which runs the stages (ffmpeg, COLMAP, Brush, the `namma` Python
stages, splat-transform). Each option maps to one of the script's environment variables; nothing is duplicated
here. Standard library only, so any Python 3.8+ can run it.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / "scripts" / "reconstruct.sh"
STEPS = ("frames features mapper undistort txt train check_frame align clean grid layout verify tour plan views "
         "spz spz_mobile").split()
BUNDLE_STEPS = ("ingest colmap colmap_check train train_gate fuse align grid pois rooms layout verify tour plan views "
                "clean spz spz_mobile report package").split()
VENUE_STEPS = ("ingest colmap colmap_check refine train train_gate drift_gate final_colmap final_train final_gate fuse "
               "align grid pois rooms layout verify tour plan views clean spz spz_mobile report package").split()
TRAINERS = ("none", "gsplat-kaggle", "gsplat-runpod", "gsplat-modal", "gsplat-local", "brush")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pipeline.py", description="Reconstruct a walkable 3D scene from a phone video (wraps scripts/reconstruct.sh).",
        epilog="Example: python3 pipeline.py --video data/home/video.mov --out viewer/public/scenes/home. "
               "Finished steps are skipped on a rerun. See README.md and docs/SOP.md.")
    p.add_argument("--video", type=Path, help="the phone video (capture.json next to it is read automatically)")
    p.add_argument("--dataset", type=Path, help="an existing COLMAP folder (images/ + sparse/0/) instead of --video")
    p.add_argument("--bundle", type=Path, nargs="+", help="ARKit zone bundle folder(s) from the capture app instead of "
                   "--video; several zones make a venue (M6), the first is the reference zone")
    p.add_argument("--venue", help="--bundle: venue name (scene package scenes/<venue>/v<N>/)")
    p.add_argument("--trainer", choices=TRAINERS, help="--bundle: where the splat is trained (default none: BLOCKED)")
    p.add_argument("--segments", choices=("register", "reference", "all"), help="--bundle: segment policy (default "
                   "register: every tracking segment registered like a zone, M6)")
    p.add_argument("--refine", choices=("colmap", "off"), help="--bundle: drift gate / COLMAP refinement (always on for "
                   "several zones; default colmap there)")
    p.add_argument("--out", type=Path, help="scene folder to write (default: viewer/public/scenes/<name>)")
    p.add_argument("--name", help="scene name (default: the --out folder's name)")
    p.add_argument("--capture", type=Path, help="capture.json (default: the one next to the video)")
    p.add_argument("--cam-height", type=float, help="phone height above the floor while filming, metres "
                   "(overrides capture.json; required without one)")
    p.add_argument("--from", dest="from_step", choices=sorted(set(STEPS) | set(BUNDLE_STEPS) | set(VENUE_STEPS)),
                   help="rerun this step and everything after it")
    p.add_argument("--force", action="store_true", help="rerun every step")
    p.add_argument("--train-steps", type=int, help="Brush training steps (default 30000)")
    p.add_argument("--frame-fps", type=float, help="frames extracted per second of video (default 6; raise for short clips)")
    p.add_argument("--frame-group", type=int, help="keep the sharpest of every N extracted frames (default 3)")
    p.add_argument("--scale-correct", choices=("yes", "no"), help="rescale from the tape measurements "
                   "(default: capture.json scaleCorrection)")
    p.add_argument("--check", action="store_true", help="only check the external tools and print their versions")
    p.add_argument("--dry-run", action="store_true", help="print the command instead of running it")
    return p


def build_command(args) -> tuple[list[str], dict[str, str]]:
    """The reconstruct.sh call and the environment variables it reads."""
    if args.check:
        return ["bash", str(SCRIPT), "--check"], {}
    if args.bundle:
        if args.video or args.dataset:
            raise SystemExit("pipeline.py: give exactly one of --video, --dataset or --bundle")
        if not args.venue:
            raise SystemExit("pipeline.py: --bundle needs --venue")
        steps = BUNDLE_STEPS if args.segments in ("reference", "all") else VENUE_STEPS
        if args.from_step and args.from_step not in steps:
            raise SystemExit(f"pipeline.py: --from {args.from_step} is not a bundle step ({' '.join(steps)})")
        env = {k: v for k, v in {"TRAINER": args.trainer, "SEGMENTS": args.segments, "FROM": args.from_step,
                                 "REFINE": args.refine,
                                 "FORCE": "1" if args.force else None,
                                 "STEPS": str(args.train_steps) if args.train_steps else None,
                                 "CAPTURE": str(args.capture.resolve()) if args.capture else None,
                                 "OUT": str(args.out.resolve()) if args.out else None}.items() if v}
        return ["bash", str(SCRIPT), "--bundle", *[str(b.resolve()) for b in args.bundle], args.venue], env
    if bool(args.video) == bool(args.dataset):
        raise SystemExit("pipeline.py: give exactly one of --video or --dataset")
    if args.from_step and args.from_step not in STEPS:
        raise SystemExit(f"pipeline.py: --from {args.from_step} is not a video step ({' '.join(STEPS)})")
    if not (args.out or args.name):
        raise SystemExit("pipeline.py: give --out (or --name)")
    name = args.name or args.out.name
    env = {}
    if args.out:
        env["OUT"] = str(args.out.resolve())
    if args.dataset:
        env["DATASET"] = str(args.dataset.resolve())
    if args.capture:
        env["CAPTURE"] = str(args.capture.resolve())
    if args.cam_height is not None:
        env["CAM_HEIGHT"] = str(args.cam_height)
    if args.from_step:
        env["FROM"] = args.from_step
    if args.force:
        env["FORCE"] = "1"
    if args.train_steps:
        env["STEPS"] = str(args.train_steps)
    if args.frame_fps:
        env["FRAME_FPS"] = f"{args.frame_fps:g}"
    if args.frame_group:
        env["FRAME_GROUP"] = str(args.frame_group)
    if args.scale_correct:
        env["SCALE_CORRECT"] = "1" if args.scale_correct == "yes" else "0"
    video = str(args.video.resolve()) if args.video else "-"
    return ["bash", str(SCRIPT), video, name], env


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    cmd, env = build_command(args)
    if args.dry_run:
        print(" ".join(f"{k}={v}" for k, v in env.items()), " ".join(cmd))
        return 0
    return subprocess.call(cmd, env={**os.environ, **env}, cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main())
