"""Multi-zone venue input (M6, Architecture v1.1 5.1, 5.3, 7 stage 3): several zone bundles -> one input in V.

`namma venue-ingest ZONE [ZONE ...]` validates every zone bundle (namma.bundle.load_bundle), then the venue as a
whole, registers every tracking segment of every zone into V (namma.zones) and writes:

  ingest.json        kind "venue": zones (bundle paths + manifest sha256), units and their status, the keyframe
                     selection, and the REGISTERED ARKit pose set (every used keyframe's camera -> V pose)
  registration.json  the full registration record (transforms, residuals, overlap, failures)

Venue checks (errors stop the run; nothing is reconstructed):
  unique zone ids · one venue identity across manifests · no mix of synthetic and device bundles · one depth size ·
  one measured size per marker id across zones (a conflict means two prints share an id or a width was mistyped) ·
  POI ids unique across the venue (POI-1) · the same bundle given twice (identical manifest) · every zone loads
  without error. Warnings: the CLI venue differs from the manifests'; a zone with no marker observation.

Identities. With one zone nothing is renamed (identical to M4). With several zones, deterministically:
  keyframe   "<zone>/<frame id>"         (frames.jsonl ids are only unique inside a bundle)
  image      "<zone>__<file name>"        (dataset images/ is flat; arkit_io.image_name)
  camera/image id  venue-wide position + 1 (zones in input order, then frames.jsonl order)
  marker observation "<zone>/obs-<n>" with frameId namespaced; POI keyframeId namespaced (POI ids stay: POI-1)
  LiDAR point ids are assigned by the COLMAP model of the combined input (arkit_io), as for one zone.
The raw records are kept unchanged (Keyframe.record, `origin` on markers and POIs) and every zone's provenance is
carried into ingest.json, the report and build.json.

The reference zone is the first zone given (or --reference). Its reference segment (most normal-tracking keyframes,
then lowest index) defines V. Every other segment of every zone is a registration UNIT; a unit that cannot be
registered stays UNRESOLVED: its keyframes are excluded with the reason, its POIs cannot be placed (the POI gate
fails the build), and the coverage record marks the release partial. Nothing unregistered enters the reconstruction.
"""

import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path

import numpy as np

from namma.bundle import Bundle, Finding, load_bundle, pose_set_digest
from namma.cli import COMMANDS
from namma.conventions import column_major
from namma.zones import REG_DEFAULTS, register, unit_key

ZONE_ID = re.compile(r"^zone-[0-9]+$")   # the manifest schema's pattern
MARKER_SIZE_TOL_M = 0.001                # (P) one marker id, one measured print size (1 mm)
POSE_SOURCE_REGISTERED = "arkit-registered"


def _err(code, path, msg):
    return Finding("error", code, path, msg)


def venue_findings(zones: list[Bundle], venue: str | None = None) -> list[Finding]:
    """Checks across zones (each zone's own findings are prefixed and added separately)."""
    out = []
    ids = [z.manifest.get("zone") for z in zones]
    for zid in ids:
        if not isinstance(zid, str) or not ZONE_ID.match(zid):
            out.append(_err("zone-id", "manifest.zone", f"zone id {zid!r} is not of the form zone-<n>"))
    for zid in sorted({i for i in ids if ids.count(i) > 1}, key=str):
        out.append(_err("zone-id", "manifest.zone", f"zone id {zid} is used by {ids.count(zid)} bundles: zone ids must "
                        "be unique within a venue"))
    shas = [z.provenance.get("manifestSha256") for z in zones]
    for s in sorted({s for s in shas if s and shas.count(s) > 1}):
        out.append(_err("zone-duplicate", "manifest.json", f"the same bundle (manifest {s[:12]}) is given "
                        f"{shas.count(s)} times"))
    venues = sorted({str(z.manifest.get("venue")) for z in zones})
    if len(venues) > 1:
        out.append(_err("venue", "manifest.venue", f"zones belong to different venues: {', '.join(venues)}"))
    elif venue is not None and venues and venues[0] != venue and venues[0] != "None":
        out.append(Finding("warning", "venue", "manifest.venue", f"the bundles say venue {venues[0]!r}; the scene "
                           f"package is named {venue!r}"))
    synth = {bool(z.synthetic) for z in zones}
    if len(synth) > 1:
        out.append(_err("synthetic", "manifest.synthetic", "a venue cannot mix synthetic test bundles with device "
                        "captures"))
    sizes = {tuple(z.manifest.get("depth", {}).get(k) for k in ("width", "height")) for z in zones}
    if len(sizes) > 1:
        out.append(_err("depth-size", "manifest.depth", f"zones have different depth sizes: {sorted(sizes)}"))
    marker_sizes: dict[str, set] = {}
    for z in zones:
        for m in z.markers:
            marker_sizes.setdefault(m["markerId"], set()).add((z.manifest.get("zone"), tuple(m["size"])))
    for mid, seen in sorted(marker_sizes.items()):
        ws = sorted({s[0] for _, s in seen})
        if ws and ws[-1] - ws[0] > MARKER_SIZE_TOL_M:
            out.append(_err("marker-size", f"markers:{mid}", f"marker {mid} has different measured sizes across "
                            f"zones ({', '.join(f'{w:.4f} m' for w in ws)}): one id must be one print"))
    pois: dict[str, list] = {}
    for z in zones:
        for p in z.pois:
            pois.setdefault(p["id"], []).append(z.manifest.get("zone"))
    for pid, zs in sorted(pois.items()):
        if len(zs) > 1:
            out.append(_err("poi-id", f"pois:{pid}", f"POI id {pid!r} is used in {', '.join(map(str, zs))}: POI ids must "
                            "be unique across the venue (POI-1)"))
    for z in zones:
        if not z.markers:
            out.append(Finding("warning", "markers", f"{z.manifest.get('zone')}:markers.jsonl", "no marker observation: "
                               "this zone can only be the reference zone"))
    return out


def namespaced(zone: str, local: str, multi: bool) -> str:
    return f"{zone}/{local}" if multi else local


def unit_table(zones: list[Bundle]) -> dict:
    """{unit key: {"zone", "segment", "keyframes": [Keyframe normal-tracking, unit-local]}} in zone/segment order."""
    out = {}
    for z in zones:
        zid = z.manifest["zone"]
        for seg in sorted({k.segment for k in z.keyframes}):
            kfs = [k for k in z.keyframes if k.segment == seg and k.tracking == "normal"]
            if kfs:
                out[unit_key(zid, seg)] = {"zone": zid, "segment": seg, "keyframes": kfs}
    return out


def reference_unit(zone: Bundle) -> str | None:
    counts = {}
    for k in zone.keyframes:
        if k.tracking == "normal":
            counts[k.segment] = counts.get(k.segment, 0) + 1
    return unit_key(zone.manifest["zone"], min(counts, key=lambda s: (-counts[s], s))) if counts else None


def combine(zones: list[Bundle], unit_ordinal: dict | None = None) -> Bundle:
    """One Bundle over every zone: namespaced keyframes (zone-local ARKit poses, raw records), markers and POIs.
    Depth and images are read from each zone's own folder (absolute paths)."""
    multi = len(zones) > 1
    kfs, markers, pois = [], [], []
    offset = 0
    for z in zones:
        zid = z.manifest["zone"]
        for k in z.keyframes:
            uk = unit_key(zid, k.segment)
            kfs.append(replace(
                k, id=namespaced(zid, k.id, multi), index=offset + k.index,
                image=str((z.root / k.image).resolve()) if multi else k.image,
                depth=(str((z.root / k.depth).resolve()) if multi else k.depth) if k.depth else None,
                confidence=(str((z.root / k.confidence).resolve()) if multi else k.confidence) if k.confidence else None,
                segment=unit_ordinal.get(uk, -1) if (multi and unit_ordinal is not None) else k.segment,
                zone=zid if multi else None, unit=uk))
        offset += len(z.keyframes)
        for n, m in enumerate(z.markers, start=1):
            markers.append({**m, "frameId": namespaced(zid, m["frameId"], multi),
                            "origin": {"zone": zid, "frameId": m["frameId"], "line": n}})
        for p in z.pois:
            pois.append({**p, "keyframeId": namespaced(zid, p["keyframeId"], multi),
                         "origin": {"zone": zid, "keyframeId": p["keyframeId"]}})
    ref = zones[0]
    manifest = {"venue": ref.manifest.get("venue"), "zone": ref.manifest.get("zone") if not multi else None,
                "zones": [z.manifest.get("zone") for z in zones], "synthetic": all(z.synthetic for z in zones),
                "depth": ref.manifest["depth"], "image": ref.manifest.get("image")}
    findings = [replace(f, path=f"{z.manifest.get('zone')}:{f.path}") if multi else f for z in zones for f in z.findings]
    return Bundle(ref.root, manifest, kfs, markers, pois, [r for z in zones for r in z.log], findings)


def registered_pose_set(combined: Bundle, transforms: dict, used: list[str]) -> dict:
    """camera -> V for every used keyframe: T_V<-unit · (recorded ARKit camera -> unit world). The reference unit's
    poses are copied exactly as recorded (no arithmetic), so a single zone gives the M4 poses bit for bit."""
    out = {}
    for kid in used:
        k = combined.keyframe(kid)
        T = transforms[k.unit]
        out[kid] = list(map(float, k.record["transform"])) if np.array_equal(T, np.eye(4)) else column_major(T @ k.T)
    sha = pose_set_digest(POSE_SOURCE_REGISTERED, out)
    return {"source": POSE_SOURCE_REGISTERED, "id": f"{POSE_SOURCE_REGISTERED}-{sha[:16]}", "sha256": sha,
            "complete": True, "transforms": out,
            "note": "ARKit poses as recorded, each segment moved into V by its registration transform (zones.py)"}


def venue_ingest(paths: list[Path], venue: str | None = None, reference: str | None = None, cfg: dict | None = None,
                 verify_checksums: bool = True, icp: bool = True) -> tuple[dict, dict | None, list[Finding]]:
    """(ingest.json, registration.json, findings). Registration is None when there are errors."""
    zones = [load_bundle(p, verify_checksums=verify_checksums) for p in paths]
    findings = [replace(f, path=f"{z.manifest.get('zone') or z.root.name}:{f.path}") if len(zones) > 1 else f
                for z in zones for f in z.findings]
    findings += venue_findings(zones, venue)
    if reference is not None:
        order = [z.manifest.get("zone") for z in zones]
        if reference not in order:
            findings.append(_err("reference", "--reference", f"{reference} is not one of the zones {order}"))
        else:
            zones.insert(0, zones.pop(order.index(reference)))
    if any(f.severity == "error" for f in findings):
        return {"version": 1, "kind": "venue", "findings": [vars(f) for f in findings]}, None, findings
    units = unit_table(zones)
    ordinal = {u: n for n, u in enumerate(units)}
    combined = combine(zones, ordinal)
    ref = reference_unit(zones[0])
    if ref is None:
        findings.append(_err("reference", zones[0].manifest["zone"], "the reference zone has no normal-tracking keyframe"))
        return {"version": 1, "kind": "venue", "findings": [vars(f) for f in findings]}, None, findings
    multi = len(zones) > 1
    reg_units = {}
    for u, rec in units.items():
        zb = next(z for z in zones if z.manifest["zone"] == rec["zone"])
        local = {k.id for k in rec["keyframes"]}
        obs = [{**m, "ref": namespaced(rec["zone"], f"obs-{n}", multi)} for n, m in enumerate(zb.markers, start=1)
               if m["frameId"] in local]
        reg_units[u] = {"keyframes": rec["keyframes"], "observations": obs}
    depth_source = zones[0]  # all zones share one depth size; Bundle.depth reads the keyframe's own paths
    reg = register(reg_units, ref, bundle=_DepthReader(zones) if icp else None, cfg={**(cfg or {}), "icp": icp})
    reg["zones"] = [z.manifest["zone"] for z in zones]
    status = reg["units"]
    used, excluded = [], {}
    for k in combined.keyframes:
        st = status.get(k.unit, {"status": "unresolved", "reason": "no normal-tracking keyframe in this segment"})
        if k.tracking != "normal":
            excluded[k.id] = f"tracking {k.tracking}"
        elif st["status"] == "unresolved":
            excluded[k.id] = f"segment {k.record['segment']} of {k.unit.split('/s')[0]} is UNRESOLVED ({k.unit}): " \
                             f"{st['reason']}"
        else:
            used.append(k.id)
    transforms = {u: _m(s["transform"]) for u, s in status.items() if "transform" in s}
    pose_set = registered_pose_set(combined, transforms, used)
    if icp and used:
        # The drift-gate signals have ONE definition (refine.signals_for_poses: every keyframe through its own pose);
        # the registration's own seam figures (unit clouds moved rigidly) stay in the record as diagnostics.
        from namma.conventions import matrix_from_column_major
        from namma.refine import signals_for_poses
        sig = signals_for_poses(combined, {"units": {u: {"keyframes": [namespaced(units[u]["zone"], k.id, multi)
                                                                         for k in units[u]["keyframes"]]}
                                                     for u in units}},
                                {k: matrix_from_column_major(v) for k, v in pose_set["transforms"].items()},
                                {k: v for k, v in reg["config"].items() if k in REG_DEFAULTS})
        reg["registrationDiagnostics"] = {"signals": reg["signals"], "seams": reg["seams"]}
        reg["seams"] = sig["seams"]
        reg["signals"] = {"markerResidualMedianM": sig["markerResidualMedianM"],
                          "markerResidualObservations": sig["markerResidualObservations"],
                          "seamResidualM": sig["seamResidualM"], "seamsMeasured": len(sig["seams"]),
                          "localSeamResidualM": sig["localSeamResidualM"],
                          "definition": "refine.signals_for_poses (per-keyframe poses; the drift gate's own)"}
    unresolved = [u for u, s in status.items() if s["status"] == "unresolved"]
    for u in unresolved:
        findings.append(Finding("warning", "unresolved", u, f"UNRESOLVED: {status[u]['reason']}"))
    for e in reg["rejectedEdges"]:
        findings.append(Finding("warning", "registration", f"{e['a']}~{e['b']}", "; ".join(e["problems"])))
    for c in reg["conflicts"]:
        findings.append(Finding("warning", "marker-conflict", c["unit"], c["reason"]))
    for u, r in reg["icp"].items():
        if not r.get("accepted"):
            findings.append(Finding("warning", "icp", u, f"ICP refinement not applied (marker transform kept): "
                                    f"{r.get('reason', 'rejected')}"))
    reg_bytes = json.dumps(reg, sort_keys=True).encode()
    ingest = {
        "version": 1, "kind": "venue", "venue": venue or combined.manifest.get("venue"),
        "synthetic": combined.synthetic, "referenceZone": zones[0].manifest["zone"], "referenceUnit": ref,
        "namespaced": multi,
        "zones": [{"zone": z.manifest["zone"], "bundle": str(z.root.resolve()), "manifestSha256": z.provenance["manifestSha256"],
                   "keyframes": len(z.keyframes), "markerObservations": len(z.markers), "pois": len(z.pois),
                   "provenance": z.provenance, "qa": z.qa} for z in zones],
        "units": {u: {"zone": units[u]["zone"], "segment": units[u]["segment"], "ordinal": ordinal[u],
                      "keyframes": [namespaced(units[u]["zone"], k.id, multi) for k in units[u]["keyframes"]],
                      **{k: v for k, v in status[u].items() if k not in ("transform", "markerTransform", "keyframes")}}
                  for u in units},
        "provenance": {"manifestSha256": hashlib.sha256("".join(z.provenance["manifestSha256"] for z in zones).encode()).hexdigest(),
                       "venue": combined.manifest.get("venue"), "zone": None if multi else zones[0].manifest["zone"],
                       "zones": [z.manifest["zone"] for z in zones], "synthetic": combined.synthetic,
                       "bundle": str(zones[0].root.resolve()) if not multi else None},
        "counts": {"keyframes": len(combined.keyframes), "markerObservations": len(combined.markers),
                   "pois": len(combined.pois), "zones": len(zones), "units": len(units)},
        "findings": [vars(f) for f in findings],
        "qa": zones[0].qa if not multi else {"gates": [dict(g, zone=z.manifest["zone"]) for z in zones for g in z.qa.get("gates", [])]},
        "selection": {"policy": "register", "referenceSegment": ref, "used": used, "excluded": excluded,
                      "segmentsUsed": sorted({combined.keyframe(k).unit for k in used}),
                      "unresolvedUnits": unresolved, "unregisteredSegments": False},
        "registration": {"sha256": hashlib.sha256(reg_bytes).hexdigest(), "signals": reg["signals"]},
        "poseSet": pose_set,
    }
    return ingest, reg, findings


class _DepthReader:
    """Depth for registration clouds from each zone bundle (unit keyframes keep their zone-local paths)."""

    def __init__(self, zones):
        self.zones = zones
        self.depth_size = zones[0].depth_size
        self._by_id = {}
        for z in zones:
            for k in z.keyframes:
                self._by_id.setdefault(id(k), z)

    def depth(self, kf):
        z = self._by_id.get(id(kf))
        return z.depth(kf) if z is not None else None


def _m(values):
    from namma.conventions import matrix_from_column_major
    return matrix_from_column_major(values)


def load_venue_input(ingest: dict) -> Bundle:
    """The combined Bundle a stage reads for a venue ingest.json. The bundles must be the ones ingested (manifest
    sha256 unchanged); `excluded` carries the selection's reasons (POIs on unresolved units say why)."""
    zones = []
    for z in ingest["zones"]:
        b = load_bundle(Path(z["bundle"]), verify_checksums=False)
        if b.errors:
            from namma.bundle import BundleError
            raise BundleError(b)
        if b.provenance["manifestSha256"] != z["manifestSha256"]:
            raise ValueError(f"{z['bundle']}: manifest changed since venue-ingest (rerun the ingest stage)")
        zones.append(b)
    ordinal = {u: rec["ordinal"] for u, rec in ingest["units"].items()}
    combined = combine(zones, ordinal)
    combined.excluded = dict(ingest["selection"]["excluded"])
    combined.provenance = dict(ingest["provenance"])
    return combined


def _args(p):
    p.add_argument("zones", type=Path, nargs="+", help="zone bundle folders; the first is the reference zone (V)")
    p.add_argument("--venue", help="venue id of the scene package (checked against the manifests)")
    p.add_argument("--reference", help="reference zone id (default: the first zone given)")
    p.add_argument("--out", type=Path, required=True, help="ingest.json (kind venue)")
    p.add_argument("--registration", type=Path, required=True, help="registration.json (full record)")
    p.add_argument("--config", type=Path, help="JSON object overriding provisional registration parameters")
    p.add_argument("--no-icp", action="store_true", help="marker registration only (diagnostics)")
    p.add_argument("--no-checksums", action="store_true")


def _run(args) -> int:
    cfg = json.loads(args.config.read_text()) if args.config else None
    unknown = sorted(set(cfg or {}) - set(REG_DEFAULTS))
    if unknown:
        print(f"!! unknown registration parameter(s): {', '.join(unknown)}")
        return 2
    ingest, reg, findings = venue_ingest(args.zones, args.venue, args.reference, cfg, not args.no_checksums,
                                         icp=not args.no_icp)
    for sev in ("error", "warning", "omitted", "info"):
        for f in findings:
            if f.severity == sev:
                print(f)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(ingest, indent=1))
    if reg is None:
        print(f"venue-ingest: REJECTED, {sum(f.severity == 'error' for f in findings)} error(s); nothing was reconstructed")
        return 1
    args.registration.write_text(json.dumps(reg, indent=1))
    sel = ingest["selection"]
    sig = reg["signals"]
    for u, s in reg["units"].items():
        print(f"   {u}: {s['status']}{' via ' + s['via'] if s.get('via') else ''}"
              f"{': ' + s['reason'] if s['status'] == 'unresolved' else ''}")
    print(f"venue-ingest: {len(ingest['zones'])} zone(s), {len(ingest['units'])} unit(s), "
          f"{len(sel['unresolvedUnits'])} unresolved; {len(sel['used'])} of {ingest['counts']['keyframes']} keyframes "
          f"used; marker residual median {sig['markerResidualMedianM']} m, worst seam {sig['seamResidualM']} m; "
          f"pose set {ingest['poseSet']['id']}")
    return 0


COMMANDS.append(("venue-ingest", _args, _run))


# --- AR metadata (Architecture 7 `ar`: per-zone ARWorldMap + worldFromArkit, ar/markers.json) ------------------------

def ar_metadata(ingest: dict, scene: dict) -> dict:
    """Per zone: worldFromArkit = scene matrix · T_V<-unit for the unit holding the zone's LAST keyframe (an
    ARWorldMap is saved at the end of the session, in that tracking episode's world; provisional), and whether a
    genuine world map file exists. Markers: every observed marker's pose in the scene frame (mean of its
    observations through their own keyframes' FINAL poses), size and spread. Nothing is fabricated."""
    from namma.clean import scene_matrix
    from namma.conventions import matrix_from_column_major
    from namma.zones import invert, rot_y, yaw_of
    M = scene_matrix(scene)
    combined = load_venue_input(ingest)
    poses = {k: matrix_from_column_major(v) for k, v in ingest["poseSet"]["transforms"].items()}
    zones = []
    for z in ingest["zones"]:
        kfs = [k for k in combined.keyframes if (k.zone or ingest["zones"][0]["zone"]) == z["zone"] and k.id in poses]
        entry = {"zone": z["zone"], "worldMap": None, "worldFromArkit": None}
        if kfs:
            last = kfs[-1]
            T_V_unit = poses[last.id] @ invert(last.T)  # registered: exactly T_V<-unit; refined: that frame's
            entry.update(unit=last.unit, worldFromArkit=column_major(M @ T_V_unit))
        manifest = json.loads((Path(z["bundle"]) / "manifest.json").read_text())
        listed = {f["path"] for f in manifest.get("files", [])}
        if "worldmap.arworldmap" in listed and (Path(z["bundle"]) / "worldmap.arworldmap").is_file():
            entry["worldMap"] = str(Path(z["bundle"]) / "worldmap.arworldmap")
        else:
            entry["worldMapAbsent"] = next((o["reason"] for o in manifest.get("omitted", [])
                                            if o["path"] == "worldmap.arworldmap"), "not in the bundle")
        zones.append(entry)
    obs = {}
    for m in combined.markers:
        k = combined.keyframe(m["frameId"])
        if k is None or k.id not in poses:
            continue
        W = M @ poses[k.id] @ invert(k.T) @ matrix_from_column_major(m["worldFromMarker"])
        obs.setdefault(m["markerId"], []).append((W, m["size"]))
    markers = []
    for mid, ws in sorted(obs.items()):
        P = np.array([w[:3, 3] for w, _ in ws])
        R = ws[0][0][:3, :3]
        yaw = float(np.mean([yaw_of(w[:3, :3] @ R.T) for w, _ in ws]))  # mean yaw deviation about the first
        T = np.eye(4)
        T[:3, :3] = rot_y(yaw) @ R
        T[:3, 3] = P.mean(axis=0)
        markers.append({"id": mid, "size": ws[0][1], "sceneFromMarker": column_major(T), "observations": len(ws),
                        "spreadM": round(float(np.linalg.norm(P - P.mean(axis=0), axis=1).max()), 4)})
    return {"version": 1, "poseSet": ingest["poseSet"]["id"], "zones": zones, "markers": markers,
            "provisional": "worldFromArkit uses the zone's last tracking segment; marker frames follow CAP-P1/P2 (P)"}


def _ar_args(p):
    p.add_argument("--ingest", type=Path, required=True, help="final.json (FINAL pose set)")
    p.add_argument("--registration", type=Path)
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True, help="work-folder record of the prepared AR metadata")
    p.add_argument("--package-dir", type=Path, help="staging scene: ar/ files + scene.json `ar` only with real world maps")


def _ar_run(args) -> int:
    import shutil
    from namma.scene import read_scene, update_optional
    ingest = json.loads(args.ingest.read_text())
    meta = ar_metadata(ingest, read_scene(args.scene))
    args.out.write_text(json.dumps(meta, indent=1))
    real = [z for z in meta["zones"] if z["worldMap"] and z["worldFromArkit"]]
    if args.package_dir:
        ar_dir = args.package_dir / "ar"
        if ar_dir.exists():
            shutil.rmtree(ar_dir)
        # M9A-1 (corrects M6A-15): measured marker poses are packaged whenever markers were observed, because
        # native relocalisation is marker-first (M8); world maps (and their zone transforms) only when genuine.
        ar = {}
        if real:
            ar_dir.mkdir(parents=True, exist_ok=True)
            entries = []
            for z in real:
                name = f"ar/{z['zone']}.arworldmap"
                shutil.copy2(z["worldMap"], args.package_dir / name)
                entries.append({"worldMap": name, "worldFromArkit": z["worldFromArkit"]})
            ar["zones"] = entries
        if meta["markers"]:
            ar_dir.mkdir(parents=True, exist_ok=True)
            (ar_dir / "markers.json").write_text(json.dumps({"version": 1, "poseSet": meta["poseSet"],
                                                             "markers": meta["markers"]}, indent=1))
            ar["markers"] = "ar/markers.json"
        if ar:
            update_optional(args.scene, ar=ar)
        else:
            update_optional(args.scene, remove=("ar",))
    print(f"ar-prep: {len(meta['zones'])} zone transform(s), {len(meta['markers'])} marker(s) packaged; "
          + (f"{len(real)} genuine world map(s) packaged" if real else
             "no genuine world map in any zone: world-map relocalisation unavailable (prepared in " + str(args.out) + ")"))
    return 0


COMMANDS.append(("ar-prep", _ar_args, _ar_run))
