# Migration from the previous repository

**Source (read-only):** `../namma-iit/` (Namaste/Namma Space IIT, Round 1 implementation). It is a git repository on branch `phase3-submission`, HEAD `b1c12e7`.
**Destination:** this repository (`new/`).
**Date:** 29 Nov 2026 (M0).

The source was never modified. A snapshot of its 1078 files (size and mtime), its HEAD and its `git status` was taken before migration and again after. All three are identical; see `docs/milestones/M0.md` §9. Files were copied, not moved, and nothing in this repository imports, links to or runs anything from the source. M0 §10 proves this by running every test suite in a copy of this repo with no sibling old repo.

Classification: **REUSE** = copied unchanged. **ADAPT** = copied with listed changes. **REFERENCE** = kept for history only. **EXCLUDE** = not migrated. **DEFER** = needed in a later milestone.

## Pipeline (Python 3.12, uv)

| Source | Destination | Responsibility | Class | Dependencies | Adaptation | Status | Tests |
|---|---|---|---|---|---|---|---|
| `pipeline/namma/{align,capture,checks,clean,colmap_io,demo,frames,grid,layout,plan,ply_io,report,scene,tour,verify,views}.py` | `pipeline/namma/` | Tier-3 video pipeline stages: frames, COLMAP I/O and checks, alignment (camera-height scale), cleanup, 2D grid (5 cm, white = walkable, blockers), layout, plan, tour, views, report, scale verification, scene.json | REUSE | numpy, scipy, plyfile, pillow | none (byte-identical) | migrated, tests pass | `pipeline/tests/test_*.py` (131 tests, migrated unchanged) |
| `pipeline/namma/cli.py` | `pipeline/namma/cli.py` | `namma` CLI, registry of stage modules | ADAPT | — | registers the new `namma.contracts` and `namma.bundle` stages (2 lines) | migrated | `test_contracts.py`, `test_bundle.py` CLI tests |
| `pipeline/pyproject.toml`, `pipeline/uv.lock` | same | Python project and lockfile | ADAPT | — | added `jsonschema>=4.23` (contract validation). Lock additions only: jsonschema 4.26.0, jsonschema-specifications, referencing, rpds-py, attrs, typing-extensions. **No existing pin changed.** | migrated | full suite |
| `pipeline/tests/*` (incl. `synthetic.py`) | `pipeline/tests/` | Unit and known-answer tests for the stages above | REUSE | — | none | 130 pass, 1 pre-existing environmental failure (see M0 §15) | — |
| `pipeline/requirements.frozen-.venv.txt` | — | untracked local freeze | EXCLUDE | — | — | — | — |
| `pipeline.py` | `pipeline.py` | Python front end to `scripts/reconstruct.sh` (tier-3 video entry point) | REUSE | stdlib | none | migrated; `--check` and `--dry-run` run | `test_pipeline_entry.py` |

Pipeline modules from Architecture v1.1 §6.2 and their state:

| Module | Architecture status | M0 state |
|---|---|---|
| `bundle.py` | new | **M0 subset:** structural validation (manifest schema, files, sizes, sha256, JSONL contracts, counts, timestamps, cross-references) + `namma bundle-check`. Tracking %, frame-gap and marker-overlap QA gates: **DEFER M4**. |
| `arkit_io.py` | new | **M0 subset:** ARKit → COLMAP conversions (pose, per-frame PINHOLE intrinsics, depth intrinsics, depth unprojection, text-model writer), as needed by the reprojection known-answer test. LiDAR points3D with z-tested tracks and the `--bundle` stage: **DEFER M4**. |
| `contracts.py` | (not named; supports "schemas validated in pytest") | new in M0: schema + semantic validation, `decode_height`, `nav_params`, `namma contract-check` |
| `frames.py` (bundle loading), `zones.py`, `refine.py`, `fuse.py`, `align_arkit()`, `grid.py` (floor field, height.png, edits.json), `pois.py`, `rooms.py`, height-aware `tour/plan/views/layout`, `report.py` branches, `package.py` | new/extend | **DEFER** (M4–M7). Not started. |

## Scripts

| Source | Destination | Responsibility | Class | Adaptation | Status |
|---|---|---|---|---|---|
| `scripts/reconstruct.sh` | `scripts/reconstruct.sh` | resumable tier-3 pipeline (frames → COLMAP → train → align … → spz) | ADAPT | comments: `scripts/kaggle_train.py` → `scripts/train/kaggle_train.py`. Logic unchanged (the `basename == kaggle_train.py` test still matches). | migrated; `--check` runs (Brush binary missing, see below) |
| `scripts/kaggle_train.py` | `scripts/train/kaggle_train.py` | drop-in remote GPU trainer (Kaggle, gsplat 1.5.3 MCMC, `--no-normalize-world-space`) | ADAPT | moved under `scripts/train/` per Architecture §9; docstring paths updated. Its `HERE / "kaggle" / "train_gsplat.py"` lookup is preserved by moving both files together. | migrated; **not executed** (needs Kaggle credentials + GPU) |
| `scripts/kaggle/train_gsplat.py` | `scripts/train/kaggle/train_gsplat.py` | the Kaggle kernel script (gsplat 1.5.3) | ADAPT | header comment path | migrated; not executed |
| — | `scripts/train/gsplat_job.py` | unified RunPod/Modal/Kaggle job | DEFER M4 | — | not started |

## Viewer (Vite 7, vanilla JS, three.js 0.180, Spark 2.3.1)

| Source | Destination | Responsibility | Class | Adaptation | Status | Tests |
|---|---|---|---|---|---|---|
| `viewer/src/{collision,compare,grid,hud,input,keys,layout-view,main,minimap,motion,plan-view,player,render-loop,resolution,spot,toolbar,touch,tour}.js`, `style.css` | `viewer/src/<group>/` (M0.1 mapping below) | rendering (main, render-loop, resolution), controls (input, keys, motion, touch, player, collision), grid, UI (hud, toolbar, minimap, plan-view, layout-view, compare, tour), styles | REUSE | none | migrated | 18 migrated test files, 98 tests |
| `viewer/src/scene-config.js` | `viewer/src/core/scene-config.js` | scene.json v1 parsing | ADAPT | validates the new **optional** v1.1 keys (`height`, `pois`, `edits`, `nav`, `ar`, `quality`); `grid.width/height` must be positive integers and `cellSize` > 0 (all committed scenes comply); JSDoc annotations for checkJs. No change for existing scenes. | migrated | `scene-config.test.js` (unchanged, passes), `contracts.test.js` |
| `viewer/index.html`, `vite.config.js`, `package.json`, `package-lock.json` | same | entry point, build, published-scenes-only plugin | REUSE / ADAPT (`package.json`) | `package.json`: added `typescript@5.9.3` (dev, exact) and a `typecheck` script. The lockfile only gained typescript. | migrated; build OK | — |
| `viewer/tests/*` | `viewer/tests/` | unit tests | REUSE | none | pass | — |
| `viewer/public/scenes/index.json`, `demo/` | same | published scenes (synthetic demo; the Round 1 sample scene was removed for Round 2) | REUSE | none | migrated; load and validate on all 3 platforms | `scene-index.test.js`, `contracts.test.js`, `test_contracts.py`, Swift `SceneCompatibility` |
| `viewer/public/scenes/{ikea,store,house}/` | — | local-only third-party/test scenes, git-ignored, not redistributable | EXCLUDE | — | — | — |
| `viewer/dist/` | — | build output | EXCLUDE | — | regenerated by `npm run build` | — |

### Viewer module mapping (final, M0.1)

The flat `src/` layout was reorganised in M0.1 (decision D-REPO R-1). Every file was **moved**: there are no shims and no duplicate implementations. Only relative import specifiers changed, plus the two paths in `index.html`. A diff against the original files, ignoring relative import lines, shows all 19 legacy modules unchanged. The production bundle hash (`index-DvTa2sBB.js`) is identical before and after the move, so the build output is byte-identical.

| Old path (M0) | New path | Group |
|---|---|---|
| `src/main.js` | `src/core/main.js` | core: application bootstrap and lifecycle (`index.html` entry) |
| `src/scene-config.js` | `src/core/scene-config.js` | core: scene configuration |
| `src/core/contracts.js` | `src/core/contracts.js` | core: shared contracts |
| `src/render-loop.js` | `src/rendering/render-loop.js` | rendering |
| `src/resolution.js` | `src/rendering/resolution.js` | rendering |
| `src/layout-view.js` | `src/rendering/layout-view.js` | rendering (three.js outline overlay) |
| `src/input.js` | `src/controls/input.js` | controls (desktop keyboard and mouse) |
| `src/keys.js` | `src/controls/keys.js` | controls (bindings) |
| `src/motion.js` | `src/controls/motion.js` | controls (walking feel, click and scroll to walk) |
| `src/touch.js` | `src/controls/touch.js` | controls (mobile joystick) |
| `src/player.js` | `src/controls/player.js` | controls (player movement) |
| `src/grid.js` | `src/nav/grid.js` | nav |
| `src/collision.js` | `src/nav/collision.js` | nav |
| `src/hud.js` | `src/ui/hud.js` | ui (overlays) |
| `src/toolbar.js` | `src/ui/toolbar.js` | ui |
| `src/minimap.js` | `src/ui/minimap.js` | ui |
| `src/plan-view.js` | `src/ui/plan-view.js` | ui |
| `src/compare.js` | `src/ui/compare.js` | ui (photo vs twin) |
| `src/tour.js` | `src/ui/tour.js` | ui |
| `src/spot.js` | `src/ui/spot.js` | ui ("share this spot" link) |
| `src/style.css` | `src/styles/style.css` | styles |

`src/editor/` was created in M1 with real content (editor-state, editor-ui, save-server). `src/utils/` is still not created: no module is a genuinely shared, independent helper. Architecture v1.1 §6.3 names `player.js` and `scene-config.js` without a folder; they live at `src/controls/player.js` and `src/core/scene-config.js`.

**M1 additions** (all new files; see [VIEWER.md](VIEWER.md)):

- `core/navigation.js`, `core/scene-data.js`, `core/spatial.js`
- `nav/clearance.js`, `nav/astar.js`, `nav/height.js`, `nav/smooth.js`, `nav/route.js`, `nav/pois.js`, `nav/search.js`
- `controls/autowalk.js`, `controls/fly-to.js`
- `rendering/route-view.js`, `rendering/room-view.js`
- `ui/poi-labels.js`, `ui/info-card.js`, `ui/search-bar.js`, `ui/nav-hud.js`
- `editor/editor-state.js`, `editor/editor-ui.js`, `editor/save-server.js`
- `styles/navigation.css`

**Existing modules touched in M1**, all additive:

- `core/main.js`: wiring, toolbar buttons, shortcuts, the DEV-only editor import.
- `core/scene-config.js`: nothing new beyond M0.1.
- `controls/input.js`: key state ignores typing in text fields.
- `controls/keys.js`: new bindings (`/`, `L`, `N`, list keys), `keyLabel("Slash")` → "/", JSDoc.
- `nav/collision.js`: JSDoc only.
- `ui/minimap.js`: `setOverlay()` for the route and destination.
- `ui/toolbar.js`: two icons.
- `index.html`: search, card, HUD, label layer, editor root, help rows.

**checkJs coverage** (`viewer/jsconfig.json`, strict) is **25 modules**: all 23 M1 modules, plus the legacy `controls/keys.js` and `nav/collision.js`, which are annotated because M1 modules import them.

16 legacy modules remain **not covered**. They are tested by Vitest but not type-annotated, and retrofitting them would be unrelated refactoring:

- `core/main.js`
- `controls/{input,motion,player,touch}.js`
- `nav/grid.js`
- `rendering/{layout-view,render-loop,resolution}.js`
- `ui/{compare,hud,minimap,plan-view,spot,toolbar,tour}.js`

## Sample data, configs, docs

| Source | Destination | Class | Notes |
|---|---|---|---|
| `test/sample/` (README + precomputed synthetic scene) | `test/sample/` | ADAPT | README gains one row pointing at the synthetic ARKit bundle |
| `vercel.json`, `.vercelignore` | same | REUSE | static hosting config unchanged (deployment changes are M5) |
| `.gitignore` | `.gitignore` | ADAPT | adds Swift build dirs, `scenes/*.zip`; `data/*` except README; drops entries for excluded old submission folders |
| `docs/SOP.md`, `TOOLS.md`, `REFERENCES.md`, `RESULTS.md`, `HOME_CAPTURE.md`, `capture.template.json` | `docs/` | REUSE | Describe the tier-3 video pipeline and its measured results (still valid for that path). `TOOLS.md`: two kaggle paths updated. `capture.template.json` is read by `test_capture.py`. SOP v3 (ARKit field SOP) comes in M3/M9. |
| `docs/ARCHITECTURE.md` (Round 1) | `docs/history/ARCHITECTURE-round1.md` | REFERENCE | superseded by v1.1 |
| `docs/CHECKLIST.md`, `IMPROVEMENTS.md`, `docs/superpowers/` (Round 1 spec and plan), `problem.md`, `CLAUDE.md` | — | REFERENCE (left in source) | Round 1 process documents. `scene-config.js` originally pointed at the Round 1 spec; it now points at `shared/schemas/scene.schema.json`. |
| `docs/screens/`, `docs/diagrams/`, `docs/submission/` (15 MB of PDFs, screenshots, video kit) | — | EXCLUDE | Round 1/2 submission artefacts, not needed for development |
| `README.md` | `README.md` (rewritten) | ADAPT | the credits/licence table was carried over and updated for the new repository |
| new repo's `ARCHITECTURE.md`, `plan.md`, `plan-v2-superseded.md`, `ps.txt` | `docs/ARCHITECTURE.md` (byte-identical move), `docs/history/plan.md`, `docs/history/plan-v2-superseded.md`, `docs/PROBLEM_STATEMENT.txt` | existing work in the new repo, moved into `docs/` | contents unchanged. `docs/history/plan.md` links to `ARCHITECTURE.md` relatively, so that historical link now misses (left unedited on purpose). |

## Excluded artefacts

| Source | Reason |
|---|---|
| `tools/brush/` (183 MB Brush binary, git-ignored) | third-party binary; install per `docs/TOOLS.md`. Local Brush training is unavailable in the new repo until it is installed. |
| `data/house/` (33 MB), `work/` (1.7 GB), `target/` | raw capture and intermediates: large, regenerable, git-ignored |
| `.env.local`, `.vercel/` | credentials/local settings: never copied |
| `.git/` | history stays in the source repo |
| `viewer/node_modules`, `pipeline/.venv`, `__pycache__` | installed fresh with `npm ci` / `uv sync` |

## Existing native iOS implementation

The source repository has none. `capture-ios/` is new: in M0 it holds only the shared Swift contract models and fixture tests.
