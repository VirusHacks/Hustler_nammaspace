"""M7: the pipeline's build-time navigation (namma.nav.NavGrid: POI approach and reachability) applies the same height,
stair and WEB-10 footprint rules as the viewer and the shared fixtures. For every shared path fixture: reachability
agrees with the expected result, and every move of the expected cell path is a legal NavGrid edge."""

import json
from pathlib import Path

import numpy as np
import pytest

from namma.nav import NavGrid

FIX = Path(__file__).resolve().parents[2] / "shared/fixtures/navigation"
NAMES = json.loads((FIX / "index.json").read_text())["paths"]


def grid_of(f):
    rows = f["rows"]
    walkable = np.array([[ch == "." for ch in row] for row in rows])
    heights = None
    if f.get("heightValues"):
        heights = np.array([[int(v) for v in row.split()] for row in f["heightValues"]])
    g = f["grid"]
    stairs = np.zeros_like(walkable)
    cs = g["cellSize"]
    for s in (f.get("edits") or {}).get("stairs", []):   # R9: centre within half a cell of the rect
        x0, z0, x1, z1 = s["rect"]
        for r in range(g["height"]):
            z = g["originZ"] + (r + 0.5) * cs
            for c in range(g["width"]):
                x = g["originX"] + (c + 0.5) * cs
                if x0 - cs / 2 <= x <= x1 + cs / 2 and z0 - cs / 2 <= z <= z1 + cs / 2:
                    stairs[r, c] = True
    step = (f.get("height") or {}).get("step", 0.02)
    return NavGrid(walkable, g["originX"], g["originZ"], cs, f["params"], heights=heights, height_step=step, stairs=stairs)


@pytest.mark.parametrize("name", NAMES)
def test_build_time_navigation_matches_the_shared_fixture(name):
    f = json.loads((FIX / f"{name}.json").read_text())
    nav = grid_of(f)
    s, g = f["start"], f["goal"]
    reach = nav.reachable_from(s["col"], s["row"])
    exp = f["expected"]
    assert bool(reach[g["row"], g["col"]]) == bool(exp.get("reachable", exp.get("path") is not None)), name
    path = exp.get("path")
    if path:
        cells = [tuple(i) for i in path]  # [col, row]
        for (c, r), (nc, nr) in zip(cells, cells[1:]):
            assert (nc, nr) in set(nav.moves(c, r)), f"{name}: {(c, r)} -> {(nc, nr)} is not a legal move"
