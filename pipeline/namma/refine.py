"""Gated pose refinement (Architecture v1.1 5.4, 6.2 `refine.py`; M6): COLMAP bundle adjustment from the registered
ARKit poses, the drift gate, the T+90 hard stop, and pose-set identity.

Sequence (the approved one, run on the training dataset of the registered ARKit pose set):
  feature_extractor            SIFT on the dataset images; each image keeps its own PINHOLE intrinsics
  spatial_matcher              pairs chosen from the pose PRIORS (camera centres in V, written to the database)
  point_triangulator           tracks triangulated with the registered poses FIXED (--Mapper.fix_existing_frames 1)
  bundle_adjuster              poses and points refined; intrinsics fixed (refine_focal / principal / extra = 0)
  model_aligner                the result aligned back onto the registered ARKit camera centres (Sim(3), custom)
Capabilities are probed from the installed COLMAP and recorded, never assumed. COLMAP 4.2.1 (this Mac):
`bundle_adjuster` has NO pose-prior term and no gauge option; the priors in the database are used by
`spatial_matcher` (pair selection) only; `pose_prior_mapper` is the one command with position priors (not in the
approved sequence; escalated, D-M6A). So the BA here is INITIALISED from the ARKit poses and gauge-fixed afterwards
by model_aligner; it is not prior-constrained, and the report says exactly that.

The refined result is validated: every image refined, finite rigid poses, Sim(3) scale 1 +- 0.01 [A 5.2] (outside
it is rejected; the aligner's Sim(3) is reported, not hidden). Its signals are recomputed from raw observations with
the refined per-keyframe poses (marker residual, seam residual) and compared with the registered ARKit poses.

Drift gate [A 5.4]: fires when the median marker residual > 8 cm, the BA pose-delta p90 > 8 cm, or the seam
residual > 5 cm (strictly greater). Not fired: the registered ARKit pose set is final. Fired: the refined set is
final only if it is valid and not worse on the marker and seam residuals; otherwise the registered ARKit set is
final (consistent in itself) and the report says the gate fired and why refinement was not used. A refinement that
times out at the T+90 deadline is never a passed gate: its status is `timeout`, the BA signal is unmeasured, and the
registered ARKit pose set ships (Architecture 8: "ship the ARKit-pose version").

Event clock: T = the first zone on the Mac [A 8]. EVENT_T0 (ISO-8601 or epoch seconds) sets it explicitly; otherwise
the first ingest of the venue records it in <work>/event.json, and every rerun uses that same T. Deadline = T + 90 min.
"""

import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

from namma.cli import COMMANDS
from namma.conventions import ARKIT_TO_CV, column_major, matrix_from_column_major, rigid_problems

GATE = {"markerResidualM": 0.08, "baDeltaP90M": 0.08, "seamResidualM": 0.05}   # [A 5.4] strictly greater fires
# (P) supplemental localised trigger (D-M6A-R2 M6R2-7): the worst run of 3 consecutive keyframes at a seam, same 5 cm
# limit as the seam (no global threshold lowered). Catches drift that grows along a capture, which the p90 averages.
SUPPLEMENTAL = {"localSeamResidualM": 0.05}
DEADLINE_MIN = 90                                                              # [A 8] T+90 BA deadline
REFINE_DEFAULTS = {
    "priorStdM": 0.05,            # (P) prior position std: database priors (pair selection) and prior-BA covariance
    "backend": "auto",            # auto: PyCOLMAP prior BA when available, else the CLI bundle_adjuster (unconstrained)
    "spatialMaxDistanceM": 6.0,   # (P) spatial_matcher neighbourhood
    "spatialMaxNeighbours": 30,   # (P)
    "alignmentMaxErrorM": 0.20,   # (P) model_aligner RANSAC inlier threshold
    "maxScaleDeviation": 0.01,    # [A 5.2]
    "markerWorsenToleranceM": 0.002,  # (P) refined may not be worse than registered by more than this
    "seamWorsenToleranceM": 0.002,    # (P)
}


class Timeout(Exception):
    pass


# --- event clock -------------------------------------------------------------------------------------------------------

def parse_t0(text: str) -> float:
    text = text.strip()
    try:
        return float(text)
    except ValueError:
        from datetime import datetime
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def event_clock(work: Path, explicit: str | None = None, now: float | None = None,
                deadline_min: float = DEADLINE_MIN) -> dict:
    """{t0, source, deadline}: EVENT_T0 if given (recorded), else the recorded first ingest, else now (recorded)."""
    f = Path(work) / "event.json"
    rec = json.loads(f.read_text()) if f.exists() else None
    if explicit:
        rec = {"t0": parse_t0(explicit), "source": "EVENT_T0"}
    elif rec is None:
        rec = {"t0": float(now if now is not None else time.time()), "source": "first venue ingest on this Mac"}
    rec["deadlineMin"] = deadline_min
    rec["deadline"] = rec["t0"] + deadline_min * 60.0
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(rec, indent=1))
    return rec


# --- COLMAP capabilities -------------------------------------------------------------------------------------------

def _help(colmap: str, cmd: str) -> str:
    try:
        r = subprocess.run([colmap, cmd, "-h"], capture_output=True, text=True, timeout=30)
        return r.stdout + r.stderr
    except (OSError, subprocess.TimeoutExpired):
        return ""


def capabilities(colmap: str = "colmap") -> dict:
    """What the installed COLMAP can actually do for this sequence (parsed from its own help, not assumed)."""
    if shutil.which(colmap) is None and not Path(colmap).exists():
        return {"available": False, "reason": f"{colmap} not found"}
    head = _help(colmap, "help")
    m = re.search(r"COLMAP ([0-9][0-9.]*)", head)
    ba, tri, al, sp, ppm = (_help(colmap, c) for c in ("bundle_adjuster", "point_triangulator", "model_aligner",
                                                        "spatial_matcher", "pose_prior_mapper"))
    ba_opts = set(re.findall(r"--([A-Za-z_.]+)", ba))
    caps = {
        "available": True, "version": m.group(1) if m else None,
        "spatialMatcher": "SpatialMatching." in sp,
        "triangulatorFixesPoses": "Mapper.fix_existing_frames" in tri,
        "bundleAdjusterPriorOptions": sorted(o for o in ba_opts if "prior" in o.lower()),
        "bundleAdjusterGaugeOptions": sorted(o for o in ba_opts if "gauge" in o.lower() or "constant" in o.lower()),
        "modelAlignerReferenceImages": "--ref_images_path" in al and "--transform_path" in al,
        "posePriorMapper": "prior_position_std" in ppm,
    }
    ok, why = pycolmap_available()
    caps["pycolmapPriorBundleAdjuster"] = ok
    caps["pycolmap"] = why
    caps["priorConstrainedBundleAdjustment"] = bool(caps["bundleAdjusterPriorOptions"]) or ok
    caps["summary"] = (
        f"COLMAP {caps['version']}: the CLI bundle_adjuster " + (
            "accepts pose priors" if caps["bundleAdjusterPriorOptions"] else "has NO pose-prior term")
        + ("; bundle adjustment runs PRIOR-CONSTRAINED through " + why + " create_pose_prior_bundle_adjuster "
           "(per-image position priors with covariance; the priors fix the gauge)" if ok else
           "; " + why + ": the ARKit poses only initialise the CLI BA, model_aligner fixes the gauge afterwards")
        + "; spatial_matcher uses the database priors for pair selection"
        + ("; pose_prior_mapper has position priors (not in the approved sequence)" if caps["posePriorMapper"] else ""))
    return caps


# --- the COLMAP run ----------------------------------------------------------------------------------------------------

def _remaining(deadline):
    if deadline is None:
        return None
    r = deadline - time.time()
    if r <= 0:
        raise Timeout("the refinement deadline has passed")
    return r


def _sh(colmap, args, log, deadline):
    try:
        r = subprocess.run([colmap, *args], capture_output=True, text=True, timeout=_remaining(deadline))
    except subprocess.TimeoutExpired as e:
        raise Timeout(f"colmap {args[0]} was stopped at the deadline") from e
    log.append({"command": args[0], "returncode": r.returncode, "tail": (r.stderr + r.stdout)[-1500:]})
    if r.returncode:
        raise RuntimeError(f"colmap {args[0]} exited {r.returncode}")
    return r.stderr + r.stdout


def _qrot(q):
    w, x, y, z = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                     [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                     [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


def arkit_from_colmap(q, t) -> np.ndarray:
    """COLMAP world -> camera (q, t) -> ARKit camera -> world 4x4 (inverse of arkit_io.arkit_to_colmap)."""
    R_cw = _qrot(q)
    T = np.eye(4)
    T[:3, :3] = R_cw.T @ ARKIT_TO_CV
    T[:3, 3] = -R_cw.T @ np.asarray(t, dtype=np.float64)
    return T


def pycolmap_prior_ba(tri_dir: Path, out_dir: Path, centres: dict, sigma: float) -> dict:
    """Prior-constrained bundle adjustment through PyCOLMAP (the official binding of the same COLMAP version):
    `create_pose_prior_bundle_adjuster` with one CARTESIAN position prior per image (the registered ARKit camera
    centre in V, isotropic covariance sigma^2), intrinsics constant, sensor-from-rig fixed. The priors define the
    gauge (no camera is held fixed), so metric scale and frame stay anchored to the ARKit poses. Writes the adjusted
    model (BIN) to out_dir and returns statistics, including the number of prior residual blocks actually added."""
    import pycolmap
    r = pycolmap.Reconstruction(str(tri_dir))
    opts = pycolmap.BundleAdjustmentOptions()
    opts.refine_focal_length = opts.refine_principal_point = opts.refine_extra_params = False
    opts.refine_sensor_from_rig = False
    cfg = pycolmap.BundleAdjustmentConfig()
    for iid in r.images:
        cfg.add_image(iid)
    for cid in r.cameras:
        cfg.set_constant_cam_intrinsics(cid)
    priors = [pycolmap.PosePrior(corr_data_id=im.data_id, position=np.asarray(centres[im.name], np.float64),
                                 position_covariance=np.eye(3) * sigma ** 2,
                                 coordinate_system=pycolmap.PosePriorCoordinateSystem.CARTESIAN)
              for im in r.images.values() if im.name in centres]
    ba = pycolmap.create_pose_prior_bundle_adjuster(opts, pycolmap.PosePriorBundleAdjustmentOptions(), cfg, priors, r)
    summary = ba.solve()
    cs = summary.ceres_summary
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    r.write(str(out_dir))
    obs = sum(im.num_points3D for im in r.images.values())
    return {"backend": f"pycolmap {pycolmap.__version__} create_pose_prior_bundle_adjuster",
            "priors": len(priors), "priorStdM": sigma, "observations": int(obs),
            "residualBlocks": int(cs.num_residual_blocks),
            "priorResidualBlocks": int(cs.num_residual_blocks) - int(obs),
            "termination": str(summary.termination_type).split(".")[-1],
            "costPx": {"initialRms": float(np.sqrt(2 * cs.initial_cost / max(cs.num_residuals, 1))),
                       "finalRms": float(np.sqrt(2 * cs.final_cost / max(cs.num_residuals, 1)))}}


def pycolmap_available() -> tuple[bool, str]:
    try:
        import pycolmap
    except ImportError:
        return False, "pycolmap not installed"
    if not hasattr(pycolmap, "create_pose_prior_bundle_adjuster"):
        return False, f"pycolmap {pycolmap.__version__} has no create_pose_prior_bundle_adjuster"
    return True, f"pycolmap {pycolmap.__version__}"


def run_colmap_ba(images_dir: Path, keyframes: list, names: dict, out: Path, *, colmap="colmap", deadline=None,
                  cfg=None) -> dict:
    """The approved sequence on `keyframes` (registered poses). Returns {"poses": {kid: 4x4}, "log", "stats"}."""
    from namma.arkit_io import arkit_to_colmap, read_colmap_text_model, rotmat_to_qvec
    cfg = {**REFINE_DEFAULTS, **(cfg or {})}
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    (out / "init").mkdir(parents=True)
    db = out / "database.db"
    log = []
    _sh(colmap, ["feature_extractor", "--database_path", str(db), "--image_path", str(images_dir),
                 "--ImageReader.camera_model", "PINHOLE", "--ImageReader.single_camera_per_image", "1",
                 "--FeatureExtraction.use_gpu", "0"], log, deadline)
    con = sqlite3.connect(db)
    ids = {name: (iid, cid) for iid, name, cid in con.execute("SELECT image_id, name, camera_id FROM images")}
    missing = [k.id for k in keyframes if names[k.id] not in ids]
    if missing:
        con.close()
        raise RuntimeError(f"feature_extractor did not register {len(missing)} image(s): {missing[:3]}")
    cams, imgs, ref = [], [], []
    con.execute("DELETE FROM pose_priors")
    cov = (np.eye(3) * cfg["priorStdM"] ** 2).astype(np.float64).tobytes()
    for k in keyframes:
        iid, cid = ids[names[k.id]]
        fx, fy, cx, cy = k.K
        con.execute("UPDATE cameras SET model=1, width=?, height=?, params=?, prior_focal_length=1 WHERE camera_id=?",
                    (k.width, k.height, np.array([fx, fy, cx, cy], np.float64).tobytes(), cid))
        C = k.T[:3, 3]
        con.execute("INSERT INTO pose_priors VALUES (?,?,?,?,?,?,?,?)",
                    (iid, iid, cid, 0, np.asarray(C, np.float64).tobytes(), cov, np.full(3, np.nan).tobytes(), 1))
        R_cw, t = arkit_to_colmap(k.T)
        q = rotmat_to_qvec(R_cw)
        cams.append(f"{cid} PINHOLE {k.width} {k.height} {float(fx)!r} {float(fy)!r} {float(cx)!r} {float(cy)!r}")
        imgs.append(f"{iid} {' '.join(repr(float(v)) for v in q)} {' '.join(repr(float(v)) for v in t)} {cid} "
                    f"{names[k.id]}\n")
        ref.append(f"{names[k.id]} {float(C[0])!r} {float(C[1])!r} {float(C[2])!r}")
    con.commit()
    con.close()
    (out / "init" / "cameras.txt").write_text("\n".join(cams) + "\n")
    (out / "init" / "images.txt").write_text("\n".join(imgs) + "\n")
    (out / "init" / "points3D.txt").write_text("")
    (out / "reference_centres.txt").write_text("\n".join(ref) + "\n")
    _sh(colmap, ["spatial_matcher", "--database_path", str(db), "--FeatureMatching.use_gpu", "0",
                 "--SpatialMatching.ignore_z", "0", "--SpatialMatching.max_distance", str(cfg["spatialMaxDistanceM"]),
                 "--SpatialMatching.max_num_neighbors", str(cfg["spatialMaxNeighbours"])], log, deadline)
    con = sqlite3.connect(db)
    pairs, inliers = con.execute("SELECT COUNT(*), COALESCE(SUM(rows), 0) FROM two_view_geometries WHERE rows > 0").fetchone()
    con.close()
    for d in ("tri", "ba", "aligned", "aligned_txt"):
        (out / d).mkdir()
    _sh(colmap, ["point_triangulator", "--database_path", str(db), "--image_path", str(images_dir),
                 "--input_path", str(out / "init"), "--output_path", str(out / "tri"), "--Mapper.fix_existing_frames", "1",
                 "--refine_intrinsics", "0", "--Mapper.ba_refine_focal_length", "0",
                 "--Mapper.ba_refine_extra_params", "0", "--Mapper.ba_refine_principal_point", "0"], log, deadline)
    centres = {names[k.id]: k.T[:3, 3] for k in keyframes}
    use_prior = cfg.get("backend", "auto") in ("auto", "pycolmap") and pycolmap_available()[0]
    if cfg.get("backend") == "pycolmap" and not use_prior:
        raise RuntimeError(f"prior-constrained BA requested but unavailable: {pycolmap_available()[1]}")
    prior_stats = None
    if use_prior:
        _remaining(deadline)
        prior_stats = pycolmap_prior_ba(out / "tri", out / "ba", centres, cfg["priorStdM"])
        log.append({"command": "pycolmap.create_pose_prior_bundle_adjuster", "returncode": 0,
                    "tail": json.dumps(prior_stats)})
        ba_out = f"Initial cost : {prior_stats['costPx']['initialRms']}\nFinal cost : {prior_stats['costPx']['finalRms']}"
    else:
        ba_out = _sh(colmap, ["bundle_adjuster", "--input_path", str(out / "tri"), "--output_path", str(out / "ba"),
                              "--BundleAdjustment.refine_focal_length", "0", "--BundleAdjustment.refine_principal_point", "0",
                              "--BundleAdjustment.refine_extra_params", "0", "--BundleAdjustment.refine_sensor_from_rig", "0"],
                     log, deadline)
    _sh(colmap, ["model_aligner", "--input_path", str(out / "ba"), "--output_path", str(out / "aligned"),
                 "--ref_images_path", str(out / "reference_centres.txt"), "--ref_is_gps", "0", "--alignment_type",
                 "custom", "--alignment_max_error", str(cfg["alignmentMaxErrorM"]), "--transform_path",
                 str(out / "sim3.txt")], log, deadline)
    _sh(colmap, ["model_converter", "--input_path", str(out / "aligned"), "--output_path", str(out / "aligned_txt"),
                 "--output_type", "TXT"], log, deadline)
    _sh(colmap, ["model_converter", "--input_path", str(out / "tri"), "--output_path", str(out / "tri"),
                 "--output_type", "TXT"], log, deadline)
    model = read_colmap_text_model(out / "aligned_txt")
    by_name = {img["name"]: img for img in model["images"].values()}
    poses = {}
    for k in keyframes:
        img = by_name.get(names[k.id])
        if img is not None:
            poses[k.id] = arkit_from_colmap(img["q"], img["t"])
    sim = [float(x) for x in (out / "sim3.txt").read_text().split()] if (out / "sim3.txt").exists() else []
    cost = {k: float(v) for k, v in re.findall(r"(Initial|Final) cost\s*:\s*([0-9.eE+-]+)", ba_out)}
    tri_pts = len(read_colmap_text_model(out / "tri")["points"])
    return {"poses": poses, "log": log,
            "stats": {"pairs": int(pairs), "inlierMatches": int(inliers), "triangulatedPoints": tri_pts,
                      "refinedImages": len(poses), "images": len(keyframes),
                      "bundleAdjustment": prior_stats or {"backend": "colmap bundle_adjuster (CLI)",
                                                          "priors": 0, "constrained": False},
                      "baCostPx": {"initial": cost.get("Initial"), "final": cost.get("Final")},
                      "sim3": {"scale": sim[0], "q": sim[1:5], "t": sim[5:8]} if len(sim) >= 8 else None}}


def pose_deltas(before: dict, after: dict) -> dict:
    """Per keyframe translation (m) and rotation (deg) between two pose sets; p50 / p90 / max."""
    t, r, per = [], [], {}
    for kid, A in before.items():
        B = after.get(kid)
        if B is None:
            continue
        dt = float(np.linalg.norm(B[:3, 3] - A[:3, 3]))
        D = A[:3, :3].T @ B[:3, :3]
        dr = math.degrees(math.acos(max(-1.0, min(1.0, (float(np.trace(D)) - 1) / 2))))
        t.append(dt)
        r.append(dr)
        per[kid] = [round(dt, 5), round(dr, 4)]
    q = (lambda a, p: round(float(np.percentile(a, p)), 5) if a else None)
    return {"translationM": {"p50": q(t, 50), "p90": q(t, 90), "max": round(max(t), 5) if t else None},
            "rotationDeg": {"p50": q(r, 50), "p90": q(r, 90), "max": round(max(r), 4) if r else None},
            "perKeyframe": per}


# --- signals recomputed from raw observations for a per-keyframe pose set -------------------------------------------

def signals_for_poses(combined, ingest: dict, poses: dict, cfg: dict | None = None) -> dict:
    """Marker residual median and seam residual (zones.py definitions) for per-keyframe camera -> V poses: every
    marker observation is carried into V by its own keyframe's pose; every unit's LiDAR is re-projected through
    its keyframes' poses."""
    import open3d as o3d
    from namma import zones
    zcfg = {**zones.REG_DEFAULTS, **(cfg or {})}
    obs = []
    for m in combined.markers:
        k = combined.keyframe(m["frameId"])
        if k is None or k.id not in poses:
            continue
        W = poses[k.id] @ np.linalg.inv(k.T) @ matrix_from_column_major(m["worldFromMarker"])
        obs.append((m["markerId"], k.unit, zones.marker_points(column_major(W), m["size"], zcfg["normalOffsetM"])[:4]))
    res = []
    for i, (mid, _u, c) in enumerate(obs):
        others = [o[2] for j, o in enumerate(obs) if j != i and o[0] == mid]
        if others:
            res.append(float(np.linalg.norm(c - np.mean(others, axis=0), axis=1).mean()))
    clouds, per_kf = {}, {}
    for u, urec in ingest["units"].items():
        pts_u, kf_u = [], {}
        for kid in urec["keyframes"]:
            if kid not in poses:
                continue
            p = zones.keyframe_points(combined, replace(combined.keyframe(kid), T=poses[kid]), zcfg)
            kf_u[kid] = p
            if len(p):
                pts_u.append(p)
        if not kf_u:
            continue
        pc = o3d.geometry.PointCloud()
        if pts_u:
            pc.points = o3d.utility.Vector3dVector(np.vstack(pts_u))
            pc = pc.voxel_down_sample(zcfg["cloudVoxelM"])
            pc.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=3 * zcfg["cloudVoxelM"], max_nn=30))
        clouds[u], per_kf[u] = pc, kf_u
    seam_list = zones.seams(clouds, {u: np.eye(4) for u in clouds}, zcfg, per_kf)
    return {"markerResidualMedianM": round(float(np.median(res)), 5) if res else None,
            "markerResidualObservations": len(res),
            "seamResidualM": max((s["residualM"] for s in seam_list), default=None),
            "localSeamResidualM": max((s["localWindowM"] for s in seam_list if s.get("localWindowM") is not None),
                                      default=None), "seams": seam_list}


# --- the gate ----------------------------------------------------------------------------------------------------------

def gate_triggers(marker: float | None, ba_p90: float | None, seam: float | None, gate: dict = GATE,
                  local: float | None = None) -> dict:
    """Which architecture signals fire (strictly greater than the limit). None = not measured. `local` is the
    provisional supplemental localised seam signal; it is evaluated (and reported) only when measured."""
    sig = {"markerResidualM": marker, "baDeltaP90M": ba_p90, "seamResidualM": seam}
    limits = dict(gate)
    fired = [k for k, v in sig.items() if v is not None and v > gate[k]]
    unmeasured = [k for k, v in sig.items() if v is None]
    if local is not None:
        sig["localSeamResidualM"] = local
        limits.update(SUPPLEMENTAL)
        if local > SUPPLEMENTAL["localSeamResidualM"]:
            fired.append("localSeamResidualM")
    return {"signals": sig, "limits": limits, "fired": fired, "unmeasured": unmeasured,
            "supplemental": sorted(SUPPLEMENTAL)}


def decide(before: dict, refinement: dict, after: dict | None, cfg: dict | None = None, gate: dict = GATE) -> dict:
    """The drift-gate decision (pure). before/after: signals_for_poses-style dicts for the registered and the
    refined poses; refinement: the refine record (status, deltas, problems)."""
    cfg = {**REFINE_DEFAULTS, **(cfg or {})}
    ok = refinement.get("status") == "ok"
    p90 = (refinement.get("deltas") or {}).get("translationM", {}).get("p90") if ok else None
    trig = gate_triggers(before.get("markerResidualMedianM"), p90, before.get("seamResidualM"), gate,
                         before.get("localSeamResidualM"))
    out = {"gate": trig, "refinementStatus": refinement.get("status"), "final": "arkit-registered"}
    if not trig["fired"]:
        if refinement.get("status") == "timeout":
            out.update(fired=None, status="timeout", reason="refinement did not finish by the T+90 deadline: the BA "
                       "signal is unmeasured, so the gate is INCOMPLETE (not passed); the registered ARKit poses ship")
        elif not ok:
            out.update(fired=None, status="incomplete",
                       reason=f"marker and seam signals are within limits; the BA signal is unmeasured "
                              f"(refinement {refinement.get('status')}: {refinement.get('reason', '')}); the gate is "
                              "INCOMPLETE (not passed); the registered ARKit poses ship")
        else:
            out.update(fired=False, status="not-fired", reason="no signal exceeds its limit: registered ARKit poses kept")
        return out
    out["fired"] = True
    if not ok:
        out.update(status="fired-fallback", reason=f"gate fired ({', '.join(trig['fired'])}) but refinement is "
                   f"{refinement.get('status')}: {refinement.get('reason', '')}; the registered ARKit poses ship")
        return out
    worse = []
    for key, tol in (("markerResidualMedianM", cfg["markerWorsenToleranceM"]), ("seamResidualM", cfg["seamWorsenToleranceM"]),
                     ("localSeamResidualM", cfg["seamWorsenToleranceM"])):
        b, a = before.get(key), (after or {}).get(key)
        if b is not None and (a is None or a > b + tol):
            worse.append(f"{key} {b} -> {a}")
    if worse:
        out.update(status="fired-rejected", reason="refined poses are worse than the registered ARKit poses: "
                   + "; ".join(worse) + "; the registered ARKit poses ship")
        return out
    still = gate_triggers((after or {}).get("markerResidualMedianM"), None, (after or {}).get("seamResidualM"), gate,
                          (after or {}).get("localSeamResidualM"))
    out.update(status="fired-refined", final="refined", afterFired=still["fired"],
               reason="gate fired and the refined poses are valid and not worse: every pose-dependent artefact is "
                      "rebuilt from them" + (f" (still above limits: {', '.join(still['fired'])})" if still["fired"] else ""))
    return out


# --- CLI: refine, drift-gate, event-clock, poses-check ------------------------------------------------------------------

def _load(ingest_path):
    from namma.bundle import final_keyframes, load_stage_input
    ingest = json.loads(Path(ingest_path).read_text())
    b = load_stage_input("-", ingest)
    return ingest, b, final_keyframes(b, ingest)


def refine(ingest_path: Path, dataset: Path, out: Path, *, colmap="colmap", deadline=None, imported: Path | None = None,
           cfg=None) -> dict:
    from namma.arkit_io import image_name
    from namma.bundle import pose_set_digest
    cfg = {**REFINE_DEFAULTS, **(cfg or {})}
    ingest, _b, kfs = _load(ingest_path)
    before = {k.id: k.T for k in kfs}
    rec = {"version": 1, "basePoseSet": ingest["poseSet"]["id"], "config": cfg, "started": time.time(),
           "deadline": deadline}
    try:
        if deadline is not None:
            _remaining(deadline)
        if imported is not None:
            ps = json.loads(Path(imported).read_text())
            poses = {k: matrix_from_column_major(v) for k, v in ps.get("transforms", {}).items()}
            rec.update(method="imported", source=str(imported), capabilities=None, stats={"refinedImages": len(poses)},
                       note=ps.get("note", "an externally computed pose set; NOT a COLMAP run in this pipeline"))
        else:
            caps = capabilities(colmap)
            rec["capabilities"] = caps
            if not caps.get("available"):
                rec.update(status="unavailable", reason=caps.get("reason"), finished=time.time())
                return rec
            missing = [k for k in ("spatialMatcher", "triangulatorFixesPoses", "modelAlignerReferenceImages") if not caps[k]]
            if missing:
                rec.update(status="unsupported", reason=f"the installed COLMAP lacks {', '.join(missing)}: escalated, "
                           "no unconstrained SfM is run instead", finished=time.time())
                return rec
            r = run_colmap_ba(Path(dataset) / "images", kfs, {k.id: image_name(k) for k in kfs}, Path(out) / "colmap",
                              colmap=colmap, deadline=deadline, cfg=cfg)
            poses = r["poses"]
            constrained = r["stats"]["bundleAdjustment"].get("priorResidualBlocks", 0) > 0
            rec.update(method="colmap-prior-ba" if constrained else "colmap", stats=r["stats"], log=r["log"],
                       constrained=constrained,
                       note=("prior-constrained BA (position priors = registered ARKit camera centres); "
                             if constrained else "BA initialised from the registered ARKit poses, NOT constrained; ")
                       + caps["summary"])
        problems = []
        miss = [k for k in before if k not in poses]
        if miss:
            problems.append(f"{len(miss)} of {len(before)} keyframes were not refined (e.g. {miss[0]})")
        for kid, T in poses.items():
            if kid in before:
                problems += [f"{kid}: {m}" for m in rigid_problems(T)]
        sim = (rec.get("stats") or {}).get("sim3")
        if sim and not abs(sim["scale"] - 1) <= cfg["maxScaleDeviation"]:
            problems.append(f"Sim(3) scale {sim['scale']:.4f} from model_aligner is outside 1 +- {cfg['maxScaleDeviation']}"
                            " [A 5.2]: rejected (scale is never corrected)")
        rec["deltas"] = pose_deltas(before, poses)
        if problems:
            rec.update(status="rejected", reason="; ".join(problems[:5]), problems=problems)
        else:
            rec["status"] = "ok"
            tr = {k: column_major(poses[k]) for k in before}
            sha = pose_set_digest("refined", tr)
            rec["poseSet"] = {"source": "refined", "id": f"refined-{sha[:16]}", "sha256": sha, "complete": True,
                              "parent": ingest["poseSet"]["id"], "method": rec["method"], "transforms": tr}
    except Timeout as e:
        rec.update(status="timeout", reason=str(e))
    except (RuntimeError, OSError, ValueError, sqlite3.Error) as e:
        rec.update(status="failed", reason=str(e))
    rec["finished"] = time.time()
    return rec


def _refine_args(p):
    p.add_argument("--ingest", type=Path, required=True, help="ingest.json (registered ARKit pose set)")
    p.add_argument("--dataset", type=Path, required=True, help="training dataset (images/) of that pose set")
    p.add_argument("--out", type=Path, required=True, help="refine/ folder (refinement.json)")
    p.add_argument("--deadline", type=float, help="epoch seconds (T+90); work stops there with status timeout")
    p.add_argument("--colmap", default=os.environ.get("COLMAP", "colmap"))
    p.add_argument("--import-poses", type=Path, help="validate an externally computed pose set instead of running "
                   "COLMAP (recorded as method imported)")


def _refine_run(args) -> int:
    args.out.mkdir(parents=True, exist_ok=True)
    rec = refine(args.ingest, args.dataset, args.out, colmap=args.colmap, deadline=args.deadline,
                 imported=args.import_poses)
    tmp = args.out / "refinement.json.partial"
    tmp.write_text(json.dumps(rec, indent=1))
    os.replace(tmp, args.out / "refinement.json")   # a reader never sees half a result
    d = rec.get("deltas") or {}
    print(f"refine: {rec.get('status')} ({rec.get('method', '-')}){': ' + rec['reason'] if rec.get('reason') else ''}"
          + (f"; pose delta p90 {d['translationM']['p90']} m" if d.get("translationM") else ""))
    return 0  # a failed, rejected or timed-out refinement is an outcome for the gate, not a pipeline error


def drift_gate(ingest_path: Path, registration_path: Path | None, refinement_path: Path | None, *, now=None,
               deadline=None) -> tuple[dict, dict]:
    """(final.json: the ingest with the FINAL pose set, gate record)."""
    ingest, b, kfs = _load(ingest_path)
    refinement = None
    if refinement_path is not None and Path(refinement_path).exists():
        refinement = json.loads(Path(refinement_path).read_text())
        if refinement.get("basePoseSet") != ingest["poseSet"]["id"]:
            refinement = {"status": "stale", "reason": f"refinement of pose set {refinement.get('basePoseSet')}, not "
                          f"of the registered set {ingest['poseSet']['id']}"}
    if refinement is None:
        late = deadline is not None and (now if now is not None else time.time()) >= deadline
        refinement = {"status": "timeout" if late else "missing",
                      "reason": "no refinement result by the deadline" if late else "refinement did not run"}
    before = signals_for_poses(b, ingest, {k.id: k.T for k in kfs})
    after = None
    if refinement.get("status") == "ok":
        after = signals_for_poses(b, ingest, {k: matrix_from_column_major(v)
                                              for k, v in refinement["poseSet"]["transforms"].items()})
    dec = decide(before, refinement, after)
    final = json.loads(Path(ingest_path).read_text())
    if dec["final"] == "refined":
        final["poseSet"] = refinement["poseSet"]
    final["driftGate"] = {k: dec[k] for k in ("status", "fired", "final", "reason")}
    record = {"version": 1, "decision": dec, "before": before, "after": after,
              "refinement": {k: v for k, v in refinement.items() if k not in ("poseSet", "log")},
              "registeredPoseSet": ingest["poseSet"]["id"], "finalPoseSet": final["poseSet"]["id"],
              "registrationSignals": json.loads(Path(registration_path).read_text()).get("signals")
              if registration_path and Path(registration_path).exists() else None}
    return final, record


def _gate_args(p):
    p.add_argument("--ingest", type=Path, required=True)
    p.add_argument("--registration", type=Path)
    p.add_argument("--refinement", type=Path)
    p.add_argument("--deadline", type=float)
    p.add_argument("--out", type=Path, required=True, help="final.json (the ingest with the FINAL pose set)")
    p.add_argument("--record", type=Path, required=True, help="drift gate record (JSON)")


def _gate_run(args) -> int:
    final, rec = drift_gate(args.ingest, args.registration, args.refinement, deadline=args.deadline)
    args.out.write_text(json.dumps(final, indent=1))
    args.record.write_text(json.dumps(rec, indent=1))
    d = rec["decision"]
    sig = d["gate"]["signals"]
    print(f"drift gate: {d['status']} (marker {sig['markerResidualM']} m, BA p90 {sig['baDeltaP90M']} m, seam "
          f"{sig['seamResidualM']} m; limits {d['gate']['limits']}) -> final pose set {rec['finalPoseSet']}")
    print(f"   {d['reason']}")
    return 0


def _clock_args(p):
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--t0", help="explicit T (ISO-8601 or epoch seconds); default EVENT_T0, else the recorded T")
    p.add_argument("--minutes", type=float, default=DEADLINE_MIN)


def _clock_run(args) -> int:
    rec = event_clock(args.work, args.t0 or os.environ.get("EVENT_T0") or None, deadline_min=args.minutes)
    print(f"{rec['deadline']:.3f}")
    return 0


# Pose-dependent artefacts and where each records the pose set it was built from.
POSE_ARTEFACTS = {"dataset": "colmap.json", "fusion": "fuse.json", "alignment": "align.json", "grid": "grid.json",
                  "pois": "pois_report.json"}


def pose_consistency(work: Path, final_ingest: Path, train_dir: Path | None = None,
                     dataset_stats: Path | None = None) -> dict:
    """Every pose-dependent artefact must come from the FINAL pose set: the training dataset and the trained splat,
    fusion, alignment (scene matrix), grid and POIs record it; layout, tour, views and plan are checked through their
    recorded inputs (the final dataset model and alignment as they are now)."""
    from namma.bundle import pose_set_id
    from namma.provenance import digest, last_record
    work = Path(work)
    want = pose_set_id(json.loads(Path(final_ingest).read_text()))
    problems, seen = [], {}
    files = dict(POSE_ARTEFACTS)
    if dataset_stats is not None:
        files["dataset"] = str(dataset_stats)
    for name, rel in files.items():
        f = Path(rel) if Path(rel).is_absolute() else work / rel
        got = json.loads(f.read_text()).get("poseSetId") if f.exists() else None
        seen[name] = got
        if got != want:
            problems.append(f"{name} ({f.name}) was built from pose set {got}, not the final {want}")
    if train_dir is not None:
        tp = Path(train_dir) / "pose_set.json"
        got = json.loads(tp.read_text()).get("poseSetId") if tp.exists() else None
        seen["splat"] = got
        if (Path(train_dir) / "raw.ply").exists() and got != want:
            problems.append(f"the trained splat ({train_dir}) was trained on pose set {got}, not the final {want}")
    for step in ("layout", "tour", "views", "plan"):
        rec = last_record(work, step)
        if rec is None:
            continue
        for path, h in rec.get("inputs", {}).items():
            if (path.endswith("images.txt") or path.endswith("align.json")) and Path(path).exists() and digest(Path(path)) != h:
                problems.append(f"{step} was built from an earlier {Path(path).name} (pose set changed since)")
    return {"poseSet": want, "artefacts": seen, "problems": problems, "ok": not problems}


def _check_args(p):
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--final", type=Path, required=True)
    p.add_argument("--train", type=Path)
    p.add_argument("--dataset-stats", type=Path)
    p.add_argument("--out", type=Path)


def _check_run(args) -> int:
    r = pose_consistency(args.work, args.final, args.train, args.dataset_stats)
    if args.out:
        args.out.write_text(json.dumps(r, indent=1))
    for p in r["problems"]:
        print(f"!! {p}")
    print(f"pose consistency: {'OK' if r['ok'] else 'INCONSISTENT'} (final pose set {r['poseSet']})")
    return 0 if r["ok"] else 1


COMMANDS.append(("refine", _refine_args, _refine_run))
COMMANDS.append(("drift-gate", _gate_args, _gate_run))
COMMANDS.append(("event-clock", _clock_args, _clock_run))
COMMANDS.append(("poses-check", _check_args, _check_run))
