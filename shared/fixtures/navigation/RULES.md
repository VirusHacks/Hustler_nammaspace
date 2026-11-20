# Navigation and height rules behind the shared fixtures

**Status: approved (M0.1); NAV-14 tolerance explicitly approved at the start of M1.** The viewer implementation (`viewer/src/nav/`, M1) reproduces every fixture exactly. The decision record is [docs/decisions/M0-CONTRACTS.md](../../../docs/decisions/M0-CONTRACTS.md) (D-NAV, D-HEIGHT). These rules are normative for the viewer (`src/nav/`, M1) and the iOS app (`Navigate/AStar.swift`, M8). Both must reproduce every fixture in this folder exactly. `reference.py` is the fixture-authoring implementation, and its evaluation order is part of the rules.

| Rule | Statement |
|---|---|
| R0 | `grid.png` value > 127 = walkable, else blocked. Unknown space is written as blocked (0). Space outside the grid is blocked. Height values never make a cell walkable. |
| R1 | clearance(cell) = `cellSize × sqrt(d²)`, where d² is the squared cell distance (integers) from the cell centre to the nearest non-walkable cell centre. The ring of cells just outside the grid counts as non-walkable. Height is ignored. |
| R2 | A cell is **safe** when it is walkable and `clearance > agentRadius + 1e-9` (strict: a cell exactly 0.25 m from a blocked centre is not safe). |
| R3 | A POI approach cell needs `clearance ≥ clearance − 1e-9`, where the right-hand side is the 0.30 m approach parameter. |
| R4 | 8-connected moves between safe cells. A diagonal move needs both orthogonally adjacent cells to be safe (no corner cutting). R8 applies to every edge. Neighbours are evaluated in this order, as (dcol, drow): (−1,−1), (0,−1), (1,−1), (−1,0), (1,0), (−1,1), (0,1), (1,1). |
| R5 | Edge cost a→b = `L × (1 + clearanceWeight / min(clearance(a), clearance(b))) + heightWeight × (abs(Δv) × step)`. L is `cellSize` (orthogonal) or `cellSize × √2` (diagonal). clearanceWeight = 0.5, heightWeight = 2, Δv = the difference in height.png values. |
| R6 | h = `(dmax − dmin) × L_orth + dmin × L_diag`, where L_orth = `cellSize`, L_diag = `cellSize × √2`, and dmax and dmin are the larger and smaller of abs(Δcol) and abs(Δrow). |
| R7 | The open set is ordered by (f = g + h, then h, then **cell index = row × width + col**), lowest first. Row 0 = smallest z, col 0 = smallest x. g and parent change only when the new g is strictly lower. Closed cells are never reopened. If the start or goal is not safe, there is no path. |
| R8 | Step rule on an edge of length L. Ordinary edge: `abs(Δv) × step ≤ maxRise × L / riseWindow + 1e-9`, i.e. 0.03 m orthogonally and 0.0424 m diagonally. When **both** endpoints are stair-area cells: `abs(Δv) × step ≤ maxRise + 1e-9` (0.18 m inclusive, rising or falling). Entering or leaving a stair area is an ordinary edge. A forbidden step blocks only that edge. |
| R9 | A cell is in an `edits.json` stairs rect (or any edits rect) when its centre is within half a cell of the rect. This is the existing `namma.grid.rasterize_blockers` rule. |
| R10 | Heights stored under blocked or unknown cells are ignored, because no edge ever enters those cells. There is no no-data value. |
| R11 | Route smoothing (line-of-sight string pulling) may only produce segments that pass R2, R4 and R8 at every cell they cross. Catmull-Rom is display-only. Implemented in M1 by `viewer/src/nav/smooth.js`: a segment becomes its chain of grid moves (one diagonal move at an exact corner crossing), and each move must be a legal A* edge. Tests: every smoothed fixture path, plus the step-rule and corner cases. |

All arithmetic is IEEE-754 binary64, evaluated in the order written above. For example, f is computed as `g + h`, and g accumulates as `g_parent + edge_cost`.

## Hand derivation: `tiebreak-hand`

The grid is 3 × 2 cells, all walkable, with agentRadius 0 and clearanceWeight 0, so cost = length. Write c = 0.05.

- Start S = (0,0), index 0. Goal G = (2,1), index 5.
- Expand S. It pushes:
  - (1,0): g = c, h = c√2, f = c + c√2
  - (0,1): g = c, h = 2c, f = 3c
  - (1,1): g = c√2, h = c, f = c√2 + c
- f(1,0) and f(1,1) are equal: both evaluate to `0.12071067811865477`. The tie goes to the lower h, so (1,1) is expanded first.
- Expanding (1,1) pushes G with f equal to f(1,0) again. G wins on h (0).
- **Expected path: (0,0) → (1,1) → (2,1).** Reversing the h tie-break would give (0,0) → (1,0) → (2,1).

## Hand derivations: corner cutting

- `diagonal-corner-cut`: the room is the 2 × 2 cells at the top left. Its only exit is the diagonal (1,1) → (2,2), and both (2,1) and (1,2) are blocked, so the goal is **unreachable**.
- `diagonal-one-side-blocked`: (1,0) is blocked, so (0,0) → (1,1) is forbidden even though (0,1) is free. The path is (0,0) → (0,1) → (1,1), cost 0.10.

## Fixture coverage

| Situation | Fixtures |
|---|---|
| walkable / blocked / unknown, start and goal | open-room, unknown-is-blocked |
| obstacle avoidance, clearance | pillar-detour, narrow-gap-vs-doorway, doorway-passable, clearance-values |
| unreachable destinations | unreachable-sealed, unreachable-narrow-only, unsafe-goal, stairs-too-steep, stairs-riser-at-entry, stairs-riser-at-exit, diagonal-corner-cut |
| deterministic tie-breaking | tiebreak-hand, tiebreak-symmetric |
| diagonal movement near blocked cells | diagonal-corner-cut, diagonal-one-side-blocked |
| height transitions, maximum rise | ramp-allowed, step-outside-stairs, `../height/step-rule.json` (18 edges) |
| stair areas: inside, entering, leaving, excessive at the boundary | stairs-in-stair-area, stairs-riser-at-entry, stairs-riser-at-exit, stairs-too-steep, step-rule edges |
| height next to or under blocked cells; clearance independent of forbidden steps | height-under-blocked-ignored, step-outside-stairs (test `test_forbidden_steps_do_not_change_cells_or_clearance`) |

## Regenerating

```bash
uv run --project pipeline python shared/fixtures/navigation/generate.py
```

`pipeline/tests/test_shared_fixtures.py` checks every expected path as follows:

- It re-derives the result with an independent Dijkstra search that shares no code with `reference.py`, and confirms the optimal cost.
- It checks that every step is legal under R2, R4 and R8.
- It pins the hand-derived cases above.
- It checks that regenerating reproduces every file byte-for-byte.
