"""SYNTHETIC multi-zone venue for the M6 tests: a 14 m x 5 m hall captured as three overlapping zones. Not captured on a
device. Independent of `namma` (NumPy + the M4 ray caster in tests/arkit_scene.py), so the known answers (each
zone's true transform into V, marker poses, POI positions) are not computed by the code under test.

The hall (hall frame H, +Y up, floor at FLOOR_Y) has obstacles inside every overlap (so ICP is well conditioned),
including a free-standing pillar in the middle of the walkway. Zones are walked along the hall with a zig-zag, each
in its own ARKit world: zone k's world is H moved by a known yaw + translation (gravity-aligned, metric, origin at
the zone's first camera), exactly like separate ARKit sessions. Images and depth are rendered in H and are frame
independent; only the recorded poses and marker observations are expressed in the zone's world.

Markers (150 mm prints on the side walls, facing into the hall) are shared across seams; marker D is seen by all
three zones (a loop: 1-2, 2-3, 3-1). Optional faults: a tracking discontinuity (a new segment with its own world),
progressive pose drift, missing markers, wrong marker ids, scale error, and corridors without features.
"""

import json
import math
from pathlib import Path

import numpy as np

import tests.arkit_scene as A

FLOOR_Y = A.FLOOR_Y
HALL_BOXES = {
    "table": ((1.0, FLOOR_Y, -2.2), (2.0, FLOOR_Y + 0.75, -1.4), (120, 80, 40)),
    "crate-a": ((4.0, FLOOR_Y, -2.5), (4.6, FLOOR_Y + 0.9, -1.7), (160, 110, 60)),
    "crate-b": ((5.2, FLOOR_Y, 1.6), (5.8, FLOOR_Y + 1.2, 2.5), (90, 140, 90)),
    "pillar": ((8.4, FLOOR_Y, -0.2), (8.8, 1.30, 0.2), (90, 90, 160)),
    "bench": ((9.6, FLOOR_Y, 1.8), (10.6, FLOOR_Y + 0.45, 2.5), (200, 200, 90)),
    "cabinet": ((11.5, FLOOR_Y, -2.5), (12.2, FLOOR_Y + 1.8, -1.9), (150, 60, 60)),
}
MARKERS = {  # id -> (x, wall side: -1 = z0 wall, +1 = z1 wall)
    "namma-marker-A": (0.5, -1), "namma-marker-B": (4.0, 1), "namma-marker-C": (5.0, -1),
    "namma-marker-D": (6.6, 1), "namma-marker-E": (8.0, -1), "namma-marker-F": (9.4, -1),
    "namma-marker-G": (12.0, 1),
}
ZONES = {  # zone -> (camera x range, true yaw of its ARKit world in H (deg), first-camera offset)
    "zone-1": ((-0.3, 6.6), 12.0),
    "zone-2": ((3.2, 10.4), -27.0),
    "zone-3": ((6.4, 12.3), 71.0),
}
YAWS = [0.0, 180.0, -40.0, 220.0, 40.0, 140.0]  # look at the -z wall, the +z wall, and diagonally along the hall


def hall(boxes=None) -> A.Room:
    return A.Room(x0=-1.0, x1=13.0, z0=-2.5, z1=2.5, floor=FLOOR_Y, ceiling=1.30,
                  boxes=dict(HALL_BOXES if boxes is None else boxes))


def yaw_T(deg: float, t) -> np.ndarray:
    a = math.radians(deg)
    T = np.eye(4)
    T[:3, :3] = [[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]]
    T[:3, 3] = t
    return T


def col(T) -> list[float]:
    return [float(v) for v in np.asarray(T).T.ravel()]


def mat(values) -> np.ndarray:
    return np.asarray(values, dtype=np.float64).reshape(4, 4).T


def marker_pose_H(mid: str, height: float = 1.25) -> np.ndarray:
    """Marker -> H: +y out of the print into the hall, +x image right, +z image down (CAP-P1/P2 as documented)."""
    x, side = MARKERS[mid]
    z = 2.5 if side > 0 else -2.5
    n = np.array([0.0, 0.0, -float(side)])           # into the hall
    right = np.array([-float(side), 0.0, 0.0])       # facing the wall, image right
    down = np.array([0.0, -1.0, 0.0])
    T = np.eye(4)
    T[:3, 0], T[:3, 1], T[:3, 2] = right, n, down
    T[:3, 3] = [x, FLOOR_Y + height, z - 0.001 * side]
    assert abs(np.linalg.det(T[:3, :3]) - 1) < 1e-12
    return T


def zone_cams(xr, step=0.45, pitch=-20.0, phase=0):
    cams = []
    xs = np.arange(xr[0], xr[1] + 1e-9, step)
    for i, x in enumerate(xs):
        z = 0.9 if (i + phase) % 2 == 0 else -0.9
        cams.append(dict(c=(float(x), 0.0, z), ypr=(YAWS[(i + phase) % len(YAWS)], pitch, 0.0)))
    return cams


def build_venue(root: Path, *, zones=None, boxes=None, markers=None, segment_jump=None, drift=None, pois=None,
                wrong_ids=None, scale=None, image_size=(320, 240), marker_noise=0.0, seed=7, extra_obs=None) -> dict:
    """Write zone bundles under root/<zone>/ and return the known answers.

    segment_jump: (zone, first frame index, yaw deg, translation) - frames from that index on are a new tracking
        segment whose ARKit world is the zone's moved by that jump.
    drift: (zone, first frame index, total metres[, ramp frames]) - recorded poses drift from that frame on by up to
        `total` metres (direction (1, 0, 1)/sqrt 2), like accumulated VIO drift: linearly to the zone's last frame,
        or, with a ramp, reaching `total` after that many frames and staying there (the "injected 15 cm drift").
    markers: {zone: [marker ids it observes]} (default: every marker within 1.2 m of the zone's camera x range).
    wrong_ids: {zone: {true id: recorded id}} - the zone logs a print under the wrong id.
    scale: (zone, factor) - the zone's recorded geometry (poses and markers) is scaled about its origin.
    pois: [(id, label, zone, frame index)].
    extra_obs: [(zone, marker id, frame index)] - additional observations (e.g. a marker revisited after a tracking
        discontinuity, which is how the SOP ties segments together).
    """
    rng = np.random.default_rng(seed)
    zones = zones or ZONES
    room = hall(boxes)
    truth = {"T_H_zone": {}, "T_V_zone": {}, "T_V_unit": {}, "markers_H": {m: marker_pose_H(m) for m in MARKERS},
             "zones": {}, "room": room}
    for zi, (zone, (xr, yaw)) in enumerate(zones.items()):
        cams = zone_cams(xr, phase=zi)
        T_H_z = yaw_T(yaw, cams[0]["c"])            # the zone's world: origin at its first camera, own yaw
        truth["T_H_zone"][zone] = T_H_z
        seen = (markers or {}).get(zone)
        if seen is None:
            seen = [m for m, (mx, _) in MARKERS.items() if xr[0] - 1.2 <= mx <= xr[1] + 1.2]
        mk = []
        for m in seen:
            k = int(np.argmin([abs(c["c"][0] - MARKERS[m][0]) for c in cams]))
            mk.append((m, k))
            if k + 6 < len(cams) and m == seen[0]:
                mk.append((m, k + 6))  # a revisit later in the same zone
        mk += [(m, k) for z_, m, k in (extra_obs or []) if z_ == zone]
        segs = {}
        jump = np.eye(4)
        if segment_jump and segment_jump[0] == zone:
            first = segment_jump[1]
            segs = {i: (1 if i >= first else 0) for i in range(len(cams))}
            jump = yaw_T(segment_jump[2], segment_jump[3])
        zpois = [(pid, label, k) for pid, label, z, k in (pois or []) if z == zone]
        out = Path(root) / zone
        rec = A.build_bundle(out, room=room, cams=cams, image_size=image_size, pois=zpois, segments=segs, zone=zone,
                             venue="synthetic-hall", t0=1000.0 + 100 * zi,
                             markers=[(m, k, col(truth["markers_H"][m])) for m, k in mk])
        # re-express every recorded pose and marker observation in the zone's (segment's) own ARKit world
        frames = [json.loads(line) for line in (out / "frames.jsonl").read_text().splitlines() if line.strip()]
        n = len(frames)
        Tw = {}
        for i, f in enumerate(frames):
            T_world_H = np.linalg.inv(T_H_z @ (jump if segs.get(i, 0) == 1 else np.eye(4)))
            D = np.eye(4)
            if drift and drift[0] == zone and i >= drift[1]:
                ramp = drift[3] if len(drift) > 3 else max(1, n - drift[1])
                frac = min(1.0, (i - drift[1] + 1) / ramp)
                D[:3, 3] = np.array([1.0, 0.0, 1.0]) / math.sqrt(2) * drift[2] * frac
            S = np.eye(4)
            if scale and scale[0] == zone:
                S[:3, :3] *= scale[1]
            Tw[f["id"]] = S @ D @ T_world_H   # recorded = scale · drift · (H -> world)
            C = Tw[f["id"]] @ mat(f["transform"])
            if scale and scale[0] == zone:     # keep the recorded rotation orthonormal (scale moves positions only)
                C[:3, :3] = (D @ T_world_H @ mat(f["transform"]))[:3, :3]
            f["transform"] = col(C)
        (out / "frames.jsonl").write_text("".join(json.dumps(f) + "\n" for f in frames))
        obs = [json.loads(line) for line in (out / "markers.jsonl").read_text().splitlines() if line.strip()]
        for o in obs:
            W = Tw[o["frameId"]] @ mat(o["worldFromMarker"])
            if scale and scale[0] == zone:
                W[:3, :3] = (np.linalg.inv(S) @ W)[:3, :3]
            if marker_noise:
                W[:3, 3] += rng.normal(0, marker_noise, 3)
            o["worldFromMarker"] = col(W)
            o["markerId"] = ((wrong_ids or {}).get(zone) or {}).get(o["markerId"], o["markerId"])
        (out / "markers.jsonl").write_text("".join(json.dumps(o) + "\n" for o in obs))
        A.rewrite_manifest(out)
        truth["zones"][zone] = {"bundle": out, "frames": frames, "segments": segs, "rec": rec,
                                "jump": jump, "markers": mk}
    ref = next(iter(zones))
    for zone, T in truth["T_H_zone"].items():
        truth["T_V_zone"][zone] = np.linalg.inv(truth["T_H_zone"][ref]) @ T
        truth["T_V_unit"][f"{zone}/s0"] = truth["T_V_zone"][zone]
        if segment_jump and segment_jump[0] == zone:
            truth["T_V_unit"][f"{zone}/s1"] = truth["T_V_zone"][zone] @ truth["zones"][zone]["jump"]
    truth["T_V_H"] = np.linalg.inv(truth["T_H_zone"][ref])
    return truth


DEFAULT_POIS = [("whiteboard", "Whiteboard", "zone-1", 2), ("pillar-sign", "Pillar sign", "zone-2", 9),
                ("cabinet", "Cabinet", "zone-3", 10)]
