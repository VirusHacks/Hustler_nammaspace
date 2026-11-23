# Runs inside a Kaggle GPU kernel; scripts/train/kaggle_train.py prepends `CONFIG = {...}` and pushes it.
#
# Trains a Gaussian splat with gsplat's reference trainer (examples/simple_trainer.py, MCMC densification) on the
# COLMAP dataset attached to the kernel, kept in COLMAP's coordinate frame (--no-normalize-world-space) so the
# pipeline's alignment applies unchanged. With two GPUs, two runs go in parallel:
#   full: every frame except the first (the model we publish)       -> /kaggle/working/raw.ply
#   eval: every 8th frame held out, scored against the real photos  -> /kaggle/working/metrics.json, renders/
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

GSPLAT = "1.5.3"
WORK, TEMP = Path("/kaggle/working"), Path("/kaggle/temp")
TEMP.mkdir(parents=True, exist_ok=True)
STEPS = int(CONFIG["steps"])  # noqa: F821 (prepended)
EVAL = bool(CONFIG.get("eval", True))  # noqa: F821


def sh(cmd: str, **kw) -> None:
    print(f"$ {cmd}", flush=True)
    subprocess.run(cmd, shell=True, check=True, **kw)


def find_dataset() -> Path:
    """The folder holding images/ and sparse/0/ (Kaggle may or may not have unzipped colmap.zip)."""
    for d in Path("/kaggle/input").rglob("sparse"):
        if (d / "0").is_dir() and (d.parent / "images").is_dir():
            return d.parent
    for z in Path("/kaggle/input").rglob("colmap.zip"):
        out = TEMP / "data"
        zipfile.ZipFile(z).extractall(out)
        return out
    raise SystemExit("no COLMAP dataset (images/ + sparse/0/) under /kaggle/input")


data = find_dataset()
print("dataset:", data, len(list((data / "images").iterdir())), "images", flush=True)


def drop_unobserved_images(data: Path) -> Path:
    """gsplat's COLMAP loader indexes every training image's 3D points (depth loss) and crashes with a KeyError on an
    image that observes none (first real capture: kf_0042, the single frame taken at a tracking recovery, had no
    LiDAR depth). Such images cannot be supervised: train on a copy of the model without them, and say which. The
    copy is BINARY (images.bin), because the pinned pycolmap SceneManager's text reader fails under Python 3."""
    import struct
    sparse = data / "sparse" / "0"
    if not (sparse / "images.txt").exists() or not (sparse / "images.bin").exists():
        return data
    body = [ln for ln in (sparse / "images.txt").read_text().splitlines() if not ln.startswith("#")]
    keep, dropped = [], []
    for i in range(0, len(body) - 1, 2):
        pts = body[i + 1].split()
        if any(pts[k] != "-1" for k in range(2, len(pts), 3)):
            keep.append((body[i].split(), pts))
        else:
            dropped.append(body[i].split()[-1])
    if not dropped:
        return data
    out = TEMP / "data_train"
    (out / "sparse" / "0").mkdir(parents=True, exist_ok=True)
    for f in ("cameras.bin", "points3D.bin"):  # the files gsplat's reader loads; images.bin is rewritten below
        shutil.copy(sparse / f, out / "sparse" / "0" / f)
    with open(out / "sparse" / "0" / "images.bin", "wb") as fh:  # COLMAP binary layout (read_write_model.py)
        fh.write(struct.pack("<Q", len(keep)))
        for h, pts in keep:
            fh.write(struct.pack("<idddddddi", int(h[0]), *map(float, h[1:8]), int(h[8])))
            fh.write(h[9].encode() + b"\x00")
            n = len(pts) // 3
            fh.write(struct.pack("<Q", n))
            for k in range(n):
                fh.write(struct.pack("<ddq", float(pts[3 * k]), float(pts[3 * k + 1]), int(pts[3 * k + 2])))
    if not (out / "images").exists():
        (out / "images").symlink_to(data / "images")
    print(f"training without {len(dropped)} image(s) that observe no 3D point (no LiDAR depth): {dropped}", flush=True)
    return out


data = drop_unobserved_images(data)
sh("nvidia-smi --query-gpu=name,memory.total --format=csv")

# Install gsplat and the example trainer's dependencies. Its requirements pin numpy<2, which has no build for
# Kaggle's Python 3.13, so that pin is skipped and the COLMAP reader's one numpy-1-only line is patched below.
os.environ["TORCH_CUDA_ARCH_LIST"] = "7.5"  # T4: compile CUDA code for this GPU only
sh(f"pip install -q gsplat=={GSPLAT}")
sh(f"git clone -q --depth 1 -b v{GSPLAT} https://github.com/nerfstudio-project/gsplat.git {TEMP}/gsplat")
# examples/datasets has no __init__.py, so Kaggle's preinstalled Hugging Face `datasets` package would shadow it.
(TEMP / "gsplat" / "examples" / "datasets" / "__init__.py").touch()
sh("pip install -q viser 'git+https://github.com/nerfstudio-project/nerfview@4538024fe0d15fd1a0e4d760f3695fc44ca72787' "
   "'imageio[ffmpeg]' scikit-learn tqdm 'torchmetrics[image]' 'tyro>=0.8.8' tensorboard tensorly pyyaml matplotlib "
   "splines 'git+https://github.com/rmbrualla/pycolmap@cc7ea4b7301720ac29287dbe450952511b32125e'")
sh("pip install -q --no-build-isolation 'git+https://github.com/rahul-goel/fused-ssim@328dc9836f513d00c4b5bc38fe30478b4435cbb5'")
# That COLMAP reader has one numpy-1-only line: np.uint64(-1) overflows under numpy 2. Same value, written for both.
import importlib.util  # noqa: E402
sm = Path(importlib.util.find_spec("pycolmap").submodule_search_locations[0]) / "scene_manager.py"
sm.write_text(sm.read_text().replace("np.uint64(-1)", "np.uint64(np.iinfo(np.uint64).max)"))
sh(f"{sys.executable} -c 'import pycolmap; print(\"pycolmap ok\", pycolmap.SceneManager.INVALID_POINT3D)'")
t0 = time.time()
sh("python -c \"from gsplat.cuda._backend import _C; print('gsplat CUDA ready', _C is not None)\"")  # compile once
print(f"gsplat compile: {time.time() - t0:.0f} s", flush=True)

examples = TEMP / "gsplat" / "examples"
# An early evaluation and PLY export exercise every later stage within minutes, so a failure there doesn't cost
# a full training run.
checks = f"{min(300, STEPS)} {STEPS}" if STEPS > 1000 else f"{STEPS}"
# ARKit profile (M4): the approved extra flags come from gsplat_job.py via CONFIG; absent for the video profile.
PROFILE_FLAGS = CONFIG.get("profile_flags", "")  # noqa: F821
common = (f"mcmc --disable-viewer --disable-video --data-dir {data} --data-factor 1 --no-normalize-world-space "
          + (f"{PROFILE_FLAGS} " if PROFILE_FLAGS else "") +
          f"--max-steps {STEPS} --eval-steps {checks} --save-steps {STEPS} --save-ply --ply-steps {checks}")
gpus = int(subprocess.run("nvidia-smi -L | wc -l", shell=True, capture_output=True, text=True).stdout.strip() or 1)
runs = {"full": f"--test-every 100000 --result-dir {TEMP}/full"}
if EVAL:
    runs["eval"] = f"--test-every 8 --result-dir {TEMP}/eval"
procs = {}
for i, (name, extra) in enumerate(runs.items()):
    env = {**os.environ, "CUDA_VISIBLE_DEVICES": str(i % gpus)}
    log = open(WORK / f"train_{name}.log", "w")
    cmd = f"{sys.executable} simple_trainer.py {common} {extra}"
    print(f"[{name}] GPU {i % gpus}: {cmd}", flush=True)
    procs[name] = (subprocess.Popen(cmd, shell=True, cwd=examples, env=env, stdout=log, stderr=subprocess.STDOUT), log)
    if gpus == 1:  # one GPU: run one after the other
        procs[name][0].wait()
start = time.time()
while any(p.poll() is None for p, _ in procs.values()):
    time.sleep(120)
    for name, (p, log) in procs.items():
        log.flush()
        tail = Path(log.name).read_text(errors="replace").replace("\r", "\n").strip().splitlines()[-1:]
        print(f"[{name}] {(time.time() - start) / 60:.0f} min: {tail[0][-160:] if tail else ''}", flush=True)
for name, (p, log) in procs.items():
    log.close()
    if p.returncode != 0:
        print(Path(log.name).read_text(errors="replace")[-6000:], flush=True)
        raise SystemExit(f"{name} training failed ({p.returncode})")

def by_step(paths):
    return sorted(paths, key=lambda f: int(re.search(r"(\d+)(?:_\d+)?\.\w+$", f).group(1)))


plys = by_step(glob.glob(f"{TEMP}/full/ply/point_cloud_*.ply"))
shutil.copy(plys[-1], WORK / "raw.ply")
result = {"steps": STEPS, "trainer": f"gsplat {GSPLAT} simple_trainer mcmc", "train_minutes": round((time.time() - start) / 60, 1)}
if EVAL:
    stats = by_step(glob.glob(f"{TEMP}/eval/stats/val_step*.json"))
    result["heldout"] = json.loads(Path(stats[-1]).read_text())
    (WORK / "renders").mkdir(exist_ok=True)
    for f in sorted(glob.glob(f"{TEMP}/eval/renders/val_step{STEPS - 1}_*.png")):
        shutil.copy(f, WORK / "renders" / Path(f).name)  # real photo | render, side by side
if "--pose-opt" in PROFILE_FLAGS:
    # Learned per-image pose corrections (on top of the ARKit poses, which stay authoritative): exported so the
    # report shows how far the splat's cameras moved. Same maths as gsplat_job.pose_delta_summary.
    import torch  # noqa: E402
    sys.path.insert(0, str(examples))
    from utils import rotation_6d_to_matrix  # noqa: E402  (gsplat examples/utils.py)
    ckpts = by_step(glob.glob(f"{TEMP}/full/ckpts/ckpt_*_rank0.pt"))
    emb = torch.load(ckpts[-1], map_location="cpu")["pose_adjust"]["embeds.weight"]
    ident = torch.tensor([1.0, 0, 0, 0, 1, 0])
    R = rotation_6d_to_matrix(emb[:, 3:] + ident)
    ang = torch.rad2deg(torch.arccos(((R.diagonal(dim1=-2, dim2=-1).sum(-1) - 1) / 2).clamp(-1, 1)))
    tr = emb[:, :3].norm(dim=1)
    q = lambda v, p: float(v.quantile(p))  # noqa: E731
    result["poseDeltas"] = {"images": len(emb), "translationM": {"median": q(tr, .5), "p90": q(tr, .9), "max": float(tr.max())},
                            "rotationDeg": {"median": q(ang, .5), "p90": q(ang, .9), "max": float(ang.max())},
                            "meanTranslationCameraAxesM": emb[:, :3].mean(0).tolist()}
    (WORK / "pose_deltas.json").write_text(json.dumps(result["poseDeltas"], indent=1))
(WORK / "metrics.json").write_text(json.dumps(result, indent=1))
print("done:", json.dumps(result), flush=True)
