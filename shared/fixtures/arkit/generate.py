#!/usr/bin/env python3
"""Generate the SYNTHETIC ARKit zone bundle and the reprojection known-answer data.

    uv run --project pipeline python shared/fixtures/arkit/generate.py            # rewrite the fixtures
    uv run --project pipeline python shared/fixtures/arkit/generate.py --out DIR  # write elsewhere (determinism test)

Nothing here was captured on an iPhone. The scene is a ray-cast box room with three printed markers, viewed by six
hand-placed cameras. The generator deliberately does NOT import the `namma` pipeline: cameras are built from
yaw/pitch/roll basis vectors and projected with plain dot products, following the convention table in
docs/ARCHITECTURE.md section 5.1 directly:

    ARKit world   right-handed, +Y up, metres, origin = session start
    ARKit camera  +X right, +Y up, looks down -Z      -> transform columns = [right, up, -forward, centre]
    OpenCV camera +X right, +Y down, looks down +Z    -> u = cx + fx * (d.right)/(d.forward), v = cy + fy * (d.down)/(d.forward)

Pixel coordinates use the pixel-corner origin (COLMAP convention): pixel (i, j) covers [i, i+1) x [j, j+1) and its
centre is (i + 0.5, j + 0.5). Depth intrinsics are the image intrinsics scaled by depth_size / image_size.
Only NumPy and Pillow are used, so the expected values are established independently of the code under test.
"""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
FIXTURES = HERE.parent
BUNDLE_NAME = "synthetic-zone-1"

IMG_W, IMG_H = 1920, 1440
DEP_W, DEP_H = 256, 192
FLOOR_Y, CEIL_Y = -1.40, 1.40          # session started with the phone 1.40 m above the floor
X0, X1, Z0, Z1 = -2.5, 3.5, -4.0, 1.5  # wall planes

# Box room planes: (name, axis index, coordinate, inward normal sign, RGB)
PLANES = [
    ("floor", 1, FLOOR_Y, +1, (150, 120, 90)),
    ("ceiling", 1, CEIL_Y, -1, (230, 230, 225)),
    ("wall-x0", 0, X0, +1, (120, 160, 200)),
    ("wall-x1", 0, X1, -1, (200, 170, 120)),
    ("wall-z0", 2, Z0, +1, (170, 200, 150)),
    ("wall-z1", 2, Z1, -1, (200, 140, 160)),
]

MARKER_SIZE = (0.20, 0.20)
# markerId -> (centre, image-right axis x, out-of-print normal y); image-down axis z = x cross y (right-handed)
MARKERS = {
    "M1": ((0.5, 0.2, Z0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "M2": ((X0, 0.0, -1.0), (0.0, 0.0, -1.0), (1.0, 0.0, 0.0)),
    "M3": ((1.0, FLOOR_Y, -1.5), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
}

# Six keyframes: centre (ARKit world), yaw / pitch / roll (degrees), tracking, segment, intrinsics [fx, fy, cx, cy].
# yaw 0 looks down -Z, positive yaw turns left (counter-clockwise seen from above); positive pitch looks up;
# positive roll turns the image clockwise as seen by the viewer. kf_0005 is held in portrait (roll 90).
FRAMES = [
    dict(c=(0.02, 0.01, -0.03), ypr=(0.0, -5.0, 3.0), tracking="normal", segment=0, K=(1452.30, 1452.30, 957.50, 721.30)),
    dict(c=(0.80, 0.05, -0.60), ypr=(-12.0, -25.0, -4.0), tracking="normal", segment=0, K=(1455.10, 1455.10, 958.20, 720.90)),
    dict(c=(0.30, -0.05, -1.20), ypr=(68.0, -10.0, 6.0), tracking="normal", segment=0, K=(1449.80, 1449.80, 958.90, 720.50)),
    dict(c=(-0.60, 0.10, -2.20), ypr=(122.0, -8.0, 2.0), tracking="normal", segment=0, K=(1451.60, 1451.60, 959.60, 720.10)),
    dict(c=(1.50, 0.00, -1.00), ypr=(45.0, -55.0, -10.0), tracking="limited", reason="excessiveMotion", segment=0,
         K=(1458.40, 1458.40, 960.30, 719.70)),
    dict(c=(0.50, 0.10, -0.50), ypr=(5.0, -3.0, 90.0), tracking="normal", segment=1, K=(1453.90, 1453.90, 961.00, 719.30)),
]
T0 = 1832.408333
DT = [0.0, 0.733, 1.467, 2.4, 2.9, 4.633]  # seconds after T0; the gap before kf_0005 is a tracking break

# Keyframe-anchored POIs: dropped at the image centre of a keyframe.
POIS = [
    dict(id="main-whiteboard", label="Main whiteboard", keyframe=0, category="board"),
    dict(id="notice-board", label="Notice board", keyframe=2, category="board"),
]

LIDAR_STRIDE = 32  # sample every 32nd depth pixel in both directions for the known-answer points


def basis(yaw_deg, pitch_deg, roll_deg):
    """right, up, forward unit vectors in ARKit world, built from explicit trigonometry."""
    y, p, r = (math.radians(v) for v in (yaw_deg, pitch_deg, roll_deg))
    fwd = np.array([-math.sin(y) * math.cos(p), math.sin(p), -math.cos(y) * math.cos(p)])
    right0 = np.array([math.cos(y), 0.0, -math.sin(y)])
    up0 = np.cross(right0, fwd)
    right = math.cos(r) * right0 - math.sin(r) * up0   # roll the image clockwise: right dips towards -up
    up = math.sin(r) * right0 + math.cos(r) * up0
    return right, up, fwd


def arkit_transform(c, right, up, fwd):
    """ARKit camera.transform as 16 column-major numbers: columns right, up, back (-forward), centre."""
    cols = [list(right) + [0.0], list(up) + [0.0], list(-fwd) + [0.0], list(c) + [1.0]]
    return [float(v) for col in cols for v in col]


def project(X, c, right, up, fwd, K):
    """OpenCV pinhole projection of world point X; returns (u, v, depth along forward)."""
    d = np.asarray(X, dtype=np.float64) - np.asarray(c, dtype=np.float64)
    z = float(d @ fwd)
    fx, fy, cx, cy = K
    return cx + fx * float(d @ right) / z, cy + fy * float(d @ -up) / z, z


def marker_frame(mid):
    centre, x, y = (np.array(v, dtype=np.float64) for v in MARKERS[mid])
    z = np.cross(x, y)
    return centre, x, y, z


def marker_corners(mid):
    centre, x, _, z = marker_frame(mid)
    w, h = MARKER_SIZE
    return [centre + sx * w / 2 * x + sz * h / 2 * z for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def marker_transform(mid):
    centre, x, y, z = marker_frame(mid)
    cols = [list(x) + [0.0], list(y) + [0.0], list(z) + [0.0], list(centre) + [1.0]]
    return [float(v) for col in cols for v in col]


def ray_cast(origin, dirs):
    """Distance along each unit ray to the first room plane, plus the plane index. dirs: (N, 3)."""
    best_t = np.full(len(dirs), np.inf)
    best_i = np.full(len(dirs), -1)
    for i, (_, axis, coord, _, _) in enumerate(PLANES):
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (coord - origin[axis]) / dirs[:, axis]
        ok = (t > 1e-9) & (t < best_t)
        best_t[ok], best_i[ok] = t[ok], i
    return best_t, best_i


def pixel_rays(w, h, K, right, up, fwd):
    """Unit world-space rays through every pixel centre of a w x h image, plus the forward component per ray."""
    fx, fy, cx, cy = K
    uu, vv = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
    xr = ((uu - cx) / fx).ravel()
    yd = ((vv - cy) / fy).ravel()  # down
    d = xr[:, None] * right + (-yd)[:, None] * up + fwd
    norm = np.linalg.norm(d, axis=1)
    return d / norm[:, None], 1.0 / norm  # unit ray, cos(angle to forward)


def marker_hit(points, mid):
    """Inside the marker print: a 4x4 black/white code with a black border, deterministic per marker."""
    centre, x, y, z = marker_frame(mid)
    w, h = MARKER_SIZE
    d = points - centre
    a, b, n = d @ x / w + 0.5, d @ z / h + 0.5, d @ y
    inside = (np.abs(n) < 1e-6) & (a >= 0) & (a < 1) & (b >= 0) & (b < 1)
    code = {"M1": 0b1011010011100101, "M2": 0b0110100111010011, "M3": 0b1100011010110001}[mid]
    ia, ib = np.clip((a * 6).astype(int), 0, 5), np.clip((b * 6).astype(int), 0, 5)
    border = (ia == 0) | (ia == 5) | (ib == 0) | (ib == 5)
    bit = (code >> ((ib - 1).clip(0, 3) * 4 + (ia - 1).clip(0, 3))) & 1
    white = ~border & (bit == 1)
    return inside, white


def render_image(c, right, up, fwd, K):
    dirs, _ = pixel_rays(IMG_W, IMG_H, K, right, up, fwd)
    t, idx = ray_cast(np.asarray(c), dirs)
    pts = np.asarray(c) + dirs * t[:, None]
    rgb = np.zeros((len(dirs), 3), dtype=np.float64)
    for i, (_, axis, _, _, color) in enumerate(PLANES):
        sel = idx == i
        rgb[sel] = color
        # 0.5 m checker on every surface, for visual texture
        other = [k for k in range(3) if k != axis]
        chk = (np.floor(pts[sel][:, other[0]] / 0.5) + np.floor(pts[sel][:, other[1]] / 0.5)) % 2
        rgb[sel] *= (0.85 + 0.15 * chk)[:, None]
    for mid in MARKERS:
        inside, white = marker_hit(pts, mid)
        rgb[inside] = 20
        rgb[inside & white] = 245
    return Image.fromarray(rgb.reshape(IMG_H, IMG_W, 3).astype(np.uint8), "RGB")


def depth_K(K):
    sx, sy = DEP_W / IMG_W, DEP_H / IMG_H
    return (K[0] * sx, K[1] * sy, K[2] * sx, K[3] * sy)


def render_depth(c, right, up, fwd, K):
    """z-depth (metres along forward) at every depth pixel centre, and ARKit-style confidence."""
    dirs, cos = pixel_rays(DEP_W, DEP_H, depth_K(K), right, up, fwd)
    t, _ = ray_cast(np.asarray(c), dirs)
    z = (t * cos).astype(np.float32)
    conf = np.where(z < 3.0, 2, np.where(z < 4.0, 1, 0)).astype(np.uint8)  # synthetic rule: range only
    return z.reshape(DEP_H, DEP_W), conf.reshape(DEP_H, DEP_W)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def r6(v):
    return float(f"{v:.6f}")


def build(out_root: Path) -> dict:
    bundle = out_root / "arkit" / BUNDLE_NAME
    (bundle / "keyframes").mkdir(parents=True, exist_ok=True)
    (bundle / "depth").mkdir(parents=True, exist_ok=True)
    files: dict[str, bytes] = {}
    cams, frame_lines, marker_lines, poi_lines, log_rows = [], [], [], [], []
    log_rows.append([f"{T0 - 0.5:.6f}", "session_start", "", "normal", "synthetic fixture; not captured on a device"])

    for i, f in enumerate(FRAMES):
        fid = f"kf_{i:04d}"
        right, up, fwd = basis(*f["ypr"])
        c = np.array(f["c"])
        t = T0 + DT[i]
        img = render_image(c, right, up, fwd, f["K"])
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80, optimize=False)
        files[f"keyframes/{fid}.jpg"] = buf.getvalue()
        z, conf = render_depth(c, right, up, fwd, f["K"])
        files[f"depth/{fid}.f32"] = z.astype("<f4").tobytes()
        files[f"depth/{fid}.conf"] = conf.tobytes()
        rec = {"id": fid, "t": round(t, 6), "image": f"keyframes/{fid}.jpg", "depth": f"depth/{fid}.f32",
               "confidence": f"depth/{fid}.conf", "width": IMG_W, "height": IMG_H, "intrinsics": list(f["K"]),
               "transform": arkit_transform(c, right, up, fwd), "tracking": f["tracking"], "segment": f["segment"]}
        if "reason" in f:
            rec["trackingReason"] = f["reason"]
        frame_lines.append(rec)
        cams.append(dict(id=fid, c=c, right=right, up=up, fwd=fwd, K=f["K"], z=z, t=t))
        if i > 0 and f["tracking"] != FRAMES[i - 1]["tracking"]:
            log_rows.append([f"{t - 0.01:.6f}", "tracking_change", fid, f["tracking"], f.get("reason", "")])
        if i > 0 and f["segment"] != FRAMES[i - 1]["segment"]:
            log_rows.append([f"{t - 0.005:.6f}", "segment_start", fid, f["tracking"], f"segment {f['segment']}"])
        log_rows.append([f"{t:.6f}", "keyframe", fid, f["tracking"], ""])

        for mid in MARKERS:
            centre, _, normal, _ = marker_frame(mid)
            if (c - centre) @ normal <= 0:
                continue
            uvz = [project(X, c, right, up, fwd, f["K"]) for X in marker_corners(mid)]
            if all(zz > 0.1 and 0 <= u < IMG_W and 0 <= v < IMG_H for u, v, zz in uvz):
                marker_lines.append({"markerId": mid, "frameId": fid, "t": round(t, 6), "size": list(MARKER_SIZE),
                                     "worldFromMarker": marker_transform(mid)})
                log_rows.append([f"{t:.6f}", "marker", fid, f["tracking"], mid])

    # Drop POI: depth ray-hit at the image centre, stored in that keyframe's ARKit camera coordinates.
    expected_pois = []
    for p in POIS:
        cam = cams[p["keyframe"]]
        fx, fy, cx, cy = cam["K"]
        u, v = IMG_W / 2, IMG_H / 2
        ray = ((u - cx) / fx) * cam["right"] + (-(v - cy) / fy) * cam["up"] + cam["fwd"]
        t_hit, _ = ray_cast(cam["c"], (ray / np.linalg.norm(ray))[None, :])
        world = cam["c"] + ray / np.linalg.norm(ray) * t_hit[0]
        d = world - cam["c"]
        offset = [float(d @ cam["right"]), float(d @ cam["up"]), float(d @ -cam["fwd"])]  # ARKit camera axes
        poi_lines.append({"id": p["id"], "label": p["label"], "keyframeId": cam["id"],
                          "offsetCam": [r6(v) for v in offset], "t": round(cam["t"] + 0.2, 6), "category": p["category"]})
        expected_pois.append({"id": p["id"], "keyframeId": cam["id"], "world": [float(v) for v in world]})
        log_rows.append([f"{cam['t'] + 0.2:.6f}", "poi", cam["id"], "normal", p["id"]])
    log_rows.append([f"{T0 + DT[-1] + 0.5:.6f}", "session_end", "", "normal", ""])

    files["frames.jsonl"] = "".join(json.dumps(r) + "\n" for r in frame_lines).encode()
    files["markers.jsonl"] = "".join(json.dumps(r) + "\n" for r in marker_lines).encode()
    files["pois.jsonl"] = "".join(json.dumps(r) + "\n" for r in poi_lines).encode()
    files["mesh.ply"] = room_mesh_ply()
    s = io.StringIO()
    wr = csv.writer(s, lineterminator="\n")
    wr.writerow(["t", "event", "frameId", "tracking", "detail"])
    wr.writerows(sorted(log_rows, key=lambda r: float(r[0])))
    files["capture_log.csv"] = s.getvalue().encode()

    for rel, data in files.items():
        (bundle / rel).write_bytes(data)
    manifest = {
        "format": "namma-capture-bundle", "version": 1, "synthetic": True, "venue": "synthetic-room",
        "zone": "zone-1", "createdAt": "2026-11-29T00:00:00Z",
        "device": {"model": "synthetic (shared/fixtures/arkit/generate.py)", "os": "n/a", "app": "n/a"},
        "image": {"width": IMG_W, "height": IMG_H, "orientation": "landscape-native"},
        "depth": {"width": DEP_W, "height": DEP_H, "format": "f32le-metres", "confidenceFormat": "u8-arkit"},
        "counts": {"keyframes": len(frame_lines), "markerObservations": len(marker_lines), "pois": len(poi_lines),
                   "segments": len({r["segment"] for r in frame_lines})},
        "files": [{"path": rel, "bytes": len(data), "sha256": sha256(data)} for rel, data in sorted(files.items())],
        "omitted": [
            {"path": "worldmap.arworldmap", "reason": "device-only: an ARWorldMap can only be serialised by ARKit on a device"},
            {"path": "video.mov", "reason": "device-only: raw HEVC video is recorded by AVAssetWriter on the device"},
        ],
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    expected = reprojection_expected(cams, marker_lines, expected_pois)
    rp = out_root / "reprojection"
    rp.mkdir(parents=True, exist_ok=True)
    (rp / "expected.json").write_text(json.dumps(expected, indent=1) + "\n")
    return {"bundle": bundle, "expected": rp / "expected.json", "frames": frame_lines, "markers": marker_lines}


def reprojection_expected(cams, marker_lines, expected_pois) -> dict:
    """Expected pixel positions, computed with the dot-product projection above."""
    markers = []
    for m in marker_lines:
        cam = next(c for c in cams if c["id"] == m["frameId"])
        corners = marker_corners(m["markerId"])
        px = [list(project(X, cam["c"], cam["right"], cam["up"], cam["fwd"], cam["K"])[:2]) for X in corners]
        markers.append({"markerId": m["markerId"], "frameId": m["frameId"],
                        "cornersWorld": [[float(v) for v in X] for X in corners],
                        "cornersPx": [[float(u), float(v)] for u, v in px]})
    lidar = []
    for cam in cams:
        for j in range(LIDAR_STRIDE // 2, DEP_H, LIDAR_STRIDE):
            for i in range(LIDAR_STRIDE // 2, DEP_W, LIDAR_STRIDE):
                fx, fy, cx, cy = depth_K(cam["K"])
                z = float(cam["z"][j, i])
                # world point of the depth pixel centre, from the float32 value exactly as stored
                X = cam["c"] + z * (((i + 0.5 - cx) / fx) * cam["right"] - ((j + 0.5 - cy) / fy) * cam["up"] + cam["fwd"])
                obs = []
                for other in cams:
                    u, v, zz = project(X, other["c"], other["right"], other["up"], other["fwd"], other["K"])
                    if zz > 0.1 and 0 <= u < IMG_W and 0 <= v < IMG_H:
                        obs.append({"frameId": other["id"], "px": [float(u), float(v)]})
                lidar.append({"frameId": cam["id"], "depthPixel": [i, j], "world": [float(v) for v in X], "observations": obs})
    return {
        "description": "SYNTHETIC known-answer data for the ARKit -> COLMAP reprojection test (Architecture 5.1). "
                       "Generated by shared/fixtures/arkit/generate.py without the namma pipeline.",
        "bundle": f"arkit/{BUNDLE_NAME}", "thresholdPx": 1.0,
        "conventions": {"pixelOrigin": "corner (pixel centre at i+0.5, j+0.5)", "depth": "z-depth metres, float32",
                        "depthIntrinsics": "image intrinsics x (256/1920, 192/1440)",
                        "markerCorners": "TL, TR, BR, BL = marker (-w/2,0,-h/2), (+w/2,0,-h/2), (+w/2,0,+h/2), (-w/2,0,+h/2)"},
        "markers": markers, "lidar": lidar, "pois": expected_pois,
    }


def room_mesh_ply() -> bytes:
    """mesh.ply stand-in: the room box as an ASCII triangle mesh in ARKit world (hints only, like ARMeshAnchor)."""
    v = [(x, y, z) for x in (X0, X1) for y in (FLOOR_Y, CEIL_Y) for z in (Z0, Z1)]
    quads = [(0, 2, 6, 4), (1, 5, 7, 3), (0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6)]
    tris = [t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))]
    lines = ["ply", "format ascii 1.0", "comment SYNTHETIC room box, shared/fixtures/arkit/generate.py",
             f"element vertex {len(v)}", "property float x", "property float y", "property float z",
             f"element face {len(tris)}", "property list uchar int vertex_indices", "end_header"]
    lines += [f"{x:.3f} {y:.3f} {z:.3f}" for x, y, z in v] + [f"3 {a} {b} {c}" for a, b, c in tris]
    return ("\n".join(lines) + "\n").encode()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=FIXTURES, help="fixtures root (default: shared/fixtures)")
    args = ap.parse_args()
    res = build(args.out)
    seen = {}
    for m in res["markers"]:
        seen.setdefault(m["frameId"], []).append(m["markerId"])
    print(f"bundle {res['bundle']}")
    for f in res["frames"]:
        print(f"  {f['id']} tracking={f['tracking']:<7} segment={f['segment']} markers={seen.get(f['id'], [])}")
    print(f"expected {res['expected']}")


if __name__ == "__main__":
    main()
