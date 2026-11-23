#!/usr/bin/env python3
"""Train the splat on a Kaggle GPU instead of locally. A drop-in for Brush in reconstruct.sh:

    BRUSH=scripts/train/kaggle_train.py python3 pipeline.py --video … --out …

reconstruct.sh calls it like Brush (`<dataset> --total-steps N --max-splats N --export-path DIR --export-name raw.ply`).
It uploads the COLMAP dataset (images/ + sparse/0/) as a private Kaggle dataset, pushes a private GPU kernel
(scripts/train/kaggle/train_gsplat.py: gsplat, MCMC densification, kept in COLMAP's frame), waits for it, and downloads
the trained PLY plus held-out accuracy results into DIR. Needs the Kaggle CLI, logged in. Standard library only.

Env: KAGGLE_ACCELERATOR (default NvidiaTeslaT4) · KAGGLE_EVAL=0 to skip the held-out accuracy run.
     KAGGLE_PROFILE=video (default, Tier 3: unchanged flags) | arkit (M4: + depth loss, pose and appearance
     optimisation; flags from gsplat_job.py) · KAGGLE_NAME overrides the dataset/kernel name (default: the folder
     above the dataset).
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRAINER = HERE / "kaggle" / "train_gsplat.py"
sys.path.insert(0, str(HERE))
from gsplat_job import PROFILES  # noqa: E402  (one definition of the trainer flags)


def kaggle(*args: str, check: bool = True) -> str:
    out = subprocess.run(["kaggle", *args], capture_output=True, text=True)
    text = "\n".join(line for line in (out.stdout + out.stderr).splitlines() if "outdated `kaggle` version" not in line)
    if check and out.returncode != 0:
        raise SystemExit(f"kaggle {' '.join(args)} failed:\n{text}")
    return text


def username() -> str:
    m = re.search(r"username:\s*(\S+)", kaggle("config", "view"))
    if not m or m.group(1) == "None":
        raise SystemExit("Kaggle CLI is not logged in (kaggle config view shows no username)")
    return m.group(1)


def fingerprint(dataset: Path) -> str:
    files = sorted(f for sub in ("images", "sparse/0") for f in (dataset / sub).rglob("*") if f.is_file())
    return hashlib.sha1("".join(f"{f.relative_to(dataset)}:{f.stat().st_size};" for f in files).encode()).hexdigest()


def uploaded_fingerprint(ref: str) -> str | None:
    with tempfile.TemporaryDirectory() as tmp:
        if "ready" not in kaggle("datasets", "status", ref, check=False):
            return None
        kaggle("datasets", "metadata", ref, "-p", tmp, check=False)
        meta = Path(tmp) / "dataset-metadata.json"
        if not meta.exists():
            return None
        m = re.search(r"fingerprint ([0-9a-f]{40})", meta.read_text())
        return m.group(1) if m else None


def upload_dataset(dataset: Path, user: str, slug: str, log) -> str:
    ref = f"{user}/{slug}"
    fp = fingerprint(dataset)
    if uploaded_fingerprint(ref) == fp:
        log(f"{ref} already holds this COLMAP dataset (skip upload)")
        return ref
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        with zipfile.ZipFile(stage / "colmap.zip", "w", zipfile.ZIP_STORED) as z:
            for sub in ("images", "sparse/0"):
                for f in sorted((dataset / sub).rglob("*")):
                    if f.is_file():
                        z.write(f, f.relative_to(dataset).as_posix())
        (stage / "dataset-metadata.json").write_text(json.dumps(
            {"title": slug, "id": ref, "licenses": [{"name": "other"}],
             "description": f"COLMAP dataset for Namma Space training (fingerprint {fp})"}))
        log(f"uploading {ref} ({(stage / 'colmap.zip').stat().st_size / 1e6:.0f} MB, private)")
        exists = "ready" in kaggle("datasets", "status", ref, check=False)
        if exists:
            kaggle("datasets", "version", "-p", str(stage), "-m", "new COLMAP dataset", "-q")
        else:
            kaggle("datasets", "create", "-p", str(stage), "-q")
    for _ in range(120):  # Kaggle processes the upload before kernels can mount it
        if "ready" in kaggle("datasets", "status", ref, check=False):
            return ref
        time.sleep(10)
    raise SystemExit(f"Kaggle dataset {ref} never became ready")


def push_kernel(user: str, slug: str, dataset_ref: str, config: dict, accelerator: str, log) -> str:
    ref = f"{user}/{slug}"
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "train.py").write_text(f"CONFIG = {config!r}\n" + TRAINER.read_text())  # a Python literal, not JSON
        (d / "kernel-metadata.json").write_text(json.dumps({
            "id": ref, "title": slug, "code_file": "train.py", "language": "python", "kernel_type": "script",
            "is_private": True, "enable_gpu": True, "enable_internet": True, "dataset_sources": [dataset_ref],
            "competition_sources": [], "kernel_sources": []}))
        log(f"pushing kernel {ref} on {accelerator}")
        kaggle("kernels", "push", "-p", str(d), "--accelerator", accelerator)
    return ref


def wait(ref: str, log, timeout_h: float = 6.0) -> str:
    start, last = time.time(), ""
    while time.time() - start < timeout_h * 3600:
        status = kaggle("kernels", "status", ref, check=False)
        state = re.search(r'status "([^"]+)"', status)
        state = state.group(1) if state else status.strip()
        if state != last:
            log(f"kernel {state} ({(time.time() - start) / 60:.0f} min)")
            last = state
        if any(word in state.upper() for word in ("COMPLETE", "ERROR", "CANCEL")):
            return state
        time.sleep(30)
    raise SystemExit(f"Kaggle kernel {ref} still running after {timeout_h} h")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("dataset", type=Path)
    p.add_argument("--total-steps", type=int, default=30000)
    p.add_argument("--max-splats", type=int, default=1_500_000)
    p.add_argument("--export-path", type=Path, default=Path("."))
    p.add_argument("--export-name", default="raw.ply")
    args, _ignored = p.parse_known_args(argv)  # Brush-only flags (--export-every, --eval-every) don't apply

    def log(msg):
        print(f"[kaggle] {msg}", flush=True)

    name = re.sub(r"[^a-z0-9-]", "-", os.environ.get("KAGGLE_NAME", args.dataset.resolve().parent.name).lower())
    profile = os.environ.get("KAGGLE_PROFILE", "video")
    if profile not in PROFILES:
        raise SystemExit(f"KAGGLE_PROFILE must be one of {', '.join(PROFILES)}")
    user = username()
    dataset_ref = upload_dataset(args.dataset, user, f"namma-{name}-colmap", log)
    config = {"steps": args.total_steps, "cap_max": args.max_splats,
              "eval": os.environ.get("KAGGLE_EVAL", "1") != "0", "dataset_slug": f"namma-{name}-colmap"}
    if PROFILES[profile]:  # the video profile adds nothing: its kernel config stays exactly as before
        config["profile"], config["profile_flags"] = profile, " ".join(PROFILES[profile])
    ref = push_kernel(user, f"namma-train-{name}", dataset_ref, config,
                      os.environ.get("KAGGLE_ACCELERATOR", "NvidiaTeslaT4"), log)
    state = wait(ref, log)
    out = args.export_path / "kaggle"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    log(f"downloading results and logs -> {out}")
    kaggle("kernels", "output", ref, "-p", str(out), check=False)
    if "COMPLETE" not in state.upper():
        for f in sorted(out.glob("*.log")):
            log(f"--- {f.name} (end) ---\n" + f.read_text(errors="replace")[-3000:])
        raise SystemExit(f"Kaggle kernel {ref} ended with {state}; logs in {out}, https://www.kaggle.com/code/{ref}")
    ply = out / "raw.ply"
    if not ply.exists():
        raise SystemExit(f"the kernel finished without raw.ply; see {out} and https://www.kaggle.com/code/{ref}")
    shutil.copy2(ply, args.export_path / args.export_name)
    metrics = out / "metrics.json"
    if metrics.exists():
        log("held-out accuracy: " + metrics.read_text().strip())
    if profile == "arkit":  # the bundle pipeline reads these next to raw.ply (video runs keep them in kaggle/ only)
        for extra in ("metrics.json", "pose_deltas.json", "train_full.log"):
            if (out / extra).exists():
                shutil.copy2(out / extra, args.export_path / extra)
    return 0


if __name__ == "__main__":
    sys.exit(main())
