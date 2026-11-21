"""Capture metadata: capture.json next to the video (template: docs/capture.template.json, rules: docs/SOP.md)."""

import datetime
import json
import sys
from pathlib import Path

from namma.cli import COMMANDS

CAMERA_HEIGHT_RANGE = (0.8, 2.0)  # metres, phone lens above the floor while filming
MEASUREMENT_RANGE = (0.3, 30.0)   # metres, one tape measurement
REQUIRED = ("version", "scene", "date", "device", "orientation", "cameraHeight", "measurements")
OPTIONAL = ("video", "overheadSegments", "blockers", "scaleCorrection", "cleanMargin", "notes")


class CaptureError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _point(v) -> bool:
    return isinstance(v, list) and len(v) == 2 and all(_num(c) for c in v)


def _check_measurements(ms, problems):
    if not isinstance(ms, list) or len(ms) < 2:
        problems.append("measurements: need a list of at least 2 tape measurements (SOP step 2)")
        return
    lo, hi = MEASUREMENT_RANGE
    seen = set()
    for i, m in enumerate(ms):
        where = f"measurements[{i}]"
        if not isinstance(m, dict):
            problems.append(f"{where}: must be an object")
            continue
        if not isinstance(m.get("id"), str) or not m["id"]:
            problems.append(f"{where}.id: a short name is required, e.g. \"living-length\"")
        elif m["id"] in seen:
            problems.append(f"{where}.id: \"{m['id']}\" is used twice")
        else:
            seen.add(m["id"])
        if not isinstance(m.get("description"), str) or not m["description"].strip():
            problems.append(f"{where}.description: say what was measured and where")
        if not _num(m.get("metres")) or not lo <= m["metres"] <= hi:
            problems.append(f"{where}.metres: must be a number between {lo} and {hi} (got {m.get('metres')!r})")
        if ("at" in m) != ("axis" in m):
            problems.append(f"{where}: give both \"at\" and \"axis\" (where to measure in the model), or neither")
        elif "at" in m:
            if not _point(m["at"]):
                problems.append(f"{where}.at: must be [x, z] in metres (from the viewer's ?debug readout)")
            if m["axis"] not in ("x", "z"):
                problems.append(f"{where}.axis: must be \"x\" or \"z\"")


def _check_segments(segs, problems):
    if not isinstance(segs, list):
        problems.append("overheadSegments: must be a list of [startSeconds, endSeconds]")
        return
    for i, s in enumerate(segs):
        if not (isinstance(s, list) and len(s) == 2 and all(_num(t) for t in s) and 0 <= s[0] < s[1]):
            problems.append(f"overheadSegments[{i}]: must be [start, end] in seconds with 0 ≤ start < end (got {s!r})")


def _check_blockers(blockers, problems):
    if not isinstance(blockers, list):
        problems.append("blockers: must be a list")
        return
    for i, b in enumerate(blockers):
        where = f"blockers[{i}]"
        if not isinstance(b, dict) or ("rect" in b) == ("line" in b):
            problems.append(f"{where}: needs exactly one of \"rect\": [x0, z0, x1, z1] or \"line\": [[x, z], [x, z]]")
            continue
        if "rect" in b:
            r = b["rect"]
            if not (isinstance(r, list) and len(r) == 4 and all(_num(v) for v in r) and r[0] < r[2] and r[1] < r[3]):
                problems.append(f"{where}.rect: must be [x0, z0, x1, z1] in metres with x0 < x1 and z0 < z1")
        else:
            ln = b["line"]
            if not (isinstance(ln, list) and len(ln) == 2 and all(_point(p) for p in ln)):
                problems.append(f"{where}.line: must be [[x, z], [x, z]] in metres")
            if "width" in b and (not _num(b["width"]) or not 0.01 <= b["width"] <= 1.0):
                problems.append(f"{where}.width: must be between 0.01 and 1 m")


def validate_capture(obj) -> tuple[dict, list[str]]:
    """Return (capture, warnings), or raise CaptureError listing every problem at once."""
    if not isinstance(obj, dict):
        raise CaptureError(["capture.json must be a JSON object"])
    problems, warnings = [], []
    missing = [k for k in REQUIRED if k not in obj]
    if missing:
        problems.append(f"missing required fields: {', '.join(missing)}")
    unknown = [k for k in obj if k not in REQUIRED + OPTIONAL and not k.startswith("_")]
    if unknown:
        warnings.append(f"unknown fields ignored (typo?): {', '.join(unknown)}")
    if "version" in obj and obj["version"] != 1:
        problems.append(f"version: expected 1 (got {obj['version']!r})")
    for key in ("scene", "device"):
        if key in obj and (not isinstance(obj[key], str) or not obj[key].strip()):
            problems.append(f"{key}: must be a non-empty string")
    if "date" in obj:
        try:
            datetime.date.fromisoformat(str(obj["date"]))
        except ValueError:
            problems.append(f"date: use YYYY-MM-DD (got {obj['date']!r})")
    if "orientation" in obj:
        if obj["orientation"] not in ("landscape", "portrait"):
            problems.append("orientation: must be \"landscape\" or \"portrait\"")
        elif obj["orientation"] == "portrait":
            warnings.append("orientation: portrait video; the SOP asks for landscape (narrower view, weaker matching)")
    if "cameraHeight" in obj:
        lo, hi = CAMERA_HEIGHT_RANGE
        if not _num(obj["cameraHeight"]) or not lo <= obj["cameraHeight"] <= hi:
            problems.append(f"cameraHeight: must be metres between {lo} and {hi} (got {obj['cameraHeight']!r}); "
                            "it is the phone's height above the floor while filming")
    if "measurements" in obj:
        _check_measurements(obj["measurements"], problems)
    if "overheadSegments" in obj:
        _check_segments(obj["overheadSegments"], problems)
    if "blockers" in obj:
        _check_blockers(obj["blockers"], problems)
    if "scaleCorrection" in obj and not isinstance(obj["scaleCorrection"], bool):
        problems.append("scaleCorrection: must be true or false")
    if "cleanMargin" in obj and obj["cleanMargin"] != "auto" and \
            (not _num(obj["cleanMargin"]) or not 0 <= obj["cleanMargin"] <= 50):
        problems.append("cleanMargin: must be \"auto\" or metres between 0 and 50")
    if "notes" in obj and not isinstance(obj["notes"], str):
        problems.append("notes: must be text")
    if problems:
        raise CaptureError(problems)
    return obj, warnings


def load_capture(path: Path) -> tuple[dict, list[str]]:
    try:
        obj = json.loads(Path(path).read_text())
    except FileNotFoundError:
        raise CaptureError([f"{path} not found"]) from None
    except json.JSONDecodeError as e:
        raise CaptureError([f"{path} is not valid JSON: {e.msg} at line {e.lineno}, column {e.colno}"]) from None
    return validate_capture(obj)


def optional_path(s: str) -> Path | None:
    """argparse type: an empty string (an unset shell variable) means "not given"."""
    return Path(s) if s else None


def optional_float(s: str) -> float | None:
    return float(s) if s else None


def camera_height(cli_value: float | None, capture: Path | None) -> tuple[float, str]:
    """Phone height above the floor while filming, and where it came from (CAM_HEIGHT wins over capture.json)."""
    if cli_value is not None:
        return cli_value, "CAM_HEIGHT / --cam-height" + (" (overrides capture.json)" if capture else "")
    if capture:
        return float(load_capture(capture)[0]["cameraHeight"]), f"{capture}"
    raise SystemExit("no camera height: set CAM_HEIGHT or put cameraHeight in capture.json (docs/SOP.md step 2)")


def in_segments(t: float, segments) -> bool:
    return any(start <= t <= end for start, end in segments or [])


def overhead_names(manifest: Path | None) -> set[str]:
    """Frame names marked overhead (Loop C) in a frames.json manifest; empty when there is no manifest."""
    if not manifest or not Path(manifest).exists():
        return set()
    frames = json.loads(Path(manifest).read_text())["frames"]
    return {name for name, f in frames.items() if f.get("overhead")}


def _check_args(p):
    p.add_argument("capture", type=Path, help="capture.json")
    p.add_argument("--name", help="scene name the pipeline was given (warns on a mismatch)")


def _check_run(args) -> int:
    try:
        cap, warnings = load_capture(args.capture)
    except CaptureError as e:
        print(f"capture-check FAILED for {args.capture}:", file=sys.stderr)
        for p in e.problems:
            print(f"  - {p}", file=sys.stderr)
        print("  Template and field guide: docs/capture.template.json, docs/SOP.md", file=sys.stderr)
        return 1
    if args.name and args.name != cap["scene"]:
        warnings.append(f"scene is \"{cap['scene']}\" in capture.json but the pipeline was given \"{args.name}\"")
    located = sum("at" in m for m in cap["measurements"])
    print(f"capture-check ok: {cap['scene']} · {cap['date']} · {cap['device']} · camera height {cap['cameraHeight']} m · "
          f"{len(cap['measurements'])} measurements ({located} located in the model) · "
          f"{len(cap.get('overheadSegments', []))} overhead segments · {len(cap.get('blockers', []))} blockers",
          file=sys.stderr)
    for w in warnings:
        print(f"  warning: {w}", file=sys.stderr)
    return 0


COMMANDS.append(("capture-check", _check_args, _check_run))
