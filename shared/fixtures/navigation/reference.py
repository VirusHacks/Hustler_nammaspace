"""Reference 2.5D grid A* used ONLY to author the expected paths in shared/fixtures/navigation.

It is not product code: the viewer (viewer/src/nav/astar.js, M1) and the iOS app (Navigate/AStar.swift, M8) get
their own implementations, which must reproduce these fixtures exactly. Pure Python, no NumPy, no imports from
the pipeline or viewer. Rules R0-R10 are spelled out in RULES.md and
approved in docs/decisions/M0-CONTRACTS.md.
"""

import heapq
import math

SQRT2 = math.sqrt(2.0)
EPS = 1e-9  # metres; tolerance for boundary comparisons (R2, R3, R8)

DEFAULTS = {"agentRadius": 0.25, "clearance": 0.30, "maxRise": 0.18, "riseWindow": 0.30,
            "clearanceWeight": 0.5, "heightWeight": 2.0}

# 8 neighbours (dcol, drow), evaluated in this fixed order (row-major: up-left, up, up-right, left, right,
# down-left, down, down-right). Each neighbour is reached at most once per expansion.
NEIGHBOURS = [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)]


class Grid:
    def __init__(self, rows, cell=0.05, origin=(0.0, 0.0), heights=None, height_meta=None, stairs=(), params=None):
        self.rows = rows
        self.h, self.w = len(rows), len(rows[0])
        self.cell = cell
        self.origin_x, self.origin_z = origin
        self.walkable = [[ch == "." for ch in r] for r in rows]  # '#' blocked, '?' unknown = blocked (R0)
        self.values = heights  # list of rows of 0..255 height.png values, or None
        self.height_meta = height_meta or {"origin": 0.0, "step": 0.02}
        self.p = {**DEFAULTS, **(params or {})}
        self.stairs = self._rasterize(stairs)
        self.clear = self._clearance()

    # R9 (existing edits/blocker semantics, namma.grid.rasterize_blockers): a cell is inside a rect when its centre
    # lies within half a cell of the rect.
    def _rasterize(self, rects):
        out = [[False] * self.w for _ in range(self.h)]
        half = self.cell / 2
        for x0, z0, x1, z1 in rects:
            for r in range(self.h):
                z = self.origin_z + (r + 0.5) * self.cell
                for c in range(self.w):
                    x = self.origin_x + (c + 0.5) * self.cell
                    if x0 - half <= x <= x1 + half and z0 - half <= z <= z1 + half:
                        out[r][c] = True
        return out

    # R1: clearance = cellSize * sqrt(d2), d2 = squared cell distance from the cell centre to the nearest
    # non-walkable cell centre; the cells just outside the grid count as non-walkable (unknown = blocked).
    def _clearance(self):
        blocked = [(c, r) for r in range(self.h) for c in range(self.w) if not self.walkable[r][c]]
        out = [[0.0] * self.w for _ in range(self.h)]
        for r in range(self.h):
            for c in range(self.w):
                if not self.walkable[r][c]:
                    continue
                border = min(c + 1, self.w - c, r + 1, self.h - r)
                d2 = border * border
                for bc, br in blocked:
                    dd = (bc - c) ** 2 + (br - r) ** 2
                    if dd < d2:
                        d2 = dd
                out[r][c] = self.cell * math.sqrt(d2)
        return out

    def index(self, c, r):
        return r * self.w + c

    def inside(self, c, r):
        return 0 <= c < self.w and 0 <= r < self.h

    # R2: a cell is safe when walkable and its clearance exceeds the agent radius.
    def safe(self, c, r):
        return self.inside(c, r) and self.walkable[r][c] and self.clear[r][c] > self.p["agentRadius"] + EPS

    def height(self, c, r):
        if self.values is None:
            return 0.0
        return self.height_meta["origin"] + self.values[r][c] * self.height_meta["step"]

    def dv(self, a, b):
        if self.values is None:
            return 0
        return abs(self.values[b[1]][b[0]] - self.values[a[1]][a[0]])

    # R8: |dh| <= maxRise * L / riseWindow, except between two stair-area cells where |dh| <= maxRise.
    # A forbidden step is a blocked EDGE only; it never changes either cell's walkability or clearance.
    def step_ok(self, a, b, length):
        dh = self.dv(a, b) * self.height_meta["step"]
        if self.stairs[a[1]][a[0]] and self.stairs[b[1]][b[0]]:
            return dh <= self.p["maxRise"] + EPS
        return dh <= self.p["maxRise"] * length / self.p["riseWindow"] + EPS

    def lengths(self):
        return self.cell, self.cell * SQRT2

    # R5: cost = L * (1 + w_c / min(clearance(a), clearance(b))) + w_h * |dv| * step
    def edge_cost(self, a, b):
        orth, diag = self.lengths()
        length = diag if a[0] != b[0] and a[1] != b[1] else orth
        ce = min(self.clear[a[1]][a[0]], self.clear[b[1]][b[0]])
        return length * (1.0 + self.p["clearanceWeight"] / ce) + self.p["heightWeight"] * (self.dv(a, b) * self.height_meta["step"])

    # R4: 8-connected; a diagonal move needs both orthogonal neighbours safe (no corner cutting); R8 on every edge.
    def moves(self, a):
        orth, diag = self.lengths()
        c, r = a
        for dc, dr in NEIGHBOURS:
            b = (c + dc, r + dr)
            if not self.safe(*b):
                continue
            if dc and dr and not (self.safe(c + dc, r) and self.safe(c, r + dr)):
                continue
            if not self.step_ok(a, b, diag if dc and dr else orth):
                continue
            yield b

    # R6: octile heuristic in metres, h = (dmax - dmin) * L_orth + dmin * L_diag
    def heuristic(self, a, goal):
        orth, diag = self.lengths()
        dx, dy = abs(a[0] - goal[0]), abs(a[1] - goal[1])
        return (max(dx, dy) - min(dx, dy)) * orth + min(dx, dy) * diag


def astar(grid: Grid, start, goal, trace=None):
    """R7: open set ordered by (f, h, cell index); g/parent only replaced by a strictly lower g; closed nodes are
    never reopened. Returns (path cells, cost) or (None, None)."""
    start, goal = tuple(start), tuple(goal)
    if not (grid.safe(*start) and grid.safe(*goal)):
        return None, None
    g = {start: 0.0}
    parent = {start: None}
    h0 = grid.heuristic(start, goal)
    heap = [(0.0 + h0, h0, grid.index(*start), start)]
    closed = set()
    while heap:
        f, h, idx, cur = heapq.heappop(heap)
        if cur in closed:
            continue
        if trace is not None:
            trace.append((cur, f, h))
        if cur == goal:
            path = []
            n = cur
            while n is not None:
                path.append(n)
                n = parent[n]
            return path[::-1], g[cur]
        closed.add(cur)
        for nb in grid.moves(cur):
            if nb in closed:
                continue
            ng = g[cur] + grid.edge_cost(cur, nb)
            if ng < g.get(nb, math.inf):
                g[nb] = ng
                parent[nb] = cur
                hn = grid.heuristic(nb, goal)
                heapq.heappush(heap, (ng + hn, hn, grid.index(*nb), nb))
    return None, None


def path_cost(grid: Grid, path):
    total = 0.0
    for a, b in zip(path, path[1:]):
        total += grid.edge_cost(a, b)
    return total


def path_length(grid: Grid, path):
    orth, diag = grid.lengths()
    return sum(diag if a[0] != b[0] and a[1] != b[1] else orth for a, b in zip(path, path[1:]))
