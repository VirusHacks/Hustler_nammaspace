"""Stage provenance for resumable runs (scripts/reconstruct.sh --bundle).

Each finished stage appends one line to <work>/provenance.jsonl: its declared inputs and outputs with sha256
(folders: a hash over their files), its configuration, and the time. `stale` answers whether a stage must run again:
never recorded, an input or the configuration changed since, or an output is gone. reconstruct.sh reruns a stale
stage and everything after it, exactly as FROM=<stage> would.
"""

import hashlib
import json
import sys
import time
from pathlib import Path

from namma.cli import COMMANDS


def digest(path: Path) -> str:
    p = Path(path)
    if p.is_file():
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    if p.is_dir():
        h = hashlib.sha256()
        for f in sorted(x for x in p.rglob("*") if x.is_file() and x.name != ".DS_Store"):
            h.update(f"{f.relative_to(p).as_posix()}:{digest(f)};".encode())
        return "dir:" + h.hexdigest()
    return "missing"


def parse_config(items) -> dict:
    out = {}
    for item in items or []:
        k, _, v = item.partition("=")
        out[k] = v
    return out


def last_record(work: Path, step: str) -> dict | None:
    f = Path(work) / "provenance.jsonl"
    if not f.exists():
        return None
    rec = None
    for line in f.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            if r["step"] == step:
                rec = r
    return rec


def record(work: Path, step: str, inputs, outputs, config: dict) -> dict:
    rec = {"step": step, "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "inputs": {str(p): digest(p) for p in inputs}, "outputs": {str(p): digest(p) for p in outputs},
           "config": config}
    with open(Path(work) / "provenance.jsonl", "a") as f:
        f.write(json.dumps(rec, sort_keys=True) + "\n")
    return rec


def stale_reasons(work: Path, step: str, inputs, config: dict) -> list[str]:
    rec = last_record(work, step)
    if rec is None:
        return ["never recorded"]
    out = []
    for p in inputs:
        now = digest(p)
        if rec["inputs"].get(str(p)) != now:
            out.append(f"input {p} changed" if str(p) in rec["inputs"] else f"new input {p}")
    if rec.get("config", {}) != config:
        out.append("configuration changed")
    for p, h in rec.get("outputs", {}).items():
        if digest(Path(p)) == "missing" and h != "missing":
            out.append(f"output {p} is gone")
    return out


def _args(p):
    p.add_argument("action", choices=("record", "stale"))
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--step", required=True)
    p.add_argument("--inputs", nargs="*", type=Path, default=[])
    p.add_argument("--outputs", nargs="*", type=Path, default=[])
    p.add_argument("--config", nargs="*", default=[], help="KEY=VALUE pairs that change the stage's result")


def _run(args) -> int:
    cfg = parse_config(args.config)
    if args.action == "record":
        record(args.work, args.step, args.inputs, args.outputs, cfg)
        return 0
    reasons = stale_reasons(args.work, args.step, args.inputs, cfg)
    if reasons and reasons != ["never recorded"]:
        print(f"-- {args.step}: rerun ({'; '.join(reasons)})", file=sys.stderr)
    return 0 if reasons else 1  # 0 = stale (run it), 1 = up to date


COMMANDS.append(("provenance", _args, _run))
