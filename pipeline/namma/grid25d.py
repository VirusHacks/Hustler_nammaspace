"""2.5D walkability grid and floor height field from fused LiDAR (M7; Architecture 5.3 steps 4-6, 5.5; D-HEIGHT).

Replaces the M4 flat rule (floor within +-5 cm of y = 0) for ARKit scenes. Every cell (5 cm, the grid's own box,
pinned per lineage, D-GRID) gets:

  floor        the LOWEST SUPPORTED upward-facing fused surface: the lowest height at which at least floorMinHits
               upward points of the cell agree within floorTolerance. Upward surfaces above it (table tops, shelves,
               a mezzanine) are not floors of this cell. Only surfaces below the walked camera path count.
  obstacle     at least minHits fused points between 0.15 and 1.8 m [A] above the local floor (the highest floor of
               the cell's 3x3 neighbourhood, so the top of a stair riser is not an obstacle of the step below it)
  seen free    LiDAR rays passed through the 0.15-1.8 m band above the local floor before their hit
  walkable     (floor and seen free) or the walked corridor; minus obstacles; gaps up to 0.30 m [A] filled (heights
               from the nearest measured floor); edits.json blockers win over clears; stray islands dropped
  height.png   H-1 encoding (origin + value x 0.02 m) of the walkable floor heights, same size/origin as the grid

Refused (GridError, nothing written):
  * heights that do not fit 8 bits at 0.02 m (a walkable span over 5.1 m): unrepresentable
  * overlapping walkable levels: a walked camera position more than maxEyeAboveFloor above its cell's lowest floor
    with a supported upward surface at walking height below it (a mezzanine or balcony over another floor). One
    2.5D height per X/Z cannot represent both, so the build stops instead of silently picking one.
Unknown stays blocked (Invariant 3). Heights are only meaningful where grid.png is walkable (H-2). Every parameter
not tagged [A] is provisional (P).
"""

import numpy as np
import scipy.ndimage

from namma.grid import FLOOR_NORMAL_COS, Grid, _counts, _disk, pinned_or_extent, rasterize_blockers

GRID25 = {
    "cell": 0.05, "obstacleBand": (0.15, 1.8),   # [A] 5.3 step 5 / 5.5
    "gapFill": 0.30,                              # [A] 5.3 step 4
    "minHits": 3, "seedRadius": 0.35, "pad": 0.5, "splatMinHits": 3, "splatMinOpacity": 0.3,  # as M4 (P)
    "floorMinHits": 2,            # (P) upward points that must agree for a supported floor
    "floorTolerance": 0.03,       # (P) they agree within this height
    "floorBelowCameraM": 0.40,    # (P) a floor lies at least this far below the highest walked camera
    "maxEyeAboveFloorM": 2.30,    # (P) a walked camera this high above its cell's lowest floor is on another level
    "upperLevelBelowCameraM": (0.80, 2.20),  # (P) ... when a supported upward surface lies this far below it
    "heightStep": 0.02,           # [A] H-1
    "seedFloorSearchM": 0.50,     # (P) a walked cell without measured floor takes the nearest measured floor this near
}


class GridError(ValueError):
    pass


def _cell_index(xz, origin, cell, shape):
    c = np.floor((xz[:, 0] - origin[0]) / cell).astype(np.int64)
    r = np.floor((xz[:, 1] - origin[1]) / cell).astype(np.int64)
    ok = (r >= 0) & (r < shape[0]) & (c >= 0) & (c < shape[1])
    return r, c, ok


def lowest_supported_floor(xyz, nrm, origin, shape, cell, max_y, o) -> tuple[np.ndarray, np.ndarray]:
    """(floor height per cell, NaN where none; number of upward surface levels per cell)."""
    up = (nrm[:, 1] >= FLOOR_NORMAL_COS) & (xyz[:, 1] <= max_y)
    r, c, ok = _cell_index(xyz[up][:, [0, 2]], origin, cell, shape)
    ys = xyz[up][ok, 1]
    idx = (r[ok] * shape[1] + c[ok])
    order = np.lexsort((ys, idx))
    idx, ys = idx[order], ys[order]
    floor = np.full(shape, np.nan)
    levels = np.zeros(shape, dtype=np.int32)
    if not len(idx):
        return floor, levels
    starts = np.r_[0, np.flatnonzero(np.diff(idx)) + 1]
    ends = np.r_[starts[1:], len(idx)]
    tol, need = o["floorTolerance"], o["floorMinHits"]
    for s, e in zip(starts, ends):
        y = ys[s:e]
        found, k, nlev = None, 0, 0
        while k < len(y):
            j = np.searchsorted(y, y[k] + tol, side="right")
            if j - k >= need:
                nlev += 1
                if found is None:
                    found = float(np.median(y[k:j]))
            k = j
        if found is not None:
            floor.flat[idx[s]] = found
            levels.flat[idx[s]] = nlev
    return floor, levels


def _nearest_fill(values: np.ndarray, valid: np.ndarray, max_cells: float) -> np.ndarray:
    """Copy each invalid cell's nearest valid value when it lies within max_cells; NaN otherwise."""
    if not valid.any():
        return np.full(values.shape, np.nan)
    d, (ir, ic) = scipy.ndimage.distance_transform_edt(~valid, return_indices=True)
    out = values[ir, ic].astype(np.float64)
    out[d > max_cells] = np.nan
    out[valid] = values[valid]
    return out


def build_grid_25d(fused_xyz, fused_normals, free_xyz, seeds_xyz, *, edits=None, pinned=None, splat_xyz=None,
                   splat_opacity=None, walked=(), **options) -> tuple[Grid, np.ndarray, dict]:
    """(grid, floor heights per cell in scene metres with NaN where not walkable, height.png meta). Scene frame.

    seeds_xyz: walked camera positions (x, y, z); walked: corridor lines (grid.walked_segments)."""
    o = {**GRID25, **options}
    cell = o["cell"]
    xyz = np.asarray(fused_xyz, dtype=np.float64)
    nrm = np.asarray(fused_normals, dtype=np.float64)
    seeds = np.asarray(seeds_xyz, dtype=np.float64).reshape(-1, 3)
    max_y = float(seeds[:, 1].max()) - o["floorBelowCameraM"] if len(seeds) else np.inf
    up_all = (nrm[:, 1] >= FLOOR_NORMAL_COS) & (xyz[:, 1] <= max_y)
    extent = np.vstack([xyz[up_all][:, [0, 2]], seeds[:, [0, 2]]]) if len(seeds) else xyz[up_all][:, [0, 2]]
    origin, shape, was_pinned = pinned_or_extent(pinned, extent, cell, o["pad"])
    floor, levels = lowest_supported_floor(xyz, nrm, origin, shape, cell, max_y, o)
    has_floor = np.isfinite(floor)
    # local floor for obstacle tests: the highest floor of the 3x3 neighbourhood (a riser's top is not an obstacle)
    f0 = np.where(has_floor, floor, -np.inf)
    local = scipy.ndimage.maximum_filter(f0, size=3, mode="constant", cval=-np.inf)
    local = np.where(np.isfinite(local), local, np.nan)
    local = _nearest_fill(np.nan_to_num(local, nan=0.0), np.isfinite(local), o["gapFill"] / cell + 1)
    rr, cc, ok = _cell_index(xyz[:, [0, 2]], origin, cell, shape)
    h_above = np.full(len(xyz), np.nan)
    h_above[ok] = xyz[ok, 1] - local[rr[ok], cc[ok]]
    band = ok & (h_above >= o["obstacleBand"][0]) & (h_above <= o["obstacleBand"][1])
    obstacle = scipy.ndimage.binary_closing(_counts(xyz[band][:, [0, 2]], origin, cell, shape) >= o["minHits"])
    fx = np.asarray(free_xyz, dtype=np.float64).reshape(-1, 3)
    fr, fc, fok = _cell_index(fx[:, [0, 2]], origin, cell, shape)
    fh = np.full(len(fx), np.nan)
    fh[fok] = fx[fok, 1] - local[fr[fok], fc[fok]]
    fsel = fok & (fh >= o["obstacleBand"][0]) & (fh <= o["obstacleBand"][1])
    seen_free = _counts(fx[fsel][:, [0, 2]], origin, cell, shape) >= 1
    unmeasured = ~seen_free & ~obstacle
    splat_blocked = np.zeros(shape, dtype=bool)
    if splat_xyz is not None and len(splat_xyz):
        s = np.asarray(splat_xyz, dtype=np.float64)
        sr, sc, sok = _cell_index(s[:, [0, 2]], origin, cell, shape)
        sh = np.full(len(s), np.nan)
        sh[sok] = s[sok, 1] - local[sr[sok], sc[sok]]
        sb = sok & (sh >= o["obstacleBand"][0]) & (sh <= o["obstacleBand"][1]) & \
            (np.asarray(splat_opacity) >= o["splatMinOpacity"])
        splat_blocked = (_counts(s[sb][:, [0, 2]], origin, cell, shape) >= o["splatMinHits"]) & unmeasured
    # walked cells and the overlapping-levels check
    gr, gc = np.mgrid[0:shape[0], 0:shape[1]]
    cx, cz = origin[0] + (gc + 0.5) * cell, origin[1] + (gr + 0.5) * cell
    seed_cells = np.zeros(shape, dtype=bool)
    for sx, _, sz in seeds:
        seed_cells |= (cx - sx) ** 2 + (cz - sz) ** 2 <= o["seedRadius"] ** 2
    if walked:
        seed_cells |= rasterize_blockers([{**w, "width": 2 * o["seedRadius"]} for w in walked], origin, cell, shape)
    overlap = []
    sr, sc, sok = _cell_index(seeds[:, [0, 2]], origin, cell, shape)
    for k in np.flatnonzero(sok):
        r_, c_ = sr[k], sc[k]
        if not has_floor[r_, c_]:
            continue
        above = seeds[k, 1] - floor[r_, c_]
        if above > o["maxEyeAboveFloorM"]:
            lo, hi = seeds[k, 1] - o["upperLevelBelowCameraM"][1], seeds[k, 1] - o["upperLevelBelowCameraM"][0]
            m = (np.abs(xyz[:, 0] - cx[r_, c_]) <= cell) & (np.abs(xyz[:, 2] - cz[r_, c_]) <= cell) & \
                (nrm[:, 1] >= FLOOR_NORMAL_COS) & (xyz[:, 1] >= lo) & (xyz[:, 1] <= hi)
            if m.sum() >= o["floorMinHits"]:
                overlap.append((float(cx[r_, c_]), float(cz[r_, c_]), round(float(above), 2)))
    if overlap:
        raise GridError(f"overlapping walkable levels: the capture walked on an upper level above another floor at "
                        f"{len(overlap)} place(s), e.g. x={overlap[0][0]:.2f}, z={overlap[0][1]:.2f} ({overlap[0][2]} m "
                        "above the lowest floor). A 2.5D height field holds one floor per X/Z: capture the levels as "
                        "separate venues, or block one with edits.json")
    # heights for walked cells without a measured floor: nearest measured floor within seedFloorSearchM
    heights = _nearest_fill(np.nan_to_num(floor, nan=0.0), has_floor, o["seedFloorSearchM"] / cell)
    edits = edits or {}
    blocked = rasterize_blockers(edits.get("blockers", []), origin, cell, shape)
    cleared = rasterize_blockers([{"rect": c["rect"]} for c in edits.get("clears", [])], origin, cell, shape)
    hard = obstacle | splat_blocked
    free = ((has_floor & seen_free) | (seed_cells & np.isfinite(heights))) & ~hard
    k = int(round(o["gapFill"] / 2 / cell))
    if k >= 1:  # fill gaps up to gapFill wide, never across an obstacle; filled cells take the nearest floor
        filled = scipy.ndimage.binary_closing(free, structure=_disk(k)) & ~hard
        heights = np.where(filled & ~free & ~np.isfinite(heights),
                           _nearest_fill(np.nan_to_num(heights, nan=0.0), free & np.isfinite(heights), 2 * k), heights)
        free = filled & np.isfinite(heights)
    free = (free | (cleared & np.isfinite(heights))) & ~blocked
    seeds_kept = seed_cells & free
    r = int(round(0.25 / cell))
    disk = _disk(r)
    fits = scipy.ndimage.binary_erosion(free, structure=disk)
    lab, _ = scipy.ndimage.label(fits)
    touched = scipy.ndimage.binary_dilation(seeds_kept, structure=disk) & fits
    reach = np.isin(lab, np.setdiff1d(np.unique(lab[touched]), [0]))
    reachable = (free & scipy.ndimage.binary_dilation(reach, structure=disk)) | seeds_kept | (cleared & free)
    labels, _ = scipy.ndimage.label(reachable)
    keep = np.setdiff1d(np.unique(labels[seeds_kept | (cleared & reachable)]), [0])
    final = np.isin(labels, keep)
    walk_h = np.where(final, heights, np.nan)
    meta = encode_meta(walk_h, o["heightStep"])
    c2 = cell ** 2
    stats = {"cellSize": cell, "source": "fused LiDAR (TSDF), 2.5D floor field (M7)",
             "walkableM2": round(float(final.sum()) * c2, 2), "areas": int(len(keep)),
             "floorMeasuredM2": round(float(has_floor.sum()) * c2, 2),
             "multiLevelCellsM2": round(float((levels > 1).sum()) * c2, 2),
             "bandSeenFreeM2": round(float(seen_free.sum()) * c2, 2), "obstacleM2": round(float(obstacle.sum()) * c2, 2),
             "splatBlockedM2": round(float(splat_blocked.sum()) * c2, 4),
             "splatEvidence": "used" if splat_xyz is not None else "unavailable (no trained splat)",
             "unknownBlockedM2": round(float((~has_floor & ~seed_cells & ~obstacle).sum()) * c2, 2),
             "heightRangeM": [round(float(np.nanmin(walk_h)), 3), round(float(np.nanmax(walk_h)), 3)] if final.any() else None,
             "heightOrigin": meta["origin"], "heightStep": meta["step"], "pinned": was_pinned,
             "walkedSegments": len(walked), "blockers": len(edits.get("blockers", [])),
             "clears": len(edits.get("clears", [])), "stairAreas": len(edits.get("stairs", [])),
             "options": {k2: v for k2, v in o.items()}}
    return Grid(free=final, origin_x=float(origin[0]), origin_z=float(origin[1]), cell=cell, stats=stats), walk_h, meta


def encode_meta(walk_h: np.ndarray, step: float) -> dict:
    finite = np.isfinite(walk_h)
    if not finite.any():
        return {"origin": 0.0, "step": step}
    origin = float(np.floor(np.nanmin(walk_h) / step) * step)
    span = float(np.nanmax(walk_h) - origin)
    if np.round(span / step) > 255:
        raise GridError(f"walkable floor heights span {span:.2f} m: more than 255 steps of {step} m (5.1 m) cannot be "
                        "represented in height.png (H-1); split the venue or block the unreachable level")
    return {"origin": round(origin, 6), "step": step}


def encode_values(walk_h: np.ndarray, meta: dict) -> np.ndarray:
    """height.png values: round((h - origin) / step) where walkable, origin (0) elsewhere (H-2: no sentinel)."""
    v = np.where(np.isfinite(walk_h), np.round((np.nan_to_num(walk_h, nan=meta["origin"]) - meta["origin"]) / meta["step"]), 0)
    return v.astype(np.uint8)
