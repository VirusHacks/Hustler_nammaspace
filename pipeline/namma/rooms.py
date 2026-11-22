"""Rooms and zones (Architecture 5.6, 6.2 `rooms.py`; D-ROOM ROOM-1..5, WEB-1).

Rooms and zones are POI records (category "room" / "zone") with an optional polygon, merged and resolved like any
POI by pois.py (approach from `position`, ROOM-3). Polygons are semantic only: never obstacles (ROOM-4, WEB-1).

This module (a) checks the room records of a merged POI list against the approved region rules, and (b) SUGGESTS
room regions from the walkable grid: the floor is split at narrow necks (door-width gaps) and each large region
becomes a suggested room polygon (convex hull of its cells). Suggestions are written to a separate
rooms.suggested.json for the operator to name in the editor; they are never added to pois.json automatically.
"""

import json
from pathlib import Path

import numpy as np
import scipy.ndimage
import scipy.spatial

from namma.cli import COMMANDS
from namma.contracts import ROOM_CATEGORIES, polygon_problem

DOOR_WIDTH = 0.9      # (P) a neck narrower than this separates two rooms
MIN_ROOM_M2 = 2.0     # (P) smaller regions are not suggested


def room_problems(pois: dict) -> list[str]:
    out = []
    for p in pois["pois"]:
        if "polygon" in p:
            if p.get("category") not in ROOM_CATEGORIES:
                out.append(f"{p['id']}: polygon on a {p.get('category')!r} record (rooms and zones only, ROOM-2)")
            msg = polygon_problem(p["polygon"])
            if msg:
                out.append(f"{p['id']}: {msg}")
    return out


def _disk(r: int) -> np.ndarray:
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    return xx ** 2 + yy ** 2 <= r ** 2


def suggest_rooms(free: np.ndarray, origin_x: float, origin_z: float, cell: float, door_width: float = DOOR_WIDTH,
                  min_area: float = MIN_ROOM_M2) -> list[dict]:
    """Suggested room records (pois-manual shape, source "suggested"), largest first, deterministic ids."""
    r = max(1, int(round(door_width / 2 / cell)))
    cores = scipy.ndimage.binary_opening(free, structure=_disk(r))
    labels, n = scipy.ndimage.label(cores)
    out = []
    for lab in range(1, n + 1):
        region = scipy.ndimage.binary_dilation(labels == lab, structure=_disk(r)) & free
        area = float(region.sum()) * cell ** 2
        if area < min_area:
            continue
        rr, cc = np.nonzero(region)
        corners = np.vstack([np.c_[origin_x + (cc + dx) * cell, origin_z + (rr + dz) * cell]
                             for dx in (0, 1) for dz in (0, 1)])
        hull = scipy.spatial.ConvexHull(corners)
        poly = [[round(float(x), 3), round(float(z), 3)] for x, z in corners[hull.vertices]]
        if polygon_problem(poly):
            continue
        # label anchor: the region cell nearest to its centroid (always inside the region)
        mx, mz = origin_x + (cc.mean() + 0.5) * cell, origin_z + (rr.mean() + 0.5) * cell
        k = int(np.argmin((origin_x + (cc + 0.5) * cell - mx) ** 2 + (origin_z + (rr + 0.5) * cell - mz) ** 2))
        out.append({"area": round(area, 2), "polygon": poly,
                    "position": [round(origin_x + (cc[k] + 0.5) * cell, 3), 0.0, round(origin_z + (rr[k] + 0.5) * cell, 3)]})
    out.sort(key=lambda s: (-s["area"], s["position"][0], s["position"][2]))
    return [{"id": f"suggested-room-{i}", "label": f"Room {i} (suggested: rename)", "category": "room",
             "source": "suggested", "position": s["position"], "polygon": s["polygon"], "areaM2": s["area"]}
            for i, s in enumerate(out, start=1)]


def _args(p):
    p.add_argument("--scene", type=Path, required=True)
    p.add_argument("--pois", type=Path, required=True, help="the built pois.json (room records are checked)")
    p.add_argument("--out", type=Path, required=True, help="rooms.suggested.json (for the editor; not packaged)")


def _run(args) -> int:
    from namma.grid import load_grid_png
    from namma.scene import read_scene
    scene = read_scene(args.scene)
    grid = load_grid_png(scene["grid"], args.scene.parent / scene["grid"]["url"])
    pois = json.loads(args.pois.read_text())
    problems = room_problems(pois)
    suggestions = suggest_rooms(grid.free, grid.origin_x, grid.origin_z, grid.cell)
    rooms = [p["id"] for p in pois["pois"] if p.get("category") in ROOM_CATEGORIES]
    args.out.write_text(json.dumps({"version": 1, "note": "SUGGESTIONS ONLY: name them in the editor (?edit) to keep "
                                    "them; never packaged as-is", "doorWidth": DOOR_WIDTH, "minAreaM2": MIN_ROOM_M2,
                                    "rooms": rooms, "suggestions": suggestions}, indent=1))
    for msg in problems:
        print(f"!! {msg}")
    print(f"rooms: {len(rooms)} room/zone record(s); {len(suggestions)} suggested region(s) -> {args.out}")
    return 1 if problems else 0


COMMANDS.append(("rooms", _args, _run))
