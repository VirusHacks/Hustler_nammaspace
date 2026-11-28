# M6-A: multi-zone registration and gated bundle adjustment (hardware-independent)

**Status: M6-A COMPLETE (software and available automated verification); full M6 NOT complete. Awaiting orchestrator review.** Date: 1 Dec 2026.

**What this covers:**

- the M6-A rulings recorded;
- the plain-HTTP scene.json integrity gap closed;
- multi-zone ingestion, segment and zone registration (markers + Open3D ICP);
- COLMAP refinement with the drift gate and the T+90 hard stop;
- pose-set identity with rebuild-on-change and a consistency check at packaging;
- unified venue reconstruction and AR metadata preparation.

Everything is verified on **synthetic** venues with real COLMAP 4.2.1 and Open3D 0.20 runs.

**What it does not cover, and does not claim:**

- **No real zone was captured.** Every residual below comes from generated data, not a sensor.
- **No GPU training ran** (no CUDA, no Kaggle login): every venue run ends BLOCKED at training, exit 3, and no package is made.
- **No COLMAP refinement was ever accepted.** COLMAP 4.2.1's `bundle_adjuster` cannot take pose priors; this is escalation **E-M6A-1**. The "accepted refinement" path is demonstrated with an **imported synthetic ground-truth pose set**, labelled as such, never as a BA result.
- No native relocalisation, no AR guidance (M8), no height field (M7).

**Authority.** [ARCHITECTURE.md](../ARCHITECTURE.md) v1.1 (unchanged). [M0-CONTRACTS.md](../decisions/M0-CONTRACTS.md): new sections **D-M6A-R** (rulings), **D-M6A** (16 proposed decisions) and **E-M6A-1** (escalation).

**Classifications.** PASS · FAIL · BLOCKED · NOT RUN · DEFERRED. **(S)** marks synthetic evidence; **(P)** marks a provisional parameter.

## 1. Baseline: PASS

| Check | Result |
|---|---|
| Python | 490 |
| JavaScript | 464 |
| Swift (host) | 121 |
| Typecheck | clean |
| Analyser | 12/12 |
| Old repository snapshot | 1078 files, HEAD `b1c12e7…` |

## 2. Rulings recorded and the M5 correction: PASS

The rulings are recorded as **D-M6A-R** (M6R-1…14). They cover the D-M4A items that D-M4AR left open and the D-M5A items the brief names. M4A-12's "binary packaging" question is resolved there: the packaging ruling is M4A-12; binary PLY is M3A-2.

**D-M5A items flagged, not ratified:** M5A-2, -3, -4, -5, -6, -7, -9, -11, -12, -13, -14, -15. The material ones are:

- **M5A-3**: what production refuses;
- **M5A-4**: lineage;
- **M5A-9**: which version a deep link may resolve to;
- **M5A-12**: ZIP import limits.

All are applied as proposed and unchanged.

**Plain-HTTP integrity fix (M6R-14).** On an origin without WebCrypto, `viewer/src/core/sha256.js` (pure-JS FIPS 180-4) now hashes scene.json; `digestHex` prefers native WebCrypto when the page has it. `openScene`:

- verifies scene.json on every versioned load;
- refuses a build.json that lists no scene.json checksum (before, this passed silently);
- reports `verified: {sceneJson: true, method: "webcrypto" | "js"}`.

**Tests (Vitest, 8 new):**

- NIST vectors, including a million `a`s;
- parity with `node:crypto` for every length 0–300 and up to 200 kB;
- a single flipped bit changes the digest;
- WebCrypto/JS parity;
- every sha256 the real packager wrote for `shared/fixtures/packages/tiny-room`;
- `openScene` with WebCrypto forced off: intact package accepted, tampered scene.json refused, build.json without a scene.json checksum refused.

**Browser (new smoke mode `m6-insecure`), 8/8 PASS.** Brave/Chromium 158 is pointed at `http://namma-hotspot.test:4191/namma/`, a made-up LAN host mapped to 127.0.0.1, so the page is genuinely **not** a secure context.

| Check | Result |
|---|---|
| Page context | `isSecureContext` false, `crypto.subtle` undefined |
| Intact package | loads, verified with the JS digest |
| Tampered scene.json | refused (`hash-mismatch`) |
| build.json without a scene.json checksum | refused |
| Control: same server via 127.0.0.1 | verifies with WebCrypto |

This ran on the real Brush-trained M4-A synthetic-room package and on a labelled development package. Screenshots:

- [M6-A-screens/web-m6-insecure-origin-js-sha256.jpg](M6-A-screens/web-m6-insecure-origin-js-sha256.jpg)
- [M6-A-screens/web-m6-insecure-tampered-refused.jpg](M6-A-screens/web-m6-insecure-tampered-refused.jpg)

**Partial releases show their limits (M6R-13).** The footer now spells out what a `partial` / `coverage-unknown` version leaves out: unresolved zones and segments, and places not published. The text comes from the index `coverage` (2 Vitest tests).

## 3. Implemented modules

| Module | Status | What it does |
|---|---|---|
| `namma/venue.py` | new | `venue-ingest`: per-zone validation plus venue checks; units; namespacing; registration; registered ARKit pose set; `load_venue_input` for every stage; `ar-prep`. |
| `namma/zones.py` | new | Marker estimation with diagnostics, joint fit and loop closure, conflicts, unit clouds, measured overlap, conditioning, Open3D ICP, free-space contradiction, seam residuals. |
| `namma/refine.py` | new | COLMAP capability probe; the approved sequence; pose deltas; `signals_for_poses`; gate decision; event clock. CLI commands `refine`, `drift-gate`, `event-clock`, `poses-check`. |
| `namma/bundle.py` | extended | `load_stage_input` (zone or venue); `pose_set_id` / `pose_set_digest`; a complete pose set missing a keyframe is an error. |
| `namma/frames.py` | extended | Optional `zone` and `unit` on `Keyframe` (None for every M4 path). |
| `arkit_io`, `fuse`, `align`, `grid`, `pois` | extended | Read through `load_stage_input` and record `poseSetId`. Zone-prefixed image names; POIs carry their zone. `read_fused` returns vertices in canonical order (§7). |
| `report.py`, `package.py`, `release.py` | extended | Venue sections; `quality.seamResidualM`; venue provenance (zones, pose set, drift gate); `venue_coverage`; index coverage carries unresolved zones/units. |
| `scripts/reconstruct.sh`, `pipeline.py` | extended | `--bundle Z1 [Z2 …] VENUE`; venue mode (25 stages); `SEGMENTS=register` default; `REFINE`, `REFINE_POSES`, `EVENT_T0`, `REFINE_DEADLINE_MIN`, `UNTIL`. |
| `viewer/src/core/sha256.js`, `scene-config.js`, `main.js`, `ui/build-info.js` | new / extended | Integrity fix and the coverage footer. |
| `scripts/dev/viewer-smoke.mjs` | extended | `m6-insecure` mode (other modes unchanged). |
| `pipeline/tests/venue_scene.py` | new | Independent synthetic venue generator (NumPy plus the M4 ray caster). |

## 4. Multi-zone ingestion: PASS (S)

`reconstruct.sh --bundle zone-1 zone-2 zone-3 VENUE`. The first zone is the reference, i.e. the venue frame V. Single-zone and Tier 3 calls are unchanged.

**Venue errors** (nothing is reconstructed): duplicate or malformed zone ids, venues that disagree, synthetic mixed with device bundles, different depth sizes, one marker id with different measured sizes (±1 mm, P), a POI id reused across zones, the same bundle given twice, any zone error. A later stage also refuses a bundle whose manifest changed since ingest.

**Identifiers (multi-zone):**

| Identifier | Form |
|---|---|
| Keyframe | `zone-2/kf_0003` |
| Image | `zone-2__kf_0003.jpg` |
| Camera / image id | venue-wide position + 1 |
| Marker observation | `zone-2/obs-4` |

POI ids are unchanged. Raw records and every zone's provenance are kept. With one zone nothing is renamed, and the reference segment's poses are copied bit for bit (tested).

**Segments.** Every tracking segment of every zone is a registration **unit**. The reference-only exclusion (M4A-1) is replaced: a segment is recovered whenever it can be registered. A unit that cannot be registered is **UNRESOLVED**:

- its keyframes are excluded with the reason;
- its POIs cannot be placed, so the POI gate fails;
- coverage is partial;
- `release publish` needs `--accept-partial` and the footer names what is missing.

## 5. Registration algorithms (D-M6A-5…9; every value provisional)

1. **Marker initial guess.** Each observation gives 6 points: the 4 corners via the CAP-P1/P2 conventions (only through `conventions.py`), the centre, and +10 cm along the normal so mirror images cannot fit.
   - Observations of one marker in one unit are averaged.
   - The per-pair transform is **gravity-preserving** (yaw + translation, closed form). Both worlds are gravity-aligned ARKit worlds, so Y-up and metric scale hold by construction.
   - Unconstrained diagnostics reject:
     - degeneracy;
     - **reflection** (det < 0);
     - **Sim(3) scale outside 1 ± 0.01** [A]; rejected, never applied;
     - tilt > 2°;
     - corner residual > 5 cm.
   - With ≥ 3 shared markers, one bad marker is identified and dropped.
2. **Joint fit and loop closure.** Robust least squares over all accepted constraints, reference fixed, initialised on the best spanning tree. Every cycle's closure error is reported. An observation > 30 cm from the other units' observations of that marker is a conflict: it is removed and the fit repeated. Units not connected to V are unresolved.
3. **ICP refinement** (Open3D 0.20 point-to-plane, Tukey kernel, 20/10/5 cm), projected back to yaw + translation. Preconditions, all **measured** (not bounding boxes):
   - overlap ≥ **3 m** along the seam [A SOP], ≥ 300 overlapping points;
   - conditioning ≥ 0.02 (smallest eigenvalue of the normalised yaw/x/y/z information).

   Rejected when the correction exceeds 30 cm / 3°, or when it makes the seam or the unit's marker residual worse. A rejection keeps the marker transform ("markers only"). Initial and refined transforms, residuals and failure reasons are kept in `registration.json`.
4. **Free-space contradiction (new).** A unit is unresolved if more than 5 % of its points lie ≥ 20 cm inside space another unit's LiDAR saw as empty. This was added because the hall is symmetric: with swapped marker ids the markers fit exactly and matched surfaces agree, but the turned zone puts boxes where zone-1 saw empty floor.
5. **Gate signals** (definitions are D-M6A-9; one function serves ingest, gate and before/after):
   - **Marker residual**: leave-one-out median.
   - **Seam residual**: per seam, the 90th percentile over overlapping keyframes of each keyframe's own point-to-plane median, walls and floors taken separately. The worst seam is reported.

   Why per keyframe: a whole-cloud median measured **1.4 mm** for a 15 cm drift, because floor and ceiling dominated it and drift is not rigid.

## 6. Synthetic evidence (S): actual seam errors and gate signals

The venue is a 14 m × 5 m hall with six obstacles. Three zones of 16, 17 and 14 keyframes (320×240) are each in their own ARKit world, with known yaw (12°, −27°, 71°) and translation. Markers are shared across seams; marker D is seen by all three zones (a 1-2-3-1 loop). Errors are measured against the generator's true transforms. All runs are synthetic, from `pipeline/tests/venue_scene.py`.

| Case | Units | Transform error vs truth | Marker residual | Worst seam | Gate (marker/seam) |
|---|---|---|---|---|---|
| Clean | 1 ref, 2 reg (markers + ICP) | zone-2 2.1 mm / 0.004°, zone-3 2.5 mm / 0.003° (markers alone: 0.0 mm) | 0.9 mm | **1.2 mm** | not fired |
| 1 cm marker noise | 2 reg (markers + ICP) | 2.1 / 2.5 mm (markers alone 10.1 / 5.0 mm) | 18 mm | 0.4 mm | not fired |
| Segment discontinuity in zone-2 | 3 reg, segment 1 recovered | 0.9 / 1.9 / 1.9 mm | 0.7 mm | 0.7 mm (6 seams) | not fired |
| **15 cm drift, injected** (reached in 3 frames, held) | zone-2 markers only | zone-2 150 mm (it follows the drifted geometry) | 2.1 mm | **142.7 mm** | **seam fires** |
| 15 cm drift, linear ramp to the last frame | 2 reg | 22 / 12 mm | 35 mm | 48.6 mm | **not fired** (just under 5 cm) |
| zone-3 without markers | zone-3 UNRESOLVED ("no marker observation") | | | | |
| zone-3 disconnected (only its own marker) | zone-3 UNRESOLVED ("shares no marker") | | | | |
| zone-3 logs marker E as A | conflict found (7.50 m), removed; zone-3 still correct | 2.5 mm | | | |
| Swapped ids on a 2-marker seam | zone-2 UNRESOLVED: 8.1 % of its points in observed free space | | | | |
| zone-3 scale ×1.03 | multi-marker edge rejected (scale 0.971); single-marker edge kept, nothing rescaled | zone-3 12 mm | 32 mm | 54 mm | seam fires |
| Overlap too small | ICP rejected ("insufficient overlap: 0.00 m"), markers only | 0.0 mm | | not measurable | |
| Featureless hall (no obstacles) | zone-2 ICP rejected ("ambiguous geometry: x", conditioning 0.0004) | | | | |

**Notes on the table:**

- **Loop closure:** 0.0 mm on clean data; with 1 cm marker noise the cycle closes to 26 mm / 0.24° and the joint fit absorbs it.
- **Free-space share:** ≤ 0.04 % on clean data, ≤ 1.0 % with drift, 8.1 % for the swap (limit 5 %, P).
- **ICP on exact markers:** it adds about 2 mm, a consequence of the 5 cm voxelisation. Where the markers are noisy it removes 8 mm.
- **The linear-ramp drift is not detected.** Its seam residual is 4.9 cm, under the 5 cm limit, and its marker median is 3.5 cm, under 8 cm. A drift that only reaches 15 cm at the very last frame produces a seam residual of about one third of that.

## 7. Gated COLMAP refinement: implemented; prior-constrained BA unavailable (escalated)

**Capabilities are probed from the installed binary on every run and recorded** (COLMAP 4.2.1, Homebrew, no GPU):

| Capability | Finding |
|---|---|
| `bundle_adjuster` | **no pose-prior options, no gauge option** |
| `spatial_matcher` | uses the database `pose_priors` (written by us: camera centres in V, σ 5 cm, P) for pair selection |
| `point_triangulator` | keeps poses fixed only with `--Mapper.fix_existing_frames 1` (default 0 moves them) |
| `model_aligner` | `--ref_images_path` + `--transform_path` available |
| `pose_prior_mapper` | the only command with position priors |

**The approved sequence** `spatial_matcher → point_triangulator → bundle_adjuster → model_aligner` (after `feature_extractor`; per-frame PINHOLE intrinsics written into the database; intrinsics fixed) therefore runs **initialised from the registered ARKit poses, not constrained by them**. It is labelled exactly so in `refinement.json` and the report.

**Measured outcomes** (BA is not reproducible between identical runs):

| Input | model_aligner Sim(3) scale | BA pose delta p90 | Gate outcome |
|---|---|---|---|
| Clean venue, run A | 1.0121 | 0.167 m | refinement rejected (scale) → `incomplete` |
| Clean venue, run B | within tolerance | 0.119 m | gate fired on BA p90; refined poses worse (marker 0.9 → 52 mm, seam 0.4 → 28 mm) → `fired-rejected` |
| Clean venue, run C (final evidence) | 1.0056 | 0.074 m | `not-fired` (BA 777 pairs, 3,377 points, cost 0.658 → 0.520 px) |
| 15 cm drift | 0.763 / 1.540 / 1.023 | n/a | rejected → `fired-fallback` (seam 14.3 cm) |
| 24-image room probe | `bundle_adjuster` 1.0214; `pose_prior_mapper` continued from the triangulated model 1.0138 | | both would be rejected |

**No COLMAP-refined pose set was accepted in any run.** The gate's validity and no-degradation checks are what protect the output.

**Escalation E-M6A-1:** choose a prior-constrained BA (pose_prior_mapper with tuned priors, pycolmap's prior BA, or a custom Ceres BA), or accept that refinement is effectively unavailable on COLMAP 4.2.1.

**Triggers** [A, strictly greater]: marker > 8 cm, BA p90 > 8 cm, seam > 5 cm. Unit tests check the exact boundaries (0.08 / 0.05 do not fire; +1e-9 does) and the injected 15 cm values.

**Decisions:**

| Status | When | Final poses |
|---|---|---|
| `not-fired` | no signal fires, BA measured | registered ARKit |
| `incomplete` / `timeout` | no signal fires, BA unmeasured; **never a pass** | registered ARKit |
| `fired-refined` | fired; refined poses valid and not worse | refined |
| `fired-rejected` | fired; refined poses worse | registered ARKit |
| `fired-fallback` | fired; refinement unavailable, rejected or timed out | registered ARKit |

## 8. Authoritative pose selection: PASS (S)

- **Identity.** Every pose set has an id = source + sha256 of its transforms (`arkit-registered-…`, `refined-…`; M4: `arkit-<manifest>`). The training dataset, the splat (`pose_set.json`), fusion, alignment, grid and POIs record it. Layout, tour, views and plan are checked through their recorded inputs. `namma poses-check` runs before packaging and refuses any mismatch (tested by tampering with grid.json).
- **Parallel refinement.** `refine` starts in the background right after the registered dataset and runs while `train` trains on the registered ARKit poses. `drift_gate` waits, decides and writes `final.json`.
  - `final_colmap` always rebuilds the dataset from raw observations with the final poses.
  - `final_train` reuses the splat only when it was trained on exactly the final pose set, otherwise it retrains.
  - Every later stage reads `final.json`.
- **Rebuild on change (tested end to end).** Drift venue, run 1 `REFINE=off`: the gate fires (seam), falls back and the registered poses ship. Run 2 `REFINE_POSES=<synthetic ground truth>`:
  - `fired-refined`; seam 14.3 cm → < 5 cm;
  - final pose set `refined-…`, whose parent is the registered set;
  - `drift_gate, final_colmap, final_train, fuse, align, grid, pois, rooms, layout, tour, plan, views, report` all reran from raw data;
  - every artefact records the new id; pois.json and tour.json changed; the consistency check is OK.
- **T+90.** `EVENT_T0` if given, else the venue's first ingest, recorded once in `event.json`; deadline T + 90 min. Tested with a COLMAP stub that never finishes and a 9 s deadline: refinement `timeout`, gate `timeout` (`fired: null`, "INCOMPLETE (not passed)"), registered ARKit poses final. A unit test shows a past deadline stops before COLMAP runs.
- **Interrupted / resumed.** `UNTIL=grid` stops after `grid` (exit 4). The rerun skips the stages already done and finishes. Its scene.json, grid.png, pois.json, layout, tour, plan, colmap.json and align.json are **byte-identical** to an uninterrupted run, and the fused geometry is the same vertex set.

  Getting there exposed two sources of run-to-run noise, now fixed:
  - Open3D ICP differed by about 1e-16 between identical runs; registration transforms are now snapped to 1e-12.
  - The voxel-block TSDF extracts vertices in a run-dependent order; `read_fused` now returns a canonical order.

## 9. Unified venue reconstruction: PASS (S, everything except training and packaging)

**Synthetic 3-zone venue, `TRAINER=none`, real COLMAP:**

| Measure | Result |
|---|---|
| Wall time | 54 s |
| Stages that took time | ingest 6 s, drift_gate 18 s (waiting for COLMAP), colmap_check 3 s, final_colmap 3 s, grid 3 s |
| Fusion | TSDF from all 47 keyframes' raw depth with the final poses (one mesh, no concatenation) |
| Alignment | one `align_arkit` scene matrix |
| Grid | pinned-lineage logic, unknown = blocked, edits and obstacles unchanged |

- **Walked corridors never cross zones:** each unit has its own segment number (tested).
- **POIs: 3 of 3 reachable**, one per zone. The zone-3 cabinet's approach cell is more than 8 m from the spawn in zone-1, and the existing navigation engine (`NavGrid.reachable_from`) reaches it across both seams. No connection is added: the grid comes only from measured floor and walked corridors.
- **Rerun:** all 25 stages skipped, exit 3.
- **Report:** zones, units, constraints, ICP overlap and conditioning, conflicts, loops, seams with the worst keyframe, gate table, COLMAP capabilities, BA statistics, pose-set consistency. scene.json `quality.seamResidualM` is measured (1.2 mm here).
- **AR (prepared, not packaged):** `work/…/ar.json` holds per-zone `worldFromArkit` (scene matrix · T_V←unit of the zone's last segment, P) and all 7 markers in the scene frame. No synthetic zone has a genuine world map, so **no `ar/` folder and no `ar` key** are written; `ar-prep` writes them only from real `worldmap.arworldmap` files.

## 10. Generated artefacts (per venue run, `work/<venue>/venue/`)

`event.json` · `ingest.json` (registered ARKit pose set) · `registration.json` · `dataset/` · `colmap-registered.json` · `refine/` (`refinement.json`, COLMAP database and models, `sim3.txt`, logs) · `train/` · `drift_gate.json` · `final.json` · `dataset-final/` · `colmap.json` · `train-final/` · `fused.ply` / `fuse.json` · `align.json` · `grid.json` · `pois_report.json` · `ar.json` · `rooms.suggested.json` · `pose_consistency.json` · `report.md` · `provenance.jsonl` · `timings.txt` · staging `scene/`.

`build.json` provenance gains `input.zones`, `input.units`, `poseSet`, `registration`, `driftGate`, and a venue `coverage`.

## 11. Test totals and regressions: PASS

| Suite | Baseline | After M6-A |
|---|---|---|
| Python (pytest) | 490 | **539** (+21 units/gate, +19 venue registration, +9 venue orchestration) |
| JavaScript (Vitest) | 464 | **474** (+8 integrity, +2 coverage footer) |
| Swift (macOS host **and** iOS Simulator, iPhone 17 Pro) | 121 | **121 / 121** |
| Production browser smoke | 54 | **54/54** |
| M5 smoke (development build, `/namma/`) | 26 | **26/26** |
| M6 insecure-origin smoke | — | **8/8** |
| Editor smoke | 4 | **4/4** (demo files restored byte-identical) |
| Analyser | 12 | **12/12** |
| Typecheck / production build | PASS | PASS (`index-CNvaGN2A.js`) |
| Simulator build, unsigned device build | PASS | PASS |
| `release-check.sh` | OK | OK (hosting 35/35) |
| `m3a_e2e.sh` | OK | OK |

**One existing test was changed, because the brief reverses the behaviour it pinned.** `test_multi_zone_is_refused_in_m4` asserted that several bundles are refused ("multi-zone is M6"). It is now `test_multi_zone_arguments_are_validated`: several zones are accepted, a non-bundle argument is refused with nothing run, and a missing venue is a usage error.

No other existing test, fixture or assertion was changed. All M4/M5 single-zone tests pass with segment registration now on by default.

## 12. Old repository and independence: PASS

- **Old repository:** the before/after snapshots are identical (1078 files, HEAD `b1c12e7…`, status, refs).
- **Isolation copy** (no node_modules, .venv, .build, dist, .git, tools or work), installed from lock files:

| Check | Result |
|---|---|
| Python | 3.12.16, Open3D 0.20.0 |
| pytest | **539** |
| Vitest | **474** |
| Typecheck | clean |
| Bundle | `index-CNvaGN2A.js` (identical) |
| Swift | **121** |
| `release-check.sh` | OK |

- **New repository:** 0 commits, 0 remotes, nothing staged, no symlinks, no old-repo paths in code. No new dependency.

## 13. Unresolved decisions and limits

1. **E-M6A-1:** no prior-constrained BA in the approved COLMAP 4.2.1 sequence; COLMAP refinement has never been accepted.
2. **D-M6A-1…16** need review. The most material:
   - the gate signal definitions (9);
   - the free-space contradiction rule (8);
   - gravity-preserving estimation (5);
   - the `register` default for single zones (2);
   - single-zone runs keep the 20 M4 stages, with the drift gate only on `REFINE=` (14);
   - no new release label for a fired-fallback gate (11, open).
3. **Linear drift that only reaches 15 cm at the last frame is not detected** (seam 4.9 cm, marker 3.5 cm). Whether the seam limit or the definition should change is for the orchestrator.
4. Carried over: CAP-P1/P2/P3 provisional (marker corners are used only through `conventions.py`); M4/M5 physical gates (M2-B, M3-B, M4-B, M5-B); gsplat/Brush unresolved; raw-video rule; Vercel not verified.

## 14. M6-B: physical verification instructions

**Prerequisites:**

- M2-B done;
- the signed app on a LiDAR iPhone;
- 12 markers printed at 100 % and measured;
- a GPU trainer (Kaggle login or RunPod/Modal);
- a building with three connected zones, each ≤ 5 min, with seams at doors or corridors.

**Steps:**

1. **Plan and tape.** Overlap ≥ 3 m at each seam; tape **two markers per seam**. For a loop, one marker visible from all three zones, or a third seam closing the loop. Photograph every marker.
2. **Capture** zone-1 (reference), zone-2 and zone-3. Look at the seam markers from both sides, and look at a marker again after any tracking interruption. Drop POIs in every zone, including at least one in zone-3 far from zone-1. Take 2–3 tape measurements spanning a seam.
3. **Transfer** to `data/<venue>/zone-<n>/` and check each zone:
   ```
   uv run --project pipeline namma bundle-check data/<venue>/zone-1
   ```
4. **Run:**
   ```
   EVENT_T0=<time zone-1 reached the Mac> TRAINER=gsplat-kaggle CAPTURE=data/<venue>/capture.json \
     ./scripts/reconstruct.sh --bundle data/<venue>/zone-1 data/<venue>/zone-2 data/<venue>/zone-3 <venue>
   ```
5. **Exit checks** (full M6):
   - `registration.json` has every unit `registered`;
   - `drift_gate.json` `before.seamResidualM` **< 0.05 m**;
   - `pois_report.json` `ok` with POIs in all three zones;
   - `pose_consistency.json` `ok`;
   - quality gate passed;
   - `namma package --verify scenes/<venue>/v1`.
6. **Drift-gate activation on real data.** Copy zone-2 and inject 15 cm into its recorded poses from some frame on (as `venue_scene.py` does), then rerun into a separate work folder: `drift_gate.json` must show the gate **fired**. Also record the honest result of an uninjected run.
7. **Inspect** `report.md`: seams with the worst keyframe, ICP overlap and conditioning, conflicts, the BA outcome. Load the scene in `vite preview` and walk from zone-1 to the zone-3 POI.
8. Record everything in `docs/milestones/M6-B.md`.

## 15. Exit criteria

| Criterion | Status |
|---|---|
| Rulings recorded; uncovered D-M5A choices flagged | PASS |
| Plain-HTTP SHA-256 fallback, tested in a real insecure context; never skipped | PASS |
| Multi-zone ingestion, validation, namespacing, provenance; single zone and Tier 3 preserved | PASS (S) |
| Marker registration: SE(3) (gravity-preserving), scale and Y-up kept, reflection/degenerate/inconsistent rejected, disconnected and conflicts detected, ≥ 3 zones with loop closure | PASS (S) |
| ICP refinement with measured overlap, conditioning, no-worse rule, records kept | PASS (S) |
| COLMAP sequence implemented with priors written and capabilities probed | PASS; prior-constrained BA **ESCALATED** (E-M6A-1) |
| Refinement triggers, exact boundaries, injected 15 cm drift fires | PASS (S); linear-ramp drift not detected (§13.3) |
| Pose-set identity; rebuild every pose-dependent artefact on change; consistency enforced | PASS (S, imported ground-truth pose set) |
| T+90 hard stop; timeout never a pass | PASS (S) |
| Unified fusion, one scene transform, cross-zone POI reachability, AR metadata prepared | PASS (S) |
| Interrupted/resumed consistency | PASS (S) |
| Regressions, Simulator, unsigned device build, release validation, smokes | PASS |
| Old repository unchanged; new repository independent | PASS |
| Three real zones, seam < 5 cm, cross-zone reachability, drift gate on real data | **NOT RUN (M6-B)** |
| GPU training / package of a venue | **BLOCKED** (no GPU) |
| **Full M6** | **NOT complete** |

**M6-A is complete as software. M6 is not complete.** Stopping here for orchestrator review. M7 and M8 have not been started.

## Files

**Created:**

- pipeline: `pipeline/namma/{venue,zones,refine}.py`, `pipeline/tests/{venue_scene,test_m6_units,test_m6_venue,test_m6_pipeline}.py`
- viewer: `viewer/src/core/sha256.js`, `viewer/tests/m6-integrity.test.js`
- docs: `docs/milestones/M6-A.md`, `M6-A-screens/` (2 jpg)

**Modified:**

- pipeline: `pipeline/namma/{bundle,frames,arkit_io,fuse,align,grid,pois,report,package,release,cli}.py`, `pipeline/tests/test_m4_pipeline.py` (the one superseded test, §11)
- scripts: `scripts/reconstruct.sh`, `pipeline.py`, `scripts/dev/viewer-smoke.mjs`
- viewer: `viewer/src/core/{scene-config,main}.js`, `viewer/src/ui/build-info.js`
- docs: `docs/decisions/M0-CONTRACTS.md`, `docs/TOOLS.md`, `docs/DEPLOY.md`, `README.md`

**Not modified:** Architecture v1.1, shared schemas and fixtures, navigation and rendering code, the capture app, the Tier 3 path. `work/m6a-scratch/` (git-ignored) holds the old-repository snapshot copies.
