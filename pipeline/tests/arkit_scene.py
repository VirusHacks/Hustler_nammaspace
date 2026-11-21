"""SYNTHETIC ARKit zone bundles with known geometry, for the M4 tests. Not captured on a device.

Independent of the `namma` package on purpose (NumPy + Pillow only), like shared/fixtures/arkit/generate.py, so the
known answers are not computed by the code under test. A box room with axis-aligned boxes (a table, a pillar, a low
step) is ray-cast from cameras walked around it; images, z-depth and confidence follow the bundle contract
(D-CAP), with the same conventions as the shared generator:

    ARKit camera transform columns = [right, up, -forward, centre] (camera -> world, column-major)
    pixel (i, j) centre at (i + 0.5, j + 0.5); depth intrinsics = image intrinsics x depth / image size

World: ARKit-style, +Y up, floor at FLOOR_Y (the session started with the phone above the floor).
"""

import csv
import hashlib
import io
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

FLOOR_Y = -1.40


@dataclass
class Room:
    x0: float = -2.0
    x1: float = 3.0
    z0: float = -3.0
    z1: float = 2.0
    floor: float = FLOOR_Y
    ceiling: float = 1.30
    # name -> (min xyz, max xyz, rgb)
    boxes: dict = field(default_factory=lambda: {
        "table": ((0.8, FLOOR_Y, -2.2), (1.8, FLOOR_Y + 0.75, -1.4), (120, 80, 40)),
        "pillar": ((-1.2, FLOOR_Y, 0.4), (-0.8, 1.30, 0.8), (90, 90, 160)),
        "step": ((1.6, FLOOR_Y, 0.8), (2.6, FLOOR_Y + 0.08, 1.6), (200, 200, 90)),
    })

    def planes(self):
        return [("floor", 1, self.floor, (150, 120, 90)), ("ceiling", 1, self.ceiling, (230, 230, 225)),
                ("wall-x0", 0, self.x0, (120, 160, 200)), ("wall-x1", 0, self.x1, (200, 170, 120)),
                ("wall-z0", 2, self.z0, (170, 200, 150)), ("wall-z1", 2, self.z1, (200, 140, 160))]


def basis(yaw_deg, pitch_deg, roll_deg=0.0):
    y, p, r = (math.radians(v) for v in (yaw_deg, pitch_deg, roll_deg))
    fwd = np.array([-math.sin(y) * math.cos(p), math.sin(p), -math.cos(y) * math.cos(p)])
    right0 = np.array([math.cos(y), 0.0, -math.sin(y)])
    up0 = np.cross(right0, fwd)
    right = math.cos(r) * right0 - math.sin(r) * up0
    up = math.sin(r) * right0 + math.cos(r) * up0
    return right, up, fwd


def transform(c, right, up, fwd):
    cols = [list(right) + [0.0], list(up) + [0.0], list(-fwd) + [0.0], list(c) + [1.0]]
    return [float(v) for col in cols for v in col]


def ray_cast(room: Room, origin, dirs):
    """Distance to the first surface along each unit ray, and a surface label index (planes, then boxes)."""
    origin = np.asarray(origin, dtype=np.float64)
    best = np.full(len(dirs), np.inf)
    label = np.full(len(dirs), -1)
    for i, (_, axis, coord, _) in enumerate(room.planes()):
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (coord - origin[axis]) / dirs[:, axis]
        ok = (t > 1e-9) & (t < best)
        best[ok], label[ok] = t[ok], i
    for j, (lo, hi, _) in enumerate(room.boxes.values()):
        lo, hi = np.asarray(lo), np.asarray(hi)
        with np.errstate(divide="ignore", invalid="ignore"):
            t1, t2 = (lo - origin) / dirs, (hi - origin) / dirs
        tmin = np.nanmax(np.minimum(t1, t2), axis=1)
        tmax = np.nanmin(np.maximum(t1, t2), axis=1)
        ok = (tmax >= tmin) & (tmin > 1e-9) & (tmin < best)
        best[ok], label[ok] = tmin[ok], len(room.planes()) + j
    return best, label


def visible(room: Room, eye, points, tol=1e-4):
    """True where nothing lies between the eye and each point (independent occlusion truth)."""
    d = np.asarray(points, dtype=np.float64) - np.asarray(eye, dtype=np.float64)
    dist = np.linalg.norm(d, axis=1)
    t, _ = ray_cast(room, eye, d / dist[:, None])
    return t >= dist - tol


def pixel_rays(w, h, K, right, up, fwd):
    fx, fy, cx, cy = K
    uu, vv = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
    d = ((uu - cx) / fx).ravel()[:, None] * right - ((vv - cy) / fy).ravel()[:, None] * up + fwd
    n = np.linalg.norm(d, axis=1)
    return d / n[:, None], 1.0 / n


def render(room: Room, c, right, up, fwd, K, size):
    w, h = size
    dirs, _ = pixel_rays(w, h, K, right, up, fwd)
    t, lab = ray_cast(room, c, dirs)
    pts = np.asarray(c) + dirs * t[:, None]
    colours = [p[3] for p in room.planes()] + [b[2] for b in room.boxes.values()]
    rgb = np.array(colours, dtype=np.float64)[lab]
    chk = (np.floor(pts[:, 0] / 0.25) + np.floor(pts[:, 1] / 0.25) + np.floor(pts[:, 2] / 0.25)) % 2
    rgb *= (0.8 + 0.2 * chk)[:, None]
    return Image.fromarray(rgb.reshape(h, w, 3).clip(0, 255).astype(np.uint8), "RGB")


def depth_map(room: Room, c, right, up, fwd, K, image_size, depth_size, high_below=3.5):
    sx, sy = depth_size[0] / image_size[0], depth_size[1] / image_size[1]
    Kd = (K[0] * sx, K[1] * sy, K[2] * sx, K[3] * sy)
    dirs, cos = pixel_rays(*depth_size, Kd, right, up, fwd)
    t, _ = ray_cast(room, c, dirs)
    z = (t * cos).astype(np.float32).reshape(depth_size[1], depth_size[0])
    conf = np.where(z < high_below, 2, np.where(z < 4.5, 1, 0)).astype(np.uint8)
    return z, conf


def loop_cameras(room: Room, n=24, height=0.0, pitch=-22.0, radius=1.6):
    """Cameras walked around the room's interior (yaw sweeping), phone at `height` above the session origin."""
    cams = []
    cx, cz = (room.x0 + room.x1) / 2, (room.z0 + room.z1) / 2
    for k in range(n):
        a = 2 * math.pi * k / n
        c = (cx + radius * math.cos(a), height, cz + radius * math.sin(a))
        yaw = math.degrees(math.atan2(-(cx - c[0]) * -1, -(cz - c[2]) * -1)) + 180.0  # look roughly outwards
        cams.append(dict(c=c, ypr=(yaw + 35.0 * math.sin(3 * a), pitch, 0.0)))
    return cams


def build_bundle(out: Path, room: Room | None = None, cams=None, *, image_size=(480, 360), depth_size=(256, 192),
                 fov_deg=63.0, pois=(), markers=(), tracking=None, segments=None, zone="zone-1",
                 venue="synthetic-test", t0=1000.0, dt=0.25, depth_edit=None, omit_depth=()) -> dict:
    """Write a complete bundle (manifest with sha256) and return the generation record (known answers).

    pois: (id, label, keyframe index) dropped at that keyframe's image centre.
    depth_edit(index, depth, conf) -> (depth, conf): inject faults (NaN, wrong low-confidence values).
    """
    room = room or Room()
    cams = cams if cams is not None else loop_cameras(room)
    out = Path(out)
    (out / "keyframes").mkdir(parents=True, exist_ok=True)
    (out / "depth").mkdir(parents=True, exist_ok=True)
    w, h = image_size
    f = (w / 2) / math.tan(math.radians(fov_deg) / 2)
    files, frames, pois_out, marker_lines = {}, [], [], []
    log = [[f"{t0 - 0.5:.6f}", "session_start", "", "normal", "SYNTHETIC test bundle"]]
    rec = {"room": room, "cams": []}
    for i, cam in enumerate(cams):
        fid = f"kf_{i:04d}"
        right, up, fwd = basis(*cam["ypr"])
        c = np.array(cam["c"], dtype=np.float64)
        K = (f, f, w / 2 + 0.3, h / 2 - 0.2)
        buf = io.BytesIO()
        render(room, c, right, up, fwd, K, image_size).save(buf, format="JPEG", quality=85)
        files[f"keyframes/{fid}.jpg"] = buf.getvalue()
        z, conf = depth_map(room, c, right, up, fwd, K, image_size, depth_size)
        if depth_edit is not None:
            z, conf = depth_edit(i, z, conf)
        r = {"id": fid, "t": round(t0 + i * dt, 6), "image": f"keyframes/{fid}.jpg", "width": w, "height": h,
             "intrinsics": list(K), "transform": transform(c, right, up, fwd),
             "tracking": (tracking or {}).get(i, "normal"), "segment": (segments or {}).get(i, 0)}
        if i not in omit_depth:
            files[f"depth/{fid}.f32"] = z.astype("<f4").tobytes()
            files[f"depth/{fid}.conf"] = conf.astype(np.uint8).tobytes()
            r["depth"], r["confidence"] = f"depth/{fid}.f32", f"depth/{fid}.conf"
        frames.append(r)
        log.append([f"{r['t']:.6f}", "keyframe", fid, r["tracking"], ""])
        rec["cams"].append(dict(id=fid, c=c, right=right, up=up, fwd=fwd, K=K))
    for pid, label, k in pois:
        cam = rec["cams"][k]
        fx, fy, cx, cy = cam["K"]
        ray = ((w / 2 - cx) / fx) * cam["right"] - ((h / 2 - cy) / fy) * cam["up"] + cam["fwd"]
        ray /= np.linalg.norm(ray)
        t, _ = ray_cast(room, cam["c"], ray[None, :])
        world = cam["c"] + ray * t[0]
        d = world - cam["c"]
        pois_out.append({"id": pid, "label": label, "keyframeId": cam["id"],
                         "offsetCam": [float(d @ cam["right"]), float(d @ cam["up"]), float(d @ -cam["fwd"])],
                         "t": frames[k]["t"] + 0.1})
        rec.setdefault("poiWorld", {})[pid] = world
    for mid, k, wfm in markers:
        marker_lines.append({"markerId": mid, "frameId": frames[k]["id"], "t": frames[k]["t"], "size": [0.15, 0.15],
                             "worldFromMarker": wfm})
    log.append([f"{t0 + len(cams) * dt + 0.5:.6f}", "session_end", "", "normal", ""])
    files["frames.jsonl"] = "".join(json.dumps(r) + "\n" for r in frames).encode()
    files["markers.jsonl"] = "".join(json.dumps(m) + "\n" for m in marker_lines).encode()
    files["pois.jsonl"] = "".join(json.dumps(p) + "\n" for p in pois_out).encode()
    s = io.StringIO()
    csv.writer(s, lineterminator="\n").writerows([["t", "event", "frameId", "tracking", "detail"]] + log)
    files["capture_log.csv"] = s.getvalue().encode()
    for rel, data in files.items():
        (out / rel).write_bytes(data)
    manifest = {"format": "namma-capture-bundle", "version": 1, "synthetic": True, "venue": venue, "zone": zone,
                "createdAt": "2026-11-30T00:00:00Z", "device": {"model": "synthetic (pipeline/tests/arkit_scene.py)"},
                "image": {"width": w, "height": h, "orientation": "landscape-native"},
                "depth": {"width": depth_size[0], "height": depth_size[1], "format": "f32le-metres",
                          "confidenceFormat": "u8-arkit"},
                "counts": {"keyframes": len(frames), "markerObservations": len(marker_lines), "pois": len(pois_out),
                           "segments": len({r["segment"] for r in frames})},
                "files": [{"path": k, "bytes": len(v), "sha256": hashlib.sha256(v).hexdigest()}
                          for k, v in sorted(files.items())],
                "omitted": [{"path": p, "reason": "synthetic test bundle: device-only artefact"}
                            for p in ("mesh.ply", "worldmap.arworldmap", "video.mov")]}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    rec["frames"] = frames
    return rec


def rewrite_manifest(bundle: Path) -> None:
    """Recompute sizes and checksums after a test edits a file (so only the intended fault remains)."""
    m = json.loads((bundle / "manifest.json").read_text())
    for e in m["files"]:
        p = bundle / e["path"]
        if p.exists():
            data = p.read_bytes()
            e["bytes"], e["sha256"] = len(data), hashlib.sha256(data).hexdigest()
    (bundle / "manifest.json").write_text(json.dumps(m, indent=1))
