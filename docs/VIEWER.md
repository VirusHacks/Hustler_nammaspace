# Web viewer: navigation, search and the annotation editor (M1)

The viewer is a Vite app with vanilla JavaScript, three.js 0.180, Spark 2.3.1 and Fuse.js 7.5.0. It is static: every feature on this page runs in the browser from scene files. The local editor's save endpoint is the only server code, and it exists only under `npm run edit` (development).

Contracts and rules: [decisions/M0-CONTRACTS.md](decisions/M0-CONTRACTS.md) (D-NAV, D-HEIGHT, D-POI, D-ROOM, D-GRID) and [shared/fixtures/navigation/RULES.md](../shared/fixtures/navigation/RULES.md).

## Commands

```bash
cd viewer
npm ci
npm run dev          # http://localhost:5173/?scene=demo       (add &debug for the fps/position readout)
npm test             # Vitest (unit, shared fixtures, editor and endpoint tests)
npm run typecheck    # tsc --checkJs, strict, on every M1 module
npm run build        # static production build in dist/ (no editor code, no write endpoint)
npm run preview      # serve dist/ locally (offline demo / LAN phones)
npm run edit         # development server WITH the editor save endpoint; open ?scene=<name>&edit
```

Browser smoke test (production build and editor). It has no npm dependencies and drives a local Chromium browser:

```bash
cd viewer && npm run build && npx vite preview --port 4179 --strictPort &
node scripts/dev/viewer-smoke.mjs "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser" /tmp/smoke prod http://localhost:4179/
npx vite --mode edit --port 5180 --strictPort &      # the editor pass writes the demo scene's annotation files
node scripts/dev/viewer-smoke.mjs "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser" /tmp/smoke-edit editor http://localhost:5180/
```

## Modules (`viewer/src/`)

| Folder | M1 modules | Responsibility |
|---|---|---|
| `core/` | `navigation.js` | Route lifecycle state machine: idle → calculating → active → recalculating → arrived / cancelled / unreachable. Re-plans when the player is more than 1 m off the route, at most once per second. Pure. |
| | `scene-data.js` | Loads the optional `pois.json` + `pois.manual.json` and `edits.json`. Problems are reported, never fatal. |
| | `spatial.js` | Wires everything to the existing player, camera, grid and render loop, per scene; `dispose()` cleans up. |
| `nav/` | `clearance.js` | Exact Euclidean distance transform with a blocked outside ring (R1). Cached per grid. |
| | `astar.js` | Navigation graph and deterministic A* (R2–R8). Reproduces all 19 shared fixtures exactly, bit-identical costs included. |
| | `height.js` | Height decoding, stair-area rasterisation (R9) and the step rule (R8). Flat when a scene has no height map. |
| | `smooth.js` | Safe line-of-sight string pulling (R11). Every move a shortcut implies is checked as an A* edge. |
| | `route.js` | Route model: A* cells, validated polyline, distance, ETA at 1.2 m/s, turns over 30°, room crossings, progress. |
| | `pois.js` | POI merge precedence (POI-3), rooms and zones (D-ROOM), approach positions (NAV-5). |
| | `search.js` | Fuse.js search over label, aliases, category and room. Exact label matches first. |
| `controls/` | `fly-to.js` | Search jump: glide, a fade when the straight line would cross a wall, or a cut under reduced motion. Always under 1 s. |
| | `autowalk.js` | "Walk me there" through the existing `player.target` mechanism. Collision is always on and nothing is teleported. |
| `rendering/` | `route-view.js`, `room-view.js` | Floor-level route ribbon with chevrons and a destination marker; room and zone outlines. |
| `ui/` | `poi-labels.js`, `info-card.js`, `search-bar.js`, `nav-hud.js` | Spatial labels, place card, search box, navigation HUD. The existing `minimap.js` gained a route overlay. |
| `editor/` | `editor-state.js`, `editor-ui.js`, `save-server.js` | `?edit` document model, panel, and the development-only save plugin. |

The navigation and data logic (`nav/*`, `core/navigation.js`, `core/scene-data.js`) never touches the DOM or three.js.

## Places, rooms and search

- **Data.** `scene.json` `"pois": { "url": "pois.json" }` names the generated list (pipeline, M4). `pois.manual.json` beside it holds manual changes and is merged with the approved precedence (D-POI). Rooms and zones are POI records with `category: "room"` or `"zone"` and a `polygon` (D-ROOM). Scenes without the key behave exactly as before.
- **Approach points.** Every place is navigated to the nearest cell reachable from the spawn's walkable area that has at least 0.30 m clearance. The label stays at the place's own position. A place with no such cell shows "No walkable route" and is never claimed reachable.
- **Labels** are anchored DOM buttons. They hide behind tall walls (layout.json walls, ≥ 1.9 m; furniture never hides a label), beyond 9 m (rooms 30 m) and when they would overlap a nearer label. `L` toggles them.
- **Rooms.** `N`, or the toolbar rooms button, shows room and zone outlines. A floor click inside one then selects it, and room labels are always clickable. Polygons are semantic only and never obstacles.
- **Search.** `/` focuses the box. Typing never moves the player. `↑` `↓` `Enter` choose a result and `Esc` clears or leaves. Choosing a result **jumps** there (fly-to) and opens its card. Walking navigation is the separate **Go here** button.

## Route lifecycle

1. **Go here** (on a place or room card) plans from the player's position to the approach point. It starts at the nearest safe cell within 1 m that the player can reach in a straight line without their collision footprint touching a wall, obstacle or unknown space (WEB-9). That leg is the first part of the route, so the player is never moved. If there is no such cell, the route is refused ("There is no safe way from where you stand…").
2. **Active.** The ribbon, minimap route and HUD show remaining distance, ETA and the next instruction, all computed from the route and the player's real position.
3. **Walk me there** drives the existing player along the route, turning at each validated corner. Any key, drag, joystick or click hands control back. If the player is blocked, the route is re-planned up to twice, then walking stops with a message.
4. **Recalculating** happens when the player is more than 1 m off the route, at most once per second.
5. **Arrived** within 0.4 m of the approach point. **End route** or `Esc` cancels and clears the ribbon, HUD and minimap overlay.
6. **Unreachable** shows a message, draws no route and keeps normal walking.

## Annotation editor (`?edit`, development only)

1. Run `npm run edit` and open `http://localhost:5173/?scene=<name>&edit`. The scene's `scene.json` must declare `"pois"` (for places and rooms) and `"edits": { "url": "edits.json" }` (for spatial edits).
2. Tools:
   - **Add place:** click the floor.
   - **Select:** click a label, then edit name, aliases, category, room, label height, **Move**, **Set view from camera** or **Delete**.
   - **Draw room / Draw zone:** click corners; Enter or **Finish** closes, Backspace undoes, Esc cancels.
   - **Blocker line**, **Blocker rect**, **Clear rect**, **Stair area:** two clicks.
3. **Save** validates with the shared contracts and writes `pois.manual.json` and/or `edits.json` atomically.
   - If the file changed on disk since loading (for example in another editor tab), the save is refused with a conflict instead of overwriting.
   - Deleting a place writes a `deleted: true` tombstone, so it stays deleted on later rebuilds.
4. **Spatial edits** (blockers, clears, stairs) are recorded for the grid stage. **They do not change navigation until the scene is rebuilt** (M4 grid stage); until then routes use the current `grid.png`. A clear rectangle never makes unknown space walkable. The panel says so.
5. The endpoint accepts only those two files inside an existing scene folder. It rejects path traversal, other files, invalid data, stale saves and cross-origin requests. It is part of neither `npm run build` nor `npm run preview`, and production `?edit` shows no editor.

## Known limitations (M1)

- Flat floors only. Height-aware routes, floor-following and stair integration in the player are M7. The engine already passes the height and stair fixtures.
- Saved spatial edits take effect only after a pipeline rebuild (M4).
- Door crossings are not announced, because scenes carry no reliable door data. Room crossings come from room polygons.
- Click-to-walk (existing) is a straight-line walk with collision, not pathfinding. Use **Go here** for routes.
- Mobile behaviour was verified only in desktop-browser emulation. Real-phone Safari is unverified (M2).

## Scene versions and the AR handoff (M5-A)

- `?scene=<venue>` opens the venue's active version; `?scene=<venue>&v=<N>` pins a published version. Unversioned scenes (`demo`) load exactly as before.
- The footer (bottom left; under the search box on phones) shows the scene, version and content hash, plus labels: Development build, Development, Synthetic data, Quality gate failed/overridden/unknown, Partial capture, Coverage unknown, Older version. Click it to switch scene or version.
- A versioned load is refused when the server's build.json does not match the scene list (content hash), and when scene.json's checksum differs (if the browser can hash). Unknown versions, missing files and failed splat downloads show the published versions and a "Try again" button.
- On iPhone/iPad Safari, place cards of versioned scenes show **Navigate in AR**: `nammacapture://navigate?scene=…&poi=…&v=…&hash=…`. It opens the Namma Capture app, which installs that exact version and shows the destination. AR guidance itself arrives in M8.
