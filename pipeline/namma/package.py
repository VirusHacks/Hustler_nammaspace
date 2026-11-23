"""Versioned scene package (Architecture 5.8, 7 "Scene package", 6.2 `package.py`).

    scenes/<venue>/v<N>/           immutable: never overwritten; files made read-only
    scenes/scene-<venue>-v<N>.zip  transfer copy (git-ignored by the existing `scenes/*.zip` rule)
    build.json                     content hash, file list with sha256, sizes, budgets, provenance

Before anything is copied the staging scene folder must pass the shared contract checker
(`validate_scene_files`), every POI must be reachable (pois_report.json), the splat named by scene.json must
exist (no package without a real trained splat: nothing is substituted), and every file must fit the hosting
budgets (each file < 100 MB; mobile splat <= 15 MB). scene.json stays version 1 with optional keys only.
The content hash covers every file except build.json, so two packages of the same inputs hash identically.

Lineage (D-GRID G-5, M5-A): consecutive versions of one venue form a scene lineage whose grid block is identical
(G-2). A new version joins the latest version's lineage and must keep its grid block exactly; a different grid is
refused unless a new lineage is started explicitly (`--new-lineage`, reconstruct.sh `NEW_LINEAGE=1`), which also
turns grid pinning off. build.json records `lineage: {id, parent, gridPinned}` and `provenance.coverage` (which
keyframes, segments and POIs of the capture are in the package) so a release can never present a partial capture
as a complete venue.
"""

import hashlib
import json
import os
import shutil
import stat
import re
import zipfile
from pathlib import Path

from namma.cli import COMMANDS
from namma.contracts import grid_bounds_problems, validate_scene_files

VENUE_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")  # capture venue rule (CaptureIdentity, POI-1 slug), <= 64

MAX_FILE_BYTES = 100 * 1000 * 1000      # [A] 5.8 hosting limit (Vercel / GitHub Pages)
MAX_MOBILE_SPLAT_BYTES = 15 * 1000 * 1000  # [A] 4 / 5.8
PACKAGE_FILES = ("scene.json", "splat.spz", "splat-mobile.spz", "grid.png", "grid.json", "height.png", "pois.json",
                 "pois.manual.json", "edits.json", "layout.json", "plan.svg", "tour.json", "report.md",
                 "coverage.png")
PACKAGE_DIRS = ("views", "ar")
ZIP_TIME = (2026, 1, 1, 0, 0, 0)        # fixed zip entry times: the same files give the same zip bytes
BLOCKED = 3


class PackageError(RuntimeError):
    def __init__(self, problems: list[str], blocked: bool = False):
        self.problems, self.blocked = problems, blocked
        super().__init__("; ".join(problems))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def referenced_files(scene: dict) -> list[str]:
    """Every file scene.json points at (splat, mobile splat, grid, height, pois, edits, layout, plan, tour, views)."""
    refs = [scene.get("splat", {}).get("url"), scene.get("splat", {}).get("mobileUrl")]
    refs += [scene.get(k, {}).get("url") for k in ("grid", "height", "pois", "edits", "layout", "plan", "tour")]
    refs += [v.get("image") for v in scene.get("views", [])]
    refs += [z.get("worldMap") for z in scene.get("ar", {}).get("zones", [])] + [scene.get("ar", {}).get("markers")]
    return [r for r in refs if r]


def package_files(scene_dir: Path) -> list[str]:
    scene = json.loads((scene_dir / "scene.json").read_text()) if (scene_dir / "scene.json").exists() else {}
    out = sorted({f for f in list(PACKAGE_FILES) + referenced_files(scene) if (scene_dir / f).is_file()})
    for d in PACKAGE_DIRS:
        if (scene_dir / d).is_dir():
            out += sorted(p.relative_to(scene_dir).as_posix() for p in (scene_dir / d).rglob("*") if p.is_file()
                          and p.name != ".DS_Store")
    return sorted(set(out))


def next_version(venue_dir: Path) -> int:
    nums = [int(p.name[1:]) for p in venue_dir.glob("v*") if p.is_dir() and p.name[1:].isdigit()]
    return max(nums, default=0) + 1


def latest_version(venue_dir: Path) -> Path | None:
    n = next_version(venue_dir) - 1
    return venue_dir / f"v{n}" if n >= 1 else None


def preflight(scene_dir: Path, work: Path | None) -> list[str]:
    """Everything that must hold before a version is created; empty = OK."""
    problems = []
    if not (scene_dir / "scene.json").exists():
        return ["scene.json not found"]
    scene = json.loads((scene_dir / "scene.json").read_text())
    problems += [str(p) for p in validate_scene_files(scene_dir, scene)]
    for ref in referenced_files(scene):
        if ref not in (scene.get("splat", {}).get("url"), scene.get("splat", {}).get("mobileUrl")) and \
                not (scene_dir / ref).exists():
            problems.append(f"{ref} is referenced by scene.json but missing")
    splat = scene.get("splat", {}).get("url")
    if splat and not (scene_dir / splat).exists():
        problems.append(f"BLOCKED: {splat} not found: no trained splat exists for this scene (training BLOCKED or not "
                        "run); a package is never made with a missing or substituted splat")
    mobile = scene.get("splat", {}).get("mobileUrl")
    if mobile and not (scene_dir / mobile).exists():
        problems.append(f"{mobile} (splat.mobileUrl) not found")
    for rel in package_files(scene_dir):
        size = (scene_dir / rel).stat().st_size
        if size >= MAX_FILE_BYTES:
            problems.append(f"{rel} is {size / 1e6:.1f} MB: every file must be < 100 MB")
        if rel == mobile and size > MAX_MOBILE_SPLAT_BYTES:
            problems.append(f"{rel} is {size / 1e6:.1f} MB: the mobile splat must be <= 15 MB")
    if work is not None:
        rep = work / "pois_report.json"
        if not rep.exists():
            problems.append("pois_report.json not found: run the pois stage")
        else:
            r = json.loads(rep.read_text())
            if not r.get("ok"):
                problems.append(f"unreachable or unplaced POIs: {', '.join(r.get('failed', []))}")
    return problems


def _grid_block(scene: dict) -> dict | None:
    g = scene.get("grid")
    return {k: g[k] for k in ("cellSize", "originX", "originZ", "width", "height")} if g else None


def lineage_for(scene_dir: Path, venue_dir: Path, new_lineage: bool = False) -> tuple[dict, list[str]]:
    """The lineage record of the next version, and problems (a grid block that breaks the lineage)."""
    prev = latest_version(venue_dir)
    if prev is None:
        return {"id": f"{venue_dir.name}/L1", "parent": None, "gridPinned": False}, []
    prev_build = json.loads((prev / "build.json").read_text()) if (prev / "build.json").exists() else {}
    prev_lineage = prev_build.get("lineage") or {"id": f"{venue_dir.name}/L1"}
    if new_lineage:
        ids = []
        for v in venue_dir.glob("v*"):
            b = v / "build.json"
            if v.is_dir() and b.exists():
                ids.append((json.loads(b.read_text()).get("lineage") or {"id": f"{venue_dir.name}/L1"})["id"])
        n = max([int(i.rsplit("/L", 1)[1]) for i in ids if "/L" in i and i.rsplit("/L", 1)[1].isdigit()], default=1)
        return {"id": f"{venue_dir.name}/L{n + 1}", "parent": None, "gridPinned": False}, []
    cur = _grid_block(json.loads((scene_dir / "scene.json").read_text()))
    old = _grid_block(json.loads((prev / "scene.json").read_text())) if (prev / "scene.json").exists() else None
    problems = []
    if (cur is None) != (old is None):
        problems.append(f"lineage {prev_lineage['id']}: {prev.name} {'has' if old else 'has no'} grid but this build "
                        f"{'has' if cur else 'has no'} grid; start a new lineage (--new-lineage) to change that")
    elif cur is not None:
        problems += [f"lineage {prev_lineage['id']} (pinned to {prev.name}): {p}; start a new lineage (--new-lineage) "
                     "to change the bounding box" for p in grid_bounds_problems(old, cur)]
    return {"id": prev_lineage["id"], "parent": int(prev.name[1:]), "gridPinned": cur is not None}, problems


def build_json(scene_dir: Path, files: list[str], venue: str, version: int, provenance: dict,
               lineage: dict | None = None) -> dict:
    entries = [{"path": rel, "bytes": (scene_dir / rel).stat().st_size, "sha256": sha256_file(scene_dir / rel)}
               for rel in sorted(files)]
    content = hashlib.sha256("".join(f"{e['path']}:{e['sha256']};" for e in entries).encode()).hexdigest()
    scene = json.loads((scene_dir / "scene.json").read_text())
    mobile = scene.get("splat", {}).get("mobileUrl")
    sizes = {e["path"]: e["bytes"] for e in entries}
    return {"version": 1, "venue": venue, "sceneVersion": version, "contentHash": content,
            "files": entries, "totalBytes": sum(sizes.values()),
            "budgets": {"maxFileBytes": MAX_FILE_BYTES, "maxMobileSplatBytes": MAX_MOBILE_SPLAT_BYTES,
                        "largestFile": max(entries, key=lambda e: e["bytes"])["path"] if entries else None,
                        "splatBytes": sizes.get(scene.get("splat", {}).get("url")),
                        "mobileSplatBytes": sizes.get(mobile) if mobile else None},
            "lineage": lineage or {"id": f"{venue}/L1", "parent": None, "gridPinned": False},
            "provenance": provenance}


def write_zip(src_dir: Path, files: list[str], zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in sorted(files):
            info = zipfile.ZipInfo(rel, date_time=ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o444 << 16
            z.writestr(info, (src_dir / rel).read_bytes())


def make_package(scene_dir: Path, scenes_root: Path, venue: str, work: Path | None = None,
                 provenance: dict | None = None, new_lineage: bool = False) -> tuple[Path, dict]:
    scene_dir, scenes_root = Path(scene_dir), Path(scenes_root)
    if not VENUE_ID.match(venue):
        raise PackageError([f"venue {venue!r} must be a lowercase slug (letters, digits, single dashes)"])
    problems = preflight(scene_dir, work)
    if problems:
        raise PackageError(problems, blocked=any(p.startswith("BLOCKED") for p in problems))
    venue_dir = scenes_root / venue
    lineage, lineage_problems = lineage_for(scene_dir, venue_dir, new_lineage) if venue_dir.is_dir() else \
        ({"id": f"{venue}/L1", "parent": None, "gridPinned": False}, [])
    if lineage_problems:
        raise PackageError(lineage_problems)
    venue_dir.mkdir(parents=True, exist_ok=True)
    n = next_version(venue_dir)
    dst = venue_dir / f"v{n}"
    if dst.exists():
        raise PackageError([f"{dst} already exists: versions are immutable"])
    files = package_files(scene_dir)
    tmp = venue_dir / f".v{n}.partial"
    if tmp.exists():
        shutil.rmtree(tmp)
    for rel in files:
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(scene_dir / rel, tmp / rel)
    info = build_json(tmp, files, venue, n, provenance or {}, lineage)
    (tmp / "build.json").write_text(json.dumps(info, indent=1) + "\n")
    os.rename(tmp, dst)  # atomic: a version folder is complete or absent
    zip_path = scenes_root / f"scene-{venue}-v{n}.zip"
    write_zip(dst, files + ["build.json"], zip_path)
    for p in [*dst.rglob("*"), zip_path]:
        if p.is_file():
            p.chmod(p.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
    return dst, info


def verify_package(version_dir: Path) -> list[str]:
    """Re-check an existing version against its build.json (sizes, sha256, content hash, contracts)."""
    version_dir = Path(version_dir)
    info = json.loads((version_dir / "build.json").read_text())
    problems = []
    listed = {e["path"] for e in info["files"]}
    present = {p.relative_to(version_dir).as_posix() for p in version_dir.rglob("*") if p.is_file()} - {"build.json"}
    problems += [f"{p}: present but not in build.json" for p in sorted(present - listed)]
    for e in info["files"]:
        p = version_dir / e["path"]
        if not p.exists():
            problems.append(f"{e['path']}: listed in build.json but missing")
        elif p.stat().st_size != e["bytes"] or sha256_file(p) != e["sha256"]:
            problems.append(f"{e['path']}: does not match build.json")
    content = hashlib.sha256("".join(f"{e['path']}:{e['sha256']};" for e in sorted(info["files"], key=lambda e: e["path"]))
                             .encode()).hexdigest()
    if content != info["contentHash"]:
        problems.append("contentHash does not match the files")
    problems += [str(p) for p in validate_scene_files(version_dir)]
    return problems


def _args(p):
    p.add_argument("--scene-dir", type=Path, help="staging scene folder (built by the stages); required unless --verify")
    p.add_argument("--venue", help="venue id; required unless --verify")
    p.add_argument("--scenes-root", type=Path, default=Path("scenes"))
    p.add_argument("--work", type=Path, help="work folder (pois_report.json, provenance.jsonl, ingest.json)")
    p.add_argument("--verify", type=Path, help="only re-check an existing version folder")
    p.add_argument("--new-lineage", action="store_true",
                   help="start a new scene lineage (new grid bounding box); otherwise the grid must equal the latest "
                        "version's exactly (D-GRID G-2)")


def _provenance(work: Path | None, scene_dir: Path | None = None) -> dict:
    if work is None:
        return {}
    out = {}
    ing = work / "final.json" if (work / "final.json").exists() else work / "ingest.json"
    venue_mode = (work / "final.json").exists()
    if ing.exists():
        i = json.loads(ing.read_text())
        if i.get("kind") == "venue":
            from namma.bundle import pose_set_id
            out["input"] = {"type": "arkit-venue" if len(i["zones"]) > 1 else "arkit-bundle",
                            **{k: i["provenance"].get(k) for k in ("manifestSha256", "venue", "zone", "synthetic")},
                            "zones": [{"zone": z["zone"], "manifestSha256": z["manifestSha256"],
                                       "createdAt": z["provenance"].get("createdAt")} for z in i["zones"]],
                            "referenceZone": i["referenceZone"], "keyframesUsed": len(i["selection"]["used"]),
                            "segmentPolicy": i["selection"]["policy"],
                            "units": {u: {"status": r["status"], **({"reason": r["reason"]} if r.get("reason") else {})}
                                      for u, r in i["units"].items()}}
            out["poseSet"] = {"id": pose_set_id(i), "source": i["poseSet"].get("source"),
                              "parent": i["poseSet"].get("parent")}
            out["registration"] = i.get("registration", {}).get("signals")
            if i.get("driftGate"):
                out["driftGate"] = i["driftGate"]
        else:
            out["input"] = {"type": "arkit-bundle", **{k: i["provenance"].get(k) for k in
                                                       ("manifestSha256", "venue", "zone", "createdAt", "synthetic")},
                            "keyframesUsed": len(i["selection"]["used"]), "segmentPolicy": i["selection"]["policy"]}
    tdir = work / ("train-final" if venue_mode else "train")
    gate = tdir / "gate.json"
    if gate.exists():
        g = json.loads(gate.read_text())
        out["qualityGate"] = {"status": g["status"], "failed": g.get("failed", []), "override": g.get("override")}
    status = work / ("train_final_status.txt" if venue_mode else "train_status.txt")
    if status.exists():
        out["training"] = status.read_text().strip()
    cov = coverage(work, scene_dir)
    if cov is not None:
        out["coverage"] = cov
    prov = work / "provenance.jsonl"
    if prov.exists():
        steps = {}
        for line in prov.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                steps[r["step"]] = {k: r[k] for k in ("inputs", "outputs", "config") if k in r}
        out["stages"] = steps
    return out


def coverage(work: Path, scene_dir: Path | None = None) -> dict | None:
    """What part of the capture this package contains (M4A-1 reference-segment policy, approved until M6).

    complete = no keyframe of another tracking segment was left out and every recorded capture POI is published.
    Limited-tracking keyframes are always excluded (M3A-3) and are listed, but alone they do not make a capture partial.
    """
    ing = work / "final.json" if (work / "final.json").exists() else work / "ingest.json"
    if not ing.exists():
        return None
    i = json.loads(ing.read_text())
    if i.get("kind") == "venue":
        return venue_coverage(i, scene_dir if scene_dir is not None else work / "scene")
    sel = i.get("selection", {})
    excluded = sel.get("excluded", {})
    seg_excluded = {k: r for k, r in excluded.items() if r.startswith("segment ")}
    segs = sorted({int(r.split()[1]) for r in seg_excluded.values() if r.split()[1].isdigit()})
    recorded_n = i.get("counts", {}).get("pois", 0)
    jsonl = Path(i.get("provenance", {}).get("bundle") or "/nonexistent") / "pois.jsonl"
    recorded = [json.loads(line)["id"] for line in jsonl.read_text().splitlines() if line.strip()] \
        if jsonl.exists() else None
    pois_file = scene_dir / "pois.json" if scene_dir is not None else work / "scene" / "pois.json"
    published = {p["id"] for p in json.loads(pois_file.read_text()).get("pois", [])} if pois_file.exists() else set()
    if recorded is None:   # bundle no longer readable: unknown, never assumed complete
        missing = None if recorded_n else []
    else:
        missing = [p for p in recorded if p not in published]
    qa_failed = [g["id"] for g in (i.get("qa") or {}).get("gates", []) if not g.get("passed")]
    return {"keyframesTotal": i.get("counts", {}).get("keyframes"), "keyframesUsed": len(sel.get("used", [])),
            "excludedKeyframes": excluded, "segmentPolicy": sel.get("policy"),
            "referenceSegment": sel.get("referenceSegment"), "segmentsUsed": sel.get("segmentsUsed", []),
            "excludedSegments": segs, "unregisteredSegments": bool(sel.get("unregisteredSegments")),
            "poisRecorded": recorded_n, "poisPublished": len(published), "excludedPois": missing,
            "qaGatesFailed": qa_failed,
            "complete": not segs and missing == [] and not sel.get("unregisteredSegments")}


def venue_coverage(i: dict, scene_dir: Path) -> dict:
    """Coverage of a venue ingest (M6): complete = every unit registered (no UNRESOLVED zone or segment) and every
    recorded capture POI of every zone published. Limited-tracking keyframes alone do not make it partial (M3A-3)."""
    sel = i["selection"]
    unresolved = sel.get("unresolvedUnits", [])
    recorded, unknown = [], False
    for z in i["zones"]:
        f = Path(z["bundle"]) / "pois.jsonl"
        if f.exists():
            recorded += [json.loads(line)["id"] for line in f.read_text().splitlines() if line.strip()]
        elif z.get("pois"):
            unknown = True
    pois_file = Path(scene_dir) / "pois.json"
    published = {p["id"] for p in json.loads(pois_file.read_text()).get("pois", [])} if pois_file.exists() else set()
    missing = None if unknown else [p for p in recorded if p not in published]
    unresolved_zones = sorted({i["units"][u]["zone"] for u in unresolved
                               if all(i["units"][v]["status"] == "unresolved" for v in i["units"]
                                      if i["units"][v]["zone"] == i["units"][u]["zone"])})
    qa_failed = [f"{g.get('zone', '')}:{g['id']}".lstrip(":") for g in (i.get("qa") or {}).get("gates", []) if not g.get("passed")]
    return {"keyframesTotal": i["counts"]["keyframes"], "keyframesUsed": len(sel["used"]),
            "excludedKeyframes": sel["excluded"], "segmentPolicy": sel["policy"],
            "referenceSegment": sel["referenceSegment"], "segmentsUsed": sel.get("segmentsUsed", []),
            "excludedSegments": unresolved, "unresolvedUnits": unresolved, "unresolvedZones": unresolved_zones,
            "zones": [z["zone"] for z in i["zones"]], "unregisteredSegments": False,
            "poisRecorded": len(recorded), "poisPublished": len(published), "excludedPois": missing,
            "qaGatesFailed": qa_failed, "complete": not unresolved and missing == []}


def _run(args) -> int:
    if args.verify:
        problems = verify_package(args.verify)
        for p in problems:
            print(f"!! {p}")
        print(f"{args.verify}: {'OK' if not problems else f'{len(problems)} problem(s)'}")
        return 1 if problems else 0
    if not args.scene_dir or not args.venue:
        print("!! --scene-dir and --venue are required to create a package (or use --verify <version folder>)")
        return 2
    try:
        dst, info = make_package(args.scene_dir, args.scenes_root, args.venue, args.work, _provenance(args.work, args.scene_dir),
                                 new_lineage=args.new_lineage)
    except PackageError as e:
        for p in e.problems:
            print(f"!! {p}")
        print("package: NOT created" + (" (BLOCKED)" if e.blocked else ""))
        return BLOCKED if e.blocked else 1
    print(f"package: {dst} ({len(info['files'])} files, {info['totalBytes'] / 1e6:.1f} MB, content {info['contentHash'][:12]}) "
          f"+ scene-{args.venue}-v{info['sceneVersion']}.zip")
    return 0


COMMANDS.append(("package", _args, _run))
