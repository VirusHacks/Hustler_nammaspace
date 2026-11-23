#!/usr/bin/env python3
"""One training-job interface for every GPU provider (Architecture 6.2 `scripts/train/gsplat_job.py`).

    python3 scripts/train/gsplat_job.py prepare DATASET --profile arkit --steps 30000 --out JOB_DIR
    python3 scripts/train/gsplat_job.py run JOB_DIR/job.json --provider local|kaggle|runpod|modal
    python3 scripts/train/gsplat_job.py gate JOB_DIR --preview PREVIEW_DIR      # automatic quality gate
    python3 scripts/train/gsplat_job.py pose-deltas CKPT.pt --out pose_deltas.json   # on the GPU host (needs torch)

The trainer is gsplat 1.5.3 `examples/simple_trainer.py` with identical flags on every provider. Two profiles:
  video  Tier 3 COLMAP datasets: exactly the flags the Kaggle kernel has always used (unchanged behaviour)
  arkit  ARKit bundles (M4): MCMC, depth loss on the z-tested LiDAR tracks, pose optimisation, appearance
         optimisation, NO world-space normalisation (the splat stays metric, in the venue frame V)
Every run trains the published model (all frames) and a held-out copy (every 8th frame) for honest metrics.

Pose optimisation learns a small per-image correction on top of the ARKit poses. The ARKit poses stay the
authoritative pose set for geometry, grid and POIs; `pose-deltas` exports the learned corrections so the report can
show how far the splat's cameras moved (and flag a common shift that would offset the splat from the geometry).

Standard library only (the kernel and remote hosts import this file as is). Nothing here fabricates a result: a
provider that is not configured on this machine reports BLOCKED (exit 3) and trains nothing.
"""

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

GSPLAT = "1.5.3"
BLOCKED = 3

# Flags shared by both profiles: the Kaggle kernel's existing command line, in the same order.
PROFILES = {
    "video": [],
    "arkit": ["--depth-loss", "--pose-opt", "--app-opt"],
}
RUNS = {"full": ["--test-every", "100000"], "eval": ["--test-every", "8"]}
# Quality gate (Architecture 6.2). All values provisional (P) until M4-B measurements exist.
GATE = {"psnrDropDb": 1.0, "minSplats": 50_000, "maxSplats": 1_500_000, "divergeRatio": 1.5}


def trainer_args(profile: str, data_dir: str, steps: int, run: str, result_dir: str) -> list[str]:
    """The exact simple_trainer.py argument list for one run (identical on every provider)."""
    if profile not in PROFILES:
        raise SystemExit(f"unknown profile {profile!r} (expected {', '.join(PROFILES)})")
    checks = [str(min(300, steps)), str(steps)] if steps > 1000 else [str(steps)]
    return (["mcmc", "--disable-viewer", "--disable-video", "--data-dir", data_dir, "--data-factor", "1",
             "--no-normalize-world-space"] + PROFILES[profile] +
            ["--max-steps", str(steps), "--eval-steps", *checks, "--save-steps", str(steps), "--save-ply",
             "--ply-steps", *checks] + RUNS[run] + ["--result-dir", result_dir])


def dataset_problems(dataset: Path, profile: str) -> list[str]:
    """A training dataset is images/ + sparse/0/ with cameras, images and points3D (txt or bin)."""
    out = []
    if not (dataset / "images").is_dir() or not any((dataset / "images").iterdir()):
        out.append("images/ is missing or empty")
    sparse = dataset / "sparse" / "0"
    for name in ("cameras", "images", "points3D"):
        if not ((sparse / f"{name}.txt").exists() or (sparse / f"{name}.bin").exists()):
            out.append(f"sparse/0/{name}.txt|bin is missing")
    pts = sparse / "points3D.txt"
    if profile == "arkit" and pts.exists():
        n = sum(1 for line in pts.read_text().splitlines() if line and not line.startswith("#"))
        if n == 0:
            out.append("points3D.txt has no LiDAR points: depth supervision would have nothing to use")
    return out


def fingerprint(dataset: Path) -> str:
    files = sorted(f for sub in ("images", "sparse/0") for f in (dataset / sub).rglob("*") if f.is_file())
    h = hashlib.sha256()
    for f in files:
        h.update(f"{f.relative_to(dataset)}:{f.stat().st_size};".encode())
        if f.parent.name == "0":
            h.update(f.read_bytes())
    return h.hexdigest()


def prepare(dataset: Path, profile: str, steps: int, out: Path) -> dict:
    problems = dataset_problems(dataset, profile)
    if problems:
        raise SystemExit("dataset is not trainable: " + "; ".join(problems))
    job = {"version": 1, "trainer": f"gsplat {GSPLAT} examples/simple_trainer.py", "profile": profile,
           "steps": steps, "dataset": str(dataset.resolve()), "datasetFingerprint": fingerprint(dataset),
           "runs": {run: trainer_args(profile, "<DATA_DIR>", steps, run, f"<RESULT_DIR>/{run}") for run in RUNS},
           "gate": GATE, "outputs": ["raw.ply", "metrics.json", "renders/", "pose_deltas.json (arkit)"]}
    out.mkdir(parents=True, exist_ok=True)
    (out / "job.json").write_text(json.dumps(job, indent=1))
    return job


def has_cuda() -> bool:
    return shutil.which("nvidia-smi") is not None and subprocess.run(
        ["nvidia-smi", "-L"], capture_output=True).returncode == 0


def run_local(job: dict, job_dir: Path) -> int:
    """On a CUDA host with gsplat installed and its examples/ checked out (GSPLAT_EXAMPLES)."""
    if not has_cuda():
        print("BLOCKED: no CUDA GPU on this machine (gsplat needs one). Use --provider kaggle|runpod|modal, or "
              "the Brush fallback (BRUSH=...) for a local Metal run without depth supervision.")
        return BLOCKED
    examples = Path(os.environ.get("GSPLAT_EXAMPLES", ""))
    if not (examples / "simple_trainer.py").exists():
        print("BLOCKED: set GSPLAT_EXAMPLES to gsplat v1.5.3's examples/ folder")
        return BLOCKED
    for run in RUNS:
        args = [a.replace("<DATA_DIR>", job["dataset"]).replace("<RESULT_DIR>", str(job_dir))
                for a in job["runs"][run]]
        with open(job_dir / f"train_{run}.log", "w") as log:
            rc = subprocess.run([sys.executable, "simple_trainer.py", *args], cwd=examples, stdout=log,
                                stderr=subprocess.STDOUT).returncode
        if rc:
            print(f"{run} training failed ({rc}); see {job_dir / f'train_{run}.log'}")
            return rc
    return collect(job, job_dir)


def by_step(paths):
    return sorted(paths, key=lambda f: int(re.search(r"(\d+)(?:_\d+)?\.\w+$", str(f)).group(1)))


def collect(job: dict, job_dir: Path) -> int:
    """raw.ply + metrics.json from the two result folders (same layout as the Kaggle kernel)."""
    plys = by_step((job_dir / "full" / "ply").glob("point_cloud_*.ply"))
    if not plys:
        print("no trained PLY was written")
        return 1
    shutil.copy(plys[-1], job_dir / "raw.ply")
    result = {"steps": job["steps"], "profile": job["profile"], "trainer": f"gsplat {GSPLAT} simple_trainer mcmc"}
    stats = by_step((job_dir / "eval" / "stats").glob("val_step*.json"))
    if stats:
        result["heldout"] = json.loads(stats[-1].read_text())
        result["heldoutHistory"] = [{"file": s.name, **json.loads(s.read_text())} for s in stats]
    (job_dir / "metrics.json").write_text(json.dumps(result, indent=1))
    return 0


def run_kaggle(job: dict, job_dir: Path) -> int:
    if shutil.which("kaggle") is None:
        print("BLOCKED: the Kaggle CLI is not installed or not logged in on this machine")
        return BLOCKED
    env = {**os.environ, "KAGGLE_PROFILE": job["profile"]}
    return subprocess.run([sys.executable, str(Path(__file__).with_name("kaggle_train.py")), job["dataset"],
                           "--total-steps", str(job["steps"]), "--export-path", str(job_dir),
                           "--export-name", "raw.ply"], env=env).returncode


def run_sagemaker(job: dict, job_dir: Path) -> int:
    if shutil.which("aws") is None or not os.environ.get("SAGEMAKER_ROLE"):
        print("BLOCKED: SageMaker needs the AWS CLI (signed in) and SAGEMAKER_ROLE (execution role ARN)")
        return BLOCKED
    env = {**os.environ, "KAGGLE_PROFILE": job["profile"]}
    return subprocess.run([sys.executable, str(Path(__file__).with_name("sagemaker_train.py")), job["dataset"],
                           "--total-steps", str(job["steps"]), "--export-path", str(job_dir),
                           "--export-name", "raw.ply"], env=env).returncode


def run_remote(job: dict, provider: str) -> int:
    print(f"BLOCKED: provider {provider} is not configured on this machine (no credentials, no instance). On the "
          f"GPU host, with gsplat {GSPLAT} and the dataset copied over, run:\n"
          f"  GSPLAT_EXAMPLES=/path/to/gsplat/examples python3 gsplat_job.py run job.json --provider local")
    return BLOCKED


# ---- quality gate ------------------------------------------------------------------------------------------------

def ply_vertex_count(path: Path) -> int | None:
    if not path.exists():
        return None
    with open(path, "rb") as f:
        for raw in f:
            line = raw.decode("ascii", "replace").strip()
            if line.startswith("element vertex"):
                return int(line.split()[-1])
            if line == "end_header":
                return None
    return None


STAND_IN_COMMENT = "namma-rehearsal-stand-in"   # written by `namma rehearsal-splat` (M9-A): never a trained model


def ply_is_stand_in(path: Path) -> bool:
    if not path.exists():
        return False
    with open(path, "rb") as f:
        for raw in f:
            line = raw.decode("ascii", "replace").strip()
            if line.startswith("comment") and STAND_IN_COMMENT in line:
                return True
            if line == "end_header":
                return False
    return False


def losses_from_log(text: str) -> list[float]:
    """simple_trainer's progress lines: 'loss=0.123| sh degree=…' (tqdm, carriage returns)."""
    return [float(v) if v not in ("nan", "inf") else math.nan
            for v in re.findall(r"loss=([0-9.]+|nan|inf)", text.replace("\r", "\n"))]


def diverging(losses: list[float], ratio: float) -> tuple[bool | None, str]:
    if len(losses) < 20:
        return None, f"{len(losses)} loss values in the log: not enough to judge"
    if any(not math.isfinite(v) for v in losses):
        return True, "the loss became NaN/inf"
    n = max(5, len(losses) // 10)
    tail = sorted(losses[-n:])[n // 2]
    best = min(sorted(losses[i:i + n])[n // 2] for i in range(0, len(losses) - n + 1, n))
    return tail > ratio * best, f"median loss of the last {n} values {tail:.4f} vs best window {best:.4f}"


def quality_gate(job_dir: Path, preview_dir: Path | None = None, gate: dict | None = None) -> dict:
    """Architecture 6.2: PSNR below the preview - 1 dB, a splat count out of band, or a diverging loss -> failed.
    Checks that cannot be measured are reported as such, never assumed to pass."""
    g = {**GATE, **(gate or {})}
    checks = []
    m = job_dir / "metrics.json"
    metrics = json.loads(m.read_text()) if m.exists() else None
    psnr = (metrics or {}).get("heldout", {}).get("psnr")
    if psnr is None:
        checks.append({"id": "heldoutPsnr", "status": "unavailable", "detail": "no held-out metrics"})
    elif preview_dir is not None and (preview_dir / "metrics.json").exists():
        prev = json.loads((preview_dir / "metrics.json").read_text()).get("heldout", {}).get("psnr")
        ok = prev is None or psnr >= prev - g["psnrDropDb"]
        checks.append({"id": "psnrVsPreview", "status": "pass" if ok else "fail",
                       "detail": f"PSNR {psnr:.2f} dB vs preview {prev} dB (limit -{g['psnrDropDb']} dB)"})
    else:
        checks.append({"id": "psnrVsPreview", "status": "unavailable", "detail": f"PSNR {psnr:.2f} dB, no preview run"})
    n = ply_vertex_count(job_dir / "raw.ply")
    if n is None:
        checks.append({"id": "splatCount", "status": "unavailable", "detail": "no raw.ply"})
    else:
        ok = g["minSplats"] <= n <= g["maxSplats"]
        checks.append({"id": "splatCount", "status": "pass" if ok else "fail",
                       "detail": f"{n:,} Gaussians (band {g['minSplats']:,}-{g['maxSplats']:,}, P)"})
    logs = [p for p in (job_dir / "train_full.log", job_dir / "kaggle" / "train_full.log") if p.exists()]
    if logs:
        div, detail = diverging(losses_from_log(logs[0].read_text(errors="replace")), g["divergeRatio"])
        checks.append({"id": "loss", "status": "unavailable" if div is None else ("fail" if div else "pass"),
                       "detail": detail})
    else:
        checks.append({"id": "loss", "status": "unavailable", "detail": "no training log"})
    if ply_is_stand_in(job_dir / "raw.ply"):
        checks.append({"id": "trainedModel", "status": "fail",
                       "detail": "SYNTHETIC rehearsal stand-in (namma rehearsal-splat): not a trained splat"})
    failed = [c["id"] for c in checks if c["status"] == "fail"]
    measured = [c for c in checks if c["status"] != "unavailable"]
    status = "failed" if failed else ("passed" if measured else "not-measurable")
    return {"version": 1, "status": status, "failed": failed, "checks": checks, "limits": g}


# ---- pose optimisation export --------------------------------------------------------------------------------

def rotation_6d_to_matrix(d6):
    """gsplat's rotation_6d_to_matrix (Zhou et al.): two columns -> Gram-Schmidt -> rows b1, b2, b3."""
    a1, a2 = d6[:3], d6[3:]
    n1 = math.sqrt(sum(v * v for v in a1))
    b1 = [v / n1 for v in a1]
    dot = sum(x * y for x, y in zip(b1, a2))
    u2 = [y - dot * x for x, y in zip(b1, a2)]
    n2 = math.sqrt(sum(v * v for v in u2))
    b2 = [v / n2 for v in u2]
    b3 = [b1[1] * b2[2] - b1[2] * b2[1], b1[2] * b2[0] - b1[0] * b2[2], b1[0] * b2[1] - b1[1] * b2[0]]
    return [b1, b2, b3]


def pose_delta_summary(embeds, names=None) -> dict:
    """gsplat CameraOptModule embeddings (N x 9: translation in camera axes, 6D rotation delta from identity)."""
    identity = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
    rows = []
    for i, e in enumerate(embeds):
        R = rotation_6d_to_matrix([a + b for a, b in zip(e[3:9], identity)])
        angle = math.degrees(math.acos(max(-1.0, min(1.0, (R[0][0] + R[1][1] + R[2][2] - 1) / 2))))
        rows.append({"image": names[i] if names else i, "translationM": math.sqrt(sum(v * v for v in e[:3])),
                     "rotationDeg": angle, "t": list(e[:3])})
    ts = sorted(r["translationM"] for r in rows)
    rs = sorted(r["rotationDeg"] for r in rows)

    def p(vals, q):
        return vals[min(len(vals) - 1, int(round(q * (len(vals) - 1))))] if vals else None

    mean_t = [sum(r["t"][k] for r in rows) / max(len(rows), 1) for k in range(3)]
    return {"images": len(rows), "translationM": {"median": p(ts, 0.5), "p90": p(ts, 0.9), "max": p(ts, 1.0)},
            "rotationDeg": {"median": p(rs, 0.5), "p90": p(rs, 0.9), "max": p(rs, 1.0)},
            "meanTranslationCameraAxesM": mean_t, "perImage": rows,
            "note": "corrections learned by pose_opt on top of the ARKit poses; the ARKit poses remain authoritative "
                    "for fusion, grid and POIs"}


def export_pose_deltas(ckpt: Path, out: Path) -> int:
    try:
        import torch  # only on the GPU host
    except ImportError:
        print("BLOCKED: torch is not installed here; run pose-deltas on the GPU host next to the checkpoint")
        return BLOCKED
    state = torch.load(ckpt, map_location="cpu")
    embeds = state.get("pose_adjust", {}).get("embeds.weight")
    if embeds is None:
        print("the checkpoint has no pose_adjust embeddings (pose_opt was off)")
        return 1
    out.write_text(json.dumps(pose_delta_summary(embeds.tolist()), indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("dataset", type=Path)
    p.add_argument("--profile", choices=sorted(PROFILES), required=True)
    p.add_argument("--steps", type=int, default=30000)
    p.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("run")
    r.add_argument("job", type=Path)
    r.add_argument("--provider", choices=("local", "kaggle", "sagemaker", "runpod", "modal"), required=True)
    g = sub.add_parser("gate")
    g.add_argument("job_dir", type=Path)
    g.add_argument("--preview", type=Path)
    g.add_argument("--out", type=Path)
    d = sub.add_parser("pose-deltas")
    d.add_argument("ckpt", type=Path)
    d.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "prepare":
        job = prepare(a.dataset, a.profile, a.steps, a.out)
        print(json.dumps(job["runs"]["full"]))
        return 0
    if a.cmd == "run":
        job = json.loads(a.job.read_text())
        t0 = time.time()
        rc = {"local": lambda: run_local(job, a.job.parent), "kaggle": lambda: run_kaggle(job, a.job.parent),
              "sagemaker": lambda: run_sagemaker(job, a.job.parent)}.get(
            a.provider, lambda: run_remote(job, a.provider))()
        print(f"run {a.provider}: exit {rc} after {time.time() - t0:.0f} s")
        return rc
    if a.cmd == "gate":
        res = quality_gate(a.job_dir, a.preview)
        if a.out:
            a.out.write_text(json.dumps(res, indent=1))
        for c in res["checks"]:
            print(f"  {c['status']:>11}  {c['id']}: {c['detail']}")
        print(f"quality gate: {res['status']}")
        return 1 if res["status"] == "failed" else 0
    return export_pose_deltas(a.ckpt, a.out)


if __name__ == "__main__":
    sys.exit(main())
