"""Navigation semantics the pipeline needs at build time (POI approach cells and reachability, Architecture 5.6/5.7).

Same rules as the viewer (viewer/src/nav/astar.js, pois.js) and the shared reference
(shared/fixtures/navigation/RULES.md, D-NAV), checked against the shared fixtures in tests/test_m4_nav.py:

  NAV-2  unknown and out-of-grid space is blocked
  NAV-3  clearance = cellSize * sqrt(d²) to the nearest blocked cell centre; the ring just outside the grid is blocked
  NAV-4  safe = walkable and clearance > agentRadius + 1e-9
  NAV-5  approach cell: clearance >= 0.30 - 1e-9
  NAV-7  8-connected moves, no diagonal corner cutting (both orthogonal neighbours safe)
  nearest cell: centre distance, then lowest cell index (row * width + col)

M7: height-aware edges (H-3 ordinary rise <= maxRise * L / riseWindow; H-4 stair areas: <= maxRise per step only when
both ends are stair cells; H-6 a forbidden step blocks the edge, never the cell) and the shared WEB-10 footprint (the
agent's centre and 8 ring points at agentRadius in walkable cells, at both cell centres and the half-cell substep
between them; viewer astar.js footprintClear). Without height.png every edge is level (old behaviour).
"""

import math

from collections import deque

import numpy as np
import scipy.ndimage

from namma.contracts import NAV_DEFAULTS

EPS = 1e-9
NEIGHBOURS = [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)]  # (dcol, drow), NAV-13


def clearance_field(walkable: np.ndarray, cell: float) -> np.ndarray:
    """NAV-3 clearance (metres) of every cell; 0 for blocked cells. Exact Euclidean distance transform."""
    w = np.asarray(walkable, dtype=bool)
    padded = np.pad(w, 1, constant_values=False)  # the ring just outside the grid is blocked
    d = scipy.ndimage.distance_transform_edt(padded)[1:-1, 1:-1]
    return np.where(w, cell * d, 0.0)


RING = [(math.cos(k * math.pi / 4), math.sin(k * math.pi / 4)) for k in range(8)]  # viewer collision.js RING


class NavGrid:
    def __init__(self, walkable: np.ndarray, origin_x: float, origin_z: float, cell: float, params: dict | None = None,
                 heights: np.ndarray | None = None, height_step: float = 0.02, stairs: np.ndarray | None = None,
                 height_origin: float = 0.0):
        self.walkable = np.asarray(walkable, dtype=bool)
        self.h, self.w = self.walkable.shape
        self.origin_x, self.origin_z, self.cell = float(origin_x), float(origin_z), float(cell)
        self.p = {**NAV_DEFAULTS, **(params or {})}
        self.clearance = clearance_field(self.walkable, self.cell)
        self.safe = self.walkable & (self.clearance > self.p["agentRadius"] + EPS)
        self.approach_ok = self.walkable & (self.clearance >= self.p["clearance"] - EPS)
        self.heights = None if heights is None else np.asarray(heights, dtype=np.int64)
        if self.heights is not None and self.heights.shape != self.walkable.shape:
            raise ValueError("height values must have the grid's shape")
        self.height_step = float(height_step)
        self.height_origin = float(height_origin)
        self.stairs = np.zeros_like(self.walkable) if stairs is None else np.asarray(stairs, dtype=bool)
        self.footprint = np.zeros_like(self.safe)
        for r, c in zip(*np.nonzero(self.safe)):
            self.footprint[r, c] = self.footprint_clear(*self.centre(c, r))

    def footprint_clear(self, x: float, z: float) -> bool:
        """WEB-10 shared footprint: centre and the 8 RING points at agentRadius in walkable cells."""
        rad = self.p["agentRadius"]
        for px, pz in [(x, z)] + [(x + cx * rad, z + cz * rad) for cx, cz in RING]:
            c, r = math.floor((px - self.origin_x) / self.cell), math.floor((pz - self.origin_z) / self.cell)
            if not (0 <= c < self.w and 0 <= r < self.h and self.walkable[r, c]):
                return False
        return True

    def floor_y(self, c: int, r: int) -> float:
        """Floor height of a cell (H-1 decode; 0 on a flat scene). Meaningful only where walkable (H-2)."""
        return 0.0 if self.heights is None else self.height_origin + float(self.heights[r, c]) * self.height_step

    def step_allowed(self, c: int, r: int, nc: int, nr: int, diagonal: bool) -> bool:
        """H-3 / H-4 with the NAV-14 tolerance (viewer height.js stepAllowed)."""
        if self.heights is None:
            return True
        dh = abs(int(self.heights[nr, nc]) - int(self.heights[r, c])) * self.height_step
        if self.stairs[r, c] and self.stairs[nr, nc]:
            return dh <= self.p["maxRise"] + EPS
        length = self.cell * math.sqrt(2) if diagonal else self.cell
        return dh <= (self.p["maxRise"] * length) / self.p["riseWindow"] + EPS

    @classmethod
    def from_meta(cls, walkable, meta: dict, params=None) -> "NavGrid":
        return cls(walkable, meta["originX"], meta["originZ"], meta["cellSize"], params)

    def index(self, c: int, r: int) -> int:
        return r * self.w + c

    def centre(self, c: int, r: int) -> tuple[float, float]:
        return self.origin_x + (c + 0.5) * self.cell, self.origin_z + (r + 0.5) * self.cell

    def cell_at(self, x: float, z: float) -> tuple[int, int] | None:
        c, r = int(np.floor((x - self.origin_x) / self.cell)), int(np.floor((z - self.origin_z) / self.cell))
        return (c, r) if 0 <= c < self.w and 0 <= r < self.h else None

    def moves(self, c: int, r: int):
        for dc, dr in NEIGHBOURS:
            nc, nr = c + dc, r + dr
            if not (0 <= nc < self.w and 0 <= nr < self.h) or not self.safe[nr, nc]:
                continue
            if dc and dr and not (self.safe[r, c + dc] and self.safe[r + dr, c]):
                continue  # NAV-7: no corner cutting
            if not (self.footprint[r, c] and self.footprint[nr, nc]):
                continue  # WEB-10 footprint at both centres
            mx, mz = self.centre(c, r)
            if not self.footprint_clear(mx + dc * self.cell / 2, mz + dr * self.cell / 2):
                continue  # ... and at the half-cell substep
            if not self.step_allowed(c, r, nc, nr, bool(dc and dr)):
                continue  # H-3 / H-4: a forbidden step blocks the edge, never the cell (H-6)
            yield nc, nr

    def reachable_from(self, c: int, r: int) -> np.ndarray:
        """Cells reachable from (c, r) through legal edges (empty if the start is not safe)."""
        seen = np.zeros_like(self.safe)
        if not (0 <= c < self.w and 0 <= r < self.h) or not self.safe[r, c]:
            return seen
        seen[r, c] = True
        q = deque([(c, r)])
        while q:
            cc, rr = q.popleft()
            for nc, nr in self.moves(cc, rr):
                if not seen[nr, nc]:
                    seen[nr, nc] = True
                    q.append((nc, nr))
        return seen

    def nearest(self, x: float, z: float, accept: np.ndarray, max_dist: float = np.inf) -> tuple[int, int] | None:
        """Accepted cell nearest to (x, z) by centre distance, then lowest index (viewer nearestCell)."""
        rr, cc = np.nonzero(accept)
        if not len(rr):
            return None
        px, pz = self.origin_x + (cc + 0.5) * self.cell, self.origin_z + (rr + 0.5) * self.cell
        d = np.hypot(px - x, pz - z)
        ok = d <= max_dist
        if not ok.any():
            return None
        idx = rr * self.w + cc
        order = np.lexsort((idx[ok], d[ok]))
        k = order[0]
        return int(cc[ok][k]), int(rr[ok][k])

    def start_cell(self, x: float, z: float, max_dist: float = 1.0) -> tuple[int, int] | None:
        """The spawn's start: its own cell when safe, else the nearest safe cell within max_dist (WEB-9 radius)."""
        return self.nearest(x, z, self.safe, max_dist)
