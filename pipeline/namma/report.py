"""Quality report for a run: the numbers judges ask for, plus a coverage map that flags capture gaps."""

import json
from pathlib import Path

import numpy as np
import scipy.ndimage
from PIL import Image

from namma.align import apply_matrix
from namma.checks import count_registered
from namma.clean import scene_matrix
from namma.cli import COMMANDS
from namma.colmap_io import read_images_txt
from namma.grid import Grid, load_grid_png
from namma.scene import read_scene

WHITE, GREY, RED, BLUE, DARK = (255, 255, 255), (150, 150, 150), (229, 72, 77), (47, 125, 225), (30, 32, 38)


def parse_timings(text: str) -> dict[str, int]:
    """'step seconds' lines; a step re-run later overrides earlier runs."""
    out = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1])
    return out


def floor_holes(free: np.ndarray, obstacle: np.ndarray) -> np.ndarray:
    """Cells enclosed by walkable floor that are neither walkable nor furniture: likely missed during capture."""
    return scipy.ndimage.binary_fill_holes(free) & ~free & ~obstacle


def render_coverage(grid: Grid, obstacle, holes, path_xz) -> Image.Image:
    img = np.full(grid.free.shape + (3,), DARK, dtype=np.uint8)
    img[grid.free], img[obstacle], img[holes] = WHITE, GREY, RED
    h, w = grid.free.shape
    for x, z in np.asarray(path_xz).reshape(-1, 2):
        r, c = grid.cell_of(x, z)
        if 0 <= r < h and 0 <= c < w:
            img[r, c] = BLUE
    return Image.fromarray(img, mode="RGB")


def layout_obstacles(grid: Grid, layout: dict) -> np.ndarray:
    """Cells whose centre lies in a wall rect or an object box (three.js yaw: local +X → (cos, −sin))."""
    h, w = grid.free.shape
    rr, cc = np.mgrid[0:h, 0:w]
    x, z = grid.origin_x + (cc + 0.5) * grid.cell, grid.origin_z + (rr + 0.5) * grid.cell
    mask = np.zeros((h, w), dtype=bool)
    for wall in layout["walls"]:
        x0, z0, x1, z1 = wall["rect"]
        mask |= (x >= x0) & (x < x1) & (z >= z0) & (z < z1)
    for o in layout["objects"]:
        dx, dz, a = x - o["center"][0], z - o["center"][1], o["yaw"]
        along, across = dx * np.cos(a) - dz * np.sin(a), dx * np.sin(a) + dz * np.cos(a)
        mask |= (np.abs(along) <= o["size"][0] / 2) & (np.abs(across) <= o["size"][1] / 2)
    return mask


def ply_vertex_count(path: Path) -> int:
    with open(path, "rb") as f:
        for raw in f:
            line = raw.decode("ascii", "replace").strip()
            if line.startswith("element vertex"):
                return int(line.split()[-1])
            if line == "end_header":
                break
    raise ValueError(f"no vertex count in {path}")


def _load(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None


def scale_section(work: Path, scene: dict) -> list[str]:
    """How the scale was set (camera height, which cameras) and how it compares with the tape."""
    al, sc = _load(work / "align.json"), _load(work / "scale.json")
    rec = scene.get("scale", {})
    factor = float(rec.get("tapeFactor", 1.0))
    md = ["", "## Scale", ""]
    if al:
        md += [f"- Camera height: **{al['cameraHeight']} m** (from {al['cameraHeightSource']})",
               f"- Cameras used for the height: {al['camerasForHeight']} of {al['cameras']} "
               f"({al['overheadMarked']} Loop C frames left out, {al['heightOutliersDropped']} height outliers dropped)",
               f"- Floor check: {al['floorCheck']} (cameras above floor {al['camerasAboveFloor']:.0%}, "
               f"floor covers {al['floorCoverage']:.0%} of the walked area)"]
    md.append(f"- Scale source: **{rec.get('source', 'cameraHeight')}**" + (
        f", corrected ×{factor:.4f} from the tape (camera-height scale was {(1 / factor - 1) * 100:+.1f} % off)"
        if abs(factor - 1) > 1e-9 else ", no tape correction applied"))
    if not sc or not sc["measurements"]:
        md.append("- Tape check: " + (sc.get("note", "not run") if sc else "not run"))
        return md
    md += ["", "| Measurement | Real (m) | Model (m) | Error | Status |", "|---|---|---|---|---|"]
    for m in sc["measurements"]:
        model = f"{m['model']:.3f}" if m["model"] else "–"
        err = f"{m['errorPct']:+.1f} %" if m["errorPct"] is not None else "–"
        if m["model"] and abs(factor - 1) > 1e-9:
            err += f" (before correction {(m['model'] / factor - m['real']) / m['real'] * 100:+.1f} %)"
        md.append(f"| {m['id']}: {m['description']} | {m['real']:.3f} | {model} | {err} | {m['status']} |")
    return md


FILTER_NAMES = {"opacity": "nearly transparent", "bounds": "outside the space", "oversized": "longer than 1 m",
                "needles": "needles (long thin streaks)", "floaters": "floaters (lonely, in the walking air)"}


def cleanup_section(work: Path) -> list[str]:
    st = _load(work / "clean.json")
    if not st:
        return []
    md = ["", "## Cleanup", "", f"Bounds: {st['bounds']['mode']}.", "",
          "| Filter | Removed | % of raw | Left |", "|---|---|---|---|", f"| raw (trained) | – | – | {st['raw']:,} |"]
    left = st["raw"]
    for name, n in st["removed"].items():
        left -= n
        md.append(f"| {FILTER_NAMES.get(name, name)} | {n:,} | {n / max(st['raw'], 1):.1%} | {left:,} |")
    md += [f"| **final** | {st['raw'] - st['final']:,} | {(st['raw'] - st['final']) / max(st['raw'], 1):.1%} | "
           f"**{st['final']:,}** |", "",
           "See what was removed: `filters.png` (top and side view: red = needles, orange = floaters, blue = cameras) "
           "and `removed.ply` (open it in any splat viewer, e.g. SuperSplat)."]
    if st["removed"].get("bounds", 0) > 0.3 * st["raw"]:
        md.append(f"⚠️ {st['removed']['bounds'] / st['raw']:.0%} of splats were outside the bounds: check that no walls "
                  "or rooms are missing, else raise cleanMargin.")
    return md


def grid_section(work: Path) -> list[str]:
    st = _load(work / "grid.json")
    if not st:
        return []
    g = st["gaps"]
    md = ["", "## Walkable map", "", "| Metric | Value |", "|---|---|",
          f"| Cell size | {st['cellSize'] * 100:.0f} cm |",
          f"| Walkable floor | {st['walkableM2']} m² in {st['areas']} connected area(s) |",
          f"| Stray islands removed | {st['islandsRemoved']} ({st['islandsRemovedM2']} m²) |",
          f"| Floor out of a walker's reach (gaps < 0.5 m, corners) | {st['outOfReachM2']} m² |",
          f"| Manual blockers | {st['blockers']} ({st['blockedCells']} cells) |",
          f"| ⚠️ Walkable but > {g['farThresholdM']:g} m from every camera | {g['farFromCamerasM2']} m² (orange in gaps.png) |",
          f"| ⚠️ Narrow necks (< {g['neckWidthM']:g} m) off the camera path | {g['narrowNecks']} ({g['narrowNecksM2']} m², red) |"]
    if g["farFromCamerasM2"] > 0 or g["narrowNecks"]:
        md += ["", "Check the flagged spots in the viewer: glass, mirrors and plain walls can leave a wall out of the map. "
               "Fix with a blocker in capture.json and `FROM=grid` (see README, \"Fixing the walkable map\")."]
    return md


def _mb(path: Path) -> str:
    return f"{path.stat().st_size / 1e6:.1f} MB" if path.exists() else "n/a"


def build_report(work: Path, scene_dir: Path) -> tuple[str, Image.Image]:
    if (work / "ingest.json").exists():  # ARKit bundle run (M4): its own report; the video report below is unchanged
        return build_arkit_report(work, scene_dir)
    scene = read_scene(scene_dir / "scene.json")
    grid = load_grid_png(scene["grid"], scene_dir / scene["grid"]["url"])
    layout = json.loads((scene_dir / scene["layout"]["url"]).read_text()) if "layout" in scene else None
    frames = len(list((work / "images").glob("*.jpg"))) if (work / "images").exists() else 0
    model_txt = work / "model.txt"
    if model_txt.exists() and frames:
        model = Path(model_txt.read_text().split()[-1])
        registered = f"{count_registered(model / 'images.bin') / frames:.0%} of {frames} frames"
    else:
        registered = "n/a (existing COLMAP dataset)"
    raw, clean = work / "raw.ply", work / "clean.ply"
    gaussians = (f"{ply_vertex_count(raw):,} → {ply_vertex_count(clean):,}"
                 if raw.exists() and clean.exists() else "n/a")
    visual = json.loads((work / "clean.json").read_text()).get("visual") if (work / "clean.json").exists() else None
    if visual:
        gaussians += f" ({visual:,} in the viewer: window views and floor reflections kept)"
    scale = float(np.linalg.norm(scene_matrix(scene)[:3, 0]))

    obstacle = layout_obstacles(grid, layout) if layout else np.zeros_like(grid.free)
    holes = floor_holes(grid.free, obstacle)
    images_txt = work / "sparse_txt" / "images.txt"
    path_xz = (apply_matrix(scene_matrix(scene), np.array([p.center for p in read_images_txt(images_txt)]))[:, [0, 2]]
               if images_txt.exists() else np.empty((0, 2)))
    cell2 = grid.cell ** 2
    timings = parse_timings((work / "timings.txt").read_text()) if (work / "timings.txt").exists() else {}
    rows = [
        ("Frames used", str(frames) if frames else "n/a"),
        ("Registered (COLMAP)", registered),
        ("Gaussians (raw → clean)", gaussians),
        ("splat.spz / phone", f"{_mb(scene_dir / 'splat.spz')} / {_mb(scene_dir / 'splat-mobile.spz')}"),
        ("Scale", f"{scale:.4f} m per model unit"),
        ("Ceiling", f"{layout['ceilingHeight']:.2f} m" if layout else "n/a"),
        ("Walkable floor", f"{grid.free.sum() * cell2:.1f} m²"),
        ("Walls / objects", f"{len(layout['walls'])} / {len(layout['objects'])}" if layout else "n/a"),
        ("Unexplained floor holes", f"{holes.sum() * cell2:.2f} m² (red in coverage.png)"),
        ("Processing time", f"{sum(timings.values()) / 60:.1f} min"),
    ]
    md = [f"# Reconstruction report: {scene.get('name', scene_dir.name)}", "", "| Metric | Value |", "|---|---|"]
    md += [f"| {k} | {v} |" for k, v in rows]
    md += scale_section(work, scene)
    md += cleanup_section(work)
    md += grid_section(work)
    md += ["", "## Per-step seconds (last run of each step)", "", "| Step | Seconds |", "|---|---|"]
    md += [f"| {k} | {v} |" for k, v in timings.items()]
    md += ["", "Coverage map: white = walkable, grey = walls/furniture, red = unexplained holes, blue = capture path."]
    return "\n".join(md) + "\n", render_coverage(grid, obstacle, holes, path_xz)


# --- M4: ARKit bundle report (Architecture 6.2 `report.py`: branch on input type) ----------------------------------

def _fmt(v, unit="", nd=3):
    return "n/a" if v is None else (f"{v:.{nd}f}{unit}" if isinstance(v, float) else f"{v}{unit}")


def marker_consistency(bundle_dir: Path, used: list[str]) -> list[dict]:
    """Spread of each marker's observed world position across the used keyframes (a drift indicator; markers are
    fixed in the room). Uses only the marker origin, so it does not depend on the provisional corner order."""
    from namma.bundle import read_jsonl
    obs = [m for m in read_jsonl(bundle_dir / "markers.jsonl") if m["frameId"] in set(used)]
    out = []
    for mid in sorted({m["markerId"] for m in obs}):
        pos = np.array([m["worldFromMarker"][12:15] for m in obs if m["markerId"] == mid])
        spread = float(np.linalg.norm(pos - pos.mean(axis=0), axis=1).max()) if len(pos) > 1 else None
        sizes = sorted({tuple(m["size"]) for m in obs if m["markerId"] == mid})
        out.append({"markerId": mid, "observations": len(pos), "maxSpreadM": spread, "sizes": [list(x) for x in sizes]})
    return out


def _train_dir(work: Path) -> Path:
    """The splat the package uses: train-final/ in venue mode (M6), else train/."""
    return work / "train-final" if (work / "final.json").exists() else work / "train"


def arkit_quality(work: Path) -> dict:
    """scene.json `quality`: only values that were actually measured (no zeros standing in for unknowns)."""
    q = {}
    m = _load(_train_dir(work) / "metrics.json") or _load(work / "metrics.json")
    held = (m or {}).get("heldout") or {}
    for key in ("psnr", "ssim", "lpips"):
        if isinstance(held.get(key), (int, float)):
            q[key] = round(float(held[key]), 4)
    sc = _load(work / "scale.json")
    errs = [abs(x["errorPct"]) for x in (sc or {}).get("measurements", []) if x.get("errorPct") is not None]
    if errs:
        q["tapeErrPct"] = round(max(errs), 3)
    gate = _load(work / "drift_gate.json")
    reg = _load(work / "registration.json")
    seam = ((gate or {}).get("after") if (gate or {}).get("decision", {}).get("final") == "refined" else
            (gate or {}).get("before") or (reg or {}).get("signals") or {}).get("seamResidualM")
    if isinstance(seam, (int, float)):
        q["seamResidualM"] = round(float(seam), 5)
    return q


def venue_sections(work: Path, ing: dict) -> list[str]:
    """M6: zones, units and their registration, the drift gate, refinement and pose-set identity."""
    reg, gate, cons = _load(work / "registration.json"), _load(work / "drift_gate.json"), _load(work / "pose_consistency.json")
    md = []
    if ing.get("kind") == "venue" and len(ing.get("zones", [])) > 1:
        md += ["## Venue zones", "", "| Zone | Bundle | Manifest sha256 | Keyframes | Markers | POIs |", "|---|---|---|---|---|---|"]
        md += [f"| {z['zone']}{' (reference: V)' if z['zone'] == ing['referenceZone'] else ''} | `{z['bundle']}` | "
               f"`{z['manifestSha256'][:16]}…` | {z['keyframes']} | {z['markerObservations']} | {z['pois']} |"
               for z in ing["zones"]]
        md += ["", "Identifiers are namespaced `<zone>/<frame id>` (images `<zone>__<file>`); raw records unchanged."]
    if reg:
        md += ["", "## Registration into V (markers + ICP; every parameter provisional, P)", "",
               "| Unit | Status | Via | Markers | ICP overlap (m) | Conditioning | ICP | Reason |", "|---|---|---|---|---|---|---|---|"]
        for u, st in reg["units"].items():
            icp = reg.get("icp", {}).get(u, {})
            md.append(f"| {u} | **{st['status']}** | {st.get('via', '')} | {', '.join(st.get('markers', [])) or '-'} | "
                      f"{_fmt(icp.get('overlapExtentM'), '', 2)} | {_fmt((icp.get('conditioning') or {}).get('minEigen'), '', 4)} | "
                      f"{'accepted' if icp.get('accepted') else ('rejected' if icp else '-')} | "
                      f"{st.get('reason') or icp.get('reason') or ''} |")
        md += ["", "| Constraint | Markers | Sim(3) scale | Tilt (deg) | Residual max (m) | Problems |", "|---|---|---|---|---|---|"]
        md += [f"| {e['a']} ~ {e['b']} | {', '.join(e['markers'])} | {e['scale']} | {e['tiltDeg']} | {e['residualMaxM']} | "
               f"{'; '.join(e['problems']) or 'accepted'} |" for e in reg["edges"] + reg["rejectedEdges"]]
        for c in reg.get("conflicts", []):
            md.append(f"- ⚠️ Conflict: {c['reason']}")
        for l in reg.get("loops", []):
            md.append(f"- Loop closed by {l['edge'][0]} ~ {l['edge'][1]}: {l['translationM']} m / {l['rotationDeg']}°")
        if reg.get("weaklyConditioned"):
            md.append("- Weakly conditioned (fewer than two shared markers): " + ", ".join(" ~ ".join(w) for w in reg["weaklyConditioned"]))
        md += ["", "| Seam | Residual (p90 keyframe, m) | Keyframes | Worst keyframe | Overlap area (m²) |", "|---|---|---|---|---|"]
        md += [f"| {s_['units'][0]} ~ {s_['units'][1]} | {s_['residualM']} | {s_.get('keyframes')} | "
               f"{s_.get('worstKeyframe')} ({s_.get('worstKeyframeM')} m) | {s_.get('overlapAreaM2')} |" for s_ in reg.get("seams", [])]
        sig = reg["signals"]
        md.append(f"\nMarker residual (median, leave-one-out): **{_fmt(sig['markerResidualMedianM'], ' m', 4)}** over "
                  f"{sig['markerResidualObservations']} observations; worst seam **{_fmt(sig['seamResidualM'], ' m', 4)}** "
                  "(target < 0.05 m).")
    if gate:
        d = gate["decision"]
        r = gate.get("refinement", {})
        sig = d["gate"]["signals"]
        md += ["", "## Drift gate and refinement (Architecture 5.4)", "",
               "| Signal | Measured | Limit | Fires |", "|---|---|---|---|"]
        md += [f"| {k} | {_fmt(v, ' m', 4)} | {d['gate']['limits'][k]} m | {'**yes**' if k in d['gate']['fired'] else ('unmeasured' if v is None else 'no')} |"
               for k, v in sig.items()]
        md += ["", f"- Decision: **{d['status']}**; final pose set **{gate['finalPoseSet']}** "
               f"(registered ARKit: {gate['registeredPoseSet']}).", f"- {d['reason']}",
               f"- Refinement: status **{r.get('status')}**, method {r.get('method', 'n/a')}"
               + (f": {r.get('reason')}" if r.get("reason") else "")]
        caps = r.get("capabilities") or {}
        if caps.get("summary"):
            md.append(f"- COLMAP capabilities: {caps['summary']}.")
        st = r.get("stats") or {}
        if st.get("sim3"):
            md.append(f"- model_aligner Sim(3) scale {st['sim3']['scale']:.4f} (limit 1 ± 0.01); BA cost "
                      f"{st.get('baCostPx', {}).get('initial')} -> {st.get('baCostPx', {}).get('final')} px; "
                      f"{st.get('triangulatedPoints')} triangulated points; {st.get('pairs')} matched pairs.")
        dl = r.get("deltas") or {}
        if dl.get("translationM"):
            md.append(f"- BA pose deltas: translation p50 {dl['translationM']['p50']} / p90 {dl['translationM']['p90']} / "
                      f"max {dl['translationM']['max']} m; rotation p90 {dl['rotationDeg']['p90']}°.")
        if gate.get("after"):
            md.append(f"- With the refined poses: marker residual {gate['after']['markerResidualMedianM']} m, seam "
                      f"{gate['after']['seamResidualM']} m (registered: {gate['before']['markerResidualMedianM']} m, "
                      f"{gate['before']['seamResidualM']} m).")
    if cons:
        md += ["", "## Pose-set consistency", "", f"- Final pose set `{cons['poseSet']}`: "
               + ("**every pose-dependent artefact matches**" if cons["ok"] else "**INCONSISTENT**: " + "; ".join(cons["problems"])),
               "- " + ", ".join(f"{k}: `{v}`" for k, v in cons["artefacts"].items())]
    return md


def build_arkit_report(work: Path, scene_dir: Path) -> tuple[str, Image.Image]:
    ing = _load(work / "final.json") or _load(work / "ingest.json")
    prov, qa, sel = ing["provenance"], ing["qa"], ing["selection"]
    venue = ing.get("kind") == "venue"
    tdir = _train_dir(work)
    dsf = work / ("dataset-final" if (work / "final.json").exists() else "dataset")
    scene = read_scene(scene_dir / "scene.json") if (scene_dir / "scene.json").exists() else {}
    col, ver, fuse, al = (_load(work / n) for n in ("colmap.json", "colmap_verify.json", "fuse.json", "align.json"))
    gr, pr, sc = _load(work / "grid.json"), _load(work / "pois_report.json"), _load(work / "scale.json")
    tsf = work / ("train_final_status.txt" if (work / "final.json").exists() else "train_status.txt")
    train_status = tsf.read_text().strip() if tsf.exists() else "not run"
    gate = _load(tdir / "gate.json")
    metrics = _load(tdir / "metrics.json")
    deltas = _load(tdir / "pose_deltas.json")
    md = [f"# Reconstruction report: {scene.get('name', scene_dir.name)} (ARKit bundle)", ""]
    if ing["synthetic"]:
        md += ["> **SYNTHETIC INPUT.** This bundle was generated for testing, not captured on a device. Every number "
               "below describes the pipeline's behaviour on generated data; none is a sensor or accuracy measurement.", ""]
    md += ["## Input", "", "| | |", "|---|---|",
           f"| Bundle | `{prov.get('bundle') or ', '.join(prov.get('zones', []))}` |",
           f"| Venue / zone | {prov.get('venue')} / {prov.get('zone') or ', '.join(prov.get('zones', []))} |",
           f"| Created | {prov.get('createdAt')} |", f"| Device | {(prov.get('device') or {}).get('model', 'n/a')} |",
           f"| Manifest sha256 | `{prov['manifestSha256']}` |",
           f"| Keyframes | {ing['counts']['keyframes']} recorded, **{len(sel['used'])} used** "
           f"(segment policy `{sel['policy']}`, reference segment {sel['referenceSegment']}) |",
           f"| Markers / POIs | {ing['counts']['markerObservations']} observations / {ing['counts']['pois']} dropped |"]
    if sel["excluded"]:
        md += ["", "Excluded keyframes:", ""] + [f"- `{k}`: {v}" for k, v in sel["excluded"].items()]
    if sel.get("unregisteredSegments"):
        md += ["", "⚠️ Several segments are used WITHOUT registration (policy `all`): segment registration is M6."]
    if venue:
        md += [""] + venue_sections(work, ing)
    md += ["", "## Capture QA (all limits provisional, P)", "", "| Gate | Measured | Limit | Result |", "|---|---|---|---|"]
    md += [f"| {g.get('zone', '') + ' ' if g.get('zone') else ''}{g['id']} | {g['measured']} | {g['limit']} | "
           f"{'pass' if g['passed'] else '**FAIL**'} |" for g in qa["gates"]]
    if qa.get("appGates"):
        md += ["", "Phone-side end-of-zone gates (capture_log.csv): " + ", ".join(
            f"{g['id']} {'pass' if g['passed'] else 'FAIL'}" for g in qa["appGates"])]
    if qa.get("appOverrides"):
        md += ["", "Operator overrides: " + "; ".join(qa["appOverrides"])]
    finds = [f for f in ing["findings"] if f["severity"] in ("warning", "omitted")]
    if finds:
        md += ["", "Findings:", ""] + [f"- [{f['severity']}] `{f['path']}`: {f['message']}" for f in finds]
    md += ["", "## Metric consistency", "",
           "- Scale: **1 (ARKit metric)**; no rescaling is ever applied to ARKit input."]
    mk = marker_consistency(Path(prov["bundle"]), sel["used"]) if prov.get("bundle") and not ing.get("namespaced") else []
    if mk:
        md += ["", "| Marker | Observations (used keyframes) | Max position spread | Measured size (m) |", "|---|---|---|---|"]
        md += [f"| {m['markerId']} | {m['observations']} | {_fmt(m['maxSpreadM'], ' m', 4)} | {m['sizes']} |" for m in mk]
    else:
        md.append("- Markers: none observed in the used keyframes.")
    errs = [x for x in (sc or {}).get("measurements", []) if x.get("errorPct") is not None]
    if errs:
        md += ["", "| Tape measurement | Real (m) | Model (m) | Error |", "|---|---|---|---|"]
        md += [f"| {x['id']}: {x['description']} | {x['real']:.3f} | {x['model']:.3f} | {x['errorPct']:+.2f} % |" for x in errs]
        md.append(f"- Tape error (max): **{max(abs(x['errorPct']) for x in errs):.2f} %** (target < 2 %)")
    else:
        md.append("- Tape error: **not measured** (no tape measurements supplied: capture.json `measurements`).")
    md += ["", "## COLMAP model (ARKit poses, LiDAR tracks)", ""]
    if col:
        md += [f"- {col['images']} images, one PINHOLE camera each; poses = the final pose set `{col.get('poseSetId')}` "
               "(no SfM).",
               f"- LiDAR points: {col['points']:,} with tracks of >= {col['config']['minTrack']} keyframes "
               f"(mean {col['trackLength']['mean']}), from {col['samples']:,} high-confidence samples "
               f"({col['afterVoxel']:,} after the {col['config']['voxel']} m voxel filter).",
               "- Rejected observations: " + ", ".join(f"{k} {v:,}" for k, v in col["rejections"].items())]
    if ver:
        cost = (ver.get("colmapReprojection") or {}).get("initialCostPx")
        md += [f"- COLMAP check: model_converter {ver.get('modelConverter', ver.get('colmap'))}; analyzer "
               f"{ver.get('modelAnalyzer')}; reprojection cost computed by COLMAP **{_fmt(cost, ' px', 3) if cost is None else f'{cost:.2e} px'}**; "
               f"cross-reference problems {len(ver['consistency'])}."]
    md += ["", "## Geometry (Open3D TSDF) and alignment", ""]
    if fuse:
        md += [f"- {fuse['method']}: {len(fuse['frames'])} keyframes, {fuse['pixelsIntegrated']:,} high-confidence depth "
               f"pixels, voxel {fuse['voxel']} m, truncation {fuse['sdfTrunc']} m, max depth {fuse['maxDepth']} m -> "
               f"{fuse['vertices']:,} vertices, {fuse['triangles']:,} triangles (`fused.ply`, metres, frame V)."]
    if al:
        md += [f"- Floor (lowest supported surface): y = {al['floorYInV']} m in V, tilt {al['floorTiltDeg']}° (measured, "
               f"not corrected: ARKit is gravity-aligned); yaw {al['yawDeg']}° from {al['yawSource']}; "
               f"eye height {al.get('eyeHeight')} m; floor check {al['floorCheck']}."]
    md += ["", "## Walkable grid", ""]
    if gr:
        md += ["| Metric | Value |", "|---|---|"] + [f"| {k} | {v} |" for k, v in gr.items() if k not in ("options",)]
    md += ["", "## POI reachability", ""]
    if pr:
        md += ["| POI | Source | Reachable | Approach distance | Clearance |", "|---|---|---|---|---|"]
        md += [f"| {r['id']} | {r.get('source')} | {'yes' if r['reachable'] else '**NO**: ' + r['reason']} | "
               f"{_fmt(r.get('approachDistance'), ' m')} | {_fmt(r.get('clearance'), ' m')} |" for r in pr["pois"]]
        md += [f"| {u['id']} | capture | **NOT PLACED**: {u['reason']} | | |" for u in pr.get("unplaced", [])]
        md.append(f"\n{pr['reachable']} of {pr['required']} required POIs reachable.")
    md += ["", "## Training (gsplat 1.5.3 simple_trainer, MCMC + depth + pose + appearance optimisation)", "",
           f"- Status: **{train_status}**"]
    if metrics and metrics.get("heldout"):
        h = metrics["heldout"]
        md.append(f"- Held-out (every 8th frame): PSNR {h.get('psnr')} dB, SSIM {h.get('ssim')}, LPIPS {h.get('lpips')}")
    else:
        md.append("- Held-out PSNR / SSIM / LPIPS: **unavailable** (no trained splat).")
    if gate:
        md.append(f"- Quality gate: **{gate['status']}** (" + "; ".join(f"{c['id']} {c['status']}: {c['detail']}"
                                                                   for c in gate["checks"]) + ")")
        if gate.get("override"):
            md.append(f"- ⚠️ **Gate overridden** on record: {gate['override']['reason']}. The failure stands; this "
                      "scene is not a production result.")
    if deltas:
        md.append(f"- Pose optimisation moved the cameras by median {deltas['translationM']['median']} m / "
                  f"{deltas['rotationDeg']['median']}° (p90 {deltas['translationM']['p90']} m); ARKit poses stay authoritative.")
    md += ["", "## Assets", "", f"- splat.spz / phone: {_mb(scene_dir / 'splat.spz')} / {_mb(scene_dir / 'splat-mobile.spz')} "
           "(budgets: every file < 100 MB, phone splat <= 15 MB)"]
    unavailable = []
    if not errs:
        unavailable.append("tape error (no tape measurements)")
    if not (metrics and metrics.get("heldout")):
        unavailable.append("PSNR / SSIM / LPIPS (no trained splat)")
    unavailable += ["PSNR vs the COLMAP-only reconstruction of the same space (needs a real capture of a space that "
                    "was also filmed for the video pipeline)"]
    if not _load(work / "drift_gate.json"):
        unavailable.append("BA drift-gate signals (no refinement in this mode: REFINE= or several zones run it)")
    if not _load(work / "registration.json") or not (_load(work / "registration.json") or {}).get("seams"):
        unavailable.append("zone-seam residual (only one registration unit, or no measurable overlap)")
    unavailable += [f"{f['path']} ({f['message']})" for f in ing["findings"] if f["severity"] == "omitted"]
    if ing["synthetic"]:
        unavailable.append("every physical accuracy figure: the input is synthetic")
    md += ["", "## Not measured in this run", ""] + [f"- {u}" for u in unavailable]
    timings = parse_timings((work / "timings.txt").read_text()) if (work / "timings.txt").exists() else {}
    if timings:
        md += ["", "## Per-step seconds (last run of each step)", "", "| Step | Seconds |", "|---|---|"]
        md += [f"| {k} | {v} |" for k, v in timings.items()]
    if "grid" in scene:
        grid = load_grid_png(scene["grid"], scene_dir / scene["grid"]["url"])
        path = apply_matrix(scene_matrix(scene), np.array([p.center for p in read_images_txt(dsf / "sparse/0/images.txt")]))[:, [0, 2]] \
            if (dsf / "sparse/0/images.txt").exists() else np.empty((0, 2))
        cov = render_coverage(grid, ~grid.free & np.zeros_like(grid.free), np.zeros_like(grid.free), path)
    else:
        cov = Image.new("RGB", (1, 1))
    return "\n".join(md) + "\n", cov


def _add_arguments(p):
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--scene-dir", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)


def _run(args) -> int:
    text, coverage = build_report(args.work, args.scene_dir)
    args.out.write_text(text)
    coverage.save(args.scene_dir / "coverage.png")
    if (args.work / "ingest.json").exists():  # ARKit: report.md travels with the package; quality = measured only
        from namma.scene import update_optional
        (args.scene_dir / "report.md").write_text(text)
        q = arkit_quality(args.work)
        if q:
            update_optional(args.scene_dir / "scene.json", quality=q)
        else:
            update_optional(args.scene_dir / "scene.json", remove=("quality",))
    print(text)
    return 0


COMMANDS.append(("report", _add_arguments, _run))
