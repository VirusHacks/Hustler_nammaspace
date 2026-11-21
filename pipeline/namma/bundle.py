"""Capture zone bundle: structural validation (M0) and ingestion with capture QA (M4, Architecture 6.2 `bundle.py`).

`validate_bundle` (M0, unchanged) checks that a bundle is complete and self-consistent: manifest schema, every
listed file present with the right size and sha256, no unlisted files, per-line contracts for frames.jsonl /
markers.jsonl / pois.jsonl, counts, increasing timestamps, image and depth dimensions, and cross-references.

`load_bundle` (M4) builds on it and classifies everything it finds:
  error    malformed: the bundle cannot be reconstructed (structure, checksums, non-rigid poses, bad intrinsics,
           unreadable log, impossible POI offsets). Reconstruction refuses it with the list of problems.
  warning  quality: reconstruction can run but the result may be worse (QA gates below, excluded keyframes,
           missing depth, POIs on excluded keyframes).
  omitted  optional artefacts the bundle declares absent (manifest `omitted`), e.g. the world map or video.
  info     synthetic input and other facts the report should show.
Nothing missing is ever fabricated: a keyframe without depth simply has no depth.

Capture QA gates (D-CAP CAP-9, M4) are recomputed here from the bundle's own data and every limit is
PROVISIONAL (P): the phone-side values from M3-A where one exists, pending M2-B measurements. The app's own
end-of-zone gates (`qa_gate` rows) and operator overrides (`qa_override`) are carried into the report unchanged.
"""

import csv
import hashlib
import io
import json
import math
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from namma.cli import COMMANDS
from namma.contracts import Problem, validate
from namma.conventions import HIGH_CONFIDENCE, matrix_from_column_major, rigid_problems
from namma.frames import Keyframe, bundle_keyframes

REQUIRED_FILES = ("frames.jsonl", "markers.jsonl", "pois.jsonl", "capture_log.csv")
CAPTURE_LOG_HEADER = ["t", "event", "frameId", "tracking", "detail"]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_jsonl(path: Path) -> list:
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def _jsonl(bundle: Path, name: str, contract: str, problems: list[Problem]) -> list[dict]:
    path = bundle / name
    if not path.exists():
        return []
    out = []
    for n, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as e:
            problems.append(Problem(f"{name}:{n}", f"not valid JSON: {e.msg}"))
            continue
        problems += [Problem(f"{name}:{n}:{p.path}", p.message) for p in validate(contract, rec)]
        out.append(rec)
    return out


def validate_bundle(bundle: Path, verify_checksums: bool = True) -> list[Problem]:
    from PIL import Image

    bundle = Path(bundle)
    mpath = bundle / "manifest.json"
    if not mpath.exists():
        return [Problem("manifest.json", "not found")]
    try:
        manifest = json.loads(mpath.read_text())
    except json.JSONDecodeError as e:
        return [Problem("manifest.json", f"not valid JSON: {e.msg}")]
    problems = [Problem(f"manifest:{p.path}", p.message) for p in validate("bundle-manifest", manifest)]
    if problems:
        return problems

    listed = {f["path"]: f for f in manifest["files"]}
    on_disk = {p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_file() and p.name != ".DS_Store"}
    on_disk.discard("manifest.json")
    for rel in sorted(set(listed) - on_disk):
        problems.append(Problem(rel, "listed in manifest.json but missing"))
    for rel in sorted(on_disk - set(listed)):
        problems.append(Problem(rel, "present but not listed in manifest.json"))
    for rel in sorted(set(listed) & on_disk):
        entry, path = listed[rel], bundle / rel
        if path.stat().st_size != entry["bytes"]:
            problems.append(Problem(rel, f"size {path.stat().st_size} != manifest {entry['bytes']}"))
        elif verify_checksums and sha256_file(path) != entry["sha256"]:
            problems.append(Problem(rel, "sha256 does not match manifest.json"))
    for rel in REQUIRED_FILES:
        if rel not in listed:
            problems.append(Problem(rel, "required bundle file missing from manifest.json"))
    omitted = {o["path"] for o in manifest.get("omitted", [])}
    for rel in sorted(omitted & set(listed)):
        problems.append(Problem(rel, "both listed and marked omitted"))

    frames = _jsonl(bundle, "frames.jsonl", "frame", problems)
    markers = _jsonl(bundle, "markers.jsonl", "marker-observation", problems)
    pois = _jsonl(bundle, "pois.jsonl", "capture-poi", problems)
    counts = manifest["counts"]
    for key, recs in (("keyframes", frames), ("markerObservations", markers), ("pois", pois)):
        if counts[key] != len(recs):
            problems.append(Problem(f"manifest:counts.{key}", f"{counts[key]} != {len(recs)} records"))
    if "segments" in counts and frames and counts["segments"] != len({f["segment"] for f in frames}):
        problems.append(Problem("manifest:counts.segments", "does not match frames.jsonl"))

    ids = [f["id"] for f in frames]
    if len(set(ids)) != len(ids):
        problems.append(Problem("frames.jsonl", "duplicate keyframe id"))
    for a, b in zip(frames, frames[1:]):
        if not b["t"] > a["t"]:
            problems.append(Problem(f"frames.jsonl:{b['id']}.t", "timestamps must strictly increase"))
        if b["segment"] < a["segment"]:
            problems.append(Problem(f"frames.jsonl:{b['id']}.segment", "segments must not decrease"))
    img, dep = manifest["image"], manifest["depth"]
    for f in frames:
        fid = f["id"]
        if (f["width"], f["height"]) != (img["width"], img["height"]):
            problems.append(Problem(f"frames.jsonl:{fid}", "frame size differs from manifest image size"))
        for key in ("image", "depth", "confidence"):
            if key in f and f[key] not in listed:
                problems.append(Problem(f"frames.jsonl:{fid}.{key}", f"{f[key]} not in the bundle"))
        ip = bundle / f["image"]
        if f["image"] in listed and ip.exists():
            with Image.open(ip) as im:
                if im.size != (f["width"], f["height"]):
                    problems.append(Problem(f"frames.jsonl:{fid}.image", f"image is {im.size}, record says "
                                                                         f"{(f['width'], f['height'])}"))
        n = dep["width"] * dep["height"]
        for key, size in (("depth", 4 * n), ("confidence", n)):
            if key in f and (bundle / f[key]).exists() and (bundle / f[key]).stat().st_size != size:
                problems.append(Problem(f"frames.jsonl:{fid}.{key}", f"expected {size} bytes for "
                                                                     f"{dep['width']}x{dep['height']}"))
            elif key == "confidence" and key in f and (bundle / f[key]).exists():
                if max((bundle / f[key]).read_bytes(), default=0) > 2:  # D-CAP: ARConfidenceLevel 0, 1, 2 only
                    problems.append(Problem(f"frames.jsonl:{fid}.confidence", "confidence values must be 0, 1 or 2"))
    known = set(ids)
    for i, m in enumerate(markers, start=1):
        if m["frameId"] not in known:
            problems.append(Problem(f"markers.jsonl:{i}.frameId", f"unknown keyframe {m['frameId']}"))
    seen = set()
    for i, p in enumerate(pois, start=1):
        if p["keyframeId"] not in known:
            problems.append(Problem(f"pois.jsonl:{i}.keyframeId", f"unknown keyframe {p['keyframeId']}"))
        if p["id"] in seen:
            problems.append(Problem(f"pois.jsonl:{i}.id", f"duplicate POI id {p['id']!r}"))
        seen.add(p["id"])
    log = bundle / "capture_log.csv"
    if log.exists():
        header = log.read_text().splitlines()[:1]
        if [h.strip() for h in (header[0].split(",") if header else [])] != CAPTURE_LOG_HEADER:
            problems.append(Problem("capture_log.csv", f"header must be {','.join(CAPTURE_LOG_HEADER)}"))
    return problems


def load_frames(bundle: Path) -> list[dict]:
    return read_jsonl(Path(bundle) / "frames.jsonl")


def _args(p):
    p.add_argument("bundle", type=Path, help="zone bundle folder (manifest.json, frames.jsonl, ...)")
    p.add_argument("--no-checksums", action="store_true", help="skip sha256 (sizes are still checked)")


def _run(args) -> int:
    problems = validate_bundle(args.bundle, verify_checksums=not args.no_checksums)
    for p in problems:
        print(f"!! {p}")
    manifest = json.loads((args.bundle / "manifest.json").read_text()) if (args.bundle / "manifest.json").exists() else {}
    tag = " (SYNTHETIC fixture)" if manifest.get("synthetic") else ""
    print(f"{args.bundle}{tag}: {'OK' if not problems else f'{len(problems)} problem(s)'}")
    return 1 if problems else 0


COMMANDS.append(("bundle-check", _args, _run))


# --- M4: ingestion, classification, capture QA, keyframe selection ------------------------------------------------

OPTIONAL_FILES = ("mesh.ply", "worldmap.arworldmap", "video.mov")
# Capture QA limits (all PROVISIONAL, P). Same values as the M3-A phone gates where the phone has one.
QA_LIMITS = {
    "trackingNormal": 0.90,        # share of session time with normal tracking (M3-A: trackingNormal >= 0.9, P)
    "depthAvailability": 0.90,     # share of keyframes with readable depth + confidence (M3-A: >= 0.9, P)
    "highConfidence": 0.50,        # mean share of high-confidence depth pixels per keyframe (M3-A: >= 0.5, P)
    "maxKeyframeGapS": 5.0,        # longest gap between keyframes of one segment (new, P)
    "markerObservations": 1,       # at least one marker observation (M3-A: >= 1, P)
    "markerRevisitS": 30.0,        # a marker seen again this long after its first sighting counts as a revisit (P)
}
SEGMENT_POLICIES = ("reference", "all")  # bundle-ingest (M4). M6 segment registration: `namma venue-ingest`


@dataclass(frozen=True)
class Finding:
    severity: str   # error | warning | omitted | info
    code: str
    path: str
    message: str

    def __str__(self) -> str:
        return f"[{self.severity}] {self.path}: {self.message}"


@dataclass
class Bundle:
    root: Path
    manifest: dict
    keyframes: list[Keyframe]
    markers: list[dict]
    pois: list[dict]
    log: list[dict]
    findings: list[Finding]
    qa: dict = field(default_factory=dict)
    provenance: dict = field(default_factory=dict)

    @property
    def synthetic(self) -> bool:
        return bool(self.manifest.get("synthetic"))

    def by(self, severity: str) -> list[Finding]:
        return [f for f in self.findings if f.severity == severity]

    @property
    def errors(self) -> list[Finding]:
        return self.by("error")

    @property
    def depth_size(self) -> tuple[int, int]:
        d = self.manifest["depth"]
        return int(d["width"]), int(d["height"])

    def keyframe(self, kid: str) -> Keyframe | None:
        return next((k for k in self.keyframes if k.id == kid), None)

    def depth(self, kf: Keyframe):
        """(depth float64 metres with NaN kept, confidence uint8) for a keyframe, or None when it has none."""
        if not kf.depth or not kf.confidence:
            return None
        w, h = self.depth_size
        dp, cp = self.root / kf.depth, self.root / kf.confidence
        if not dp.exists() or not cp.exists() or dp.stat().st_size != 4 * w * h or cp.stat().st_size != w * h:
            return None
        depth = np.fromfile(dp, dtype="<f4").reshape(h, w).astype(np.float64)
        conf = np.fromfile(cp, dtype=np.uint8).reshape(h, w)
        return depth, conf


class BundleError(ValueError):
    def __init__(self, bundle: Bundle):
        self.bundle = bundle
        lines = "\n".join(f"  - {f.path}: {f.message}" for f in bundle.errors)
        super().__init__(f"{bundle.root} cannot be reconstructed ({len(bundle.errors)} error(s)):\n{lines}")


def _read_records(path: Path) -> list[dict]:
    out = []
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass  # reported by validate_bundle
    return out


def parse_capture_log(path: Path) -> tuple[list[dict], list[Finding]]:
    """capture_log.csv rows as dicts with a float `t` (RFC 4180 quoting). Malformed rows are errors."""
    rows, problems = [], []
    if not path.exists():
        return rows, problems
    reader = csv.reader(io.StringIO(path.read_text()))
    header = next(reader, None)
    if header != CAPTURE_LOG_HEADER:
        return rows, problems  # header problem reported by validate_bundle
    for n, rec in enumerate(reader, start=2):
        if not rec:
            continue
        if len(rec) != len(CAPTURE_LOG_HEADER):
            problems.append(Finding("error", "log", f"capture_log.csv:{n}", f"{len(rec)} columns, expected 5"))
            continue
        try:
            t = float(rec[0])
        except ValueError:
            problems.append(Finding("error", "log", f"capture_log.csv:{n}", f"time {rec[0]!r} is not a number"))
            continue
        rows.append({"t": t, "event": rec[1], "frameId": rec[2], "tracking": rec[3], "detail": rec[4], "line": n})
    return rows, problems


def _keyframe_findings(b: Bundle) -> list[Finding]:
    out = []
    for k in b.keyframes:
        p = f"frames.jsonl:{k.id}"
        for msg in rigid_problems(k.T):
            out.append(Finding("error", "pose", f"{p}.transform", msg))
        fx, fy, cx, cy = k.K
        if not (0 < cx < k.width and 0 < cy < k.height):
            out.append(Finding("error", "intrinsics", f"{p}.intrinsics",
                               f"principal point ({cx}, {cy}) lies outside the {k.width}x{k.height} image"))
        if abs(fx / fy - 1) > 0.05:
            out.append(Finding("warning", "intrinsics", f"{p}.intrinsics", f"fx/fy = {fx / fy:.3f} (expected about 1)"))
        if k.tracking != "normal":
            out.append(Finding("warning", "tracking", p, f"tracking {k.tracking}"
                               f"{f' ({k.reason})' if k.reason else ''}: excluded from reconstruction "
                               "(limited-tracking keyframes are never used; tracking diagnostics kept)"))
        if not k.depth or not k.confidence:
            out.append(Finding("warning", "depth-missing", p, "no depth/confidence: used for images only, "
                               "not for fusion or LiDAR tracks"))
            continue
        dc = b.depth(k)
        if dc is None:
            continue  # size problems are structural errors already
        depth, conf = dc
        valid = np.isfinite(depth) & (depth > 0)
        if not valid.any():
            out.append(Finding("warning", "depth-empty", p, "depth has no finite positive value"))
        elif not (valid & (conf == HIGH_CONFIDENCE)).any():
            out.append(Finding("warning", "depth-confidence", p, "no high-confidence depth pixel"))
    segs = [k.segment for k in b.keyframes]
    if segs and segs[0] != 0:
        out.append(Finding("warning", "segments", "frames.jsonl", f"first keyframe is in segment {segs[0]}, not 0"))
    for a, c in zip(b.keyframes, b.keyframes[1:]):
        if c.segment > a.segment + 1:
            out.append(Finding("warning", "segments", f"frames.jsonl:{c.id}.segment",
                               f"segment jumps {a.segment} -> {c.segment}"))
    logged = {int(r["detail"].split("segment=")[1].split()[0]) for r in b.log
              if r["event"] == "segment_start" and "segment=" in r["detail"]}
    logged |= {k.segment for k in b.keyframes for r in b.log
               if r["event"] == "segment_start" and r["frameId"] == k.id}
    if any(r["event"] == "segment_start" for r in b.log):
        for s in sorted(set(segs) - {0} - logged):
            out.append(Finding("warning", "segments", "capture_log.csv", f"segment {s} has no segment_start row"))
    return out


def _record_findings(b: Bundle) -> list[Finding]:
    out = []
    for i, m in enumerate(b.markers, start=1):
        try:
            T = matrix_from_column_major(m["worldFromMarker"])
        except (ValueError, KeyError, TypeError):
            continue  # schema problem already reported
        for msg in rigid_problems(T):
            out.append(Finding("error", "marker", f"markers.jsonl:{i}.worldFromMarker", msg))
        w = m.get("size", [0])[0]
        if not 0.03 <= w <= 1.0:
            out.append(Finding("warning", "marker", f"markers.jsonl:{i}.size", f"marker width {w} m is implausible "
                               "(expected 0.03-1 m: was it measured in metres?)"))
    for i, p in enumerate(b.pois, start=1):
        off = np.asarray(p.get("offsetCam", [np.nan] * 3), dtype=np.float64)
        n = float(np.linalg.norm(off)) if np.isfinite(off).all() else math.nan
        if not 0.05 <= n <= 10.0:
            out.append(Finding("error", "poi", f"pois.jsonl:{i}.offsetCam", f"offset length {n} m: a depth hit must "
                               "lie 0.05-10 m from the camera"))
        k = b.keyframe(p.get("keyframeId", ""))
        if k is not None and k.tracking != "normal":
            out.append(Finding("warning", "poi", f"pois.jsonl:{i}", f"POI {p['id']!r} is anchored to {k.id}, whose "
                               f"tracking is {k.tracking}: it cannot be placed"))
    return out


def _optional_findings(b: Bundle) -> list[Finding]:
    out = []
    listed = {f["path"] for f in b.manifest.get("files", [])}
    omitted = {o["path"]: o["reason"] for o in b.manifest.get("omitted", [])}
    for rel, reason in sorted(omitted.items()):
        out.append(Finding("omitted", "omitted", rel, reason))
    for rel in OPTIONAL_FILES:
        if rel not in listed and rel not in omitted:
            out.append(Finding("warning", "undeclared", rel, "absent and not declared in manifest.json `omitted`"))
    if b.synthetic:
        out.append(Finding("info", "synthetic", "manifest.json", "SYNTHETIC bundle: generated test data, not a "
                           "device capture. No result from it is a sensor measurement."))
    return out


def _gate(gid, measured, limit, passed, detail=""):
    return {"id": gid, "measured": measured, "limit": limit, "passed": bool(passed), "provisional": True,
            "detail": detail}


def tracking_share(log: list[dict], keyframes: list[Keyframe]) -> tuple[float | None, str]:
    """Time-weighted share of normal tracking from the log's tracking states; keyframe share if the log has none."""
    tk = [k.t for k in keyframes]
    if not tk:
        return None, "no keyframes"
    lo, hi = min(tk) - 60.0, max(tk) + 60.0  # leaves out rows on another clock (config rows: uptime before frames)
    rows = sorted((r for r in log if r["tracking"] and lo <= r["t"] <= hi), key=lambda r: r["t"])
    end = max([r["t"] for r in log if r["event"] == "session_end" and lo <= r["t"] <= hi] + [max(tk)])
    if len(rows) >= 2 and end > rows[0]["t"]:
        normal = total = 0.0
        for a, c in zip(rows, rows[1:] + [{"t": end}]):
            dt = max(0.0, min(c["t"], end) - a["t"])
            total += dt
            normal += dt if a["tracking"] == "normal" else 0.0
        if total > 0:
            return normal / total, "time-weighted from capture_log.csv tracking states"
    return sum(k.tracking == "normal" for k in keyframes) / len(keyframes), "share of keyframes (log has no states)"


def compute_qa(b: Bundle) -> dict:
    kfs = b.keyframes
    gates = []
    share, how = tracking_share(b.log, kfs)
    if share is not None:
        gates.append(_gate("trackingNormal", round(share, 4), QA_LIMITS["trackingNormal"],
                           share >= QA_LIMITS["trackingNormal"], how))
    with_depth, high = 0, []
    for k in kfs:
        dc = b.depth(k)
        if dc is None:
            continue
        depth, conf = dc
        valid = np.isfinite(depth) & (depth > 0)
        if valid.any():
            with_depth += 1
            high.append(float((valid & (conf == HIGH_CONFIDENCE)).sum() / valid.size))
    if kfs:
        avail = with_depth / len(kfs)
        gates.append(_gate("depthAvailability", round(avail, 4), QA_LIMITS["depthAvailability"],
                           avail >= QA_LIMITS["depthAvailability"], f"{with_depth} of {len(kfs)} keyframes"))
    if high:
        mean_high = float(np.mean(high))
        gates.append(_gate("highConfidence", round(mean_high, 4), QA_LIMITS["highConfidence"],
                           mean_high >= QA_LIMITS["highConfidence"], "mean share of high-confidence pixels"))
    gaps = [(c.t - a.t, a.id, c.id) for a, c in zip(kfs, kfs[1:]) if a.segment == c.segment]
    worst = max(gaps, default=(0.0, "", ""))
    gates.append(_gate("keyframeGaps", round(worst[0], 3), QA_LIMITS["maxKeyframeGapS"],
                       worst[0] <= QA_LIMITS["maxKeyframeGapS"],
                       f"longest gap {worst[1]} -> {worst[2]}" if worst[1] else "single keyframe per segment"))
    ids = sorted({m["markerId"] for m in b.markers})
    gates.append(_gate("markerObservations", len(b.markers), QA_LIMITS["markerObservations"],
                       len(b.markers) >= QA_LIMITS["markerObservations"], f"markers seen: {', '.join(ids) or 'none'}"))
    revisits = sorted({m for m in ids if (lambda ts: max(ts) - min(ts))(
        [o["t"] for o in b.markers if o["markerId"] == m]) >= QA_LIMITS["markerRevisitS"]})
    gates.append(_gate("markerRevisit", len(revisits), 1, len(revisits) >= 1,
                       f"markers seen again >= {QA_LIMITS['markerRevisitS']:g} s later: {', '.join(revisits) or 'none'}"))
    per_segment = {s: sorted({m["markerId"] for m in b.markers if (b.keyframe(m["frameId"]) or kfs[0]).segment == s})
                   for s in sorted({k.segment for k in kfs})}
    app_gates, overrides = [], []
    for r in b.log:
        if r["event"] == "qa_gate":
            kv = dict(part.split("=", 1) for part in r["detail"].split(" ") if "=" in part)
            app_gates.append({"id": kv.get("gate", "?"), "passed": kv.get("passed") == "true", "detail": r["detail"]})
        elif r["event"] == "qa_override":
            overrides.append(r["detail"])
    return {"gates": gates, "limits": QA_LIMITS, "markersPerSegment": {str(k): v for k, v in per_segment.items()},
            "appGates": app_gates, "appOverrides": overrides,
            "keyframes": len(kfs), "normalKeyframes": sum(k.tracking == "normal" for k in kfs),
            "segments": sorted({k.segment for k in kfs})}


def load_bundle(path: Path, verify_checksums: bool = True) -> Bundle:
    """Validate, classify and load a zone bundle. Never raises for bad data: errors are findings (see BundleError)."""
    root = Path(path)
    structural = validate_bundle(root, verify_checksums=verify_checksums)
    findings = [Finding("error", "structure", p.path, p.message) for p in structural]
    mpath = root / "manifest.json"
    try:
        manifest = json.loads(mpath.read_text()) if mpath.exists() else {}
    except json.JSONDecodeError:
        manifest = {}
    if not manifest or any(f.path.startswith("manifest") for f in findings):
        return Bundle(root, manifest, [], [], [], [], findings)
    frames = [r for r in _read_records(root / "frames.jsonl") if not validate("frame", r)]
    markers = [r for r in _read_records(root / "markers.jsonl") if not validate("marker-observation", r)]
    pois = [r for r in _read_records(root / "pois.jsonl") if not validate("capture-poi", r)]
    log, log_problems = parse_capture_log(root / "capture_log.csv")
    b = Bundle(root, manifest, bundle_keyframes(frames), markers, pois, log, findings + log_problems)
    b.findings += _keyframe_findings(b) + _record_findings(b) + _optional_findings(b)
    b.qa = compute_qa(b)
    for g in b.qa["gates"]:
        if not g["passed"]:
            b.findings.append(Finding("warning", "qa", f"qa:{g['id']}", f"measured {g['measured']}, limit "
                                      f"{g['limit']} (P){': ' + g['detail'] if g['detail'] else ''}"))
    for g in b.qa["appGates"]:
        if not g["passed"]:
            b.findings.append(Finding("warning", "qa-app", f"capture_log.csv:qa_gate:{g['id']}",
                                      f"failed on the phone: {g['detail']}"))
    mbytes = mpath.read_bytes()
    b.provenance = {"bundle": str(root.resolve()), "manifestSha256": hashlib.sha256(mbytes).hexdigest(),
                    "venue": manifest.get("venue"), "zone": manifest.get("zone"), "createdAt": manifest.get("createdAt"),
                    "synthetic": b.synthetic, "device": manifest.get("device"), "files": len(manifest.get("files", [])),
                    "bytes": sum(f["bytes"] for f in manifest.get("files", [])), "checksumsVerified": verify_checksums}
    return b


def select_keyframes(b: Bundle, segments: str = "reference") -> dict:
    """Which keyframes reconstruct the zone, and why the others don't.

    Limited / notAvailable tracking is always excluded (ratified M3-A decision). Segments are separate tracking
    episodes that the architecture registers like zones (5.1); that registration is M6. Policy "reference" (default)
    keeps only the reference segment (most normal keyframes, then lowest index) and reports the rest as excluded;
    "all" keeps every segment in the session's world frame UNREGISTERED and says so in the report.
    """
    if segments not in SEGMENT_POLICIES:
        raise ValueError(f"segments policy must be one of {SEGMENT_POLICIES}")
    normal = [k for k in b.keyframes if k.tracking == "normal"]
    counts = {}
    for k in normal:
        counts[k.segment] = counts.get(k.segment, 0) + 1
    reference = min(counts, key=lambda s: (-counts[s], s)) if counts else None
    used, excluded = [], {}
    for k in b.keyframes:
        if k.tracking != "normal":
            excluded[k.id] = f"tracking {k.tracking}"
        elif segments == "reference" and k.segment != reference:
            excluded[k.id] = f"segment {k.segment} is not registered to reference segment {reference} (M6)"
        else:
            used.append(k)
    return {"policy": segments, "referenceSegment": reference, "used": used, "excluded": excluded,
            "segmentsUsed": sorted({k.segment for k in used}),
            "unregisteredSegments": segments == "all" and len({k.segment for k in used}) > 1}


# --- the FINAL pose set: the one interface through which later pose refinement (M6 BA gate, refine.py) enters -----

ARKIT_POSES = {"source": "arkit", "note": "ARKit camera poses as recorded in frames.jsonl"}


def pose_set_problems(pose_set: dict, b: Bundle, used_ids) -> list[str]:
    """A refined pose set must name every used keyframe with a rigid camera -> V transform (16 column-major)."""
    out = []
    if not isinstance(pose_set, dict) or not isinstance(pose_set.get("source"), str) or \
            not isinstance(pose_set.get("transforms"), dict):
        return ["a pose set is {\"source\": str, \"transforms\": {keyframe id: 16 numbers}}"]
    known = {k.id for k in b.keyframes}
    for kid in sorted(set(pose_set["transforms"]) - known):
        out.append(f"{kid}: not a keyframe of this bundle")
    for kid in used_ids:
        t = pose_set["transforms"].get(kid)
        if t is None:
            out.append(f"{kid}: used for reconstruction but missing from the pose set")
            continue
        try:
            out += [f"{kid}: {m}" for m in rigid_problems(matrix_from_column_major(t))]
        except ValueError as e:
            out.append(f"{kid}: {e}")
    return out


def pose_set_digest(source: str, transforms: dict) -> str:
    """Identity of a pose set: sha256 of its source and every transform (canonical JSON, exact float repr)."""
    canon = json.dumps({"source": source, "transforms": {k: [float(v) for v in transforms[k]] for k in sorted(transforms)}},
                       sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


def pose_set_id(ingest: dict) -> str:
    """The id every pose-dependent artefact records (M6): a pose set's own `id`, else one derived from its content,
    else (the M4 ARKit pose set, poses exactly as recorded) one derived from the bundle manifest that holds them."""
    ps = ingest.get("poseSet") or ARKIT_POSES
    if ps.get("id"):
        return ps["id"]
    if isinstance(ps.get("transforms"), dict):
        return f"{ps.get('source', 'refined')}-{pose_set_digest(ps.get('source', ''), ps['transforms'])[:16]}"
    return "arkit-" + hashlib.sha256(str(ingest.get("provenance", {}).get("manifestSha256")).encode()).hexdigest()[:16]


def final_keyframes(b: Bundle, ingest: dict, ids=None) -> list[Keyframe]:
    """Keyframes with the FINAL pose set applied: the ARKit poses unless ingest.json names a refined set.

    Every stage (COLMAP model, fusion, alignment, grid, POIs) takes its poses from here, so a pose correction is
    applied once and every spatial artefact is recomputed from raw data plus the final poses (Invariant 1).
    A pose set marked `complete` (every M6 venue pose set: registered ARKit or refined) must name every keyframe
    asked for; a missing one is an error, never a silent fallback to the zone-local ARKit pose."""
    ps = ingest.get("poseSet") or ARKIT_POSES
    out = []
    for kid in (ids if ids is not None else ingest["selection"]["used"]):
        k = b.keyframe(kid)
        if k is not None and "transforms" in ps and kid in ps["transforms"]:
            k = replace(k, T=matrix_from_column_major(ps["transforms"][kid]))
        elif k is not None and ps.get("complete"):
            raise ValueError(f"pose set {pose_set_id(ingest)} has no pose for {kid}: it is not a pose set of this input")
        out.append(k)
    return out


def load_stage_input(bundle_path, ingest: dict) -> Bundle:
    """What a reconstruction stage reads: the zone bundle (M4), or for a venue ingest (M6, `kind: venue`) every zone
    of the venue as one Bundle with namespaced keyframes (namma.venue). Checksums were verified at ingest."""
    if ingest.get("kind") == "venue":
        from namma.venue import load_venue_input
        return load_venue_input(ingest)
    b = load_bundle(bundle_path, verify_checksums=False)
    if b.errors:
        raise BundleError(b)
    return b


def ingest_report(b: Bundle, selection: dict | None = None, pose_set: dict | None = None) -> dict:
    sel = selection or select_keyframes(b)
    ps = ARKIT_POSES if pose_set is None else {
        **pose_set, "sha256": hashlib.sha256(json.dumps(pose_set, sort_keys=True).encode()).hexdigest()}
    return {"version": 1, "provenance": b.provenance, "synthetic": b.synthetic, "poseSet": ps,
            "counts": {"keyframes": len(b.keyframes), "markerObservations": len(b.markers), "pois": len(b.pois),
                       "logRows": len(b.log)},
            "findings": [vars(f) for f in b.findings], "qa": b.qa,
            "selection": {"policy": sel["policy"], "referenceSegment": sel["referenceSegment"],
                          "used": [k.id for k in sel["used"]], "excluded": sel["excluded"],
                          "segmentsUsed": sel["segmentsUsed"], "unregisteredSegments": sel["unregisteredSegments"]}}


def _ingest_args(p):
    p.add_argument("bundle", type=Path)
    p.add_argument("--out", type=Path, help="write the classified ingestion report (JSON)")
    p.add_argument("--segments", choices=SEGMENT_POLICIES, default="reference")
    p.add_argument("--no-checksums", action="store_true")
    p.add_argument("--pose-set", type=Path, help="refined final pose set (JSON {source, transforms}); default: the "
                   "ARKit poses. The interface for the M6 BA gate; nothing in M4 produces one")


def _ingest_run(args) -> int:
    b = load_bundle(args.bundle, verify_checksums=not args.no_checksums)
    sel = select_keyframes(b, args.segments) if not b.errors else {"policy": args.segments, "referenceSegment": None,
                                                                   "used": [], "excluded": {}, "segmentsUsed": [],
                                                                   "unregisteredSegments": False}
    pose_set = None
    if args.pose_set and not b.errors:
        pose_set = json.loads(args.pose_set.read_text())
        for msg in pose_set_problems(pose_set, b, [k.id for k in sel["used"]]):
            b.findings.append(Finding("error", "pose-set", str(args.pose_set), msg))
    for sev in ("error", "warning", "omitted", "info"):
        for f in b.by(sev):
            print(f)
    for g in b.qa.get("gates", []):
        print(f"   qa {g['id']}: {'pass' if g['passed'] else 'FAIL'} (measured {g['measured']}, limit {g['limit']}, P)")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(ingest_report(b, sel, pose_set), indent=1))
    tag = " (SYNTHETIC)" if b.synthetic else ""
    if b.errors:
        print(f"{args.bundle}{tag}: REJECTED, {len(b.errors)} error(s); fix or recapture, nothing was reconstructed")
        return 1
    print(f"{args.bundle}{tag}: OK for reconstruction, {len(sel['used'])} of {len(b.keyframes)} keyframes used "
          f"(policy {sel['policy']}, reference segment {sel['referenceSegment']}), {len(b.by('warning'))} warning(s)")
    return 0


COMMANDS.append(("bundle-ingest", _ingest_args, _ingest_run))
