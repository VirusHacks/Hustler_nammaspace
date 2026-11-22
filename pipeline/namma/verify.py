"""Scale check: the tape measurements in capture.json against the same distances in the model.

A measurement located with "at": [x, z] and "axis" is measured in the model from that point, along that axis,
between the nearest wall faces on either side (layout.json walls: obstacles reaching ≥ 1.9 m, so furniture
along the wall doesn't shorten it). Optionally the scale is corrected from the tape: the median real/model
ratio is applied through scene.json, and the caller re-runs everything downstream.
"""

import json
import sys
from pathlib import Path

import numpy as np

from namma.align import eye_height
from namma.capture import load_capture, optional_path
from namma.cli import COMMANDS
from namma.scene import read_scene, update_scene

APPLY_ABOVE = 0.005  # don't rescale for less than 0.5 %


def wall_span(walls: list[dict], at, axis: str, cell: float) -> float | None:
    """Distance between the wall faces either side of `at` along x or z; None if `at` is in a wall or a side is open.

    Wall rects cover whole grid cells and the real surface lies somewhere inside the first wall cell, so each
    face is taken at that cell's centre (half a cell beyond the rect edge).
    """
    x, z = at
    a = 0 if axis == "x" else 1  # index of the measured coordinate in [x, z]
    lo_i, hi_i = (0, 2) if axis == "x" else (1, 3)
    cross_lo, cross_hi = (1, 3) if axis == "x" else (0, 2)
    pos, cross = (x, z)[a], (x, z)[1 - a]
    plus, minus = np.inf, -np.inf
    for w in walls:
        r = w["rect"]
        if not r[cross_lo] <= cross <= r[cross_hi]:
            continue
        if r[lo_i] <= pos <= r[hi_i]:
            return None  # standing inside a wall
        if r[lo_i] > pos:
            plus = min(plus, r[lo_i])
        else:
            minus = max(minus, r[hi_i])
    if not np.isfinite(plus) or not np.isfinite(minus):
        return None
    return float(plus - minus + cell)


def verify(measurements: list[dict], walls: list[dict], cell: float) -> dict:
    rows = []
    for m in measurements:
        row = {"id": m["id"], "description": m["description"], "real": m["metres"], "model": None, "errorPct": None}
        if "at" not in m:
            row["status"] = "not located (add \"at\" and \"axis\", see docs/SOP.md)"
        else:
            model = wall_span(walls, m["at"], m["axis"], cell)
            if model is None:
                row["status"] = "no wall found on both sides of that point along that axis"
            else:
                row.update(model=round(model, 3), errorPct=round((model - m["metres"]) / m["metres"] * 100, 2),
                           status="ok")
        rows.append(row)
    ratios = [r["real"] / r["model"] for r in rows if r["model"]]
    return {"measurements": rows, "located": len(ratios),
            "factor": round(float(np.median(ratios)), 5) if ratios else None,
            "maxAbsErrorPct": max((abs(r["errorPct"]) for r in rows if r["model"]), default=None)}


def apply_scale_correction(scene_path: Path, factor: float) -> dict:
    """Scale the world about its origin (floor stays at y = 0): splat matrix, spawn and the scale record."""
    scene = read_scene(scene_path)
    M = np.array(scene["splat"]["matrix"], dtype=np.float64).reshape(4, 4).T
    M = np.diag([factor, factor, factor, 1.0]) @ M
    spawn = {**scene["spawn"], "x": scene["spawn"]["x"] * factor, "z": scene["spawn"]["z"] * factor}
    old = scene.get("scale", {"tapeFactor": 1.0})
    scale = {**old, "metresPerUnit": float(np.linalg.norm(M[:3, 0])), "source": "tape",
             "tapeFactor": round(float(old.get("tapeFactor", 1.0)) * factor, 6)}
    extra = {}
    if "cameraHeight" in old:  # the filming height in metres changes with the scale, and the eye height with it
        scale["cameraHeight"] = round(old["cameraHeight"] * factor, 4)
        extra["eyeHeight"] = eye_height(scale["cameraHeight"])
    return update_scene(scene_path, splat={**scene["splat"], "matrix": [float(v) for v in M.T.ravel()]},
                        spawn=spawn, scale=scale, **extra)


def format_table(result: dict) -> str:
    lines = ["| Measurement | Real (m) | Model (m) | Error | Status |", "|---|---|---|---|---|"]
    for r in result["measurements"]:
        model = f"{r['model']:.3f}" if r["model"] else "–"
        err = f"{r['errorPct']:+.1f} %" if r["errorPct"] is not None else "–"
        lines.append(f"| {r['id']}: {r['description']} | {r['real']:.3f} | {model} | {err} | {r['status']} |")
    return "\n".join(lines)


def _bool_flag(s: str) -> bool | None:
    return None if s == "" else s.lower() in ("1", "true", "yes")


def _add_arguments(p):
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--capture", type=optional_path, help="capture.json with the tape measurements")
    p.add_argument("--correct", type=_bool_flag, default=None,
                   help="1/0: rescale from the tape (default: capture.json scaleCorrection, else no)")
    p.add_argument("--out", type=Path, required=True, help="scale.json for the report")


def _run(args) -> int:
    if not args.capture:
        args.out.write_text(json.dumps({"measurements": [], "located": 0, "factor": None, "applied": False,
                                        "note": "no capture.json: scale not verified"}, indent=1))
        print("verify-scale: no capture.json, so no tape measurements to check against")
        return 0
    cap = load_capture(args.capture)[0]
    scene = read_scene(args.scene)
    layout = json.loads((args.scene.parent / scene["layout"]["url"]).read_text())
    result = verify(cap["measurements"], layout["walls"], scene["grid"]["cellSize"])
    correct = args.correct if args.correct is not None else bool(cap.get("scaleCorrection", False))
    k = result["factor"]
    result["applied"] = bool(correct and k is not None and abs(k - 1) > APPLY_ABOVE)
    print(format_table(result))
    if k is None:
        print("verify-scale: no measurement could be located in the model yet", file=sys.stderr)
    elif result["applied"]:
        apply_scale_correction(args.scene, k)
        print(f"verify-scale: scale corrected ×{k:.4f} from the tape ({(1 / k - 1) * 100:+.1f} % before); "
              "re-run everything downstream")
    else:
        print(f"verify-scale: tape/model ratio {k:.4f}; max error {result['maxAbsErrorPct']:.1f} %"
              + ("" if correct else " (report only; set scaleCorrection: true to rescale)"))
    args.out.write_text(json.dumps(result, indent=1))
    return 0


COMMANDS.append(("verify-scale", _add_arguments, _run))
