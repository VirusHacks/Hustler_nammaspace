#!/usr/bin/env python3
"""M2 diagnostic-export analyser (Mac side). Standard library only.

Reads one folder exported by the NammaCapture diagnostic app (format "namma-diagnostic-export"; NOT a capture
bundle) and prints the measurements that docs/milestones/M2.md and capture-ios/SPIKES.md ask for:

  timing        frame count, duration, average / median / p5 FPS, interval distribution, gaps, non-monotonic stamps
  streams       RGB / depth / confidence sizes and availability, read from the same ARFrame record
  resources     thermal transitions, memory start / max / growth, battery, queue depth, processing latency
  camera        exposure / focus / white-balance before and after the lock request, and 60 s later
  markers       reprojection: Vision-detected vs predicted corners (CameraModel) and ARKit projectPoint vs CameraModel
  conventions   CAP-P1 (red corner at contract TL), CAP-P2 (normal / +x direction), CAP-P3 (depth-plane residual)
  drift         first vs last marker-observation cluster: translation (m) and rotation (deg), vs within-cluster noise
  tracking      tracking transitions, interruptions, discontinuities (limited -> normal, pose jump > 0.10 m)
  mesh          add / update / remove counts, anchor ids, local -> world vertex check
  video         video-stats.json and, if ffprobe is installed, codec / size / duration / frame count / PTS order

Usage:
  python3 scripts/dev/m2_analyze.py <export-folder> [--json out.json]
  python3 scripts/dev/m2_analyze.py --selftest     # SYNTHETIC check of the analyser itself, not a measurement

The analyser never invents values: anything missing from the export is reported as "absent".
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile


# ---------------------------------------------------------------- helpers

def pct(values, p):
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def summary(values):
    if not values:
        return {"count": 0}
    return {"count": len(values), "mean": sum(values) / len(values), "median": pct(values, 50), "p5": pct(values, 5),
            "p95": pct(values, 95), "min": min(values), "max": max(values)}


def jsonl(folder, name):
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load(folder, name):
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def rotation(cm):
    """3x3 rotation (row-major list of rows) from a 16-number column-major matrix."""
    c0, c1, c2 = cm[0:3], cm[4:7], cm[8:11]
    return [[c0[0], c1[0], c2[0]], [c0[1], c1[1], c2[1]], [c0[2], c1[2], c2[2]]]


def rot_angle_deg(a, b):
    ra, rb = rotation(a), rotation(b)
    # trace(Ra^T Rb)
    tr = sum(ra[k][i] * rb[k][i] for i in range(3) for k in range(3))
    return math.degrees(math.acos(max(-1.0, min(1.0, (tr - 1) / 2))))


def dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def thermal_name(v):
    return v if isinstance(v, str) else {0: "nominal", 1: "fair", 2: "serious", 3: "critical"}.get(v, "unknown")


# ---------------------------------------------------------------- sections

def manifest_check(folder):
    m = load(folder, "manifest.json")
    if m is None:
        return {"status": "absent"}
    problems = []
    if m.get("format") != "namma-diagnostic-export":
        problems.append("format is not namma-diagnostic-export")
    for f in m.get("files", []):
        p = os.path.join(folder, f["path"])
        if not os.path.exists(p):
            problems.append(f"missing {f['path']}")
            continue
        with open(p, "rb") as fh:
            data = fh.read()
        if len(data) != f["bytes"] or hashlib.sha256(data).hexdigest() != f["sha256"]:
            problems.append(f"size/hash mismatch {f['path']}")
    return {"experiment": m.get("experiment"), "createdAt": m.get("createdAt"), "files": len(m.get("files", [])),
            "notes": m.get("notes", []), "problems": problems,
            "device": {k: (m.get("device") or {}).get(k) for k in ("deviceModel", "systemVersion", "isSimulator")}}


def timing(frames):
    if not frames:
        return {"status": "absent"}
    ts = [f["t"] for f in frames]
    non_mono = sum(1 for a, b in zip(ts, ts[1:]) if b <= a)
    iv = [(b - a) * 1000 for a, b in zip(ts, ts[1:]) if b > a]
    med = pct(iv, 50)
    gaps = [d for d in iv if med and d > 1.5 * med]
    missed = sum(max(0, round(d / med) - 1) for d in gaps) if med else 0
    dur = ts[-1] - ts[0]
    rates = [1000 / d for d in iv]
    seqs = [f["seq"] for f in frames]
    return {"frames": len(frames), "durationSeconds": dur, "averageFPS": (len(ts) - 1) / dur if dur > 0 else None,
            "medianFPS": pct(rates, 50), "p5FPS": pct(rates, 5), "intervalMs": summary(iv), "gaps": len(gaps),
            "estimatedMissedFrames": missed, "nonMonotonic": non_mono,
            "seqContiguous": seqs == list(range(seqs[0], seqs[0] + len(seqs)))}


def streams(frames):
    if not frames:
        return {"status": "absent"}
    sizes = {}
    for f in frames:
        key = f"{f['imageWidth']}x{f['imageHeight']} depth {f.get('depthWidth')}x{f.get('depthHeight')} conf {f.get('confidenceWidth')}x{f.get('confidenceHeight')}"
        sizes[key] = sizes.get(key, 0) + 1
    n = len(frames)
    mismatch = sum(1 for f in frames if f.get("depthAvailable") and f.get("confidenceAvailable")
                   and (f.get("depthWidth"), f.get("depthHeight")) != (f.get("confidenceWidth"), f.get("confidenceHeight")))
    intr = [f["intrinsics"] for f in frames]
    return {"sizes": sizes, "depthAvailableFraction": sum(1 for f in frames if f.get("depthAvailable")) / n,
            "confidenceAvailableFraction": sum(1 for f in frames if f.get("confidenceAvailable")) / n,
            "depthConfidenceSizeMismatches": mismatch,
            "intrinsicsRange": {k: [min(i[j] for i in intr), max(i[j] for i in intr)] for j, k in enumerate(("fx", "fy", "cx", "cy"))},
            "transformsAffine": all(len(f["transform"]) == 16 and f["transform"][3] == 0 and f["transform"][7] == 0
                                    and f["transform"][11] == 0 and f["transform"][15] == 1 for f in frames)}


def samples_check(folder):
    recs = jsonl(folder, "samples.jsonl")
    if not recs:
        return {"status": "absent"}
    bad_conf = bad_depth = checked = 0
    depth_vals = []
    for r in recs:
        name = f"{r['seq']:07d}"
        dp, cp = os.path.join(folder, "samples", name + ".depth.f32"), os.path.join(folder, "samples", name + ".conf.u8")
        if os.path.exists(dp) and r.get("depthWidth"):
            raw = open(dp, "rb").read()
            if len(raw) != 4 * r["depthWidth"] * r["depthHeight"]:
                bad_depth += 1
            else:
                import struct
                vals = struct.unpack(f"<{len(raw) // 4}f", raw)
                depth_vals.extend(v for v in vals[:: max(1, len(vals) // 200)] if v > 0)
            checked += 1
        if os.path.exists(cp):
            raw = open(cp, "rb").read()
            if any(b > 2 for b in raw):
                bad_conf += 1
    return {"samples": len(recs), "depthFilesChecked": checked, "depthSizeMismatches": bad_depth,
            "confidenceFilesWithValuesAbove2": bad_conf, "depthMetresSample": summary(depth_vals)}


def resources(folder):
    m = jsonl(folder, "metrics.jsonl")
    if not m:
        return {"status": "absent"}
    thermal, prev = [], None
    for s in m:
        name = thermal_name(s["thermal"])
        if name != prev:
            thermal.append({"t": s["t"], "thermal": name})
            prev = name
    mem = [s["memoryFootprintMB"] for s in m]
    bat = [s["batteryLevel"] for s in m if s.get("batteryLevel") is not None]
    lat = [s["processingLatencyMs"] for s in m if s.get("processingLatencyMs") is not None]
    first_min = [s["memoryFootprintMB"] for s in m if s["t"] <= 60]
    last_min = [s["memoryFootprintMB"] for s in m if s["t"] >= m[-1]["t"] - 60]
    return {"samples": len(m), "intervalSeconds": pct([b["t"] - a["t"] for a, b in zip(m, m[1:])], 50),
            "elapsedSeconds": m[-1]["t"], "thermalTransitions": thermal,
            "memoryMB": {"first": mem[0], "max": max(mem), "last": mem[-1],
                         "growthFirstToLastMinuteMedian": (pct(last_min, 50) - pct(first_min, 50)) if first_min and last_min else None},
            "battery": {"first": bat[0], "last": bat[-1]} if bat else "absent",
            "queueDepthMax": max(s["queueDepth"] for s in m), "droppedSamples": m[-1]["droppedSamples"],
            "processingLatencyMs": summary(lat), "meshUpdatesTotal": m[-1]["meshUpdatesTotal"]}


def reprojection(pairs):
    errs = [dist(o, p) for o, p in pairs]
    du = sum(o[0] - p[0] for o, p in pairs) / len(pairs) if pairs else None
    dv = sum(o[1] - p[1] for o, p in pairs) / len(pairs) if pairs else None
    hist_edges = [0.5, 1, 2, 4, 8, 16]
    hist = [0] * (len(hist_edges) + 1)
    for e in errs:
        hist[next((i for i, edge in enumerate(hist_edges) if e <= edge), len(hist_edges))] += 1
    return {"observations": len(errs), "errorsPx": summary(errs), "meanSignedOffsetPx": [du, dv],
            "histogramUpperEdgesPx": hist_edges + ["inf"], "histogram": hist}


def markers(folder, frames_by_seq):
    obs = jsonl(folder, "markers.jsonl")
    checks = jsonl(folder, "marker-checks.jsonl")
    if not obs:
        return {"status": "absent (no marker observations)"}
    detected, arkit = [], []
    tracking_during = {}
    for o in obs:
        pred = o.get("predictedCornersPx")
        if pred and o.get("detectedCornersPx"):
            detected += list(zip(o["detectedCornersPx"], pred))
        if pred and o.get("arkitProjectedCornersPx"):
            arkit += list(zip(o["arkitProjectedCornersPx"], pred))
        fr = frames_by_seq.get(o["frameSeq"])
        if fr:
            tracking_during[fr["tracking"]] = tracking_during.get(fr["tracking"], 0) + 1
    out = {"observations": len(obs), "declaredSizeMetres": obs[0]["declaredSize"],
           "estimatedScaleFactor": summary([o["estimatedScaleFactor"] for o in obs if o.get("estimatedScaleFactor")]),
           "trackingDuringObservations": tracking_during,
           "reprojectionDetectedVsPredicted": reprojection(detected),
           "arkitProjectPointVsCameraModel": reprojection(arkit)}
    if checks:
        n = len(checks)
        tl = sum(1 for c in checks if c["check"]["redAtContractTL"])
        other = sum(1 for c in checks if c["check"]["redElsewhere"] > 0)
        normal = sum(1 for c in checks if c["check"]["normalFacesCamera"])
        right = sum(1 for c in checks if c["check"]["imageRightMatchesPlusX"])
        planes = [c["depthPlane"] for c in checks if c.get("depthPlane")]
        out["CAP-P1"] = {"checks": n, "redAtContractTL": tl, "redAtAnotherCorner": other,
                         "evidence": "supports provisional order" if n and tl / n > 0.9 and other == 0 else "inconclusive or contradicts: inspect samples"}
        out["CAP-P2"] = {"checks": n, "normalFacesCamera": normal, "plusXIsImageRight": right,
                         "note": "+x image-right is expected only when the phone is held roughly upright relative to the print"}
        out["CAP-P3"] = {"framesWithDepthPlane": len(planes),
                         "planeResidualMedianM": summary([p["median"] for p in planes if p.get("median") is not None]),
                         "planeResidualP95M": summary([p["p95"] for p in planes if p.get("p95") is not None])}
    return out


def drift(folder, gap_seconds=5.0):
    obs = jsonl(folder, "markers.jsonl")
    if not obs:
        return {"status": "absent"}
    obs = [o for o in obs if o.get("isTracked")]
    clusters, cur = [], []
    for o in obs:
        if cur and o["t"] - cur[-1]["t"] > gap_seconds:
            clusters.append(cur)
            cur = []
        cur.append(o)
    if cur:
        clusters.append(cur)
    if len(clusters) < 2:
        return {"status": "needs at least two separated marker-observation clusters (start and return)", "clusters": len(clusters)}

    def centre(c):
        return [pct([o["worldFromMarker"][12 + k] for o in c], 50) for k in range(3)]

    def spread(c):
        m = centre(c)
        return pct([dist([o["worldFromMarker"][12 + k] for k in range(3)], m) for o in c], 95)

    a, b = clusters[0], clusters[-1]
    ref_a = min(a, key=lambda o: dist([o["worldFromMarker"][12 + k] for k in range(3)], centre(a)))
    ref_b = min(b, key=lambda o: dist([o["worldFromMarker"][12 + k] for k in range(3)], centre(b)))
    return {"clusters": [{"start": c[0]["t"], "end": c[-1]["t"], "observations": len(c), "noiseP95M": spread(c)} for c in clusters],
            "translationDriftM": dist(centre(a), centre(b)),
            "rotationDriftDeg": rot_angle_deg(ref_a["worldFromMarker"], ref_b["worldFromMarker"]),
            "secondsBetween": b[0]["t"] - a[-1]["t"],
            "interpretation": "drift is meaningful only where it clearly exceeds both clusters' noiseP95M"}


def tracking(folder):
    tr = load(folder, "tracking-transitions.json")
    disc = load(folder, "discontinuities.json")
    return {"transitions": tr if tr is not None else "absent", "discontinuities": disc if disc is not None else "absent"}


def mesh(folder):
    m = jsonl(folder, "mesh.jsonl")
    if not m:
        return {"status": "absent"}
    kinds = {}
    for e in m:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    worst = 0.0
    for e in m:  # firstVertexWorld must equal transform * firstVertexLocal (local -> world with the same update)
        if e.get("firstVertexLocal") and e.get("firstVertexWorld"):
            t, p = e["transform"], e["firstVertexLocal"]
            w = [t[0 + r] * p[0] + t[4 + r] * p[1] + t[8 + r] * p[2] + t[12 + r] for r in range(3)]
            worst = max(worst, dist(w, e["firstVertexWorld"]))
    return {"events": kinds, "anchors": len({e["id"] for e in m}), "vertexFormats": sorted({e["vertexFormat"] for e in m}),
            "localToWorldMaxErrorM": worst}


def video(folder):
    stats = load(folder, "video-stats.json")
    path = os.path.join(folder, "video.mov")
    if stats is None and not os.path.exists(path):
        return {"status": "absent"}
    out = {"stats": stats}
    if os.path.exists(path) and shutil.which("ffprobe"):
        probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                                "stream=codec_name,width,height,nb_read_frames,duration,r_frame_rate:stream_side_data=rotation",
                                "-of", "json", path], capture_output=True, text=True)
        out["ffprobe"] = json.loads(probe.stdout) if probe.returncode == 0 else {"error": probe.stderr.strip()}
        pts = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                              "-of", "csv=p=0", path], capture_output=True, text=True)
        times = sorted(float(x) for x in pts.stdout.split() if x and x != "N/A")
        out["ptsCount"] = len(times)
        out["ptsDuplicates"] = len(times) - len(set(times))
    elif os.path.exists(path):
        out["ffprobe"] = "not installed: run `ffprobe` on another machine or install FFmpeg with owner approval"
    return out


def camera(folder):
    return {"lock": load(folder, "camera-control.json") or "absent", "after60s": load(folder, "camera-control-60s.json") or "absent"}


def analyse(folder):
    frames = jsonl(folder, "frames.jsonl") or []
    return {"folder": os.path.abspath(folder), "kind": "namma-diagnostic-export (not a capture bundle)",
            "manifest": manifest_check(folder), "config": load(folder, "config.json"), "summary": load(folder, "summary.json"),
            "timing": timing(frames), "streams": streams(frames), "samples": samples_check(folder),
            "resources": resources(folder), "camera": camera(folder),
            "markers": markers(folder, {f["seq"]: f for f in frames}), "drift": drift(folder),
            "tracking": tracking(folder), "mesh": mesh(folder), "video": video(folder)}


# ---------------------------------------------------------------- synthetic self-test (NOT a measurement)

def selftest():
    import struct
    d = tempfile.mkdtemp(prefix="m2-selftest-")
    os.makedirs(os.path.join(d, "samples"))

    def eye(x=0.0, y=0.0, z=0.0):
        return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1]

    frames = []
    t = 100.0
    for i in range(1, 601):
        t += 1 / 60 if i != 300 else 3 / 60  # one gap of 2 missed frames
        frames.append({"seq": i, "t": t, "transform": eye(), "intrinsics": [1400, 1400, 960, 720], "imageWidth": 1920,
                       "imageHeight": 1440, "depthWidth": 256, "depthHeight": 192, "confidenceWidth": 256, "confidenceHeight": 192,
                       "depthAvailable": True, "confidenceAvailable": True, "tracking": "normal"})
    with open(os.path.join(d, "frames.jsonl"), "w") as f:
        f.writelines(json.dumps(x) + "\n" for x in frames)
    with open(os.path.join(d, "samples.jsonl"), "w") as f:
        f.write(json.dumps(frames[29]) + "\n")
    with open(os.path.join(d, "samples", "0000030.depth.f32"), "wb") as f:
        f.write(struct.pack("<" + "f" * (256 * 192), *([1.5] * (256 * 192))))
    with open(os.path.join(d, "samples", "0000030.conf.u8"), "wb") as f:
        f.write(bytes([2] * (256 * 192)))
    # Marker seen at t=100..101 and again at t=200..201, 0.05 m away and rotated 2 degrees about y.
    c, s = math.cos(math.radians(2)), math.sin(math.radians(2))
    rot = [c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0]
    obs = []
    for k in range(10):
        obs.append({"markerId": "namma-marker-A", "frameSeq": k + 1, "t": 100 + k * 0.1, "declaredSize": [0.15, 0.15],
                    "worldFromMarker": eye(0, 0, -1), "isTracked": True,
                    "predictedCornersPx": [[10, 10], [20, 10], [20, 20], [10, 20]], "arkitProjectedCornersPx": [[10, 10], [20, 10], [20, 20], [10, 20]],
                    "detectedCornersPx": [[11, 10], [21, 10], [21, 20], [11, 20]]})
        obs.append({"markerId": "namma-marker-A", "frameSeq": 500 + k, "t": 200 + k * 0.1, "declaredSize": [0.15, 0.15],
                    "worldFromMarker": rot + [0.05, 0, -1, 1], "isTracked": True})
    with open(os.path.join(d, "markers.jsonl"), "w") as f:
        f.writelines(json.dumps(x) + "\n" for x in obs)
    r = analyse(d)
    shutil.rmtree(d)
    tm, mk, dr = r["timing"], r["markers"], r["drift"]
    checks = [
        ("frames", tm["frames"] == 600), ("one gap", tm["gaps"] == 1), ("2 missed", tm["estimatedMissedFrames"] == 2),
        ("median fps 60", abs(tm["medianFPS"] - 60) < 1e-6), ("monotonic", tm["nonMonotonic"] == 0),
        ("depth size ok", r["samples"]["depthSizeMismatches"] == 0), ("conf ok", r["samples"]["confidenceFilesWithValuesAbove2"] == 0),
        ("reprojection 1 px", abs(mk["reprojectionDetectedVsPredicted"]["errorsPx"]["median"] - 1) < 1e-9),
        ("signed offset +1 u", abs(mk["reprojectionDetectedVsPredicted"]["meanSignedOffsetPx"][0] - 1) < 1e-9),
        ("arkit vs model 0", mk["arkitProjectPointVsCameraModel"]["errorsPx"]["max"] == 0),
        ("drift 0.05 m", abs(dr["translationDriftM"] - 0.05) < 1e-9), ("drift 2 deg", abs(dr["rotationDriftDeg"] - 2) < 1e-6),
    ]
    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + name)
    print("SYNTHETIC self-test of the analyser only; these are not device measurements.")
    return all(ok for _, ok in checks)


def main(argv):
    if argv[1:2] == ["--selftest"]:
        return 0 if selftest() else 1
    if len(argv) < 2:
        print(__doc__)
        return 2
    report = analyse(argv[1])
    text = json.dumps(report, indent=2, default=str)
    if "--json" in argv:
        with open(argv[argv.index("--json") + 1], "w", encoding="utf-8") as f:
            f.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
