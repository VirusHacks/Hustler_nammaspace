# M7-A: 2.5D navigation (hardware-independent)

**Status: M7-A COMPLETE (software, synthetic and headless-browser evidence).** M7-B, the physical multi-level venue, is **NOT RUN**. Date: 1 Dec 2026.

**Authority.** Architecture D-HEIGHT H-1…H-7, as activated by ruling M6R-3. The decisions are recorded as **D-M7A** (M7A-1…3) in [M0-CONTRACTS.md](../decisions/M0-CONTRACTS.md).

## 1. Height field in the pipeline: PASS (S)

`pipeline/namma/grid25d.py` builds the 2.5D grid from the TSDF-fused LiDAR, ray free-space and walked camera positions.

**The floor:**

- The floor is the **lowest supported surface** in each cell.
- Gaps of 0.30 m or less are filled from neighbours.
- **Unknown cells stay blocked.**

**Obstacles:**

- An obstacle is an occupied point **0.15–1.8 m above the local floor**.
- Overhead structure, such as a shelf above head height, is neither an obstacle nor a floor.

**Encoding:**

- `height.png` is uint8 on the same grid as `grid.png`.
- The value is `origin + value × 0.02 m`. scene.json `height = {url, origin, step: 0.02}`.

**Refusals (the build fails):**

- Overlapping walkable levels, such as a mezzanine above a walked floor.
- Heights the uint8 encoding cannot represent: a range over 5.1 m.

**Preserved:**

- Lineage, editor edits including `stairs` rects, pinned cells, authoritative poses (pose-set id) and flat legacy scenes.
- Flat scenes still load without `height`.

**Height-aware pipeline consumers:**

- POI reachability and approach points;
- view poses (y = floor + eye);
- the tour;
- layout, plan and report;
- the package, which checks that `height.png` matches the grid (G-3).

## 2. One step rule in Python, JS and Swift: PASS

| Rule | Allowed rise |
|---|---|
| H-3, ordinary edge | rise ≤ `maxRise × L / riseWindow` (0.18 m per 0.30 m) |
| H-4, both cells in a stair area | ≤ `maxRise` per step |

| Language | Implementation |
|---|---|
| Python | `nav.NavGrid` |
| JS | `viewer/src/nav/grid.js attachHeights` → `stepOk` |
| Swift | `Navigate/Height.swift stepAllowed` |

All 19 shared nav fixtures produce exact paths and bit-identical costs in all three. Tests: `test_m7_nav_parity.py` (19) and Swift `NavigationEngineTests`.

## 3. WEB-10: one conservative swept footprint: PASS

An edge is allowed only if the agent footprint is in walkable cells at both cell centres and at the edge midpoint, in addition to the clearance rule. The footprint is the centre plus 8 ring points at 0.25 m (M7A-2).

The same predicate is used everywhere:

- A*;
- line-of-sight smoothing;
- start snapping;
- manual movement (`collision.js`);
- auto-walk.

The fixtures are unchanged. The viewer property test (`m7-height.test.js`) walks every smoothed route of a random grid with the collision model and never collides.

## 4. Viewer: PASS (S, headless Brave)

**Player and camera:**

- The player follows the floor: eased, with the eye clamped to 1.2–1.7 m above the floor.
- Manual movement refuses illegal rises.

**Height-aware features:** POIs, fly-to, auto-walk, the ribbon and chevrons (`floorFollowPoints`), the destination marker and the minimap.

**Editor:** draws stair areas, which are saved to `edits.json`. `FROM=grid ./scripts/reconstruct.sh …` rebuilds grid, height, POIs and everything after them.

**M7 smoke: 7/7** on a stairs scene. The splat is a point splat from fused LiDAR, labelled synthetic.

- The ribbon climbs from y 0.025 to 0.485 m.
- Walk-me-there arrives on the platform.
- A manual climb is blocked without the stair area and succeeds with it.

**Screenshots:** [M7-A-screens/](M7-A-screens/).

## 5. Tests: PASS

| Suite | Tests |
|---|---|
| `test_m7_height.py` | 11 |
| `test_m7_nav_parity.py` | 19 |
| `m7-height.test.js` | 6, including the WEB-10 property test |

`test_m7_height.py` covers:

- a flat room;
- measured and encoded platform heights;
- stairs without a stair area: the edge is blocked, the cells are not;
- legal stairs up and down;
- stairs too steep even inside a stair area;
- a gentle ramp;
- lecture-hall tiers;
- an overhead shelf;
- unknown space;
- an overlapping level refused;
- unrepresentable heights refused.

**Superseded test setups:**

- two M4 assertions that `height` was absent;
- an M4 POI test that needed a matching `height.png`.

Both changed because the ruling activates `height`.

## 6. Open

| Item | Status |
|---|---|
| M7-B: physical stairs, ramp or tiered room, with the real phone walk | **NOT RUN** ([PHYSICAL_TESTING.md](../PHYSICAL_TESTING.md)) |
| Brush 0.3.0 "early eof" on 480×360 synthetic datasets (works at 1920×1440) | Recorded, not patched (M7A-3) |
| Multi-level venues (overlapping floors) | DEFERRED: refused by design |
