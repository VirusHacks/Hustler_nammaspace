#!/usr/bin/env python3
"""Train the splat as an AWS SageMaker training job (same trainer as the Kaggle kernel). Drop-in like kaggle_train.py:
    sagemaker_train.py <dataset> --total-steps N --export-path DIR --export-name raw.ply
It packs scripts/train/kaggle/train_gsplat.py (gsplat 1.5.3 simple_trainer, MCMC; full + held-out eval runs, the
same flags and real-data fixes) with SageMaker paths, uploads the COLMAP dataset (images/ + sparse/0/) to a private
S3 bucket, runs one training job on an AWS Deep Learning Container (PyTorch, CUDA), waits for it, and downloads
raw.ply + metrics.json into DIR. The instance stops when the job ends. Needs the AWS CLI, signed in.

Env: SAGEMAKER_ROLE (execution role ARN, required) · SAGEMAKER_INSTANCE (default ml.g6e.2xlarge: one L40S, 48 GB;
     both runs share it) · SAGEMAKER_BUCKET (default namma-space-train-<account>-<region>) · AWS_PROFILE ·
     AWS_REGION (default us-east-1) · SAGEMAKER_IMAGE (default the PyTorch 2.6 training DLC) ·
     SAGEMAKER_NAME (job name stem) · KAGGLE_PROFILE / profile handling as in kaggle_train.py.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
KERNEL = HERE / "kaggle" / "train_gsplat.py"
sys.path.insert(0, str(HERE))
from gsplat_job import PROFILES  # noqa: E402

GPU_ARCH = {"ml.g6e": "8.9", "ml.g6.": "8.9", "ml.g5.": "8.6", "ml.p4d": "8.0", "ml.p4de": "8.0", "ml.p5.": "9.0"}


def aws(*args: str, check: bool = True) -> str:
    out = subprocess.run(["aws", *args], capture_output=True, text=True)
    if check and out.returncode != 0:
        raise SystemExit(f"aws {' '.join(args[:3])} … failed:\n{out.stderr.strip()[-2000:]}")
    return out.stdout


def entry_script(config: dict, arch: str) -> str:
    """The Kaggle kernel script with SageMaker paths. Both runs share one large GPU instead of running in turn."""
    src = KERNEL.read_text()
    swaps = [
        ('WORK, TEMP = Path("/kaggle/working"), Path("/kaggle/temp")',
         'WORK, TEMP = Path("/opt/ml/model"), Path("/tmp/namma")'),
        ('Path("/kaggle/input")', 'Path("/opt/ml/input/data")'),
        ('os.environ["TORCH_CUDA_ARCH_LIST"] = "7.5"', f'os.environ["TORCH_CUDA_ARCH_LIST"] = "{arch}"'),
        ("    if gpus == 1:  # one GPU: run one after the other",
         "    if gpus == 1 and not SHARE_GPU:  # one GPU: run one after the other"),
    ]
    for old, new in swaps:
        if old not in src:
            raise SystemExit(f"train_gsplat.py changed; cannot adapt: {old!r}")
        src = src.replace(old, new)
    return (f"CONFIG = {config!r}\nSHARE_GPU = True  # SageMaker: full + eval share the one GPU\n"
            "import os\nos.environ.setdefault('MAX_JOBS', '8')\n" + src)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("dataset", type=Path)
    p.add_argument("--total-steps", type=int, default=30000)
    p.add_argument("--max-splats", type=int, default=1_500_000)
    p.add_argument("--export-path", type=Path, default=Path("."))
    p.add_argument("--export-name", default="raw.ply")
    args, _ = p.parse_known_args(argv)

    def log(msg):
        print(f"[sagemaker] {msg}", flush=True)

    role = os.environ.get("SAGEMAKER_ROLE") or sys.exit("SAGEMAKER_ROLE (execution role ARN) is required")
    region = os.environ.get("AWS_REGION", "us-east-1")
    os.environ["AWS_DEFAULT_REGION"] = region
    instance = os.environ.get("SAGEMAKER_INSTANCE", "ml.g6e.2xlarge")
    arch = next((v for k, v in GPU_ARCH.items() if instance.startswith(k)), "8.0")
    image = os.environ.get("SAGEMAKER_IMAGE",
                           f"763104351884.dkr.ecr.{region}.amazonaws.com/pytorch-training:2.6.0-gpu-py312-cu126-ubuntu22.04-sagemaker")
    account = json.loads(aws("sts", "get-caller-identity"))["Account"]
    bucket = os.environ.get("SAGEMAKER_BUCKET", f"namma-space-train-{account}-{region}")
    stem = re.sub(r"[^a-z0-9-]", "-", os.environ.get("SAGEMAKER_NAME", args.dataset.resolve().parent.name).lower())[:40]
    job = f"namma-{stem}-{time.strftime('%Y%m%d-%H%M%S')}"
    profile = os.environ.get("KAGGLE_PROFILE", "video")
    config = {"steps": args.total_steps, "cap_max": args.max_splats, "eval": os.environ.get("KAGGLE_EVAL", "1") != "0"}
    if PROFILES[profile]:
        config["profile"], config["profile_flags"] = profile, " ".join(PROFILES[profile])

    if subprocess.run(["aws", "s3api", "head-bucket", "--bucket", bucket], capture_output=True).returncode != 0:
        log(f"creating private bucket s3://{bucket}")
        extra = [] if region == "us-east-1" else ["--create-bucket-configuration", f"LocationConstraint={region}"]
        aws("s3api", "create-bucket", "--bucket", bucket, *extra)
        aws("s3api", "put-public-access-block", "--bucket", bucket, "--public-access-block-configuration",
            "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true")
    data_uri = f"s3://{bucket}/datasets/{stem}/"
    log(f"uploading {args.dataset} -> {data_uri}")
    aws("s3", "sync", str(args.dataset), data_uri, "--only-show-errors", "--delete", "--exclude", "*.DS_Store")
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "train.py").write_text(entry_script(config, arch))
        with tarfile.open(Path(tmp) / "sourcedir.tar.gz", "w:gz") as t:
            t.add(Path(tmp) / "train.py", arcname="train.py")
        src_uri = f"s3://{bucket}/jobs/{job}/sourcedir.tar.gz"
        aws("s3", "cp", str(Path(tmp) / "sourcedir.tar.gz"), src_uri, "--only-show-errors")
    spec = {
        "TrainingJobName": job,
        "AlgorithmSpecification": {"TrainingImage": image, "TrainingInputMode": "File"},
        "RoleArn": role,
        "HyperParameters": {"sagemaker_program": json.dumps("train.py"), "sagemaker_submit_directory": json.dumps(src_uri),
                            "sagemaker_region": json.dumps(region)},
        "InputDataConfig": [{"ChannelName": "train", "DataSource": {"S3DataSource": {
            "S3DataType": "S3Prefix", "S3Uri": data_uri, "S3DataDistributionType": "FullyReplicated"}}}],
        "OutputDataConfig": {"S3OutputPath": f"s3://{bucket}/jobs/{job}/output"},
        "ResourceConfig": {"InstanceType": instance, "InstanceCount": 1, "VolumeSizeInGB": 50},
        "StoppingCondition": {"MaxRuntimeInSeconds": int(os.environ.get("SAGEMAKER_MAX_SECONDS", 3 * 3600))},
        "Tags": [{"Key": "project", "Value": "namma-space"}],
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(spec, f)
    aws("sagemaker", "create-training-job", "--cli-input-json", f"file://{f.name}")
    log(f"training job {job} on {instance} (GPU arch {arch}); console: "
        f"https://{region}.console.aws.amazon.com/sagemaker/home?region={region}#/jobs/{job}")
    last, t0 = None, time.time()
    while True:
        d = json.loads(aws("sagemaker", "describe-training-job", "--training-job-name", job))
        state = (d["TrainingJobStatus"], d.get("SecondaryStatus"))
        if state != last:
            log(f"{state[0]} / {state[1]} ({(time.time() - t0) / 60:.0f} min)")
            last = state
        if state[0] in ("Completed", "Failed", "Stopped"):
            break
        time.sleep(30)
    out = args.export_path / "sagemaker"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    log(f"billable seconds: {d.get('BillableTimeInSeconds')}; downloading results -> {out}")
    model = d.get("ModelArtifacts", {}).get("S3ModelArtifacts")
    if model:
        aws("s3", "cp", model, str(out / "model.tar.gz"), "--only-show-errors", check=False)
        if (out / "model.tar.gz").exists():
            with tarfile.open(out / "model.tar.gz") as t:
                t.extractall(out, filter="data")
    if d["TrainingJobStatus"] != "Completed":
        raise SystemExit(f"SageMaker job {job} ended {d['TrainingJobStatus']}: {d.get('FailureReason', '')[:1500]}\n"
                         f"logs: CloudWatch /aws/sagemaker/TrainingJobs/{job}")
    if not (out / "raw.ply").exists():
        raise SystemExit(f"job {job} finished without raw.ply; see {out}")
    shutil.copy2(out / "raw.ply", args.export_path / args.export_name)
    if (out / "metrics.json").exists():
        log("held-out accuracy: " + (out / "metrics.json").read_text().strip()[:600])
        shutil.copy2(out / "metrics.json", args.export_path / "metrics.json")  # read by the quality gate
    for extra in ("train_full.log", "train_eval.log", "pose_deltas.json"):
        if (out / extra).exists():
            shutil.copy2(out / extra, args.export_path / extra)
    return 0


if __name__ == "__main__":
    sys.exit(main())
