"""Zone and segment registration into the venue frame V (Architecture v1.1 5.1, 5.3 step 2, 6.2 `zones.py`; M6).

V is the reference zone's ARKit world (the reference segment of the first designated zone). Every other
registration UNIT (one tracking segment of one zone: a separate ARKit world, Architecture 5.1 "registered like a
zone") is moved into V by one rigid transform T_V<-unit. Nothing is rescaled and nothing is aligned on its own.

1. Marker initial guess. Every marker observation (`worldFromMarker`, measured size) gives 6 points in its unit's
   world: the 4 corners (CAP-P1/P2 conventions, provisional, from namma.conventions only), the centre and a point
   10 cm along the print's normal (so a mirror image cannot fit: reflections are detectable). Observations of one
   marker in one unit are averaged. For every pair of units sharing markers the transform is estimated
   gravity-preserving (rotation about Y + translation: both worlds are gravity-aligned ARKit worlds, so Y-up and
   metric scale are kept by construction) and checked against the unconstrained fits of the same points:
     degenerate    the points do not span two horizontal directions (no yaw), or fewer markers than required
     reflection    the best orthogonal fit is a reflection (det < 0)
     scale         Sim(3) diagnostic scale outside 1 +- 0.01 [A 5.2]: rejected, never applied
     tilt          the unconstrained rotation tilts gravity by more than the limit: the two worlds disagree on "up"
     residual      the gravity-preserving fit leaves corners further apart than the limit: inconsistent markers
   With three or more shared markers a single inconsistent marker is identified (leave one out) and dropped.
2. Joint fit (loop closure). All accepted pairwise constraints are solved together (robust least squares, the
   reference unit fixed), initialised along the best spanning tree. Every cycle's closure error is reported. A
   marker observation far from the other units' observations of the same marker is a CONFLICT (a moved marker or a
   wrong id): it is removed and the fit repeated. Units not connected to the reference are UNRESOLVED.
3. ICP refinement (Open3D) against the already-registered units' LiDAR geometry: the overlap actually measured
   (correspondences, not bounding boxes) must extend >= 3 m along the seam [A: SOP overlap] and the geometry must
   constrain all four degrees of freedom (conditioning); robust point-to-plane ICP (Tukey) coarse to fine; the
   result is projected back to gravity-preserving form and rejected if it moves the unit implausibly far or makes
   the seam or the markers worse. Initial and refined transforms, residuals and every failure reason are kept.
4. Residuals for the drift gate (refine.py): the median leave-one-out marker residual (each observation against the
   mean of the other observations of that marker) and the seam residual (per seam the median point-to-plane
   distance of the overlapping LiDAR geometry; the worst seam is reported).

Every parameter below is PROVISIONAL (P) unless tagged [A]. None was measured on a device.
"""

import math
from collections import deque

import numpy as np

from namma.conventions import (HIGH_CONFIDENCE, MAX_DEPTH_M, MIN_DEPTH_M, column_major, depth_intrinsics,
                               marker_corners_local, matrix_from_column_major, opencv_camera_to_world, rigid_problems)

REG_DEFAULTS = {
    "normalOffsetM": 0.10,          # (P) extra correspondence along the marker normal (reflections detectable)
    "minSharedMarkers": 1,          # (P) a pairwise constraint needs at least this many shared markers
    "preferSharedMarkers": 2,       # [A SOP "two per seam"] fewer is accepted but reported as weakly conditioned
    "maxScaleDeviation": 0.01,      # [A 5.2] any Sim(3) scale outside 1 +- 0.01 is rejected
    "maxTiltDeg": 2.0,              # (P) unconstrained rotation may tilt gravity by at most this
    "maxEdgeResidualM": 0.05,       # (P) max corner distance after a pairwise gravity-preserving fit
    "conflictResidualM": 0.30,      # (P) an observation this far from the other units' = conflicting
    "minHorizontalSpanM": 0.05,     # (P) points must span this much in a second horizontal direction (yaw)
    "loopTranslationM": 0.05,       # (P) cycle closure error reported as inconsistent above these
    "loopRotationDeg": 1.0,
    "icp": True,
    "cloudStride": 4,               # (P) every 4th depth pixel for registration clouds
    "cloudVoxelM": 0.05,            # (P)
    "maxDepthM": MAX_DEPTH_M,       # [A 5.3] high-confidence depth up to 4 m
    "icpDistancesM": [0.20, 0.10, 0.05],  # (P) coarse-to-fine correspondence distances
    "icpTukeyK": 0.05,              # (P) robust kernel
    "icpMaxIterations": 40,         # (P) per level
    "overlapDistanceM": 0.10,       # (P) a point overlaps when the other geometry lies within this
    "normalAgreementDeg": 30.0,     # (P) and the surface normals agree within this
    "minOverlapExtentM": 3.0,       # [A SOP 8: "at least 3 m overlap"] measured along the seam
    "minOverlapPoints": 300,        # (P)
    "minConditioning": 0.02,        # (P) weakest normalised direction of the point-to-plane information
    "maxIcpCorrectionM": 0.30,      # (P) ICP may move a unit at most this far from the marker solution
    "maxIcpCorrectionDeg": 3.0,     # (P)
    "seamEvalDistanceM": 0.25,      # (P) seam residual correspondences within this distance
    "minKeyframeSeamPoints": 40,    # (P) a keyframe "sees the seam" with at least this many correspondences
    "localWindow": 3,               # (P) consecutive keyframes in the localised (temporal) seam diagnostic
    "worsenToleranceM": 0.002,      # (P) a refinement may not make the seam worse than this
    "markerWorsenToleranceM": 0.02,  # (P) nor the unit's marker residual
    "freeSpaceMarginM": 0.20,       # (P) a point this far in front of another unit's measured surface is in its free space
    "maxFreeSpaceViolation": 0.05,  # (P) more than this share of such points: geometry contradicts the registration
    "minFreeSpaceChecks": 200,      # (P) points that must project into another unit's depth for the check to count
}

UNITS_SEPARATOR = "/s"  # unit key: "<zone>/s<segment>"


def unit_key(zone: str, segment: int) -> str:
    return f"{zone}{UNITS_SEPARATOR}{segment}"


# --- small rigid-transform helpers ---------------------------------------------------------------------------------

def rot_y(theta: float) -> np.ndarray:
    c, s = math.cos(theta), math.sin(theta)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])


def make_T(R: np.ndarray, t) -> np.ndarray:
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = np.asarray(t, dtype=np.float64)
    return T


def yaw_T(theta: float, t) -> np.ndarray:
    return make_T(rot_y(theta), t)


def yaw_of(R: np.ndarray) -> float:
    """Rotation about +Y closest to R (exact for a pure yaw)."""
    return math.atan2(R[0, 2] - R[2, 0], R[0, 0] + R[2, 2])


def tilt_deg(R: np.ndarray) -> float:
    """Angle between R·ŷ and ŷ: how much a rotation tilts gravity."""
    return math.degrees(math.acos(max(-1.0, min(1.0, float(R[1, 1])))))


def rotation_deg(R: np.ndarray) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, (float(np.trace(R)) - 1.0) / 2.0))))


def apply(T: np.ndarray, P: np.ndarray) -> np.ndarray:
    return np.asarray(P, dtype=np.float64) @ T[:3, :3].T + T[:3, 3]


def invert(T: np.ndarray) -> np.ndarray:
    R, t = T[:3, :3], T[:3, 3]
    return make_T(R.T, -R.T @ t)


def marker_points(world_from_marker, size, normal_offset: float = REG_DEFAULTS["normalOffsetM"]) -> np.ndarray:
    """6 points of one observation in its unit's world: TL, TR, BR, BL [P CAP-P1/P2], centre, centre + offset·normal."""
    T = matrix_from_column_major(world_from_marker)
    local = np.vstack([marker_corners_local(size), [[0.0, 0.0, 0.0]], [[0.0, normal_offset, 0.0]]])
    return local @ T[:3, :3].T + T[:3, 3]


# --- estimators ----------------------------------------------------------------------------------------------------

def fit_yaw(P: np.ndarray, Q: np.ndarray) -> np.ndarray:
    """Gravity-preserving rigid fit Q ~ R_y(θ) P + t (least squares, closed form)."""
    P, Q = np.asarray(P, np.float64), np.asarray(Q, np.float64)
    pc, qc = P.mean(axis=0), Q.mean(axis=0)
    p, q = P - pc, Q - qc
    a = float(np.sum(q[:, 0] * p[:, 0] + q[:, 2] * p[:, 2]))
    b = float(np.sum(q[:, 0] * p[:, 2] - q[:, 2] * p[:, 0]))
    theta = math.atan2(b, a)
    R = rot_y(theta)
    return make_T(R, qc - R @ pc)


def fit_sim3(P: np.ndarray, Q: np.ndarray) -> dict:
    """Unconstrained Umeyama similarity Q ~ s R P + t. Reports the scale and whether the best orthogonal fit is a
    reflection (determined only when the points are not coplanar)."""
    P, Q = np.asarray(P, np.float64), np.asarray(Q, np.float64)
    pc, qc = P.mean(axis=0), Q.mean(axis=0)
    p, q = P - pc, Q - qc
    H = p.T @ q / len(P)
    U, S, Vt = np.linalg.svd(H)
    sv = np.linalg.svd(p, compute_uv=False)
    coplanar = sv[2] < 1e-6 * max(sv[0], 1e-12)
    d = np.sign(np.linalg.det(Vt.T @ U.T)) or 1.0
    reflection = (not coplanar) and d < 0
    D = np.diag([1.0, 1.0, d])
    R = Vt.T @ D @ U.T
    var_p = float((p ** 2).sum() / len(P))
    s = float(np.trace(np.diag(S) @ D) / var_p) if var_p > 0 else float("nan")
    return {"scale": s, "R": R, "t": qc - s * R @ pc, "reflection": bool(reflection), "coplanar": bool(coplanar)}


def pair_estimate(P: np.ndarray, Q: np.ndarray, n_markers: int, cfg: dict) -> dict:
    """Gravity-preserving transform T (Q ~ T·P) with every diagnostic; `problems` empty = acceptable."""
    cfg = {**REG_DEFAULTS, **(cfg or {})}
    problems = []
    if n_markers < cfg["minSharedMarkers"]:
        problems.append(f"degenerate: {n_markers} shared marker(s), need {cfg['minSharedMarkers']}")
    ph = np.asarray(P, np.float64)[:, [0, 2]]
    sv = np.linalg.svd(ph - ph.mean(axis=0), compute_uv=False) / math.sqrt(max(len(ph), 1))
    if len(ph) < 3 or sv[0] < cfg["minHorizontalSpanM"] / 2:
        problems.append("degenerate: the marker points do not span a horizontal direction (yaw undetermined)")
    sim = fit_sim3(P, Q)
    if sim["reflection"]:
        problems.append("reflection: the marker geometry fits only mirrored (det < 0)")
    if not abs(sim["scale"] - 1.0) <= cfg["maxScaleDeviation"]:
        problems.append(f"scale: Sim(3) diagnostic scale {sim['scale']:.4f} is outside 1 +- {cfg['maxScaleDeviation']} "
                        "(rejected; scale is never corrected)")
    tilt = tilt_deg(sim["R"])
    if tilt > cfg["maxTiltDeg"]:
        problems.append(f"tilt: the unconstrained rotation tilts gravity by {tilt:.2f} deg "
                        f"(> {cfg['maxTiltDeg']} deg): the worlds disagree on up")
    T = fit_yaw(P, Q)
    res = np.linalg.norm(apply(T, P) - Q, axis=1)
    if res.max(initial=0.0) > cfg["maxEdgeResidualM"]:
        problems.append(f"residual: markers disagree by up to {res.max():.3f} m after the fit "
                        f"(> {cfg['maxEdgeResidualM']} m): inconsistent marker observations")
    for msg in rigid_problems(T):
        problems.append(f"not rigid: {msg}")
    return {"T": T, "problems": problems, "scale": round(sim["scale"], 6), "tiltDeg": round(tilt, 4),
            "residualRmsM": round(float(np.sqrt(np.mean(res ** 2))), 6), "residualMaxM": round(float(res.max(initial=0)), 6),
            "markerCount": n_markers, "reflection": sim["reflection"]}


# --- units and their marker evidence ---------------------------------------------------------------------------------

def unit_marker_sets(observations: list[dict], cfg: dict) -> dict:
    """{marker id: {"points": mean 6x3, "observations": [6x3, ...], "spreadM": max corner deviation}} for one unit."""
    out = {}
    for o in observations:
        pts = marker_points(o["worldFromMarker"], o["size"], cfg["normalOffsetM"])
        out.setdefault(o["markerId"], {"observations": [], "refs": []})
        out[o["markerId"]]["observations"].append(pts)
        out[o["markerId"]]["refs"].append(o.get("ref"))
    for m in out.values():
        obs = np.array(m["observations"])
        m["points"] = obs.mean(axis=0)
        m["spreadM"] = float(np.linalg.norm(obs[:, :4] - m["points"][:4], axis=2).max()) if len(obs) > 1 else 0.0
    return out


def _edge(units, a, b, cfg):
    ma, mb = units[a]["markers"], units[b]["markers"]
    shared = sorted(set(ma) & set(mb))
    if not shared:
        return None
    P = np.vstack([mb[m]["points"] for m in shared])  # b's points -> a's world: T_a<-b
    Q = np.vstack([ma[m]["points"] for m in shared])
    est = pair_estimate(P, Q, len(shared), cfg)
    dropped = []
    if est["problems"] and len(shared) >= 3 and all(p.startswith("residual") for p in est["problems"]):
        # leave one marker out: one inconsistent marker among >= 3 is identified and dropped for this pair
        best = None
        for m in shared:
            keep = [x for x in shared if x != m]
            e2 = pair_estimate(np.vstack([mb[x]["points"] for x in keep]), np.vstack([ma[x]["points"] for x in keep]),
                               len(keep), cfg)
            if not e2["problems"] and (best is None or e2["residualRmsM"] < best[1]["residualRmsM"]):
                best = (m, e2)
        if best is not None:
            dropped, est = [best[0]], best[1]
            shared = [x for x in shared if x != best[0]]
    return {"a": a, "b": b, "markers": shared, "droppedMarkers": dropped, **est}


def _spanning(nodes, edges, ref):
    """Best spanning tree from the reference (Dijkstra on residual + a penalty for few markers): parent per node."""
    import heapq
    adj = {n: [] for n in nodes}
    for e in edges:
        w = e["residualRmsM"] + 0.01 / max(1, len(e["markers"]))
        adj[e["a"]].append((w, e["b"], e, "ab"))
        adj[e["b"]].append((w, e["a"], e, "ba"))
    dist, parent, heap = {ref: 0.0}, {ref: None}, [(0.0, ref)]
    while heap:
        d, n = heapq.heappop(heap)
        if d > dist.get(n, math.inf):
            continue
        for w, m, e, way in adj[n]:
            if d + w < dist.get(m, math.inf):
                dist[m], parent[m] = d + w, (n, e, way)
                heapq.heappush(heap, (d + w, m))
    return parent


def _tree_transforms(parent, ref):
    T = {ref: np.eye(4)}
    pending = deque(n for n in parent if n != ref)
    guard = 0
    while pending and guard < 10000:
        guard += 1
        n = pending.popleft()
        p, e, way = parent[n]
        if p not in T:
            pending.append(n)
            continue
        # e["T"] maps b's world -> a's world
        T_rel = e["T"] if way == "ab" else invert(e["T"])  # way ab: p = a, n = b: T_p<-n = e.T
        T[n] = T[p] @ T_rel
    return T


def joint_fit(units: dict, edges: list[dict], ref: str, init: dict) -> dict:
    """Robust joint gravity-preserving fit of every unit in `init` (reference fixed) to all pairwise marker
    constraints, i.e. for every shared marker R_u P_u + t_u = R_v P_v + t_v. Loop closures are honoured jointly."""
    from scipy.optimize import least_squares
    free = [u for u in init if u != ref]
    if not free:
        return dict(init)
    idx = {u: i for i, u in enumerate(free)}
    x0 = np.concatenate([[yaw_of(init[u][:3, :3]), *init[u][:3, 3]] for u in free])

    def T_of(x, u):
        if u == ref:
            return np.eye(4)
        i = idx[u] * 4
        return yaw_T(x[i], x[i + 1:i + 4])

    pairs = [(e["a"], e["b"], m) for e in edges if e["a"] in init and e["b"] in init for m in e["markers"]]

    def residuals(x):
        out = []
        for a, b, m in pairs:
            out.append(apply(T_of(x, a), units[a]["markers"][m]["points"]) - apply(T_of(x, b), units[b]["markers"][m]["points"]))
        return np.concatenate([r.ravel() for r in out]) if out else np.zeros(1)

    sol = least_squares(residuals, x0, loss="soft_l1", f_scale=0.02, method="trf", xtol=1e-12, ftol=1e-12, gtol=1e-12)
    return {u: T_of(sol.x, u) for u in init}


def loop_closures(edges: list[dict], tree_parent: dict) -> list[dict]:
    """Closure error of every cycle closed by a non-tree edge: compose the pairwise transforms around it."""
    tree_edges = {id(v[1]) for v in tree_parent.values() if v is not None}
    nodes = list(tree_parent)
    Tt = _tree_transforms(tree_parent, next(n for n in nodes if tree_parent[n] is None))
    out = []
    for e in edges:
        if id(e) in tree_edges or e["a"] not in Tt or e["b"] not in Tt:
            continue
        # tree says T_ref<-b = Tt[b]; the edge with the tree's a says T_ref<-b = Tt[a] @ e.T
        D = invert(Tt[b := e["b"]]) @ Tt[e["a"]] @ e["T"]
        out.append({"edge": [e["a"], b], "translationM": round(float(np.linalg.norm(D[:3, 3])), 5),
                    "rotationDeg": round(rotation_deg(D[:3, :3]), 4)})
    return out


def marker_residuals(units: dict, transforms: dict) -> list[dict]:
    """Leave-one-out residual of every marker observation in a registered unit: mean corner distance in V between the
    observation and the mean of all OTHER observations of that marker (other observations in the same unit count,
    so a revisit inside one drifting zone is measured too). Markers seen once have no residual."""
    obs = []
    for u, T in transforms.items():
        for m, rec in units[u]["markers"].items():
            for pts, ref in zip(rec["observations"], rec["refs"]):
                obs.append((m, u, apply(T, pts)[:4], ref))
    out = []
    for i, (m, u, c, ref) in enumerate(obs):
        others = [o[2] for j, o in enumerate(obs) if j != i and o[0] == m]
        if not others:
            continue
        mean = np.mean(others, axis=0)
        out.append({"marker": m, "unit": u, "observation": ref,
                    "residualM": round(float(np.linalg.norm(c - mean, axis=1).mean()), 5),
                    "otherUnits": sorted({o[1] for j, o in enumerate(obs) if j != i and o[0] == m and o[1] != u})})
    return out


def register_markers(units: dict, ref: str, cfg: dict | None = None) -> dict:
    """Marker-based registration of every unit into the reference unit's world (steps 1-2 of the module docstring)."""
    cfg = {**REG_DEFAULTS, **(cfg or {})}
    keys = list(units)
    rejected, edges = [], []
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            e = _edge(units, a, b, cfg)
            if e is None:
                continue
            (rejected if e["problems"] else edges).append(e)
    # A scale inconsistency confirmed by a multi-marker constraint is a property of a unit, not of one edge: the
    # suspect unit must not be registered through another edge whose geometry cannot measure scale (a single marker).
    # Suspect = an end of a scale-rejected edge that has no accepted constraint with >= 2 markers (scale verified);
    # the reference unit defines V and is never the suspect (D-M6A-R2 M6R2-3).
    verified = {u for e in edges if len(e["markers"]) >= 2 for u in (e["a"], e["b"])} | {ref}
    scale_suspects = {}
    for e in rejected:
        if any(p_.startswith("scale") for p_ in e["problems"]):
            for u in (e["a"], e["b"]):
                if u not in verified:
                    scale_suspects.setdefault(u, f"{e['a']}~{e['b']}: {next(p_ for p_ in e['problems'] if p_.startswith('scale'))}")
    if scale_suspects:
        keep = []
        for e in edges:
            bad = [u for u in (e["a"], e["b"]) if u in scale_suspects]
            if bad:
                rejected.append({**e, "problems": [f"scale inconsistency of {bad[0]} confirmed by {scale_suspects[bad[0]]}: "
                                                   "not registered through other constraints"]})
            else:
                keep.append(e)
        edges = keep
    conflicts = []
    removed: set[tuple[str, str]] = set()
    transforms, parent = {}, {}
    for _ in range(6):
        parent = _spanning(keys, edges, ref)
        transforms = joint_fit(units, edges, ref, _tree_transforms(parent, ref))
        res = marker_residuals(units, transforms)
        worst = {}
        for r in res:
            if r["otherUnits"] and r["residualM"] > cfg["conflictResidualM"]:
                k = (r["marker"], r["unit"])
                worst[k] = max(worst.get(k, 0.0), r["residualM"])
        if not worst:
            break
        # remove the single worst (marker, unit) observation set and refit
        (m, u), r = max(worst.items(), key=lambda kv: kv[1])
        conflicts.append({"marker": m, "unit": u, "residualM": round(r, 4),
                          "reason": f"{m} in {u} lies {r:.2f} m from the other units' observations of it "
                                    "(moved marker or wrong id): removed from registration"})
        removed.add((m, u))
        units[u]["markers"].pop(m, None)
        keep = []
        for e in edges:
            if m in e["markers"] and u in (e["a"], e["b"]):
                e2 = _edge(units, e["a"], e["b"], cfg)
                if e2 is not None and not e2["problems"]:
                    keep.append(e2)
                elif e2 is not None:
                    rejected.append(e2)
            else:
                keep.append(e)
        edges = keep
    loops = loop_closures(edges, parent) if transforms else []
    return {"transforms": transforms, "edges": edges, "rejectedEdges": rejected, "conflicts": conflicts,
            "loops": loops, "spanning": {n: (p[0] if p else None) for n, p in parent.items()},
            "markerResiduals": marker_residuals(units, transforms), "scaleSuspects": scale_suspects}


# --- LiDAR geometry: unit clouds, overlap, conditioning, ICP, seams --------------------------------------------------

def keyframe_points(bundle, kf, cfg: dict) -> np.ndarray:
    """One keyframe's high-confidence depth samples (every cloudStride-th pixel, <= 4 m) in its unit's world."""
    w, h = bundle.depth_size
    s = cfg["cloudStride"]
    dc = bundle.depth(kf)
    if dc is None:
        return np.empty((0, 3))
    depth, conf = dc
    jj, ii = np.mgrid[s // 2:h:s, s // 2:w:s]
    ii, jj = ii.ravel(), jj.ravel()
    z = depth[jj, ii]
    ok = np.isfinite(z) & (conf[jj, ii] == HIGH_CONFIDENCE) & (z > MIN_DEPTH_M) & (z <= cfg["maxDepthM"])
    if not ok.any():
        return np.empty((0, 3))
    Kd = depth_intrinsics(kf.K, (kf.width, kf.height), (w, h))
    u, v = ii[ok] + 0.5, jj[ok] + 0.5  # [P] CAP-P3 pixel centres (namma.conventions.pixel_centres)
    cam = np.c_[(u - Kd[2]) / Kd[0] * z[ok], (v - Kd[3]) / Kd[1] * z[ok], z[ok]]
    C = opencv_camera_to_world(kf.T)
    return cam @ C[:3, :3].T + C[:3, 3]


def unit_cloud(bundle, keyframes, cfg: dict):
    """(Open3D point cloud of the unit in its own world, voxel-downsampled with normals, {keyframe id: points})."""
    import open3d as o3d
    per_kf = {kf.id: keyframe_points(bundle, kf, cfg) for kf in keyframes}
    pts = [v for v in per_kf.values() if len(v)]
    pc = o3d.geometry.PointCloud()
    if pts:
        pc.points = o3d.utility.Vector3dVector(np.vstack(pts))
        pc = pc.voxel_down_sample(cfg["cloudVoxelM"])
        pc.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=3 * cfg["cloudVoxelM"], max_nn=30))
    return pc, per_kf


def _transformed(pc, T):
    import copy
    out = copy.deepcopy(pc)
    out.transform(T)
    return out


def correspondences(src_xyz, src_n, tgt, dist: float, normal_deg: float):
    """Indices into src with a target point within `dist` and agreeing normal; (src idx, tgt idx, signed p2plane)."""
    import open3d as o3d
    tree = o3d.geometry.KDTreeFlann(tgt)
    tx, tn = np.asarray(tgt.points), np.asarray(tgt.normals)
    cos = math.cos(math.radians(normal_deg))
    si, ti, d = [], [], []
    for i, p in enumerate(src_xyz):
        k, idx, d2 = tree.search_knn_vector_3d(p, 1)
        if k and d2[0] <= dist * dist:
            j = idx[0]
            if abs(float(src_n[i] @ tn[j])) >= cos:
                si.append(i)
                ti.append(j)
                d.append(float((p - tx[j]) @ tn[j]))
    return np.array(si, int), np.array(ti, int), np.array(d)


def overlap_stats(src_V, tgt_V, cfg: dict, axis_hint=None) -> dict:
    """Measured overlap between two clouds already in V: correspondences, area, and the extent along the seam (the
    horizontal axis between the two clouds' centres, else the overlap's main axis)."""
    sx, sn = np.asarray(src_V.points), np.asarray(src_V.normals)
    if not len(sx) or not len(tgt_V.points):
        return {"points": 0, "fraction": 0.0, "extentM": 0.0, "areaM2": 0.0, "axis": None}
    si, _, _ = correspondences(sx, sn, tgt_V, cfg["overlapDistanceM"], cfg["normalAgreementDeg"])
    if len(si) < 3:
        return {"points": int(len(si)), "fraction": round(len(si) / len(sx), 4), "extentM": 0.0, "areaM2": 0.0,
                "axis": None}
    xz = sx[si][:, [0, 2]]
    axis = None
    if axis_hint is not None and np.linalg.norm(axis_hint) > 0.5:
        axis = np.asarray(axis_hint, float) / np.linalg.norm(axis_hint)
    if axis is None:
        c = xz - xz.mean(axis=0)
        axis = np.linalg.svd(c, full_matrices=False)[2][0]
    proj = xz @ axis
    extent = float(np.percentile(proj, 98) - np.percentile(proj, 2))
    cells = {(int(a), int(b)) for a, b in np.floor(xz / 0.25)}
    return {"points": int(len(si)), "fraction": round(len(si) / len(sx), 4), "extentM": round(extent, 3),
            "areaM2": round(len(cells) * 0.0625, 2), "axis": [round(float(axis[0]), 4), round(float(axis[1]), 4)]}


def conditioning(src_V, tgt_V, cfg: dict) -> dict:
    """Smallest eigenvalue of the normalised 4-DoF (yaw, x, y, z) point-to-plane information over the overlap: near
    0 = some direction is not constrained (a featureless corridor slides along itself)."""
    sx, sn = np.asarray(src_V.points), np.asarray(src_V.normals)
    si, ti, _ = correspondences(sx, sn, tgt_V, cfg["overlapDistanceM"], cfg["normalAgreementDeg"])
    if len(si) < 10:
        return {"minEigen": 0.0, "weakest": None, "eigen": []}
    p = sx[si] - sx[si].mean(axis=0)
    n = np.asarray(tgt_V.normals)[ti]
    yaw = (p[:, 2] * n[:, 0] - p[:, 0] * n[:, 2])  # d(n·Rp)/dθ about +Y at θ = 0, metres per radian
    scale = max(float(np.sqrt(np.mean(yaw ** 2))), 1e-9)
    A = np.c_[yaw / scale, n]
    w, v = np.linalg.eigh(A.T @ A / len(A))
    names = ["yaw", "x", "y", "z"]
    weakest = names[int(np.argmax(np.abs(v[:, 0])))]
    # the yaw column is normalised to unit RMS; its absolute strength is reported separately
    return {"minEigen": round(float(w[0]), 5), "weakest": weakest, "eigen": [round(float(x), 5) for x in w],
            "yawLeverM": round(scale, 3)}


def seam_residual(a_V, b_V, cfg: dict) -> dict | None:
    """Seam residual between two clouds in V: absolute point-to-plane distances over their overlap (both directions),
    with the median taken separately for wall-like surfaces (|n_y| < 0.5: horizontal misregistration) and for
    floor/ceiling-like ones (vertical misregistration); the seam residual is the worse of the two. A single median
    over all points would let the (usually dominant) floor hide a horizontal offset of the walls entirely."""
    walls, floors, n = [], [], 0
    for s, t in ((a_V, b_V), (b_V, a_V)):
        si, ti, d = correspondences(np.asarray(s.points), np.asarray(s.normals), t, cfg["seamEvalDistanceM"],
                                    cfg["normalAgreementDeg"])
        if len(d) < cfg["minOverlapPoints"]:
            return None
        ny = np.abs(np.asarray(t.normals)[ti][:, 1])
        walls.append(np.abs(d[ny < 0.5]))
        floors.append(np.abs(d[ny >= 0.5]))
        n += len(d)
    w, f = np.concatenate(walls), np.concatenate(floors)
    need = max(10, cfg["minOverlapPoints"] // 4)
    parts = {k: round(float(np.median(v)), 5) for k, v in (("walls", w), ("floors", f)) if len(v) >= need}
    if not parts:
        return None
    return {"medianM": max(parts.values()), "byOrientation": parts, "correspondences": int(n)}


def icp_refine(src_local, tgt_V, T_init: np.ndarray, cfg: dict) -> dict:
    """Robust point-to-plane ICP (Open3D, Tukey kernel, coarse to fine) of a unit cloud onto the registered geometry,
    projected back to a gravity-preserving transform. Returns the 6-DoF and projected results."""
    import open3d as o3d
    reg = o3d.pipelines.registration
    T = T_init.copy()
    fit = None
    for d in cfg["icpDistancesM"]:
        est = reg.TransformationEstimationPointToPlane(reg.TukeyLoss(k=cfg["icpTukeyK"]))
        fit = reg.registration_icp(src_local, tgt_V, d, T, est,
                                   reg.ICPConvergenceCriteria(max_iteration=cfg["icpMaxIterations"]))
        T = np.asarray(fit.transformation).copy()
    R6 = T[:3, :3]
    theta = yaw_of(R6)
    Ry = rot_y(theta)
    c = np.asarray(src_local.points).mean(axis=0)
    t = T[:3, 3] + (R6 - Ry) @ c  # keep the overlap centre where the 6-DoF solution put it
    return {"T6": T, "T": make_T(Ry, t), "tiltDeg": round(tilt_deg(R6), 4), "fitness": round(float(fit.fitness), 4),
            "inlierRmseM": round(float(fit.inlier_rmse), 5)}


def _union(clouds):
    import open3d as o3d
    out = o3d.geometry.PointCloud()
    for c in clouds:
        out += c
    return out


def refine_icp(units: dict, transforms: dict, ref: str, clouds: dict, cfg: dict, spanning: dict) -> dict:
    """ICP refinement of every registered non-reference unit, in spanning-tree order from the reference."""
    order, seen = [], {ref}
    queue = deque([ref])
    while queue:
        n = queue.popleft()
        for m, p in spanning.items():
            if p == n and m not in seen and m in transforms:
                seen.add(m)
                order.append(m)
                queue.append(m)
    order += [u for u in transforms if u != ref and u not in seen]
    final = dict(transforms)
    records = {}
    done = [ref]
    centre = {u: np.asarray(clouds[u].points).mean(axis=0) if len(clouds[u].points) else np.zeros(3) for u in clouds}
    for u in order:
        rec = {"initial": column_major(final[u]), "accepted": False}
        src = clouds[u]
        tgt = _union([_transformed(clouds[v], final[v]) for v in done if len(clouds[v].points)])
        if not len(src.points) or not len(tgt.points):
            rec["reason"] = "no LiDAR geometry to refine against"
            records[u] = rec
            done.append(u)
            continue
        src_V = _transformed(src, final[u])
        per_pair = {}
        for v in done:
            if not len(clouds[v].points):
                continue
            cu, cv = apply(final[u], centre[u][None])[0], apply(final[v], centre[v][None])[0]
            st = overlap_stats(src_V, _transformed(clouds[v], final[v]), cfg, axis_hint=(cu - cv)[[0, 2]])
            if st["points"]:
                per_pair[v] = st
        best = max(per_pair.values(), key=lambda s: s["extentM"], default={"extentM": 0.0, "points": 0})
        rec["overlap"] = per_pair
        rec["overlapExtentM"] = best["extentM"]
        cond = conditioning(src_V, tgt, cfg)
        rec["conditioning"] = cond
        seam0 = seam_residual(src_V, tgt, cfg)
        rec["seamBeforeM"] = seam0["medianM"] if seam0 else None
        problems = []
        if best["extentM"] < cfg["minOverlapExtentM"] or best["points"] < cfg["minOverlapPoints"]:
            problems.append(f"insufficient overlap: measured {best['extentM']:.2f} m along the seam with "
                            f"{best['points']} overlapping points (need >= {cfg['minOverlapExtentM']} m, "
                            f">= {cfg['minOverlapPoints']} points)")
        if cond["minEigen"] < cfg["minConditioning"]:
            problems.append(f"ambiguous geometry: the overlap does not constrain {cond['weakest']} "
                            f"(conditioning {cond['minEigen']} < {cfg['minConditioning']})")
        if not problems:
            r = icp_refine(src, tgt, final[u], cfg)
            delta = invert(final[u]) @ r["T"]
            dt = float(np.linalg.norm(r["T"][:3, 3] - final[u][:3, 3]))
            dr = rotation_deg(delta[:3, :3])
            rec.update({"icpTiltDeg": r["tiltDeg"], "fitness": r["fitness"], "inlierRmseM": r["inlierRmseM"],
                        "correctionM": round(dt, 5), "correctionDeg": round(dr, 4), "refined": column_major(r["T"])})
            seam1 = seam_residual(_transformed(src, r["T"]), tgt, cfg)
            rec["seamAfterM"] = seam1["medianM"] if seam1 else None
            mk0 = _unit_marker_res(units, {**final}, u)
            mk1 = _unit_marker_res(units, {**final, u: r["T"]}, u)
            rec["markerBeforeM"], rec["markerAfterM"] = mk0, mk1
            if dt > cfg["maxIcpCorrectionM"] or dr > cfg["maxIcpCorrectionDeg"]:
                problems.append(f"implausible correction: ICP moved the unit {dt:.3f} m / {dr:.2f} deg from the marker "
                                f"solution (limit {cfg['maxIcpCorrectionM']} m / {cfg['maxIcpCorrectionDeg']} deg)")
            if r["tiltDeg"] > cfg["maxTiltDeg"]:
                problems.append(f"tilt: the 6-DoF ICP solution tilts gravity by {r['tiltDeg']} deg")
            if seam0 and seam1 and seam1["medianM"] > seam0["medianM"] + cfg["worsenToleranceM"]:
                problems.append(f"worse: the seam residual would grow {seam0['medianM']:.4f} -> {seam1['medianM']:.4f} m")
            if seam1 is None:
                problems.append("worse: after ICP the overlap no longer supports a seam measurement")
            if mk0 is not None and mk1 is not None and mk1 > mk0 + cfg["markerWorsenToleranceM"]:
                problems.append(f"worse: the unit's marker residual would grow {mk0:.4f} -> {mk1:.4f} m")
            if not problems:
                final[u] = r["T"]
                rec["accepted"] = True
        rec["problems"] = problems
        if problems:
            rec["reason"] = "; ".join(problems)
        records[u] = rec
        done.append(u)
    return {"transforms": final, "units": records}


def _unit_marker_res(units, transforms, u):
    res = [r["residualM"] for r in marker_residuals(units, transforms) if r["unit"] == u and r["otherUnits"]]
    return round(float(np.median(res)), 5) if res else None


def keyframe_seam_residual(points_V: np.ndarray, other_V, cfg: dict) -> float | None:
    """One keyframe's own LiDAR points against another unit's geometry (both in V): correspondences within
    seamEvalDistanceM whose surface normals agree (the keyframe's normals from its own points), then per surface
    orientation the median absolute point-to-plane distance; the worse orientation. None when the keyframe does not
    see enough of the seam."""
    import open3d as o3d
    if len(points_V) < cfg["minKeyframeSeamPoints"] or not len(other_V.points):
        return None
    pc = o3d.geometry.PointCloud()
    pc.points = o3d.utility.Vector3dVector(points_V)
    pc.estimate_normals(o3d.geometry.KDTreeSearchParamKNN(knn=12))
    si, ti, d = correspondences(points_V, np.asarray(pc.normals), other_V, cfg["seamEvalDistanceM"],
                                cfg["normalAgreementDeg"])
    if len(d) < cfg["minKeyframeSeamPoints"]:
        return None
    d = np.abs(d)
    ny = np.abs(np.asarray(other_V.normals)[ti][:, 1])
    parts = [float(np.median(d[m])) for m in (ny < 0.5, ny >= 0.5) if m.sum() >= cfg["minKeyframeSeamPoints"] // 4]
    return max(parts) if parts else None


def seams(clouds: dict, transforms: dict, cfg: dict, per_kf: dict | None = None) -> list[dict]:
    """Every seam (pair of registered units whose LiDAR geometry overlaps): the residual used by the drift gate is
    the 90th percentile, over the keyframes of either unit that see the other unit's geometry, of each keyframe's
    own point-to-plane residual (walls and floors separately, the worse one). Drift inside a zone is not rigid, so a
    single whole-cloud median would average the drifted keyframes away; it is kept as a diagnostic (cloudMedianM)."""
    keys = [u for u in transforms if len(clouds[u].points)]
    V = {u: _transformed(clouds[u], transforms[u]) for u in keys}
    out = []
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            st = overlap_stats(V[a], V[b], cfg)
            if st["points"] < cfg["minOverlapPoints"]:
                continue
            r = seam_residual(V[a], V[b], cfg)
            kf_res, windows = {}, []
            for u, other in ((a, b), (b, a)):
                seq = []  # this unit's keyframes in capture order (None where it does not see the seam)
                for kid, pts in (per_kf or {}).get(u, {}).items():
                    x = keyframe_seam_residual(apply(transforms[u], pts) if len(pts) else pts, V[other], cfg)
                    seq.append((kid, x))
                    if x is not None:
                        kf_res[kid] = round(x, 5)
                # temporal/localised diagnostic: median of every run of `localWindow` consecutive keyframes that all
                # see the seam; drift that grows along the capture shows up in its latest windows
                w = cfg["localWindow"]
                for i in range(len(seq) - w + 1):
                    run = seq[i:i + w]
                    if all(x is not None for _, x in run):
                        windows.append((float(np.median([x for _, x in run])), [k for k, _ in run]))
            if not kf_res and r is None:
                continue
            vals = np.array(list(kf_res.values()))
            p90 = round(float(np.percentile(vals, 90)), 5) if len(vals) else None
            worst = max(kf_res, key=kf_res.get) if kf_res else None
            out.append({"units": [a, b], "residualM": p90 if p90 is not None else r["medianM"],
                        "measure": "p90 keyframe residual" if p90 is not None else "cloud median",
                        "keyframes": len(kf_res), "worstKeyframe": worst,
                        "localWindowM": round(max(windows)[0], 5) if windows else None,
                        "localWindowKeyframes": max(windows)[1] if windows else None,
                        "worstKeyframeM": kf_res.get(worst) if worst else None,
                        "cloudMedianM": r["medianM"] if r else None,
                        "byOrientation": r["byOrientation"] if r else None,
                        "overlapPoints": st["points"], "overlapAreaM2": st["areaM2"]})
    return out


def free_space_violation(points_V: np.ndarray, others: list, bundle, cfg: dict) -> dict:
    """Share of a unit's points (in V) that lie in space another unit's LiDAR observed as EMPTY: the point projects
    into one of that unit's keyframes (through its pose in V) with high-confidence depth there, and lies more than
    freeSpaceMarginM in front of the measured surface. A correct registration puts no surface in observed free
    space; a wrong one (a swapped marker id, a symmetric hall) does, even where the matched surfaces agree."""
    from namma.conventions import pixel_index, world_to_opencv_camera
    if not len(points_V) or not others:
        return {"checked": 0, "violations": 0, "share": None}
    w, h = bundle.depth_size
    checked = np.zeros(len(points_V), bool)
    bad = np.zeros(len(points_V), bool)
    for kf, T_V in others:
        dc = bundle.depth(kf)
        if dc is None:
            continue
        depth, conf = dc
        Wc = world_to_opencv_camera(T_V)
        pc = points_V @ Wc[:3, :3].T + Wc[:3, 3]
        z = pc[:, 2]
        fx, fy, cx, cy = kf.K
        with np.errstate(divide="ignore", invalid="ignore"):
            u, v = fx * pc[:, 0] / z + cx, fy * pc[:, 1] / z + cy
        ok = (z > MIN_DEPTH_M) & (u >= 0) & (u < kf.width) & (v >= 0) & (v < kf.height)
        di, dj = pixel_index(np.where(ok, u, 0) * w / kf.width, np.where(ok, v, 0) * h / kf.height)
        di, dj = np.clip(di, 0, w - 1), np.clip(dj, 0, h - 1)
        zm = depth[dj, di]
        ok &= np.isfinite(zm) & (conf[dj, di] == HIGH_CONFIDENCE) & (zm <= cfg["maxDepthM"])
        checked |= ok
        bad |= ok & (z < zm - cfg["freeSpaceMarginM"])
    n = int(checked.sum())
    return {"checked": n, "violations": int(bad.sum()), "share": round(float(bad.sum() / n), 5) if n else None}


# --- the whole registration -------------------------------------------------------------------------------------------

def register(units: dict, ref: str, bundle=None, cfg: dict | None = None) -> dict:
    """Register every unit into V. units: {key: {"keyframes": [Keyframe (unit-local ARKit poses)],
    "observations": [marker observation records (with "ref")]}}. bundle: depth source for ICP (None = no ICP).

    Returns a JSON-able record: per-unit status (reference | registered | unresolved) with reasons, transforms
    T_V<-unit (column-major), pairwise constraints and rejections, conflicts, loop closures, ICP records, marker
    residuals, seams and the drift-gate signals."""
    cfg = {**REG_DEFAULTS, **(cfg or {})}
    U = {k: {"markers": unit_marker_sets(v["observations"], cfg), "keyframes": v["keyframes"]} for k, v in units.items()}
    mk = register_markers(U, ref, cfg)
    transforms = mk["transforms"]
    icp = {"transforms": transforms, "units": {}}
    clouds, per_kf = {}, {}
    if cfg["icp"] and bundle is not None:
        both = {u: unit_cloud(bundle, U[u]["keyframes"], cfg) for u in U}
        clouds = {u: c for u, (c, _) in both.items()}
        per_kf = {u: k for u, (_, k) in both.items()}
        icp = refine_icp(U, transforms, ref, clouds, cfg, mk["spanning"])
    # Open3D's parallel reductions are not bit-reproducible (about 1e-16 between identical runs); snapping to 1e-12
    # (a picometre) makes identical inputs give identical transforms, pose-set ids and packages.
    final = {u: np.round(T, 12) for u, T in icp["transforms"].items()}
    contradicted = {}
    if clouds:
        # free-space consistency of every registered unit against every other registered unit (final transforms)
        for u in [x for x in final if x != ref]:
            pts = apply(final[u], np.asarray(clouds[u].points)) if len(clouds[u].points) else np.empty((0, 3))
            others = [(k, final[v] @ k.T) for v in final if v != u for k in U[v]["keyframes"]]
            fs = free_space_violation(pts, others, bundle, cfg)
            icp["units"].setdefault(u, {})["freeSpace"] = fs
            if fs["share"] is not None and fs["checked"] >= cfg["minFreeSpaceChecks"] and fs["share"] > cfg["maxFreeSpaceViolation"]:
                contradicted[u] = fs
        for u in contradicted:
            final.pop(u, None)
    res = marker_residuals(U, final)
    linked = [r["residualM"] for r in res]
    seam_list = seams(clouds, final, cfg, per_kf) if clouds else []
    status = {}
    for u in units:
        if u == ref:
            status[u] = {"status": "reference", "reason": "venue frame V (reference zone, reference segment)"}
        elif u in final:
            via = "markers + ICP" if icp["units"].get(u, {}).get("accepted") else "markers only"
            status[u] = {"status": "registered", "via": via}
        elif u in contradicted:
            fs = contradicted[u]
            status[u] = {"status": "unresolved", "reason": f"LiDAR geometry contradicts the marker registration: "
                         f"{fs['share'] * 100:.1f} % of its points ({fs['violations']} of {fs['checked']}) lie in space "
                         f"other units observed as empty (limit {cfg['maxFreeSpaceViolation'] * 100:.0f} %): a wrong or "
                         "swapped marker id, or a moved marker"}
        else:
            why = [e for e in mk["rejectedEdges"] if u in (e["a"], e["b"])]
            shared_any = any(set(U[u]["markers"]) & set(U[v]["markers"]) for v in U if v != u)
            if why:
                reason = "every marker constraint was rejected: " + " | ".join(
                    f"{e['a']}~{e['b']}: {'; '.join(e['problems'])}" for e in why)
            elif not U[u]["markers"]:
                reason = "no marker observation in this unit: it cannot be registered"
            elif not shared_any:
                reason = "shares no marker with any other unit: disconnected from the venue frame"
            else:
                reason = "not connected to the reference unit through accepted marker constraints"
            conf = [c for c in mk["conflicts"] if c["unit"] == u]
            if conf:
                reason += " (conflicting: " + "; ".join(c["reason"] for c in conf) + ")"
            status[u] = {"status": "unresolved", "reason": reason}
    weak = [e for e in mk["edges"] if len(e["markers"]) < cfg["preferSharedMarkers"]]
    seam_max = max((s["residualM"] for s in seam_list), default=None)
    return {
        "version": 1, "reference": ref, "config": cfg, "provisional": True,
        "units": {u: {**status[u], "keyframes": len(units[u]["keyframes"]),
                      "markers": sorted(U[u]["markers"]),
                      **({"transform": column_major(final[u])} if u in final else {}),
                      **({"markerTransform": column_major(transforms[u])} if u in transforms else {})}
                  for u in units},
        "edges": [_edge_json(e) for e in mk["edges"]], "rejectedEdges": [_edge_json(e) for e in mk["rejectedEdges"]],
        "weaklyConditioned": [[e["a"], e["b"]] for e in weak],
        "conflicts": mk["conflicts"], "loops": mk["loops"],
        "icp": {u: {k: v for k, v in r.items()} for u, r in icp["units"].items()},
        "markerResiduals": res, "seams": seam_list,
        "signals": {"markerResidualMedianM": round(float(np.median(linked)), 5) if linked else None,
                    "markerResidualObservations": len(linked),
                    "seamResidualM": seam_max, "seamsMeasured": len(seam_list)},
    }


def _edge_json(e):
    return {"a": e["a"], "b": e["b"], "markers": e["markers"], "droppedMarkers": e.get("droppedMarkers", []),
            "transform": column_major(e["T"]), "scale": e["scale"], "tiltDeg": e["tiltDeg"],
            "residualRmsM": e["residualRmsM"], "residualMaxM": e["residualMaxM"], "problems": e["problems"]}
