"""POIs for the scene package (Architecture 5.6, 6.2 `pois.py`; D-POI, D-ROOM).

1. Capture POIs (pois.jsonl) are keyframe-anchored: world = that keyframe's FINAL pose (today the ARKit pose) applied
   to offsetCam, then the one scene matrix (POI-4). A POI whose keyframe is not used for reconstruction (limited
   tracking, an unregistered segment) cannot be placed and fails the build: nothing is guessed.
2. pois.manual.json (the `?edit` editor's file) is merged with POI-3 precedence; manual fields win.
3. Every POI, room and zone gets an approach cell: the nearest cell (centre distance, then lowest index) that is
   reachable from the spawn and has clearance >= nav.clearance (0.30 m, NAV-5), the same rule the viewer applies
   at run time (viewer/src/nav/pois.js resolvePois). A manual `approach` is kept as the search target. A view pose
   at eye height looks from the approach towards the POI.
4. Any POI without a reachable approach fails the build (the list says which and why).
"""

import json
import math
from pathlib import Path

import numpy as np

from namma.align import apply_matrix, yaw_from_forward
from namma.cli import COMMANDS
from namma.contracts import ContractError, nav_params, validate
from namma.nav import NavGrid

MAX_PITCH = 0.35  # rad, the tour's pitch clamp (tour.py)


class PoiMergeError(ValueError):
    pass


def capture_poi_world(keyframe, offset_cam) -> np.ndarray:
    """POI-4: offsetCam (ARKit camera coordinates of that keyframe) -> V through the keyframe's final pose."""
    T = keyframe.T
    return T[:3, :3] @ np.asarray(offset_cam, dtype=np.float64) + T[:3, 3]


def generated_pois(bundle, used_ids, M: np.ndarray, final=None) -> tuple[list[dict], list[dict]]:
    """pois.json records from pois.jsonl, plus the POIs that could not be placed (with the reason).

    final: {keyframe id: Keyframe with its FINAL pose} (bundle.final_keyframes); default the recorded ARKit poses."""
    used = set(used_ids)
    final = final or {}
    out, unplaced = [], []
    zone = bundle.manifest.get("zone")
    excluded = getattr(bundle, "excluded", None) or {}   # M6 venue input: why each unused keyframe is unused
    for p in bundle.pois:
        kf = bundle.keyframe(p["keyframeId"])
        if kf is None or kf.id not in used:
            why = ("unknown keyframe" if kf is None else
                   f"its keyframe {kf.id} is not used for reconstruction ("
                   + (excluded[kf.id] if kf.id in excluded else
                      'tracking ' + kf.tracking if kf.tracking != 'normal' else
                      'segment ' + str(kf.segment) + ' not registered (M6)') + ")")
            unplaced.append({"id": p["id"], "label": p["label"], "keyframeId": p["keyframeId"], "reason": why})
            continue
        world = apply_matrix(M, capture_poi_world(final.get(kf.id, kf), p["offsetCam"])[None, :])[0]
        rec = {"id": p["id"], "label": p["label"], "position": [round(float(v), 4) for v in world],
               "source": "capture", "keyframeId": kf.id}
        if p.get("category"):
            rec["category"] = p["category"]
        if getattr(kf, "zone", None) or zone:
            rec["zone"] = kf.zone or zone
        out.append(rec)
    return out, unplaced


def merge_pois(generated: dict | None, manual: dict | None) -> dict:
    """POI-3 merge (same algorithm as viewer/src/nav/pois.js mergePois; shared fixture contracts/poi-merge.json)."""
    gen = generated if generated is not None else {"version": 1, "pois": []}
    man = manual if manual is not None else {"version": 1, "pois": []}
    for name, obj, contract in (("generated", gen, "pois"), ("manual", man, "pois-manual")):
        problems = validate(contract, obj)
        if problems:
            raise PoiMergeError(f"{name}:{problems[0].path}: {problems[0].message}")
    out = {p["id"]: dict(p) for p in gen["pois"]}
    order = [p["id"] for p in gen["pois"]]
    for i, m in enumerate(man["pois"]):
        if m.get("deleted"):
            out.pop(m["id"], None)
            continue
        fields = {k: v for k, v in m.items() if k not in ("id", "deleted")}
        if m["id"] in out:
            out[m["id"]] = {**out[m["id"]], **fields, "id": m["id"]}
            continue
        for need in ("label", "position"):
            if need not in fields:
                raise PoiMergeError(f"manual:pois[{i}].{need}: an added POI needs label and position")
        out[m["id"]] = {"id": m["id"], **fields}
        order.append(m["id"])
    merged = {"version": 1, "pois": [out[i] for i in order if i in out]}
    problems = validate("pois", merged)
    if problems:
        raise PoiMergeError(f"merged:{problems[0].path}: {problems[0].message}")
    return merged


def view_pose(approach_xz, eye_height: float, target, fallback_yaw: float = 0.0) -> dict:
    """three.js camera at eye height over the approach point, turned towards the POI (Euler YXZ: yaw, then pitch)."""
    ax, az = approach_xz
    d = np.array([target[0] - ax, target[1] - eye_height, target[2] - az], dtype=np.float64)
    horiz = float(np.hypot(d[0], d[2]))
    yaw = yaw_from_forward(d) if horiz > 0.05 else fallback_yaw
    pitch = float(np.clip(math.atan2(d[1], horiz), -MAX_PITCH, MAX_PITCH)) if horiz > 0.05 else 0.0
    cy, sy, cp, sp = math.cos(yaw / 2), math.sin(yaw / 2), math.cos(pitch / 2), math.sin(pitch / 2)
    q = [cy * sp, sy * cp, -sy * sp, cy * cp]  # q_yaw(Y) * q_pitch(X), [x, y, z, w]
    return {"position": [round(float(ax), 4), round(float(eye_height), 4), round(float(az), 4)],
            "quaternion": [round(v, 6) for v in q]}


def resolve_pois(merged: dict, nav: NavGrid, spawn_xz, eye_height: float) -> tuple[dict, list[dict]]:
    """Approach + view for every POI; returns (pois.json, per-POI reachability rows)."""
    start = nav.start_cell(*spawn_xz)
    reach = nav.reachable_from(*start) if start else np.zeros_like(nav.safe)
    accept = reach & nav.approach_ok
    rows, out = [], []
    for p in merged["pois"]:
        x, y, z = p["position"]
        target = p.get("approach") or {"x": x, "z": z}
        cell = nav.nearest(target["x"], target["z"], accept)
        rec = {k: v for k, v in p.items() if k not in ("approach", "view")}
        row = {"id": p["id"], "label": p["label"], "category": p.get("category"), "source": p.get("source"),
               "position": p["position"]}
        if cell is None:
            row.update(reachable=False, reason="no reachable cell with clearance >= "
                       f"{nav.p['clearance']} m" + ("" if start else " (the spawn is not on a safe cell)"))
            if "approach" in p:
                rec["approach"] = p["approach"]
        else:
            axz = nav.centre(*cell)
            rec["approach"] = {"x": round(axz[0], 4), "z": round(axz[1], 4)}
            # M7: eye height above the approach cell's own floor (raised floors, ramps, tiers)
            rec["view"] = p.get("view") or view_pose(axz, nav.floor_y(*cell) + eye_height, (x, y, z))
            if nav.heights is not None:
                rec["approach"]["y"] = round(nav.floor_y(*cell), 4)
            row.update(reachable=True, approach=rec["approach"], approachDistance=round(float(np.hypot(axz[0] - x, axz[1] - z)), 3),
                       clearance=round(float(nav.clearance[cell[1], cell[0]]), 3))
        out.append(rec)
        rows.append(row)
    return {"version": 1, "pois": out}, rows


def _args(p):
    p.add_argument("bundle", type=Path)
    p.add_argument("--ingest", type=Path, required=True)
    p.add_argument("--scene", type=Path, required=True, help="scene.json (matrix, grid, spawn, eyeHeight)")
    p.add_argument("--manual", type=Path, help="pois.manual.json (default: next to scene.json, if present)")
    p.add_argument("--out", type=Path, required=True, help="pois.json")
    p.add_argument("--report", type=Path, required=True, help="reachability report (JSON)")


def _run(args) -> int:
    from namma.bundle import final_keyframes, load_stage_input, pose_set_id
    from namma.clean import scene_matrix
    from namma.grid import load_grid_png
    from namma.scene import read_scene, update_optional
    scene = read_scene(args.scene)
    M = scene_matrix(scene)
    ingest = json.loads(args.ingest.read_text())
    b = load_stage_input(args.bundle, ingest)
    used = ingest["selection"]["used"]
    generated, unplaced = generated_pois(b, used, M, {k.id: k for k in final_keyframes(b, ingest)})
    manual_path = args.manual or args.scene.parent / "pois.manual.json"
    manual = json.loads(manual_path.read_text()) if manual_path.exists() else None
    try:
        merged = merge_pois({"version": 1, "pois": generated}, manual)
    except (PoiMergeError, ContractError) as e:
        print(f"!! POI merge failed: {e}")
        return 1
    # an unplaced generated POI is resolved only by the operator: deleted, or re-added with an explicit position (the
    # merge above requires label + position for it, since it has no generated record)
    manual_ids = {m["id"] for m in (manual or {}).get("pois", [])}
    resolved = [u for u in unplaced if u["id"] in manual_ids]
    unplaced = [u for u in unplaced if u["id"] not in manual_ids]
    grid =load_grid_png(scene["grid"], args.scene.parent / scene["grid"]["url"])
    heights, stairs = None, None
    if scene.get("height"):  # M7: height-aware reachability (step rule, stair areas) and view poses
        from PIL import Image
        heights = np.asarray(Image.open(args.scene.parent / scene["height"]["url"]), dtype=np.int64)
        edits_p = args.scene.parent / (scene.get("edits") or {}).get("url", "edits.json")
        if edits_p.exists():
            from namma.grid import rasterize_blockers
            stairs = rasterize_blockers([{"rect": s_["rect"]} for s_ in json.loads(edits_p.read_text()).get("stairs", [])],
                                        np.array([grid.origin_x, grid.origin_z]), grid.cell, grid.free.shape)
    nav = NavGrid(grid.free, grid.origin_x, grid.origin_z, grid.cell, nav_params(scene), heights=heights,
                  height_step=(scene.get("height") or {}).get("step", 0.02), stairs=stairs,
                  height_origin=(scene.get("height") or {}).get("origin", 0.0))
    pois, rows = resolve_pois(merged, nav, (scene["spawn"]["x"], scene["spawn"]["z"]), scene.get("eyeHeight", 1.6))
    args.out.write_text(json.dumps(pois, indent=1))
    update_optional(args.scene, pois={"url": args.out.name})
    failed = [r for r in rows if not r["reachable"]] + [{**u, "reachable": False} for u in unplaced]
    report = {"version": 1, "pois": rows, "unplaced": unplaced, "resolvedByManual": [u["id"] for u in resolved], "manual": str(manual_path) if manual else None,
              "required": len(rows) + len(unplaced), "reachable": sum(r["reachable"] for r in rows),
              "failed": [f["id"] for f in failed], "ok": not failed, "poseSetId": pose_set_id(ingest)}
    args.report.write_text(json.dumps(report, indent=1))
    for r in rows:
        print(f"   {'ok ' if r['reachable'] else '!! '}{r['id']}: " + (
            f"approach {r['approach']['x']:.2f}, {r['approach']['z']:.2f} ({r['approachDistance']} m away, clearance "
            f"{r['clearance']} m)" if r["reachable"] else r["reason"]))
    for u in unplaced:
        print(f"   !! {u['id']}: not placed: {u['reason']}")
    for u in resolved:
        print(f"   -- {u['id']}: not placed from capture; resolved by {manual_path.name} (operator)")
    print(f"pois: {report['reachable']} of {report['required']} reachable -> {args.out}")
    if failed:
        print(f"!! {len(failed)} POI(s) unreachable or unplaced: the build fails (fix the capture, add a clear rect in "
              "edits.json, or move/delete the POI in pois.manual.json)")
        return 1
    return 0


COMMANDS.append(("pois", _args, _run))
