# M4-A: ARKit reconstruction pipeline (hardware-independent)

**Status: M4-A COMPLETE (software, synthetic inputs); full M4 NOT complete. Awaiting orchestrator review.** Date: 30 Nov 2026.

**What this covers.** The ARKit bundle pipeline (`./scripts/reconstruct.sh --bundle`) is implemented and verified on synthetic bundles: ingestion and capture QA, ARKit → COLMAP with z-tested LiDAR tracks, Open3D TSDF fusion, `align_arkit`, the LiDAR grid, POIs and rooms, the training-job interface and quality gate, report and versioned packages. It also covers the ratified M3-A decisions and the 12-marker set.

**What it does not cover.**

- **No real capture bundle exists**, so tape error, PSNR against the COLMAP-only pipeline and real POI reachability are **unmeasured**. Every number below comes from generated data and is not a sensor measurement.
- **No gsplat training ran**: this Mac has no CUDA and no Kaggle CLI login. The only trained splat is a local **Brush** run on the 4-frame synthetic fixture, which **failed** the quality gate.
- M2-B, M3-B and M4-B remain mandatory. M5 has not been started.

**Authority.** [ARCHITECTURE.md](../ARCHITECTURE.md) v1.1 (unchanged), [M0-CONTRACTS.md](../decisions/M0-CONTRACTS.md) (new sections D-M3A, D-MARK, D-M4A), shared schemas and fixtures (unchanged).

**Classifications.** PASS · FAIL · BLOCKED · NOT RUN · DEFERRED. **(S)** marks evidence from synthetic input; **(P)** marks a provisional parameter.

## 1. Baseline verification: PASS

Taken before any change:

| Check | Result |
|---|---|
| Python | 345 |
| JavaScript | 393 |
| Swift | 74 |
| Analyser self-test | 12/12 |
| Browser smoke | 54/54 |
| Typecheck, build (`index-ywmxa8nP.js`) | PASS |
| Simulator build, unsigned device build | PASS |
| Old repo vs M3-A after-snapshot and the original pre-M0 snapshot | equal (1078 files) |

`scripts/dev/m3a_e2e.sh` exported the Swift engine's synthetic bundle, and `namma bundle-check` reported it **OK**. Both that bundle and the shared fixture are used below.

## 2. Ratified decisions and marker assets: PASS

Recorded in M0-CONTRACTS.md:

- **D-M3A:** the six-frame window and 0.5 s marker trigger (provisional); binary little-endian PLY; limited-tracking keyframes excluded, with diagnostics kept; capture parameters and QA thresholds still provisional; CAP-P1/P2/P3 unresolved; WEB-9 approved (WEB-10 stays with M7/M8); raw-video eligibility unconfirmed.
- **D-MARK:** the marker set (below).
- **D-M4A:** 14 implementation decisions proposed for review (§12).

**Markers.** `capture-ios/markers/generate_marker.py` (the M2 approach) now writes 12 markers, `namma-marker-A` … `namma-marker-L`:

- **Marker A is byte-identical** (PNG sha256 `70b7cc7e…ceb7bc`). Its M2 PDF is not rewritten.
- B–L each have their own seed and palette, plus a large off-centre letter.
- Each comes as a 150 mm A4 PDF with a 100 mm scale bar (10 mm ticks) and "measure it" instructions.
- `markers/registry.json` lists ids, image names, seeds, PNG checksums and design checks.
- `--check` regenerates the set and confirms it is unchanged.

**Design checks** (image statistics, **not** tracking reliability):

| Check | Limit | Result |
|---|---|---|
| Self-correlation under rotation and mirroring | ≤ 0.60 | max 0.154 |
| Cross-correlation with any other marker | ≤ 0.60 | max 0.222 (G/H) |
| Texture share | ≥ 0.02 | 0.024–0.029 (marker A: 0.028) |

**Native integration.**

- `MarkerRegistry.bundled` lists the same 12 markers; only A is enabled by default.
- The Setup screen gives each marker its own toggle and measured-width field. An enabled marker without a plausible measured width blocks Start, and ARKit receives only measured widths.
- 5 new Swift tests compare the registry with `registry.json` and the bundled PNG checksums.
- Real Simulator screenshot: [M4-A-screens/02-setup-markers-simulator-real.jpg](M4-A-screens/02-setup-markers-simulator-real.jpg).

**Physical tracking of the new prints: NOT RUN** (needs M2-B).

## 3. Implemented modules

| Module | Status | What it does |
|---|---|---|
| `namma/conventions.py` | new | The one place for frames, pixel origin, depth scaling, marker corners and axes, confidence and range. CAP-P1/P2/P3 are tagged provisional, not redefined. |
| `bundle.py` | extended | `load_bundle` classifies findings as error, warning, omitted or info. Adds semantic checks, capture QA (CAP-9), `select_keyframes`, the final pose set, provenance, and `namma bundle-ingest`. `validate_bundle` is unchanged. |
| `frames.py` | extended | `Keyframe`, bundle keyframe loading, timestamp check. The Tier 3 video path is unchanged. |
| `arkit_io.py` | extended | `build_colmap_model` (cameras, ARKit poses, z-tested LiDAR tracks), `colmap_verify` (COLMAP's own tools), `namma colmap-model` and `colmap-verify`. |
| `fuse.py` | new | Open3D TSDF → `fused.ply`, `namma fuse`. |
| `align.py` | extended | `align_arkit()`, `wall_yaw`, `namma align-arkit`. The camera-height path is untouched. |
| `grid.py` | extended | `build_grid_arkit`, LiDAR free-space rays, walked corridor, splat evidence, edits, pinned bounds, `floor_field` and `encode_height`, `namma grid-arkit`. |
| `nav.py` | new | Build-time navigation semantics (NAV-2…7, nearest cell), checked against the shared nav fixtures. |
| `pois.py`, `rooms.py` | new | POI placement from the final pose, POI-3 merge, approach and view, reachability gate; room checks and suggestions. |
| `scene.py` | extended | `update_optional`: only the Architecture's optional keys, validated, version 1. |
| `report.py` | extended | ARKit branch (on `ingest.json`). Writes `quality` only from measured values. |
| `package.py` | new | `scenes/<venue>/v<N>/` (immutable) + zip + `build.json`; `--verify`. |
| `provenance.py` | new | Per-stage input, output and config hashes; staleness. |
| `layout.py` | extended | `--fused` input (LiDAR geometry). |
| `scripts/train/gsplat_job.py` | new | The one training-job interface (profiles, providers, gate, pose deltas). |
| `scripts/reconstruct.sh`, `pipeline.py` | extended | `--bundle` mode; `--video` accepted. Video flow unchanged. |

## 4. Bundle ingestion: PASS (S)

**Errors** (nothing is reconstructed):

- manifest, file inventory, sizes, sha256, JSONL contracts and cross-references (unchanged M0 checks);
- non-rigid, reflected or non-affine poses;
- a principal point outside the image;
- malformed `capture_log.csv` rows;
- POI offsets outside 0.05–10 m;
- unknown POI or marker keyframes;
- an invalid `--pose-set`.

**Warnings:** limited tracking; missing or empty depth; no high-confidence depth; segment numbering; undeclared optional artefacts; failed QA gates, and failed phone-side `qa_gate` rows with their overrides.

**Omitted:** the manifest's `omitted` list, for example the world map and video. Nothing is fabricated.

**Info:** synthetic input.

**Capture QA (P)**, recomputed from the bundle:

| Gate | Limit |
|---|---|
| Time-weighted normal tracking | ≥ 0.9 |
| Depth availability | ≥ 0.9 |
| High-confidence share | ≥ 0.5 |
| Longest keyframe gap in a segment | ≤ 5 s |
| Marker observations | ≥ 1 |
| Marker revisit | ≥ 30 s later |

**Provenance:** manifest sha256, device, file count and bytes; every keyframe's raw record, and markers and POIs exactly as recorded.

**Results on the two genuine synthetic inputs:**

| Input | Outcome |
|---|---|
| Shared fixture | Accepted. 4 of 6 keyframes used: `kf_0004` has limited tracking; `kf_0005` is in segment 1, unregistered (M6). Tracking QA fails at 0.69, and the marker-revisit gate fails; both are warnings. |
| Swift engine bundle | Accepted. 10 of 19 used (reference segment 0 of 3). Tracking share 0.937, against the phone's own 94 %. |

## 5. ARKit → COLMAP: PASS (S)

**Model.** One PINHOLE camera per keyframe with its own intrinsics. The images are the native landscape JPEGs under stable flat names. Ids are the frames.jsonl position + 1, so `kf_0003` is always image 4. Poses are `R_cv = R_arkit·diag(1,−1,−1)`, inverted. **No SfM runs**; poses stay metric and in V.

**LiDAR points (P):**

- high-confidence depth up to 4 m, every 4th depth pixel, back-projected through the frame's scaled intrinsics and its own pose;
- one point per 2 cm voxel.

**A track entry is accepted only if:**

- the point projects inside the other image, in front of the camera;
- that frame's own high-confidence depth there agrees within max(5 cm, 3 %);
- its 2×2 depth neighbourhood also agrees (no depth edge);
- the track has at least 2 frames.

Rejections are counted by reason.

**Known-answer reprojection (S)** against the independent generator (`shared/fixtures/reprojection/expected.json`):

| Check | Result |
|---|---|
| Marker corners | 16 corners, max error **8.3e-13 px** |
| LiDAR observations | 226 z-tested, max **4.7e-13 px**; none outside the generator's visibility |
| Missed observations | 2 of 228, both depth-edge rejections, under the 1 % bound |
| Back-projected depth | within 0.2 mm of the true planes |

The 1 px gate is unchanged.

**Occlusion (S).** A room with a table, a pillar and a low step, 24 keyframes:

- 37,255 points, mean track 3.91;
- **99.957 %** of 145,631 accepted observations have a true line of sight (independent ray cast, 3 cm tolerance);
- rejected: 2,789 occluded, 62 disoccluded, 3,358 depth edge, 39,037 low confidence.

Low-confidence depth deliberately set 0.5 m wrong produces no displaced point.

**COLMAP's own tools.** `model_converter` (TXT → BIN) and `model_analyzer` read every model, and the counts match ours. In a points-only `bundle_adjuster` run on a scratch copy, COLMAP's own reprojection cost of our observations is:

| Model | COLMAP cost |
|---|---|
| Fixture | 9.5e-13 px |
| Room | 9.2e-14 px |
| Swift bundle | 1.75e-13 px |

## 6. Metric Gaussian splat training: implemented; gsplat BLOCKED; Brush run FAILED its gate (S)

`gsplat_job.py` holds the only definition of the trainer flags:

| Profile | Flags |
|---|---|
| `video` | Byte-identical to the Kaggle kernel's existing command (tested). |
| `arkit` | MCMC + `--depth-loss --pose-opt --app-opt`, `--no-normalize-world-space`. |

Both train a published run and a held-out copy (every 8th frame).

- **Depth supervision** uses the z-tested points3D tracks, which is what gsplat's COLMAP parser reads.
- **Providers:** `kaggle` goes through the existing wrapper (`KAGGLE_PROFILE=arkit`; the video default is unchanged); `local` needs CUDA plus `GSPLAT_EXAMPLES`; `runpod` and `modal` print the exact host command. Each reports **BLOCKED (exit 3)** when unavailable.
- **Pose optimisation.** The learned per-image corrections are exported (`pose_deltas.json`, Kaggle kernel). ARKit poses stay authoritative for fusion, grid and POIs, and the report states the deltas.

**Quality gate:**

- PSNR ≥ preview − 1 dB;
- 50 k–1.5 M Gaussians (P);
- loss not diverging (P);
- any check it cannot measure is reported as unavailable, never as a pass.

**Results:**

- **gsplat: BLOCKED.** No CUDA GPU; Kaggle CLI not installed or logged in here.
- **Brush 0.3.0 fallback** (installed into the git-ignored `tools/brush/`, checksum matching TOOLS.md): trained 2,000 steps on the 4-frame shared fixture in 545 s and produced 4,235 Gaussians. **Gate FAILED** on splat count. Held-out PSNR and loss are unavailable, because Brush writes neither.
- The pipeline stopped there, as designed.
- **No trained-splat quality metric exists** for M4-A.

## 7. Geometry fusion and alignment: PASS (S)

**Fusion.** Open3D TSDF: 2 cm voxels, 4 m range, high-confidence depth only, 8 cm truncation (P).

- Open3D 0.20's legacy `ScalableTSDFVolume` integrates nothing on this machine, so the sparse voxel-block grid is used (D-M4A-4).
- Its depth lookup uses the pixel-corner origin, so intrinsics pass unchanged. On the fixture floor the bias is **+0.1 mm** unchanged versus −5.6 mm with a half-pixel shift; a test keeps this.
- The ARKit `mesh.ply` is not used (hints only).

**Synthetic room, against the true surfaces:**

| Measure | Result |
|---|---|
| Surface error | median **0.08 mm**, p95 **3.8 mm**, p99 **5.1 mm** |
| Wall-to-wall spans | **5.00 m / 5.00 m** (truth 5.00 m) |
| Table height | 0.75 m ± 1 cm |
| Floor | error **0.0 mm** |

Wrong depth marked medium confidence leaves the geometry unchanged (p95 < 1 cm). The same error marked high confidence would corrupt it (> 5 cm), which shows the mask matters. NaN depth is handled, and the output is deterministic.

**`align_arkit`:**

- scale exactly 1, Y up, floor at 0;
- the first camera at x = z = 0, and spawn yaw = that camera's heading;
- yaw from wall normals: fixture −0.195°, room 0.03°; a room turned by 20° is recovered;
- floor tilt measured, not corrected;
- `eye_height` uses the existing clamp.

The Swift bundle (constant 2 m synthetic depth, so no floor) **fails alignment with an actionable message**. Nothing is invented.

**Tape check (S).** The existing `verify-scale` was given a `capture.json` with two wall-to-wall tapes (5.00 m truth), measured through the fused layout. Both come out at **−1.0 %**: 4.95 m, the 5 cm wall-face cell resolution of the existing tape method. `--correct 0` is used, and scene.json is unchanged.

## 8. Grid, POIs, rooms: PASS (S)

**Grid (D-M4A-6):**

- Walkable means a measured floor (±5 cm) whose 0.15–1.8 m band LiDAR rays saw **empty**, or the walked corridor.
- Fused obstacles always win. Splat obstacles count **only** where LiDAR never measured the band; on the fixture e2e run 4 cells were blocked that way.
- Gaps up to 0.3 m are filled. `edits.json` blockers win over clears. Pinned bounds are kept exactly (G-2).
- `grid.png` and `grid.json` keep their meaning.

**Tests:**

- space beyond walls and unmeasured areas is blocked;
- table and pillar are blocked;
- the 8 cm step is never an obstacle, but it is **not walkable** in M4: it is outside the ±5 cm floor band. Raised floors walk with M7's height field (D-M4A-6).
- The height field is written to the work folder only (H-1 round trip tested). `scene.json` gets **no** `height` key (M7).

**POIs:**

- World position = keyframe final pose · offsetCam → scene matrix; a pose correction moves the POI exactly.
- POI-3 merge: all 12 shared scenarios pass.
- Approach = the viewer's rule: build-time clearance, safety and approach checks equal the shared `clearance-values` fixture, and reachability equals all flat shared nav fixtures.
- View pose looks at the POI, with pitch clamped.
- Unreachable or unplaced POIs **fail the build** (exit 1, with reasons).

**Results:**

| Input | POIs |
|---|---|
| Fixture | 2/2 reachable: approach 0.80 m and 0.50 m away, clearance ≥ 0.30 m |
| Test scenes | all reachable |

The viewer's own engine (`viewer/tests/scene-package.test.js`) re-derives the **same approach cells**. In the browser, the fixture's "Main whiteboard", dropped at `kf_0000`'s image centre, appears at the screen centre from the spawn, which is that keyframe's pose ([M4-A-screens/01](M4-A-screens/01-synthetic-package-in-viewer.jpg)).

**Rooms.** Records are checked against D-ROOM. Suggestions (door-width splits) go to `rooms.suggested.json` only.

## 9. Orchestration and packaging: PASS (S)

`reconstruct.sh --bundle ZONE VENUE` runs these stages:

`ingest colmap colmap_check train train_gate fuse align grid pois rooms layout verify tour plan views clean spz spz_mobile report package`

**Behaviour:**

- Resumable through `.done` + **provenance** (input and output sha256 plus config per stage): a stage whose inputs change reruns, with everything after it, and prints why. `FROM=<stage>` also works.
- Single zone only; more bundles are refused (M6).
- `train=none` gives **BLOCKED (exit 3)**: everything else is built, no package is made, and a rerun still reports BLOCKED.
- A failed quality gate stops the run unless `GATE_OVERRIDE=<reason>` is set; the gate stays failed and the reason is recorded.

**M6 interfaces** (not implemented): segment policy (`reference` | `all`, UNREGISTERED flagged) and `bundle-ingest --pose-set` (the final pose set every stage reads).

**Package:**

- immutable `scenes/<venue>/v<N>/` (atomic rename, read-only files);
- `scenes/scene-<venue>-v<N>.zip`, matching the existing `scenes/*.zip` ignore rule;
- `build.json`: files with sha256, a content hash excluding itself, budgets, provenance (bundle manifest hash, synthetic flag, stage hashes, gate status and override, training status).

**Refusals:**

- no real splat (**no substitution**);
- unreachable POIs;
- a file ≥ 100 MB, or a mobile splat > 15 MB.

**scene.json** stays version 1 with optional keys only. `quality` holds measured values only, so it is absent here.

**End-to-end runs:**

| Input | Result |
|---|---|
| Fixture, no trainer | Exit 3. Staging scene passes `contract-check`. No package. |
| Fixture, Brush + `GATE_OVERRIDE` (software check of the downstream stages only) | `synthetic-room/v1`: 15 files, 344 kB. `splat.spz` 71.8 kB, `splat-mobile.spz` 69.3 kB, clean 4,235 → 4,042 Gaussians, content `4ac93cc9…`. |
| Swift bundle | Stops at `align`: no floor. |
| 12–24-frame test room (pytest) | Exit 3, everything built. |

**Checks on `synthetic-room/v1`:**

- `namma package --verify`: OK;
- `contract-check scene-dir`: OK;
- viewer `scene-package.test.js`: 3/3;
- loaded in the production build from a scratch copy, not the repo: 4,042 Gaussians rendered, both POI labels shown, spawn walkable. The only 404 is the optional `pois.manual.json` probe.

**Nothing was deployed. No package is committed.**

## 10. Test totals and regressions: PASS

| Suite | Before | After |
|---|---|---|
| Python (pytest) | 345 | **452** (+107 M4: ingest 20, COLMAP 12, fuse 7, align/grid 11, POIs/nav/rooms 36, pipeline/package/training 19, metric 2) |
| JavaScript (Vitest) | 393 | **394** (+1: scene-package check; with `NAMMA_PACKAGE_DIRS` it adds 3 per package) |
| Swift (macOS host **and** iOS Simulator) | 74 | **79** (+5 marker set) |
| Browser smoke (production build) | 54 | **54/54** |
| Analyser self-test | 12 | **12/12** |
| Typecheck / build | PASS | PASS, bundle `index-ywmxa8nP.js` (unchanged: no viewer source changed) |
| Simulator + unsigned device builds | PASS | **PASS**, 0 warnings in app and engine sources |
| `m3a_e2e.sh` | OK | OK |

No existing test or fixture was modified, and no existing assertion was weakened. One of my own first guesses in a new test was lowered: the minimum number of accepted KAT observations, 400 → 150 (only 228 are eligible). The correctness bounds are as first written: 1 px reprojection, ≤ 1 % missed KAT observations, < 0.2 % observations without line of sight. To meet the last one, the z-test was made stricter (2×2 depth-edge guard), not the test looser.

**Not changed:** Architecture v1.1, shared schemas and fixtures, viewer `src/`, the Tier 3 path (`ALL_STEPS`, video flags; `--video` is now an optional synonym).

## 11. Old repository preservation and new repository independence: PASS

**Old repository.** M4 before/after snapshots (file list with size and mtime, HEAD `b1c12e7…`, `git status`, refs) are **unchanged**, and still equal to the original pre-M0 snapshot (1078 files). Only read-only snapshot commands touched it, and Brush was downloaded fresh, not copied from it.

**Isolation copy.** No `node_modules`, `.venv`, `.build`, `dist`, `.git`, `tools/` or `work/`; installs from lock files:

| Check | Result |
|---|---|
| Python | 452 |
| Vitest | 394 |
| Typecheck | clean |
| Bundle | `index-ywmxa8nP.js` |
| Swift | 79 |

**Repository state.** 0 symlinks (outside the git-ignored `tools/`), 0 old-repo paths in code, 0 commits, 0 remotes, nothing staged. Run outputs stayed in the scratchpad; only 2 labelled screenshots were added.

**Dependency.** Open3D (Architecture §4) resolved to 0.20.0, adding 51 transitive packages; existing pins are unchanged.

**Finding fixed during this check.** On the first isolation run, `uv` chose CPython 3.15 (`requires-python` is only `>=3.12`). Open3D 0.20 has no 3.15 wheels, so the install failed; the working venv happened to be 3.12. The new `pipeline/.python-version` pins **3.12**, the Architecture's version; the lock is unchanged. Rerun on a fresh copy: `uv sync` and `uv run --project pipeline` from the repo root both create a 3.12.16 venv with Open3D 0.20.0, and **452 tests pass**.

## 12. Provisional assumptions, blockers and open decisions

1. **D-M4A-1…14** need review. The ones that most need confirmation:
   - segment policy `reference` (M4A-1);
   - LiDAR track parameters (M4A-3);
   - voxel-block TSDF (M4A-4);
   - grid floor band ±5 cm, the 0.35 m walked corridor and splat-evidence rule (M4A-6);
   - automatic grid pinning to the latest version (M4A-8; full lineage rule is M5);
   - the quality-gate splat band and divergence rule, and `GATE_OVERRIDE` (M4A-11);
   - packaging rules (M4A-12).
2. **CAP-P1/P2/P3** are still provisional; M2-B is mandatory. The pipeline's pixel and marker conventions live in `conventions.py` only.
3. **Raw-video rule** unconfirmed.
4. **Training needs a GPU account:** a Kaggle login on this Mac, or a RunPod/Modal instance.
5. **PSNR comparability:** held-out PSNR from ARKit keyframes and from video frames uses different image sets (both every 8th frame). The M4 criterion compares them as the Architecture states; this limitation should be noted when judging it.
6. **Ceiling and walls** in `layout.json` come from what LiDAR saw. A capture that never looks up records walls as low objects, which the tape check then cannot use. OPERATOR guidance may need "look up at the walls".
7. **Deferred:** `height` in scene.json and raised floors (M7); multi-zone, segment registration and BA (M6); deployment, AR handoff, scene index and rollback (M5); `ar` block (needs a real world map).

## 13. M4-B: physical bundle reconstruction procedure

**Prerequisites:**

- M2-B done (CAP-P1/P2/P3 confirmed or decided);
- signed app on a LiDAR iPhone;
- markers printed at 100 % and measured;
- Kaggle CLI logged in on the Mac (`kaggle config view`), or a RunPod/Modal GPU.

**Procedure:**

1. **Capture one zone** (OPERATOR.md): a home room of 3–5 minutes, with marker A at the start and looked at again before finishing. Drop POIs at named objects. Look at the floor **and up the walls**.
2. **Tape** 2–3 wall-to-wall distances. Note where each was taken.
3. **Film the same space** with the phone camera for the Tier 3 comparison.
4. AirDrop the bundle to `data/<venue>/zone-1/`, then validate it. Fix or recapture on any error.
   ```
   uv run --project pipeline namma bundle-check data/<venue>/zone-1
   uv run --project pipeline namma bundle-ingest data/<venue>/zone-1
   ```
5. Run the pipeline. The `capture.json` measurements need `at`/`axis` from the viewer's `?debug` readout; for the first run, omit `CAPTURE`, read the positions, then rerun with `FROM=verify`.
   ```
   TRAINER=gsplat-kaggle STEPS=30000 CAPTURE=data/<venue>/capture.json \
     ./scripts/reconstruct.sh --bundle data/<venue>/zone-1 <venue>
   ```
6. Run the COLMAP-only comparison on the same space:
   ```
   BRUSH=scripts/train/kaggle_train.py python3 pipeline.py --video data/<venue>/video.mov --out work/<venue>-video-scene
   ```
   Its held-out PSNR is in `work/<venue>-video-scene/kaggle/metrics.json`.
7. **Exit checks** (full M4):
   - tape error < 2 % (`work/<venue>/zone-1/scale.json`, report);
   - held-out PSNR from `train/metrics.json` greater than the video run's;
   - `pois_report.json` `ok` (every POI reachable);
   - quality gate `passed` (no override);
   - `namma package --verify scenes/<venue>/v1`;
   - `NAMMA_PACKAGE_DIRS=scenes/<venue>/v1 npx vitest run tests/scene-package.test.js`.
8. **Inspect:**
   - `report.md`: QA gates, marker spread, COLMAP check, pose deltas;
   - `coverage.png`;
   - the scene in a local `vite preview` (not deployed).
   Record everything in `docs/milestones/M4-B.md`.

## 14. Exit-criteria checklist

| Criterion | Status |
|---|---|
| M3-A decisions ratified and recorded | PASS |
| 12 markers, A preserved, PDFs, registry, native integration, measured widths | PASS (physical tracking NOT RUN) |
| Baseline + M3-A export through the Python checker | PASS |
| Bundle ingestion, classification, QA, provenance | PASS (S) |
| ARKit → COLMAP, tracks, KAT ≤ 1 px, COLMAP tools | PASS (S) |
| Training integration (flags, interface, gate, pose deltas) | PASS (software) |
| gsplat training run | **BLOCKED** (no CUDA / Kaggle login) |
| Brush fallback training run | run; quality gate **FAIL** (S, 4-frame fixture) |
| TSDF fusion, metric geometry | PASS (S) |
| `align_arkit`, one scene transform | PASS (S) |
| Grid (unknown blocked, obstacles, edits, pinned, splat evidence) | PASS (S) |
| Height-field interface | PASS (interface); activation DEFERRED (M7) |
| POIs and rooms (pose correction, merge, reachability, failure) | PASS (S) |
| `--bundle` orchestration, resumable, provenance | PASS (S) |
| Versioned package, checksums, budgets, viewer and contract checks | PASS (S, gate-overridden synthetic package; not committed) |
| Regressions (Python, JS, Swift host and Simulator, smoke, analyser, typecheck, builds) | PASS |
| Old repository unchanged; new repository independent | PASS |
| Tape error < 2 % on a real capture | **BLOCKED** (no capture; synthetic −1.0 %) |
| PSNR > COLMAP-only on the same space | **BLOCKED** (no capture, no GPU run) |
| All required POIs reachable on a real capture | **BLOCKED** (no capture) |
| **Full M4** | **BLOCKED** (M2-B, M3-B, M4-B) |

**M4-A is complete as software. M4 is not complete.** Stopping here for orchestrator review. M5 has not been started.

## Files created and modified

**Created:**

- `pipeline/namma/`: `conventions.py`, `fuse.py`, `nav.py`, `pois.py`, `rooms.py`, `package.py`, `provenance.py`.
- `pipeline/tests/`: `arkit_scene.py` (independent synthetic ray caster), `test_m4_ingest.py`, `test_m4_colmap.py`, `test_m4_fuse.py`, `test_m4_align_grid.py`, `test_m4_pois.py`, `test_m4_pipeline.py`, `test_m4_metric.py`.
- `scripts/train/gsplat_job.py`.
- `viewer/tests/scene-package.test.js`.
- `capture-ios/NammaCaptureTests/MarkerSetTests.swift`.
- `capture-ios/markers/registry.json` and `namma-marker-{B…L}-150mm.pdf`; `capture-ios/NammaCapture/Resources/namma-marker-{B…L}.png`.
- `docs/milestones/M4-A.md`, `M4-A-screens/` (2 jpg).

**Modified:**

- `pipeline/namma/`: `bundle.py`, `frames.py`, `arkit_io.py`, `align.py`, `grid.py`, `layout.py`, `report.py`, `scene.py`, `cli.py`.
- `pipeline/pyproject.toml`, `uv.lock` (Open3D); new `pipeline/.python-version` (3.12).
- `scripts/reconstruct.sh`, `pipeline.py`, `scripts/train/kaggle_train.py`, `scripts/train/kaggle/train_gsplat.py` (the video profile is unchanged).
- `capture-ios/markers/generate_marker.py`, `Capture/MarkerTracker.swift`, `UI/Screens/CaptureSetupScreen.swift`, `OPERATOR.md`, `README.md`.
- `docs/decisions/M0-CONTRACTS.md`, `docs/TOOLS.md`, root `README.md`, `scenes/README.md`.

**Not modified:** Architecture v1.1, shared schemas and fixtures, existing tests, viewer `src/`, `clean.py`, `tour.py`, `plan.py`, `views.py`, `verify.py`.
