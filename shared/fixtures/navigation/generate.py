#!/usr/bin/env python3
"""Generate the shared navigation fixtures (shared/fixtures/navigation) and height fixtures (shared/fixtures/height).

    uv run --project pipeline python shared/fixtures/navigation/generate.py [--out shared/fixtures]

Grids are drawn as text ('.' walkable, '#' blocked, '?' unknown) and also written as grid.png (8-bit grayscale:
255 = walkable, 0 = blocked or unknown, the existing grid.png meaning). Expected A* paths come from reference.py,
a stand-alone solver written for these fixtures (not the viewer or iOS code they will test). The pipeline test
suite re-checks every expected path with an independent Dijkstra search and checks the hand-derived cases.
"""

import argparse
import json
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reference  # noqa: E402

CELL = 0.05


def canvas(w, h, fill="."):
    return [[fill] * w for _ in range(h)]


def rect(g, c0, r0, c1, r1, ch):
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            g[r][c] = ch


def rows_of(g):
    return ["".join(r) for r in g]


def nav_fixture(name, description, g, start, goal, rules, heights=None, height_meta=None, stairs=(), params=None,
                notes=None):
    rows = rows_of(g)
    grid = reference.Grid(rows, CELL, (0.0, 0.0), heights, height_meta, stairs, params)
    path, cost = reference.astar(grid, start, goal)
    fx = {
        "name": name, "description": description,
        "grid": {"url": f"{name}.grid.png", "cellSize": CELL, "originX": 0.0, "originZ": 0.0,
                 "width": grid.w, "height": grid.h},
        "legend": {".": "walkable (255)", "#": "blocked (0)", "?": "unknown (0, blocked)"},
        "rows": rows,
        "params": {**reference.DEFAULTS, **(params or {})},
        "start": {"col": start[0], "row": start[1]}, "goal": {"col": goal[0], "row": goal[1]},
        "expected": {"reachable": path is not None},
        "rules": rules,  # approved rules (RULES.md) the expected result specifically exercises
    }
    if heights is not None:
        fx["height"] = {"url": f"{name}.height.png", **height_meta}
        fx["heightValues"] = [" ".join(f"{v:d}" for v in r) for r in heights]
    if stairs:
        fx["edits"] = {"version": 1, "stairs": [{"rect": list(s)} for s in stairs]}
    if path is not None:
        fx["expected"].update({"path": [list(p) for p in path], "cost": cost,
                               "length": reference.path_length(grid, path), "cells": len(path)})
    if notes:
        fx["notes"] = notes
    return fx, grid


def write_png(path, rows_of_values):
    h, w = len(rows_of_values), len(rows_of_values[0])
    im = Image.new("L", (w, h))
    im.putdata([v for r in rows_of_values for v in r])
    im.save(path, optimize=False)


def grid_png_values(rows):
    return [[255 if ch == "." else 0 for ch in r] for r in rows]


def build_nav():
    out = []

    # 1. Open room: straight line along the centre row.
    g = canvas(40, 25)
    out.append(nav_fixture("open-room", "Empty 2.0 x 1.25 m room. The optimal path is the straight centre row.",
                           g, (6, 12), (33, 12), ["R5", "R6"]))

    # 2. Obstacle avoidance: an off-centre pillar; the wider, shorter side (below) wins.
    g = canvas(48, 31)
    rect(g, 20, 6, 27, 19, "#")
    out.append(nav_fixture("pillar-detour", "A 0.40 x 0.70 m pillar sits above the direct line; the path passes "
                           "below it, where the corridor is wider.", g, (8, 15), (39, 15), ["R4", "R5"]))

    # 3. Clearance: a 0.40 m gap on the direct line is too narrow for a 0.25 m radius; take the 1.20 m doorway.
    g = canvas(60, 40)
    rect(g, 28, 0, 31, 39, "#")
    rect(g, 28, 4, 31, 11, ".")     # 8 cells = 0.40 m gap: max clearance 4 cells = 0.20 m < 0.25 m
    rect(g, 28, 20, 31, 35, ".")    # 16 cells = 0.80 m doorway: max clearance 8 cells = 0.40 m
    out.append(nav_fixture("narrow-gap-vs-doorway", "A wall with a 0.40 m gap on the direct line (unsafe for the "
                           "0.25 m agent) and a 0.80 m doorway further away. The path uses the doorway.",
                           g, (10, 8), (50, 8), ["R1", "R2"]))

    # 4. Passable doorway on the direct line.
    g = canvas(60, 30)
    rect(g, 28, 0, 31, 29, "#")
    rect(g, 28, 8, 31, 21, ".")     # 14 cells = 0.70 m: centre cells have clearance 7 cells = 0.35 m
    out.append(nav_fixture("doorway-passable", "A 0.70 m doorway on the direct line is wide enough "
                           "(centre clearance 0.35 m > 0.25 m); the path goes straight through.",
                           g, (10, 15), (50, 15), ["R1", "R2"]))

    # 5. Unknown space is blocked: the short way crosses unknown cells.
    g = canvas(60, 45)
    rect(g, 26, 0, 33, 26, "?")
    out.append(nav_fixture("unknown-is-blocked", "Unknown cells ('?', never measured) separate start and goal; "
                           "they are treated as blocked, so the path goes round below them.",
                           g, (12, 10), (47, 10), ["R0", "R1"]))

    # 6. Unreachable: goal in a sealed room.
    g = canvas(50, 30)
    rect(g, 30, 0, 33, 29, "#")
    out.append(nav_fixture("unreachable-sealed", "The goal is in a room with no opening.", g, (10, 15), (42, 15), ["R7"]))

    # 7. Unreachable: the only connection is narrower than the agent.
    g = canvas(50, 30)
    rect(g, 30, 0, 33, 29, "#")
    rect(g, 30, 11, 33, 18, ".")    # 0.40 m gap
    out.append(nav_fixture("unreachable-narrow-only", "The only connection is a 0.40 m gap, too narrow for the "
                           "0.25 m agent radius.", g, (10, 15), (42, 15), ["R1", "R2"]))

    # 8. Unreachable: goal cell itself is unsafe (next to a wall).
    g = canvas(40, 25)
    rect(g, 0, 0, 39, 0, "#")
    out.append(nav_fixture("unsafe-goal", "The goal cell touches a wall (clearance 0.05 m); A* reports no path. "
                           "(POIs are snapped to a safe approach point at build time, not by A*.)",
                           g, (20, 12), (20, 1), ["R2", "R7"]))

    # 9. Tie-breaking, hand-derived (see RULES.md): pure length (no clearance term, radius 0) on a 3 x 2 grid.
    g = canvas(3, 2)
    out.append(nav_fixture("tiebreak-hand", "3 x 2 open grid, agentRadius 0 and clearanceWeight 0, so cost = "
                           "length. Two paths tie at 0.05 + 0.05*sqrt(2); the (f, h, index) order picks the "
                           "diagonal-first path. Derived by hand in RULES.md.", g, (0, 0), (2, 1),
                           ["R5", "R6", "R7"], params={"agentRadius": 0.0, "clearanceWeight": 0.0}))

    # 10. Tie-breaking on a mirror-symmetric map: two mirror-image detours of equal cost.
    g = canvas(48, 41)
    rect(g, 20, 15, 27, 25, "#")
    out.append(nav_fixture("tiebreak-symmetric", "A centred pillar: the routes above and below are mirror images "
                           "with equal cost. The expected path follows the exact (f, h, index) ordering.",
                           g, (8, 20), (39, 20), ["R1", "R4", "R5", "R6", "R7"]))

    # 11. 2.5D: gentle ramp (rise 0.02 m every 2 cells = slope 0.2) is walkable.
    w, h = 50, 21
    g = canvas(w, h)
    vals = [[min(255, max(0, (c - 10) // 2)) if c >= 10 else 0 for c in range(w)] for _ in range(h)]
    vals = [[min(v, 15) for v in r] for r in vals]
    out.append(nav_fixture("ramp-allowed", "A ramp rising 0.02 m per 0.10 m (slope 0.2, well under the "
                           "0.18 m / 0.30 m limit) is walkable; the path goes straight up it.",
                           g, (5, 10), (43, 10), ["R8"], heights=vals, height_meta={"origin": 0.0, "step": 0.02}))

    # 12. 2.5D: a 0.16 m step outside a stair area blocks; a ramp further away is used instead.
    w, h = 60, 41
    g = canvas(w, h)
    vals = [[8 if c >= 30 else 0 for c in range(w)] for r in range(h)]
    for r in range(28, h):          # ramp along the bottom: +1 value (0.02 m) per 2 columns from col 14 to col 29
        for c in range(14, 30):
            vals[r][c] = (c - 14) // 2
    out.append(nav_fixture("step-outside-stairs", "A 0.16 m step (platform edge at col 30) with no stair area may "
                           "not be climbed directly (R8); the path detours over the ramp along the bottom.",
                           g, (10, 10), (45, 10), ["R8"], heights=vals, height_meta={"origin": 0.0, "step": 0.02}))

    # 13. 2.5D: stairs (0.16 m risers, 0.30 m treads) inside a stair area are walkable.
    w, h = 60, 21
    g = canvas(w, h)
    vals = [[0] * w for _ in range(h)]
    for r in range(h):
        for c in range(w):
            if c >= 18:
                vals[r][c] = min(4, (c - 18) // 6 + 1) * 8  # 4 risers of 8 values = 0.16 m
    stairs = [(0.85, 0.0, 2.15, 1.05)]  # x 0.85..2.15 m covers the risers at cols 18, 24, 30, 36
    out.append(nav_fixture("stairs-in-stair-area", "Four 0.16 m risers with 0.30 m treads inside a stair area "
                           "(edits.json 'stairs'); climbing them is allowed.",
                           g, (5, 10), (53, 10), ["R8", "R9"], heights=vals, height_meta={"origin": 0.0, "step": 0.02},
                           stairs=stairs))

    # 14. 2.5D: 0.20 m risers exceed maxRise even inside a stair area.
    vals = [[min(2, (c - 18) // 6 + 1) * 10 if c >= 18 else 0 for c in range(w)] for _ in range(h)]
    out.append(nav_fixture("stairs-too-steep", "Risers of 0.20 m exceed maxRise (0.18 m) even inside a stair "
                           "area, so the goal is unreachable.", g, (5, 10), (53, 10), ["R8", "R9"],
                           heights=vals, height_meta={"origin": 0.0, "step": 0.02}, stairs=[(0.85, 0.0, 1.55, 1.05)]))

    # 15/16. Stair-area boundaries: the riser that crosses the boundary is an ordinary edge, so it is forbidden.
    w, h = 60, 21
    g = canvas(w, h)
    vals = [[min(4, (c - 18) // 6 + 1) * 8 if c >= 18 else 0 for c in range(w)] for _ in range(h)]
    out.append(nav_fixture("stairs-riser-at-entry", "The stair area starts at col 18, the first riser's top cell, so "
                           "the 0.16 m riser from col 17 (outside) to col 18 (inside) is an ordinary edge and is "
                           "forbidden: unreachable.", g, (5, 10), (53, 10), ["R8", "R9"], heights=vals,
                           height_meta={"origin": 0.0, "step": 0.02}, stairs=[(0.925, 0.0, 2.15, 1.05)]))
    out.append(nav_fixture("stairs-riser-at-exit", "The stair area ends at col 35, so the last 0.16 m riser (col 35 "
                           "inside to col 36 outside) leaves the area as an ordinary edge and is forbidden: unreachable.",
                           g, (5, 10), (53, 10), ["R8", "R9"], heights=vals, height_meta={"origin": 0.0, "step": 0.02},
                           stairs=[(0.85, 0.0, 1.775, 1.05)]))

    # 17/18. Diagonal corner cutting (agentRadius 0 so the cells themselves are the obstacles; hand-checkable).
    g = [list(r) for r in ("..#.", "..#.", "##..", "....")]
    out.append(nav_fixture("diagonal-corner-cut", "The only way out of the top-left 2 x 2 room is the diagonal "
                           "(1,1) -> (2,2) between two blocked cells; corner cutting is forbidden, so the goal is "
                           "unreachable.", g, (0, 0), (3, 3), ["R4"], params={"agentRadius": 0.0, "clearanceWeight": 0.0}))
    g = [list(r) for r in (".#.", "...", "...")]
    out.append(nav_fixture("diagonal-one-side-blocked", "(1,0) is blocked, so the diagonal (0,0) -> (1,1) is "
                           "forbidden even though (0,1) is free; the path goes (0,0) -> (0,1) -> (1,1).",
                           g, (0, 0), (1, 1), ["R4"], params={"agentRadius": 0.0, "clearanceWeight": 0.0}))

    # 19. Heights stored under blocked and unknown cells are ignored.
    w, h = 40, 25
    g = canvas(w, h)
    rect(g, 0, 0, 39, 3, "#")
    rect(g, 0, 21, 39, 24, "?")
    vals = [[250 if r <= 3 else 255 if r >= 21 else 0 for c in range(w)] for r in range(h)]
    out.append(nav_fixture("height-under-blocked-ignored", "Blocked ('#', value 250 = 5.0 m) and unknown ('?', value "
                           "255) cells carry extreme heights next to a flat walkable floor. They stay non-walkable, "
                           "no edge enters them, and they do not affect the path or its cost (no height term).",
                           g, (6, 12), (33, 12), ["R0", "R8", "R10"], heights=vals,
                           height_meta={"origin": 0.0, "step": 0.02}))
    return out


def clearance_fixture():
    """Hand-computed clearance values (R1) and safety (R2) on a grid with one blocked column at col 10."""
    g = canvas(30, 21)
    rect(g, 10, 0, 10, 20, "#")
    rows = rows_of(g)
    grid = reference.Grid(rows, CELL)
    # (col, row, expected clearance in metres written by hand, expected safe)
    cases = [
        (11, 10, 0.05, False),          # next to the wall
        (12, 10, 0.10, False),
        (15, 10, 0.25, False),          # exactly the agent radius: not safe (strictly greater required)
        (16, 10, 0.30, True),           # 6 cells: safe, and meets the 0.30 m POI approach clearance
        (16, 4, 0.25, False),           # 5 cells from the top border ring (row -1): unknown outside = blocked
        (16, 5, 0.30, True),
        (24, 10, 0.30, True),           # 6 cells from the right border ring (col 30)
        (25, 10, 0.25, False),
    ]
    out = []
    for c, r, expect, safe in cases:
        got = grid.clear[r][c]
        assert abs(got - expect) < 1e-12, (c, r, got, expect)
        assert grid.safe(c, r) == safe, (c, r)
        out.append({"col": c, "row": r, "clearance": expect, "safe": safe,
                    "approachOk": expect >= reference.DEFAULTS["clearance"] - reference.EPS})
    return {"name": "clearance-values", "description": "Clearance (R1) and safety (R2) at hand-picked cells. "
            "Column 10 is blocked; the ring of cells just outside the grid counts as blocked.",
            "grid": {"url": "clearance-values.grid.png", "cellSize": CELL, "originX": 0.0, "originZ": 0.0,
                     "width": 30, "height": 21},
            "rows": rows, "params": dict(reference.DEFAULTS), "cases": out, "rules": ["R1", "R2", "R3"]}, rows


def build_height():
    """Height decoding fixtures: PNG values -> metres, plus step-rule edge cases."""
    fixtures = []
    # decode: every value 0..255 in a 16 x 16 image, origin -1.00 m, step 0.02 m
    vals = [[r * 16 + c for c in range(16)] for r in range(16)]
    samples = [(0, 0, -1.0), (1, 0, -0.98), (15, 0, -0.70), (0, 1, -0.68), (15, 7, 1.54), (0, 8, 1.56),
               (10, 3, 0.16), (15, 15, 4.10)]  # value = row*16+col; h = -1 + v*0.02, written by hand
    fixtures.append(({"name": "decode-all-values", "description": "Every 8-bit value once; h = origin + value * step.",
                      "height": {"url": "decode-all-values.height.png", "origin": -1.0, "step": 0.02},
                      "width": 16, "rows": 16,
                      "samples": [{"col": c, "row": r, "value": r * 16 + c, "height": hgt} for c, r, hgt in samples]},
                     vals))
    # ramp: value = col // 2  (0.02 m per 0.10 m)
    vals = [[c // 2 for c in range(40)] for _ in range(4)]
    fixtures.append(({"name": "ramp", "description": "Ramp: +1 value (0.02 m) every 2 cells (0.10 m), origin 0.",
                      "height": {"url": "ramp.height.png", "origin": 0.0, "step": 0.02}, "width": 40, "rows": 4,
                      "samples": [{"col": 0, "row": 0, "value": 0, "height": 0.0},
                                  {"col": 13, "row": 2, "value": 6, "height": 0.12},
                                  {"col": 39, "row": 3, "value": 19, "height": 0.38}]}, vals))
    # raked auditorium tiers: 0.90 m wide tiers rising 0.16 m, origin -0.40 m (stage below the spawn floor)
    vals = [[(r // 18) * 8 for _ in range(10)] for r in range(72)]
    fixtures.append(({"name": "raked-tiers", "description": "Auditorium tiers: 0.90 m (18-row) tiers each 0.16 m "
                      "(8 values) higher; origin -0.40 m, so the lowest tier is 0.40 m below the scene floor.",
                      "height": {"url": "raked-tiers.height.png", "origin": -0.40, "step": 0.02}, "width": 10,
                      "rows": 72,
                      "samples": [{"col": 0, "row": 0, "value": 0, "height": -0.40},
                                  {"col": 5, "row": 17, "value": 0, "height": -0.40},
                                  {"col": 5, "row": 18, "value": 8, "height": -0.24},
                                  {"col": 9, "row": 71, "value": 24, "height": 0.08}]}, vals))
    # step rule edge cases (R8): hand-derived limits. orthogonal L = 0.05 -> 0.03 m; diagonal L = 0.0707 -> 0.0424 m
    # (case, dv, diagonal, from-cell in stair area, to-cell in stair area, allowed): limits derived by hand.
    # Ordinary edge: |dh| <= 0.18 * L / 0.30 -> 0.03 m orthogonal (L = 0.05), 0.0424 m diagonal (L = 0.0707).
    # Both endpoints in a stair area: |dh| <= 0.18 m. Entering or leaving a stair area is an ordinary edge.
    table = [
        ("orthogonal +1 value (0.02 m <= 0.03 m)", 1, False, False, False, True),
        ("orthogonal +2 values (0.04 m > 0.03 m)", 2, False, False, False, False),
        ("diagonal +2 values (0.04 m <= 0.0424 m)", 2, True, False, False, True),
        ("diagonal +3 values (0.06 m > 0.0424 m)", 3, True, False, False, False),
        ("0.16 m riser outside a stair area", 8, False, False, False, False),
        ("0.16 m riser inside a stair area", 8, False, True, True, True),
        ("0.18 m riser inside a stair area (= maxRise, inclusive)", 9, False, True, True, True),
        ("0.20 m riser inside a stair area (> maxRise)", 10, False, True, True, False),
        ("descending 0.16 m outside a stair area (rule is on |dh|)", -8, False, False, False, False),
        ("descending 0.18 m inside a stair area", -9, False, True, True, True),
        ("descending 0.20 m inside a stair area", -10, False, True, True, False),
        ("entering a stair area with a 0.16 m riser (ordinary rule applies)", 8, False, False, True, False),
        ("entering a stair area on a 0.02 m rise", 1, False, False, True, True),
        ("leaving a stair area with a 0.16 m drop (ordinary rule applies)", -8, False, True, False, False),
        ("leaving a stair area on a 0.02 m drop", -1, False, True, False, True),
        ("entering a stair area diagonally on a 0.04 m rise", 2, True, False, True, True),
        ("0.20 m change at a stair-area boundary", 10, False, False, True, False),
        ("diagonal 0.16 m riser inside a stair area", 8, True, True, True, True),
    ]
    edges = [{"case": c, "dv": dv, "diagonal": d, "fromStairs": fs, "toStairs": ts, "allowed": ok}
             for c, dv, d, fs, ts, ok in table]
    g = reference.Grid(["..", ".."], CELL, (0, 0), [[0, 0], [0, 0]], {"origin": 0.0, "step": 0.02})
    for e in edges:
        b = (1, 1) if e["diagonal"] else (1, 0)
        g.values = [[0, 0], [0, 0]]
        g.values[b[1]][b[0]] = abs(e["dv"])
        g.stairs = [[False, False], [False, False]]
        g.stairs[0][0] = e["fromStairs"]
        g.stairs[b[1]][b[0]] = e["toStairs"]
        length = g.lengths()[1 if e["diagonal"] else 0]
        assert g.step_ok((0, 0), b, length) == e["allowed"], e
    rules = {"name": "step-rule", "description": "Step rule R8: |dh| <= maxRise * L / riseWindow on ordinary edges; "
             "|dh| <= maxRise only when BOTH endpoints are in a stair area. dh = |dv| * step. A forbidden step is a "
             "blocked edge, not a blocked cell.",
             "params": {"maxRise": 0.18, "riseWindow": 0.30, "step": 0.02, "cellSize": CELL},
             "edges": edges, "rules": ["R8", "R9"]}
    return fixtures, rules


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=HERE.parent)
    args = ap.parse_args()
    nav_dir, height_dir = args.out / "navigation", args.out / "height"
    nav_dir.mkdir(parents=True, exist_ok=True)
    height_dir.mkdir(parents=True, exist_ok=True)
    index = []
    for fx, grid in build_nav():
        (nav_dir / f"{fx['name']}.json").write_text(json.dumps(fx, indent=1) + "\n")
        write_png(nav_dir / fx["grid"]["url"], grid_png_values(fx["rows"]))
        if "height" in fx:
            write_png(nav_dir / fx["height"]["url"], grid.values)
        e = fx["expected"]
        print(f"  {fx['name']:<24} reachable={e['reachable']!s:<5} "
              f"{'cells=%d cost=%.4f' % (e['cells'], e['cost']) if e['reachable'] else ''} rules={fx['rules']}")
        index.append(fx["name"])
    cf, rows = clearance_fixture()
    (nav_dir / "clearance-values.json").write_text(json.dumps(cf, indent=1) + "\n")
    write_png(nav_dir / "clearance-values.grid.png", grid_png_values(rows))
    (nav_dir / "index.json").write_text(json.dumps({"version": 1, "paths": index, "clearance": ["clearance-values"],
                                                    "rules": "RULES.md", "cellIndex": "row * width + col",
                                                    "decisions": "docs/decisions/M0-CONTRACTS.md"}, indent=1) + "\n")
    hfx, rules = build_height()
    hindex = []
    for meta, vals in hfx:
        (height_dir / f"{meta['name']}.json").write_text(json.dumps(meta, indent=1) + "\n")
        write_png(height_dir / meta["height"]["url"], vals)
        hindex.append(meta["name"])
    (height_dir / "step-rule.json").write_text(json.dumps(rules, indent=1) + "\n")
    (height_dir / "index.json").write_text(json.dumps({"version": 1, "decode": hindex, "stepRule": "step-rule"},
                                                      indent=1) + "\n")
    print(f"wrote {len(index) + 1} navigation and {len(hindex) + 1} height fixtures")


if __name__ == "__main__":
    main()
