"""scene.json: the contract between the pipeline and the viewer (see the design spec)."""

import json
from pathlib import Path

DEFAULTS = {"version": 1, "units": "meters", "eyeHeight": 1.6}


def read_scene(path: Path) -> dict:
    return json.loads(Path(path).read_text())


def update_scene(path: Path, **sections) -> dict:
    path = Path(path)
    scene = read_scene(path) if path.exists() else dict(DEFAULTS)
    scene.update(sections)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(scene, indent=2))
    return scene


# Architecture v1.1 section 7: the only new top-level keys, all optional; "version" stays 1 (Invariant 2).
OPTIONAL_KEYS = ("height", "pois", "edits", "nav", "ar", "quality")


def update_optional(path: Path, remove: tuple = (), **sections) -> dict:
    """Set (or remove) Architecture v1.1 optional keys and check the result against the shared scene contract.

    Refuses any other key, so a stage can never add an unplanned top-level field or bump the version."""
    from namma.contracts import ContractError, validate  # late import: contracts registers a CLI command
    bad = sorted((set(sections) | set(remove)) - set(OPTIONAL_KEYS))
    if bad:
        raise ValueError(f"not an optional scene.json key: {', '.join(bad)} (allowed: {', '.join(OPTIONAL_KEYS)})")
    path = Path(path)
    scene = read_scene(path)
    for k in remove:
        scene.pop(k, None)
    scene.update(sections)
    problems = validate("scene", scene)
    if problems or scene.get("version") != 1:
        raise ContractError("scene", problems)
    path.write_text(json.dumps(scene, indent=2))
    return scene


def _set_mobile_args(p):
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--url", required=True, help="phone splat, relative to scene.json")


def _set_mobile_run(args) -> int:
    scene = read_scene(args.scene)
    update_scene(args.scene, splat={**scene["splat"], "mobileUrl": args.url})
    return 0


def _register():
    from namma.cli import COMMANDS  # late import: cli loads stage modules, not the other way round
    COMMANDS.append(("set-mobile-splat", _set_mobile_args, _set_mobile_run))


_register()
