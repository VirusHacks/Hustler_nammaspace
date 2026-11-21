"""Integrity of the shared navigation and height fixtures (M0). This checks the FIXTURES, not a navigation
implementation: full A* conformance belongs to M1 (viewer) and M8 (iOS).

Expected paths were authored with shared/fixtures/navigation/reference.py. Here they are checked independently:
grid.png matches the text rows, every step is legal, the stored cost re-adds, and a plain Dijkstra search written
below (no heuristic, no tie rules, nothing shared with reference.py) finds the same optimal cost.
"""

import heapq
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from namma.contracts import decode_height, validate

FIX = Path(__file__).resolve().parents[2] / "shared/fixtures"
NAV, HEIGHT = FIX / "navigation", FIX / "height"
NAV_INDEX = json.loads((NAV / "index.json").read_text())
PATH_FIXTURES = [json.loads((NAV / f"{n}.json").read_text()) for n in NAV_INDEX["paths"]]
EPS = 1e-9


class Map:
    """Independent re-statement of the fixture semantics (RULES.md), written separately from reference.py."""

    def __init__(self, fx):
        self.fx, self.p = fx, fx["params"]
        g = fx["grid"]
        self.w, self.h, self.cell = g["width"], g["height"], g["cellSize"]
        png = np.asarray(Image.open(NAV / g["url"]))
        self.free = png > 127
        if "height" in fx:
            self.v = np.asarray(Image.open(NAV / fx["height"]["url"])).astype(int)
            self.step = fx["height"]["step"]
        else:
            self.v, self.step = np.zeros((self.h, self.w), int), 0.02
        self.stairs = np.zeros((self.h, self.w), bool)
        for s in fx.get("edits", {}).get("stairs", []):
            x0, z0, x1, z1 = s["rect"]
            for r in range(self.h):
                for c in range(self.w):
                    x, z = g["originX"] + (c + 0.5) * self.cell, g["originZ"] + (r + 0.5) * self.cell
                    self.stairs[r, c] = self.stairs[r, c] or (x0 - self.cell / 2 <= x <= x1 + self.cell / 2 and
                                                              z0 - self.cell / 2 <= z <= z1 + self.cell / 2)
        # clearance via padding + exhaustive search over blocked centres
        padded = np.zeros((self.h + 2, self.w + 2), bool)
        padded[1:-1, 1:-1] = self.free
        br, bc = np.nonzero(~padded)
        rr, cc = np.mgrid[0:self.h, 0:self.w]
        d2 = ((rr.ravel()[:, None] + 1 - br[None, :]) ** 2 + (cc.ravel()[:, None] + 1 - bc[None, :]) ** 2).min(axis=1)
        self.clear = np.where(self.free, self.cell * np.sqrt(d2.reshape(self.h, self.w)), 0.0)

    def safe(self, c, r):
        return 0 <= c < self.w and 0 <= r < self.h and self.free[r, c] and self.clear[r, c] > self.p["agentRadius"] + EPS

    def edge(self, a, b):
        """Cost of a legal edge a -> b, or None if illegal."""
        (c0, r0), (c1, r1) = a, b
        dc, dr = c1 - c0, r1 - r0
        if max(abs(dc), abs(dr)) != 1 or not (self.safe(c0, r0) and self.safe(c1, r1)):
            return None
        diag = dc != 0 and dr != 0
        if diag and not (self.safe(c0 + dc, r0) and self.safe(c0, r0 + dr)):
            return None
        length = self.cell * (math.sqrt(2.0) if diag else 1.0)
        dh = abs(int(self.v[r1, c1]) - int(self.v[r0, c0])) * self.step
        limit = self.p["maxRise"] if (self.stairs[r0, c0] and self.stairs[r1, c1]) else \
            self.p["maxRise"] * length / self.p["riseWindow"]
        if dh > limit + EPS:
            return None
        ce = min(self.clear[r0, c0], self.clear[r1, c1])
        return length * (1.0 + self.p["clearanceWeight"] / ce) + self.p["heightWeight"] * dh

    def dijkstra(self, start, goal):
        if not (self.safe(*start) and self.safe(*goal)):
            return None
        dist, pq = {start: 0.0}, [(0.0, start)]
        while pq:
            d, a = heapq.heappop(pq)
            if a == goal:
                return d
            if d > dist[a]:
                continue
            for dc in (-1, 0, 1):
                for dr in (-1, 0, 1):
                    b = (a[0] + dc, a[1] + dr)
                    if b == a:
                        continue
                    e = self.edge(a, b)
                    if e is not None and d + e < dist.get(b, math.inf):
                        dist[b] = d + e
                        heapq.heappush(pq, (d + e, b))
        return None


@pytest.mark.parametrize("fx", PATH_FIXTURES, ids=lambda f: f["name"])
def test_grid_png_matches_rows(fx):
    png = np.asarray(Image.open(NAV / fx["grid"]["url"]))
    assert png.dtype == np.uint8 and png.shape == (fx["grid"]["height"], fx["grid"]["width"])
    expect = np.array([[255 if ch == "." else 0 for ch in row] for row in fx["rows"]], dtype=np.uint8)
    assert (png == expect).all()
    assert set("".join(fx["rows"])) <= {".", "#", "?"}
    assert fx["grid"]["cellSize"] == 0.05


@pytest.mark.parametrize("fx", PATH_FIXTURES, ids=lambda f: f["name"])
def test_fixture_parameters_and_edits(fx):
    defaults = {"agentRadius": 0.25, "clearance": 0.30, "maxRise": 0.18, "riseWindow": 0.30,
                "clearanceWeight": 0.5, "heightWeight": 2.0}
    overridden = {k for k in defaults if fx["params"][k] != defaults[k]}
    # only the small hand-checkable fixtures switch off the radius / clearance term
    hand = {"tiebreak-hand", "diagonal-corner-cut", "diagonal-one-side-blocked"}
    assert overridden <= {"agentRadius", "clearanceWeight"} and (not overridden or fx["name"] in hand)
    assert set(fx["rules"]) <= {f"R{i}" for i in range(11)} and fx["rules"]
    if "edits" in fx:
        assert validate("edits", fx["edits"]) == []
    if "height" in fx:
        png = np.asarray(Image.open(NAV / fx["height"]["url"]))
        vals = np.array([[int(v) for v in row.split()] for row in fx["heightValues"]])
        assert (png == vals).all() and fx["height"]["step"] == 0.02


@pytest.mark.parametrize("fx", PATH_FIXTURES, ids=lambda f: f["name"])
def test_expected_path_is_legal_and_optimal(fx):
    m = Map(fx)
    start, goal = (fx["start"]["col"], fx["start"]["row"]), (fx["goal"]["col"], fx["goal"]["row"])
    best = m.dijkstra(start, goal)
    exp = fx["expected"]
    if not exp["reachable"]:
        assert best is None and "path" not in exp
        return
    path = [tuple(p) for p in exp["path"]]
    assert path[0] == start and path[-1] == goal and len(path) == exp["cells"]
    cost = 0.0
    for a, b in zip(path, path[1:]):
        e = m.edge(a, b)
        assert e is not None, f"illegal step {a} -> {b}"
        cost += e
    assert cost == pytest.approx(exp["cost"], abs=1e-12)
    assert best == pytest.approx(exp["cost"], abs=1e-9), "expected path is not optimal"


def test_fixtures_cover_the_required_situations():
    by = {f["name"]: f for f in PATH_FIXTURES}
    assert {"open-room", "pillar-detour", "narrow-gap-vs-doorway", "doorway-passable", "unknown-is-blocked",
            "unreachable-sealed", "unreachable-narrow-only", "unsafe-goal", "tiebreak-hand", "tiebreak-symmetric",
            "ramp-allowed", "step-outside-stairs", "stairs-in-stair-area", "stairs-too-steep", "stairs-riser-at-entry",
            "stairs-riser-at-exit", "diagonal-corner-cut", "diagonal-one-side-blocked",
            "height-under-blocked-ignored"} <= set(by)
    assert "?" in "".join(by["unknown-is-blocked"]["rows"])
    # the path never touches an unknown cell, and would be much shorter if unknown were walkable
    assert all(by["unknown-is-blocked"]["rows"][r][c] == "." for c, r in by["unknown-is-blocked"]["expected"]["path"])


def test_tiebreak_hand_derivation():
    """RULES.md works this case by hand: equal f, lower h first -> the diagonal-first path."""
    fx = next(f for f in PATH_FIXTURES if f["name"] == "tiebreak-hand")
    assert fx["expected"]["path"] == [[0, 0], [1, 1], [2, 1]]
    assert fx["expected"]["cost"] == 0.05 + 0.05 * math.sqrt(2)


def test_tiebreak_symmetric_takes_the_lower_index_side():
    fx = next(f for f in PATH_FIXTURES if f["name"] == "tiebreak-symmetric")
    rows = [r for _, r in fx["expected"]["path"]]
    assert min(rows) < fx["start"]["row"] and max(rows) == fx["start"]["row"]  # above the pillar (lower row index)
    m = Map(fx)
    mirrored = [(c, 2 * fx["start"]["row"] - r) for c, r in fx["expected"]["path"]]
    assert sum(m.edge(a, b) for a, b in zip(mirrored, mirrored[1:])) == pytest.approx(fx["expected"]["cost"], abs=1e-12)


def test_clearance_values_hand_computed():
    fx = json.loads((NAV / "clearance-values.json").read_text())
    m = Map({**fx, "params": fx["params"]})
    for case in fx["cases"]:
        c, r = case["col"], case["row"]
        assert m.clear[r, c] == pytest.approx(case["clearance"], abs=1e-12)
        assert m.safe(c, r) == case["safe"]
        assert case["approachOk"] == (case["clearance"] >= 0.30 - EPS)


# --- height ----------------------------------------------------------------------------------------------------

HEIGHT_INDEX = json.loads((HEIGHT / "index.json").read_text())


@pytest.mark.parametrize("name", HEIGHT_INDEX["decode"])
def test_height_png_decoding(name):
    fx = json.loads((HEIGHT / f"{name}.json").read_text())
    with Image.open(HEIGHT / fx["height"]["url"]) as im:
        assert im.mode == "L" and im.size == (fx["width"], fx["rows"])
        assert "gamma" not in im.info and "icc_profile" not in im.info  # no colour management on decode
        vals = np.asarray(im)
    for s in fx["samples"]:
        assert int(vals[s["row"], s["col"]]) == s["value"]
        assert decode_height(s["value"], fx["height"]) == pytest.approx(s["height"], abs=1e-12)


def test_raked_tiers_transitions():
    fx = json.loads((HEIGHT / "raked-tiers.json").read_text())
    vals = np.asarray(Image.open(HEIGHT / fx["height"]["url"])).astype(int)
    rises = np.diff(vals[:, 0]) * fx["height"]["step"]
    assert sorted(set(np.round(rises, 6))) == [0.0, 0.16] and np.count_nonzero(rises) == 3


def test_step_rule_edges_hand_derived():
    rules = json.loads((HEIGHT / "step-rule.json").read_text())
    p = rules["params"]
    for e in rules["edges"]:
        length = p["cellSize"] * (math.sqrt(2) if e["diagonal"] else 1)
        limit = p["maxRise"] if (e["fromStairs"] and e["toStairs"]) else p["maxRise"] * length / p["riseWindow"]
        assert (abs(e["dv"]) * p["step"] <= limit + EPS) == e["allowed"], e["case"]


def test_navigation_generator_is_deterministic(tmp_path):
    subprocess.run([sys.executable, str(NAV / "generate.py"), "--out", str(tmp_path)], check=True, capture_output=True)
    for sub in ("navigation", "height"):
        for p in sorted((FIX / sub).iterdir()):
            if p.suffix in (".json", ".png"):
                assert (tmp_path / sub / p.name).read_bytes() == p.read_bytes(), p.name


# --- M0.1 approved-rule checks ---------------------------------------------------------------------------------

BY_NAME = {f["name"]: f for f in PATH_FIXTURES}


def test_cell_index_convention():
    assert NAV_INDEX["cellIndex"] == "row * width + col"


def test_stair_boundary_risers_are_ordinary_edges():
    """Same stairs as stairs-in-stair-area; only the stair-area extent changes, and a boundary riser blocks."""
    ok, entry, exit_ = (Map(BY_NAME[n]) for n in ("stairs-in-stair-area", "stairs-riser-at-entry", "stairs-riser-at-exit"))
    assert (ok.v == entry.v).all() and (ok.v == exit_.v).all()
    assert ok.edge((17, 10), (18, 10)) is not None and entry.edge((17, 10), (18, 10)) is None
    assert ok.edge((35, 10), (36, 10)) is not None and exit_.edge((35, 10), (36, 10)) is None
    assert not entry.stairs[10, 17] and entry.stairs[10, 18] and exit_.stairs[10, 35] and not exit_.stairs[10, 36]


def test_diagonal_corner_cutting_hand_cases():
    assert BY_NAME["diagonal-corner-cut"]["expected"] == {"reachable": False}
    one = BY_NAME["diagonal-one-side-blocked"]["expected"]
    assert one["path"] == [[0, 0], [0, 1], [1, 1]] and one["cost"] == 0.05 + 0.05


def test_forbidden_steps_do_not_change_cells_or_clearance():
    """A forbidden height edge blocks only that edge: the cells stay walkable and keep their geometric clearance."""
    fx = BY_NAME["step-outside-stairs"]
    m = Map(fx)
    flat = Map({k: v for k, v in fx.items() if k not in ("height", "heightValues")})
    assert np.array_equal(m.clear, flat.clear)
    forbidden_next_to_path = [(a, (a[0] + dc, a[1] + dr)) for a in map(tuple, fx["expected"]["path"])
                              for dc in (-1, 0, 1) for dr in (-1, 0, 1) if (dc or dr)
                              and m.safe(a[0] + dc, a[1] + dr) and m.edge(a, (a[0] + dc, a[1] + dr)) is None]
    assert forbidden_next_to_path, "the path should pass cells that have a forbidden step edge"
    for a, _ in forbidden_next_to_path:
        assert m.safe(*a)


def test_heights_under_blocked_and_unknown_cells_are_ignored():
    fx = BY_NAME["height-under-blocked-ignored"]
    m = Map(fx)
    flat = Map({k: v for k, v in fx.items() if k not in ("height", "heightValues")})
    assert flat.dijkstra((6, 12), (33, 12)) == pytest.approx(fx["expected"]["cost"], abs=1e-12)
    assert {fx["rows"][r][c] for r in range(fx["grid"]["height"]) for c in range(fx["grid"]["width"])
            if m.v[r, c] >= 250} <= {"#", "?"}
