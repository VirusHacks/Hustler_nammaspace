"""Static scene distribution (Architecture 5.8 and 7 "Rollback"; M5-A): scenes/index.json, publish, rollback, validate.

There is no server. The one published scene list is `viewer/public/scenes/index.json`, which the viewer serves at
`<site>/scenes/index.json` (contract: shared/schemas/scene-index.schema.json, cases in
shared/fixtures/contracts/scene-index.json). Legacy (unversioned) entries such as `demo` keep their Round 1 meaning:
`scenes/<name>/scene.json`. Versioned entries name immutable package folders `scenes/<venue>/v<N>/` (made by
package.py) and an `active` pointer:

    publish   verify the package (checksums, references, required files, budgets), decide its channel, append it
              to the venue's versions and (by default) make it active. Production refuses synthetic, gate-failed,
              gate-overridden or gate-unknown packages, and partial captures unless the operator acknowledges them.
    rollback  move `active` to an earlier listed version. Packages are never touched.
    validate  re-check the whole index and every listed package; with --dist, also the built site.

Every index change is validated first and written atomically (temporary file + rename) under a lock file, so a
reader sees the old or the new index, never a half-written one.
"""

import copy
import hashlib
import json
import os
import re
import stat
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import jsonschema

from namma.cli import COMMANDS
from namma.contracts import REPO, grid_bounds_problems
from namma.package import MAX_FILE_BYTES, MAX_MOBILE_SPLAT_BYTES, VENUE_ID, verify_package

SCHEMA = REPO / "shared" / "schemas" / "scene-index.schema.json"
DEFAULT_INDEX = REPO / "viewer" / "public" / "scenes" / "index.json"
DEFAULT_SCENES_ROOT = REPO / "scenes"
DEFAULT_LEGACY_ROOT = REPO / "viewer" / "public" / "scenes"
VERSION_PARAM = re.compile(r"^[1-9][0-9]{0,5}$")       # ?v= / deep-link version, as text
SCENE_NAME = re.compile(r"^[a-z0-9]+([-_][a-z0-9]+)*$")
DEV_ONLY_LABELS = ("synthetic", "gate-failed", "gate-overridden", "gate-unknown", "drift-gate-failed")
ACK_LABELS = ("partial", "coverage-unknown", "drift-gate-incomplete")
# M6 drift gate (D-M6A-R2 M6R2-5): fired without an accepted refinement = an unresolved quality violation
# (refused in production); BA unmeasured or timed out = shipped as the ARKit-pose version only with an explicit ack.
DRIFT_FAILED = ("fired-fallback", "fired-rejected")
DRIFT_INCOMPLETE = ("incomplete", "timeout", "not-fired-ba-unmeasured")
EDITOR_API = "/__namma/editor"                          # viewer/src/editor/save-server.js API_PREFIX


class ReleaseError(RuntimeError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


# --- the index contract ---------------------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _validator():
    s = json.loads(SCHEMA.read_text())
    cls = jsonschema.validators.validator_for(s)
    return cls(s, format_checker=cls.FORMAT_CHECKER)


def index_problems(index) -> list[tuple[str, str]]:
    """(code, message) pairs; empty = valid. Codes are shared with the viewer and the app (fixture `codes`)."""
    out = [("schema", f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}")
           for e in sorted(_validator().iter_errors(index), key=lambda e: list(map(str, e.absolute_path)))]
    if out:
        return out
    names = [s["name"] for s in index["scenes"]]
    for n in sorted({n for n in names if names.count(n) > 1}):
        out.append(("duplicate-name", f"scene {n!r} is listed more than once"))
    if index["default"] not in names:
        out.append(("default", f"default {index['default']!r} is not a listed scene"))
    for s in index["scenes"]:
        if "versions" not in s:
            continue
        name = s["name"]
        if not VENUE_ID.match(name):
            out.append(("venue-id", f"{name}: a versioned scene name must be a capture venue slug (no underscore)"))
        nums = [v["version"] for v in s["versions"]]
        if any(b <= a for a, b in zip(nums, nums[1:])):
            out.append(("version-order", f"{name}: versions must be strictly increasing, got {nums}"))
        if s["active"] not in nums:
            out.append(("active", f"{name}: active version {s['active']} is not listed"))
        for v in s["versions"]:
            if v["path"] != f"{name}/v{v['version']}/":
                out.append(("path", f"{name} v{v['version']}: path must be {name}/v{v['version']}/, got {v['path']!r}"))
            if v["channel"] == "production":
                bad = [lab for lab in v["labels"] if lab in DEV_ONLY_LABELS]
                if bad:
                    out.append(("production-label", f"{name} v{v['version']}: {', '.join(bad)} cannot be production"))
                if any(lab in ACK_LABELS for lab in v["labels"]) and not v.get("partialAck"):
                    out.append(("partial-ack", f"{name} v{v['version']}: a partial capture in production needs partialAck"))
    return out


def check_index(index) -> dict:
    problems = index_problems(index)
    if problems:
        raise ReleaseError([f"[{c}] {m}" for c, m in problems])
    return index


def production_view(index: dict) -> tuple[dict | None, list[str], str | None]:
    """The index a production build deploys: development versions removed, venues whose active version is
    development removed. Returns (view or None, dropped items, error code)."""
    out, dropped, keep = copy.deepcopy(index), [], []
    for s in out["scenes"]:
        if "versions" not in s:
            keep.append(s)
            continue
        active = next(v for v in s["versions"] if v["version"] == s["active"])
        if active["channel"] != "production":
            dropped.append(s["name"])
            continue
        dropped += [f"{s['name']}/v{v['version']}" for v in s["versions"] if v["channel"] != "production"]
        s["versions"] = [v for v in s["versions"] if v["channel"] == "production"]
        keep.append(s)
    out["scenes"] = keep
    if out["default"] not in {s["name"] for s in keep}:
        return None, dropped, "default-not-production"
    return out, dropped, None


class ResolveError(LookupError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def resolve(index: dict, scene: str | None = None, version: str | None = None) -> dict:
    """Which folder a viewer URL or deep link opens. `scene`/`version` are text exactly as received."""
    name = index["default"] if scene is None else scene
    if not SCENE_NAME.match(name) or len(name) > 64:
        raise ResolveError("invalid-scene", f"{name!r} is not a scene id")
    entry = next((s for s in index["scenes"] if s["name"] == name), None)
    if entry is None:
        raise ResolveError("unknown-scene", f"scene {name!r} is not listed")
    if "versions" not in entry:
        if version is not None:
            raise ResolveError("not-versioned", f"scene {name!r} has no versions")
        return {"name": name, "path": f"{name}/", "versioned": False}
    if version is not None and not VERSION_PARAM.match(version):
        raise ResolveError("invalid-version", f"{version!r} is not a version number")
    n = entry["active"] if version is None else int(version)
    v = next((x for x in entry["versions"] if x["version"] == n), None)
    if v is None:
        raise ResolveError("unknown-version", f"{name} v{n} is not listed")
    return {"name": name, "path": v["path"], "versioned": True, "version": n, "active": n == entry["active"],
            "contentHash": v["contentHash"], "channel": v["channel"]}


# --- packages -------------------------------------------------------------------------------------------------------

def _labels(build: dict) -> list[str]:
    prov = build.get("provenance") or {}
    labels = []
    if (prov.get("input") or {}).get("synthetic") is not False:
        labels.append("synthetic")          # missing provenance is never assumed to be a real capture
    gate = prov.get("qualityGate")
    if not gate:
        labels.append("gate-unknown")
    else:
        if gate.get("status") != "passed":
            labels.append("gate-failed")
        if gate.get("override"):
            labels.append("gate-overridden")
    cov = prov.get("coverage")
    if cov is None:
        labels.append("coverage-unknown")
    elif not cov.get("complete"):
        labels.append("partial")
    drift = (prov.get("driftGate") or {}).get("status")
    if drift in DRIFT_FAILED:
        labels.append("drift-gate-failed")
    elif drift in DRIFT_INCOMPLETE:
        labels.append("drift-gate-incomplete")
    return labels


def package_problems(version_dir: Path, venue: str, version: int, production: bool) -> list[str]:
    """verify_package + identity + required artefacts + hosting budgets (+ production artefacts)."""
    version_dir = Path(version_dir)
    if not (version_dir / "build.json").is_file():
        return [f"{version_dir}: build.json missing (not a package)"]
    try:
        build = json.loads((version_dir / "build.json").read_text())
        scene = json.loads((version_dir / "scene.json").read_text())
    except (OSError, json.JSONDecodeError) as e:
        return [f"{version_dir}: unreadable build.json or scene.json ({e})"]
    problems = [str(p) for p in verify_package(version_dir)]
    if build.get("venue") != venue or build.get("sceneVersion") != version:
        problems.append(f"build.json says {build.get('venue')} v{build.get('sceneVersion')}, expected {venue} v{version}")
    listed = {e["path"]: e["bytes"] for e in build.get("files", [])}
    need = ["scene.json", scene.get("splat", {}).get("url")]
    if production:
        need += [scene.get("splat", {}).get("mobileUrl"), (scene.get("grid") or {}).get("url"),
                 (scene.get("pois") or {}).get("url"), "report.md"]
        for key, label in (("mobileUrl", "a mobile splat"),):
            if not scene.get("splat", {}).get(key):
                problems.append(f"production needs {label} (scene.json splat.{key})")
        for key in ("grid", "pois"):
            if not scene.get(key):
                problems.append(f"production needs scene.json {key}")
    for rel in [n for n in need if n]:
        if rel not in listed:
            problems.append(f"required file {rel} is not in the package")
    mobile = scene.get("splat", {}).get("mobileUrl")
    for rel, size in listed.items():
        if size >= MAX_FILE_BYTES:
            problems.append(f"{rel} is {size / 1e6:.1f} MB: every file must be < 100 MB")
        if rel == mobile and size > MAX_MOBILE_SPLAT_BYTES:
            problems.append(f"{rel} is {size / 1e6:.1f} MB: the mobile splat must be <= 15 MB")
    return problems


def version_record(version_dir: Path, venue: str, version: int, channel: str, accept_partial: str | None = None
                   ) -> dict:
    """The index record for one package, or ReleaseError with every reason it cannot be published."""
    production = channel == "production"
    problems = package_problems(version_dir, venue, version, production)
    if problems:
        raise ReleaseError(problems)
    build = json.loads((Path(version_dir) / "build.json").read_text())
    scene = json.loads((Path(version_dir) / "scene.json").read_text())
    labels = _labels(build)
    if production:
        bad = [lab for lab in labels if lab in DEV_ONLY_LABELS]
        if bad:
            raise ReleaseError([f"{venue} v{version} cannot be a production release: {', '.join(bad)} "
                                "(publish it with --channel development; it stays labelled)"])
        if any(lab in ACK_LABELS for lab in labels) and not accept_partial:
            cov = (build.get("provenance") or {}).get("coverage")
            raise ReleaseError([f"{venue} v{version} is not a complete capture ({describe_coverage(cov)}); publishing "
                                "it to production needs --accept-partial \"<reason>\" and it stays labelled partial"])
    rec = {"version": version, "path": f"{venue}/v{version}/", "contentHash": build["contentHash"],
           "totalBytes": build.get("totalBytes", 0), "channel": channel, "labels": labels,
           "lineage": (build.get("lineage") or {}).get("id", f"{venue}/L1"),
           "publishedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "ar": bool(scene.get("ar"))}
    if accept_partial and any(lab in ACK_LABELS for lab in labels):
        rec["partialAck"] = accept_partial
    cov = (build.get("provenance") or {}).get("coverage")
    if cov is not None:
        rec["coverage"] = {k: cov.get(k) for k in ("complete", "keyframesTotal", "keyframesUsed", "excludedSegments",
                                                   "poisRecorded", "poisPublished", "excludedPois", "qaGatesFailed")}
        for k in ("zones", "unresolvedZones", "unresolvedUnits"):   # M6 venues: shown by the viewer's footer
            if cov.get(k) is not None:
                rec["coverage"][k] = cov[k]
    return rec


def describe_coverage(cov: dict | None) -> str:
    if cov is None:
        return "coverage unknown: the package predates coverage records"
    parts = [f"{cov.get('keyframesUsed')} of {cov.get('keyframesTotal')} keyframes used"]
    if cov.get("unresolvedUnits") is not None:   # M6 venue coverage
        if cov.get("unresolvedZones"):
            parts.append(f"zones {cov['unresolvedZones']} UNRESOLVED (not registered, not in the reconstruction)")
        rest = [u for u in cov.get("unresolvedUnits", []) if u.split("/s")[0] not in (cov.get("unresolvedZones") or [])]
        if rest:
            parts.append(f"segments {rest} UNRESOLVED (not registered, not in the reconstruction)")
    elif cov.get("excludedSegments"):
        parts.append(f"segments {cov['excludedSegments']} excluded (unregistered until M6)")
    if cov.get("excludedPois") is None:
        parts.append("POI coverage unknown")
    elif cov.get("excludedPois"):
        parts.append(f"POIs not published: {', '.join(cov['excludedPois'])}")
    if cov.get("qaGatesFailed"):
        parts.append(f"QA gates failed: {', '.join(cov['qaGatesFailed'])}")
    return "; ".join(parts)


def lineage_problems(scenes_root: Path, entry: dict) -> list[str]:
    """Versions of one lineage must share the grid block exactly (D-GRID G-2); different lineages may differ."""
    out, seen = [], {}
    for v in entry.get("versions", []):
        d = Path(scenes_root) / v["path"]
        try:
            grid = (json.loads((d / "scene.json").read_text()).get("grid"))
        except (OSError, json.JSONDecodeError):
            continue
        lid = v.get("lineage", f"{entry['name']}/L1")
        if lid in seen:
            prev_n, prev_grid = seen[lid]
            if (prev_grid is None) != (grid is None):
                out.append(f"{entry['name']} v{v['version']}: lineage {lid} grid presence differs from v{prev_n}")
            elif grid is not None:
                out += [f"{entry['name']} v{v['version']} (lineage {lid}, vs v{prev_n}): {p}"
                        for p in grid_bounds_problems(prev_grid, grid)]
        else:
            seen[lid] = (v["version"], grid)
    return out


# --- atomic index updates ---------------------------------------------------------------------------------------------

def load_index(path: Path) -> dict:
    return check_index(json.loads(Path(path).read_text()))


def write_index_atomic(path: Path, index: dict) -> None:
    """Validate, then replace `path` atomically under an exclusive lock file."""
    check_index(index)
    path = Path(path)
    lock = path.with_name(path.name + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        raise ReleaseError([f"{lock} exists: another release is running (delete it if it is stale)"]) from None
    try:
        os.write(fd, str(os.getpid()).encode())
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        with open(tmp, "w") as f:
            f.write(json.dumps(index, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        os.close(fd)
        os.unlink(lock)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def publish(index_path: Path, scenes_root: Path, venue: str, version: int, channel: str = "production",
            accept_partial: str | None = None, activate: bool = True, title: str | None = None,
            legacy_root: Path | None = None) -> dict:
    index = load_index(index_path)
    if legacy_root is not None and (Path(legacy_root) / venue).is_dir():
        raise ReleaseError([f"{venue}: a legacy scene folder {Path(legacy_root) / venue} has the same name"])
    entry = next((s for s in index["scenes"] if s["name"] == venue), None)
    if entry is not None and "versions" not in entry:
        raise ReleaseError([f"{venue} is a legacy (unversioned) scene in the index"])
    if entry is not None and any(v["version"] == version for v in entry["versions"]):
        raise ReleaseError([f"{venue} v{version} is already published (versions are immutable)"])
    if entry is not None and version < max(v["version"] for v in entry["versions"]):
        raise ReleaseError([f"{venue} v{version} is older than the newest published version"])
    rec = version_record(Path(scenes_root) / venue / f"v{version}", venue, version, channel, accept_partial)
    new = copy.deepcopy(index)
    if entry is None:
        new["scenes"].append({"name": venue, "title": title or venue, "active": version, "versions": [rec],
                              "history": [{"action": "publish", "at": _now(), "version": version, "from": None,
                                           "to": version}]})
    else:
        e = next(s for s in new["scenes"] if s["name"] == venue)
        old = e["active"]
        e["versions"].append(rec)
        if title:
            e["title"] = title
        if activate:
            e["active"] = version
        e.setdefault("history", []).append({"action": "publish", "at": _now(), "version": version, "from": old,
                                            "to": e["active"]})
    problems = lineage_problems(scenes_root, next(s for s in new["scenes"] if s["name"] == venue))
    if problems:
        raise ReleaseError(problems)
    write_index_atomic(index_path, new)
    return rec


def rollback(index_path: Path, scenes_root: Path, venue: str, to: int | None = None, reason: str | None = None) -> int:
    """Point `active` at an earlier listed version (default: the newest one below active). Packages untouched."""
    index = load_index(index_path)
    entry = next((s for s in index["scenes"] if s["name"] == venue and "versions" in s), None)
    if entry is None:
        raise ReleaseError([f"{venue} is not a versioned scene in the index"])
    cur = entry["active"]
    if to is None:
        lower = [v["version"] for v in entry["versions"] if v["version"] < cur]
        if not lower:
            raise ReleaseError([f"{venue}: no earlier version than v{cur} to roll back to"])
        to = max(lower)
    target = next((v for v in entry["versions"] if v["version"] == to), None)
    if target is None:
        raise ReleaseError([f"{venue} v{to} is not listed (rollback only moves between published versions)"])
    if to == cur:
        raise ReleaseError([f"{venue} v{to} is already active"])
    problems = package_problems(Path(scenes_root) / target["path"], venue, to, target["channel"] == "production")
    if not problems:
        build = json.loads((Path(scenes_root) / target["path"] / "build.json").read_text())
        if build["contentHash"] != target["contentHash"]:
            problems.append(f"{venue} v{to}: package content hash does not match the index")
    if problems:
        raise ReleaseError([f"cannot roll back to v{to}: {p}" for p in problems])
    new = copy.deepcopy(index)
    e = next(s for s in new["scenes"] if s["name"] == venue)
    e["active"] = to
    event = {"action": "rollback", "at": _now(), "from": cur, "to": to}
    if reason:
        event["reason"] = reason
    e.setdefault("history", []).append(event)
    write_index_atomic(index_path, new)
    return to


# --- whole-release validation ---------------------------------------------------------------------------------------

def _dist_problems(dist: Path, view: dict, scenes_root: Path) -> list[str]:
    out = []
    dist = Path(dist)
    if not (dist / "index.html").is_file():
        return [f"{dist}: no index.html (run npm run build)"]
    html = (dist / "index.html").read_text()
    if re.search(r'(src|href)="/(?!/)', html):
        out.append("index.html uses root-absolute asset paths: the site would break under a sub-path")
    try:
        deployed = json.loads((dist / "scenes" / "index.json").read_text())
    except (OSError, json.JSONDecodeError) as e:
        return out + [f"dist/scenes/index.json unreadable: {e}"]
    if deployed != view:
        out.append("dist/scenes/index.json differs from the expected deployed index (rebuild after releasing)")
    allowed = set()
    for s in view["scenes"]:
        if "versions" not in s:
            if not (dist / "scenes" / s["name"] / "scene.json").is_file():
                out.append(f"dist: legacy scene {s['name']}/scene.json missing")
            continue
        for v in s["versions"]:
            allowed.add(v["path"].rstrip("/"))
            d = dist / "scenes" / v["path"]
            if not d.is_dir():
                out.append(f"dist: {v['path']} missing")
                continue
            out += [f"dist {v['path']}: {p}" for p in package_problems(d, s["name"], v["version"],
                                                                    v["channel"] == "production")]
            b = json.loads((d / "build.json").read_text())
            if b.get("contentHash") != v["contentHash"]:
                out.append(f"dist {v['path']}: content hash differs from the index")
    for vdir in (dist / "scenes").glob("*/v*"):
        rel = vdir.relative_to(dist / "scenes").as_posix()
        if vdir.is_dir() and re.fullmatch(r"[^/]+/v\d+", rel) and rel not in allowed:
            out.append(f"dist: {rel}/ is deployed but not in the deployed index (development or unpublished package)")
    for p in dist.rglob("*"):
        if p.is_file():
            if p.stat().st_size >= MAX_FILE_BYTES:
                out.append(f"dist: {p.relative_to(dist)} is >= 100 MB")
            if p.suffix in (".js", ".html") and EDITOR_API.encode() in p.read_bytes():
                out.append(f"dist: {p.relative_to(dist)} contains the development editor API ({EDITOR_API})")
    return out


def validate_release(index_path: Path, scenes_root: Path, channel: str = "production", dist: Path | None = None,
                     legacy_root: Path | None = None) -> tuple[list[str], list[str]]:
    """(problems, notes). Everything a release must satisfy; problems empty = releasable."""
    problems, notes = [], []
    try:
        index = load_index(index_path)
    except ReleaseError as e:
        return e.problems, notes
    except (OSError, json.JSONDecodeError) as e:
        return [f"{index_path}: {e}"], notes
    for s in index["scenes"]:
        if "versions" not in s:
            if legacy_root is not None and not (Path(legacy_root) / s["name"] / "scene.json").is_file():
                problems.append(f"legacy scene {s['name']}: {Path(legacy_root) / s['name']}/scene.json missing")
            continue
        if legacy_root is not None and (Path(legacy_root) / s["name"]).is_dir():
            problems.append(f"{s['name']}: also a legacy scene folder in {legacy_root}")
        for v in s["versions"]:
            d = Path(scenes_root) / v["path"]
            pp = package_problems(d, s["name"], v["version"], v["channel"] == "production")
            problems += [f"{s['name']} v{v['version']}: {p}" for p in pp]
            if not pp:
                b = json.loads((d / "build.json").read_text())
                if b["contentHash"] != v["contentHash"]:
                    problems.append(f"{s['name']} v{v['version']}: package content hash differs from the index")
                if _labels(b) != v["labels"]:
                    problems.append(f"{s['name']} v{v['version']}: labels {v['labels']} differ from the package's "
                                    f"{_labels(b)}")
                writable = [p.relative_to(d).as_posix() for p in d.rglob("*")
                            if p.is_file() and p.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)]
                if writable:
                    notes.append(f"{s['name']} v{v['version']}: {len(writable)} file(s) are writable "
                                 "(packages are made read-only; was it copied?)")
            if v["channel"] == "development" or v["labels"]:
                notes.append(f"{s['name']} v{v['version']}: {v['channel']}"
                             f"{' [' + ', '.join(v['labels']) + ']' if v['labels'] else ''}")
        problems += lineage_problems(scenes_root, s)
    if channel == "production":
        view, dropped, err = production_view(index)
        if err:
            problems.append(f"[{err}] the default scene {index['default']!r} has no production version")
        notes += [f"not deployed in production: {d}" for d in dropped]
    else:
        view = {**index, "channel": "development"}   # a development build labels its deployed index
    if dist is not None and view is not None:
        problems += _dist_problems(dist, view, scenes_root)
    return problems, notes


# --- CLI --------------------------------------------------------------------------------------------------------------

def _args(p):
    sub = p.add_subparsers(dest="action", required=True)
    for name in ("publish", "rollback", "validate", "status"):
        a = sub.add_parser(name)
        a.add_argument("--index", type=Path, default=DEFAULT_INDEX)
        a.add_argument("--scenes-root", type=Path, default=DEFAULT_SCENES_ROOT)
        a.add_argument("--legacy-root", type=Path, default=DEFAULT_LEGACY_ROOT,
                       help="folder holding the legacy (unversioned) scenes")
        if name in ("publish", "rollback"):
            a.add_argument("--venue", required=True)
        if name == "publish":
            a.add_argument("--version", type=int, required=True)
            a.add_argument("--channel", choices=("production", "development"), default="production")
            a.add_argument("--accept-partial", metavar="REASON",
                           help="publish an incomplete capture to production (it stays labelled partial)")
            a.add_argument("--no-activate", action="store_true", help="list the version without making it active")
            a.add_argument("--title")
        if name == "rollback":
            a.add_argument("--to", type=int, help="version to activate (default: the newest one below active)")
            a.add_argument("--reason")
        if name == "validate":
            a.add_argument("--channel", choices=("production", "development"), default="production")
            a.add_argument("--dist", type=Path, help="also check a built site (viewer/dist)")


def _status(index: dict) -> None:
    for s in index["scenes"]:
        if "versions" not in s:
            print(f"{s['name']:<20} legacy{' (synthetic)' if s.get('synthetic') else ''}")
            continue
        for v in s["versions"]:
            mark = "*" if v["version"] == s["active"] else " "
            print(f"{s['name']:<20}{mark}v{v['version']:<4} {v['channel']:<12} {v['contentHash'][:12]} "
                  f"{v.get('totalBytes', 0) / 1e6:7.2f} MB  {','.join(v['labels']) or '-'}")


def _run(args) -> int:
    try:
        if args.action == "publish":
            rec = publish(args.index, args.scenes_root, args.venue, args.version, args.channel, args.accept_partial,
                          not args.no_activate, args.title, args.legacy_root)
            print(f"published {args.venue} v{args.version} ({rec['channel']}"
                  f"{', ' + ', '.join(rec['labels']) if rec['labels'] else ''}) content {rec['contentHash'][:12]}"
                  f"{'' if args.no_activate else ' -> active'}")
        elif args.action == "rollback":
            to = rollback(args.index, args.scenes_root, args.venue, args.to, args.reason)
            print(f"{args.venue}: active version is now v{to} (packages unchanged); rebuild and redeploy")
        elif args.action == "status":
            _status(load_index(args.index))
        else:
            problems, notes = validate_release(args.index, args.scenes_root, args.channel, args.dist,
                                               args.legacy_root)
            for n in notes:
                print(f"-- {n}")
            for p in problems:
                print(f"!! {p}")
            print(f"release ({args.channel}{', dist ' + str(args.dist) if args.dist else ''}): "
                  f"{'OK' if not problems else f'{len(problems)} problem(s)'}")
            return 1 if problems else 0
    except ReleaseError as e:
        for p in e.problems:
            print(f"!! {p}")
        print(f"release {args.action}: refused (index unchanged)")
        return 1
    return 0


def content_hash_of(build: dict) -> str:
    """The build.json content hash rule (package.py), for tests and other platforms."""
    files = sorted(build["files"], key=lambda e: e["path"])
    return hashlib.sha256("".join(f"{e['path']}:{e['sha256']};" for e in files).encode()).hexdigest()


COMMANDS.append(("release", _args, _run))
