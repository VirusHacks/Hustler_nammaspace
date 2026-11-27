# Capturing and publishing our own scene (`home`)

A checklist for the team: film, process on the team Mac, review, publish. Every step names who does it.

## A. On site (a person with a phone and a tape measure, ~20 min)

1. Follow [docs/SOP.md](SOP.md) steps 1–5: prepare the space, measure, set up the phone, film one continuous **landscape** video, check it.
2. Fill in the on-site checklist in the SOP, especially:
   - camera height (floor to the phone's lens, holding it as you film),
   - 2–3 tape measurements with a description each,
   - the start and end time of every Loop C (phone above your head).
3. Optional but useful for the demo video: a teammate films the filmer.

## B. On the team Mac (setup once, ~15 min)

```bash
git clone https://github.com/Dash10107/namma-iit.git && cd namma-iit   # or git pull on the right branch
brew install colmap ffmpeg uv node && npm i -g @playcanvas/splat-transform
# Brush v0.3.0 into tools/brush/: see docs/TOOLS.md
./scripts/reconstruct.sh --check        # every tool must say "found"
(cd pipeline && uv sync) && (cd viewer && npm ci)
```

## C. Hand-off (~5 min)

1. Copy the video to `data/home/video.mov` (`data/` is git-ignored: the raw video never goes into git).
2. `cp docs/capture.template.json data/home/capture.json` and fill it in from the on-site notes (`scene: "home"`).
3. Check it: `uv run --project pipeline namma capture-check data/home/capture.json --name home`

## D. First run (~1–2 h, mostly COLMAP and training)

```bash
./scripts/reconstruct.sh data/home/video.mov home
```

It stops early with a message if something is wrong (missing tool, bad capture.json, too few frames registered, floor not found). Fix what it says and run the same command again: finished steps are skipped.

## E. Locate the tape measurements (~10 min)

1. `cd viewer && npm run dev`, open `http://localhost:5173/?scene=home&debug`.
2. For each measurement: stand in the middle of that room (or in that doorway), read `x … z …` from the top-left readout, and add to its entry in `data/home/capture.json`: `"at": [x, z], "axis": "x"` (tape ran left–right on the minimap) or `"z"` (up–down).
3. Rerun the check: `FROM=verify ./scripts/reconstruct.sh data/home/video.mov home`
4. If an error is above ~3 %, set `"scaleCorrection": true` and run the same command again.

## F. Review the report (`work/home/report.md`)

| Check | Pass | If not |
|---|---|---|
| Registered (COLMAP) | ≥ 80 % | Capture issue: blur, fast turns, plain walls. Re-film the problem room with slower, sideways moves |
| Scale table | every error ≤ 3 % after any correction | Wrong `at`/`axis` (re-locate), or a glass wall made the ray miss: add a blocker |
| Floor check | ok | The floor was barely filmed (Loop C), or the floor is glossy/plain |
| Cleanup | final ≤ 1.5 M Gaussians; bounds < 30 % | Bounds > 30 %: raise `cleanMargin` |
| Walkable map warnings | 0 m² far from cameras, 0 narrow necks, or each one explained | Add blockers (README, "Fixing the walkable map"), then `FROM=grid` |
| `splat.spz` / phone | ≤ 60 MB / ≤ 15 MB | `SH_BANDS=1 FROM=spz …` for a smaller desktop file |

Also open `work/home/filters.png` (what cleanup removed) and `work/home/gaps.png` (suspicious walkable spots).

## G. Walk it (~10 min, desktop and phone)

`http://localhost:5173/?scene=home&debug` (phone on the same Wi-Fi: `npm run dev -- --host`, then the Network URL):

- [ ] Spawn point faces into the room
- [ ] Every room reachable through its doorway
- [ ] Can't walk through walls, glass or into mirrors
- [ ] Eye height feels natural (no view over unfilmed furniture tops)
- [ ] No obvious needles or floaters along the main routes
- [ ] Note the FPS (debug readout) on a laptop and a phone for docs/RESULTS.md
- [ ] Save 3–4 screenshots to `docs/screens/home-*.jpeg`

## H. Publish

1. Add `{ "name": "home", "title": "…" }` to `viewer/public/scenes/index.json` and set `"default": "home"`.
2. Check the files are under 90 MB each, then commit `viewer/public/scenes/home/` (never `data/` or `work/`).
3. `(cd viewer && npm test && npm run build)`, then `vercel deploy --prod` from the repo root.
4. Copy the numbers from `work/home/report.md` into `docs/RESULTS.md`.
