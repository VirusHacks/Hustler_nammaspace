"""Shared file contracts (shared/schemas): schema validation plus the semantic checks a schema can't express.

Every validator returns a list of `Problem(path, message)`; an empty list means valid. `path` is the dotted field
path (`height.step`, `pois[1].id`) that the JavaScript and Swift validators report too, so the shared contract cases
in shared/fixtures/contracts/cases.json can be checked identically on all three platforms.
"""

import json
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import jsonschema

from namma.cli import COMMANDS

REPO = Path(__file__).resolve().parents[2]
SCHEMAS = REPO / "shared" / "schemas"

CONTRACTS = {  # contract name -> schema file
    "scene": "scene.schema.json",
    "pois": "pois.schema.json",
    "pois-manual": "pois-manual.schema.json",
    "edits": "edits.schema.json",
    "grid": "grid.schema.json",
    "bundle-manifest": "bundle-manifest.schema.json",
    "frame": "frame.schema.json",
    "marker-observation": "marker-observation.schema.json",
    "capture-poi": "capture-poi.schema.json",
}

NAV_DEFAULTS = {"agentRadius": 0.25, "clearance": 0.30, "maxRise": 0.18, "riseWindow": 0.30}
HEIGHT_STEP = 0.02


@dataclass(frozen=True)
class Problem:
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path or '<root>'}: {self.message}"


class ContractError(ValueError):
    def __init__(self, contract: str, problems: list[Problem]):
        self.contract, self.problems = contract, problems
        super().__init__(f"invalid {contract}: " + "; ".join(map(str, problems)))


@lru_cache(maxsize=None)
def schema(contract: str) -> dict:
    return json.loads((SCHEMAS / CONTRACTS[contract]).read_text())


@lru_cache(maxsize=None)
def _validator(contract: str):
    s = schema(contract)
    cls = jsonschema.validators.validator_for(s)
    cls.check_schema(s)
    return cls(s, format_checker=cls.FORMAT_CHECKER)


def _dotted(parts) -> str:
    out = ""
    for p in parts:
        out += f"[{p}]" if isinstance(p, int) else (f".{p}" if out else str(p))
    return out


def _schema_problems(contract: str, obj) -> list[Problem]:
    problems = []
    for e in _validator(contract).iter_errors(obj):
        parts = list(e.absolute_path)
        if e.validator in ("required", "dependentRequired") and isinstance(e.instance, dict):
            wanted = e.validator_value if e.validator == "required" else \
                [k for deps in e.validator_value.values() for k in deps]
            missing = [k for k in wanted if k not in e.instance]
            if missing:
                parts.append(missing[0])
        elif e.validator == "oneOf" and isinstance(e.instance, dict):
            # a blocker that is neither a valid rect nor a valid line: point at the shape key it has
            for key in ("rect", "line"):
                if key in e.instance:
                    parts.append(key)
                    break
        problems.append(Problem(_dotted(parts), e.message))
    return problems


def _rect_problems(items, prefix: str) -> list[Problem]:
    out = []
    for i, it in enumerate(items or []):
        r = it.get("rect") if isinstance(it, dict) else None
        if isinstance(r, list) and len(r) == 4 and all(isinstance(v, (int, float)) for v in r):
            if r[0] > r[2] or r[1] > r[3]:
                out.append(Problem(f"{prefix}[{i}].rect", "expected x0 <= x1 and z0 <= z1"))
    return out


def _finite(obj, path=""):
    """NaN / Infinity can't come from strict JSON, but Python's json module accepts them: reject explicitly."""
    if isinstance(obj, float) and not math.isfinite(obj):
        yield Problem(path, "number must be finite")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _finite(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _finite(v, f"{path}[{i}]")


def _unique_ids(pois, prefix="pois") -> list[Problem]:
    seen, out = set(), []
    for i, p in enumerate(pois or []):
        pid = p.get("id") if isinstance(p, dict) else None
        if isinstance(pid, str):
            if pid in seen:
                out.append(Problem(f"{prefix}[{i}].id", f"duplicate POI id {pid!r}"))
            seen.add(pid)
    return out


ROOM_CATEGORIES = ("room", "zone")


def _segments_cross(a, b, c, d) -> bool:
    """Proper or touching intersection of segments ab and cd (collinear overlap counts)."""
    def orient(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (v > 0) - (v < 0)

    def on(p, q, r):
        return min(p[0], r[0]) <= q[0] <= max(p[0], r[0]) and min(p[1], r[1]) <= q[1] <= max(p[1], r[1])
    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    if o1 != o2 and o3 != o4:
        return True
    return (o1 == 0 and on(a, c, b)) or (o2 == 0 and on(a, d, b)) or (o3 == 0 and on(c, a, d)) or (o4 == 0 and on(c, b, d))


def polygon_problem(poly) -> str | None:
    """D-ROOM ROOM-2: >= 3 distinct vertices, no repeated closing vertex, simple (no self-intersection)."""
    n = len(poly)
    if n < 3:
        return "polygon needs at least 3 vertices"
    if len({tuple(p) for p in poly}) != n:
        return "polygon vertices must be distinct (do not repeat the first vertex)"
    edges = [(poly[i], poly[(i + 1) % n]) for i in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue  # adjacent edges share a vertex
            if _segments_cross(*edges[i], *edges[j]):
                return "polygon must not self-intersect"
    return None


def _polygon_problems(pois, require_room: bool) -> list[Problem]:
    out = []
    for i, p in enumerate(pois or []):
        if not isinstance(p, dict) or "polygon" not in p:
            continue
        msg = polygon_problem(p["polygon"])
        if msg:
            out.append(Problem(f"pois[{i}].polygon", msg))
        elif require_room and p.get("category") not in ROOM_CATEGORIES:
            out.append(Problem(f"pois[{i}].polygon", "polygon is only allowed on room or zone records"))
    return out


def validate(contract: str, obj) -> list[Problem]:
    """Problems with `obj` as an instance of `contract` (empty = valid)."""
    problems = list(_finite(obj)) or _schema_problems(contract, obj)
    if problems or not isinstance(obj, dict):
        return problems
    if contract in ("pois", "pois-manual"):
        problems += _unique_ids(obj.get("pois"))
        problems += _polygon_problems(obj.get("pois"), require_room=contract == "pois")
        if contract == "pois-manual":
            for i, p in enumerate(obj["pois"]):
                if not p.get("deleted") and "label" in p and not p["label"]:
                    problems.append(Problem(f"pois[{i}].label", "label must not be empty"))
    elif contract == "edits":
        for key in ("blockers", "clears", "stairs"):
            problems += _rect_problems(obj.get(key), key)
    elif contract == "grid":
        if sum(obj["runs"]) != obj["width"] * obj["height"]:
            problems.append(Problem("runs", "sum of runs must equal width * height"))
    elif contract == "bundle-manifest":
        paths = [f["path"] for f in obj["files"]]
        if len(set(paths)) != len(paths):
            problems.append(Problem("files", "duplicate file path"))
        for i, p in enumerate(paths):
            if p.startswith("/") or ".." in Path(p).parts or p == "manifest.json":
                problems.append(Problem(f"files[{i}].path", "must be a relative path inside the bundle, not manifest.json"))
    elif contract == "frame":
        # same tolerance as the app (FrameRecord.affineTolerance): device ARKit float noise in the bottom row
        if abs(obj["transform"][15] - 1) > 1e-4 or any(abs(obj["transform"][k]) > 1e-4 for k in (3, 7, 11)):
            problems.append(Problem("transform", "not an affine column-major matrix (expected [3], [7], [11] = 0 and [15] = 1)"))
    return problems


def check(contract: str, obj) -> dict:
    """Validate or raise ContractError; returns obj for chaining."""
    problems = validate(contract, obj)
    if problems:
        raise ContractError(contract, problems)
    return obj


def load(contract: str, path: Path) -> dict:
    return check(contract, json.loads(Path(path).read_text()))


# --- metadata helpers (the parts of the contracts every platform must interpret identically) -------------------

def nav_params(scene: dict) -> dict:
    """scene.nav with the Architecture v1.1 defaults filled in."""
    return {**NAV_DEFAULTS, **(scene.get("nav") or {})}


GRID_BOUNDS = ("cellSize", "originX", "originZ", "width", "height")


def grid_bounds_problems(previous: dict, current: dict) -> list[Problem]:
    """Pinned bounding box (docs/decisions/M0-CONTRACTS.md, D-GRID): a rebuild in the same scene lineage must keep
    the grid block's cellSize, origin and size exactly. Each changed field is reported."""
    return [Problem(f"grid.{k}", f"bounding box changed: {previous[k]!r} -> {current[k]!r}")
            for k in GRID_BOUNDS if previous[k] != current[k]]


def decode_height(value: int, height_meta: dict) -> float:
    """Floor height (metres) of a height.png pixel value: origin + value * step."""
    if not (isinstance(value, int) and 0 <= value <= 255):
        raise ValueError(f"height.png value must be an integer 0..255, got {value!r}")
    return float(height_meta["origin"]) + value * float(height_meta["step"])


def validate_scene_files(scene_dir: Path, scene: dict | None = None) -> list[Problem]:
    """scene.json plus the files it points at: grid/height PNG sizes and the optional JSON contracts."""
    from PIL import Image  # local: keep `import namma.contracts` light

    scene_dir = Path(scene_dir)
    scene = scene if scene is not None else json.loads((scene_dir / "scene.json").read_text())
    problems = validate("scene", scene)
    if problems:
        return problems
    grid = scene.get("grid")
    for key in ("grid", "height"):
        meta = scene.get(key)
        if not meta:
            continue
        png = scene_dir / meta["url"]
        if not png.exists():
            problems.append(Problem(f"{key}.url", f"{png.name} not found"))
            continue
        with Image.open(png) as im:
            if im.mode != "L":
                problems.append(Problem(f"{key}.url", f"{png.name} must be 8-bit grayscale (mode L), got {im.mode}"))
            if im.size != (grid["width"], grid["height"]):
                problems.append(Problem(f"{key}.url", f"{png.name} is {im.size[0]}x{im.size[1]}, grid is "
                                                      f"{grid['width']}x{grid['height']}"))
    for key, contract in (("pois", "pois"), ("edits", "edits")):
        if scene.get(key):
            f = scene_dir / scene[key]["url"]
            if not f.exists():
                problems.append(Problem(f"{key}.url", f"{f.name} not found"))
            else:
                problems += [Problem(f"{key}:{p.path}", p.message) for p in validate(contract, json.loads(f.read_text()))]
    manual = scene_dir / "pois.manual.json"
    if manual.exists():
        problems += [Problem(f"pois.manual:{p.path}", p.message)
                     for p in validate("pois-manual", json.loads(manual.read_text()))]
    return problems


def _args(p):
    p.add_argument("contract", choices=sorted(CONTRACTS) + ["scene-dir"])
    p.add_argument("path", type=Path, help="JSON file (or a scene folder for scene-dir)")


def _run(args) -> int:
    if args.contract == "scene-dir":
        problems = validate_scene_files(args.path)
    else:
        problems = validate(args.contract, json.loads(args.path.read_text()))
    for p in problems:
        print(f"!! {p}")
    print(f"{args.path}: {'OK' if not problems else f'{len(problems)} problem(s)'}")
    return 1 if problems else 0


COMMANDS.append(("contract-check", _args, _run))
