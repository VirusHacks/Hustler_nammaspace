# M9-A: integration (hardware-independent)

**Status: M9-A COMPLETE (software; synthetic end-to-end harness 24/24).** M9-B, the two physical venue rehearsals, is **NOT RUN**. Date: 1 Dec 2026.

**Authority.** The decisions are recorded as **D-M9A** (M9A-1…3) in [M0-CONTRACTS.md](../decisions/M0-CONTRACTS.md).

## 1. Automated end-to-end harness: PASS (S)

```
./scripts/dev/rehearsal.sh <new output folder>          # about 5 minutes on this Mac; exit 0 only if every outcome matched
```

Every step records its expected and actual exit code and its seconds. The outputs are:

- `results.jsonl`;
- `summary.md`, with peak memory and per-stage seconds;
- `native.json`, the Swift half's findings;
- `hosting.json`;
- browser screenshots.

The committed copy of the last run is in [M9-A-rehearsal/](M9-A-rehearsal/).

**Inputs are genuine fixtures or clearly labelled synthetic data:**

- the Swift capture engine's exported bundle (`m3a_e2e.sh`);
- a generated three-zone venue (`tests/venue_scene.py`): known transforms, 7 markers, obstacles, cross-zone POIs.

There is no GPU here, so the splat is a **SYNTHETIC rehearsal stand-in**: `TRAINER=pointsplat`, one opaque Gaussian per LiDAR point (M9A-2).

- It is refused for non-synthetic input.
- It always fails the training gate (`trainedModel`).
- Its package is therefore `synthetic`, `gate-failed` and `gate-overridden`, which makes it development-only.

### Normal chain (13 steps, all PASS)

The chain runs, in order:

1. capture export;
2. three bundle checks;
3. venue reconstruction: registration → prior-constrained BA → drift gate → TSDF → align → 2.5D grid/height → POIs → layout, tour, plan, views → splat → SPZ → report → package;
4. package re-verify;
5. **production release refused**;
6. development release;
7. development viewer build, which re-verifies packages;
8. static hosting check: cache, MIME, sub-path, refresh, no editor endpoint;
9. a **browser load over a plain-http LAN origin**, with tampering refused;
10. **Swift**:
    - import the ZIP into a fresh app store;
    - verify;
    - load for navigation;
    - route to all 3 destinations: 4.5, 6.0 and 11.6 m;
    - relocalise on the package's 7 markers under a known offset (error 6e-16, high confidence);
    - guided walk to arrival.

### Injected failures (11 steps, all PASS)

| Injection | Outcome |
|---|---|
| Corrupted keyframe | `venue-ingest` refuses it (checksum); nothing is reconstructed. |
| Zone without markers | The zone is UNRESOLVED and its POI cannot be placed, so the build fails. **Recovery:** a `pois.manual.json` tombstone; the rest builds. |
| Disconnected zone | Reported as UNRESOLVED and excluded. |
| GPU trainer unavailable (`gsplat-kaggle`, no login) | BLOCKED, exit 3: everything except the splat is built and no package is made. **Recovery:** rerun with another trainer; earlier stages are reused and the package is made. |
| Interrupted run (`UNTIL=fuse`, exit 4) | The resume starts at align with nothing stale (deterministic). |
| Refinement still running at T+90 (slow COLMAP) | `timeout`; registered ARKit poses ship and are never counted as a pass. The final pose set equals the registered one. |
| Tampered package file | `package --verify` refuses it. |

**Timings, full venue run:** 50–67 s wall time and peak RSS 619–979 MB across runs (the higher figures while Xcode builds ran in parallel).

| Stage | Seconds |
|---|---|
| Drift gate (includes prior BA) | 13 |
| Grid | 8 |
| Ingest | 6 |
| Every other stage | ≤ 3 each |

### What the harness found (fixed, with tests)

1. **The stand-in splat passed the training quality gate.** The gate passes when no measured check fails, and only the splat count was measurable. **Fix:** the stand-in PLY is stamped, and the gate adds a failing `trainedModel` check. The gate rules for real trainers are unchanged (`test_m9_rehearsal.py`).
2. **Markers were packaged only together with a world map (M6A-15).** A venue without a genuine world map therefore lost marker-first relocalisation. **Fix:** M9A-1. `ar/markers.json` and `scene.json ar.markers` are written whenever markers were observed; world maps are added only when genuine.
3. **An unplaced capture POI could not be resolved** by the documented `pois.manual.json` recovery. **Fix:** M9A-3 (`test_m4_pois.py`).
4. **The legacy path's `pois` and `tour` stages did not declare `height.png` and `edits.json`.** Fixed (see M6-C §7).

## 2. Interface, transform and identifier audit: PASS

| Interface | Python | JS | Swift | Result |
|---|---|---|---|---|
| Release labels: development-only set and acknowledgement set | `release.py` | `scene-index.js` | `SceneIndex.swift`, `ScenePackages.labelsOf` | Identical (8 labels), including the drift statuses |
| Nav parameters (agentRadius 0.25, clearance 0.30, maxRise 0.18, riseWindow 0.30) | `contracts.NAV_DEFAULTS` | `astar.js` | `NavConfig` | Identical |
| Footprint ring (8 × cos/sin kπ/4) | `nav.RING` | `collision.js RING` | `AStar.RING` | Identical |
| Height step 0.02 m, origin | `contracts.HEIGHT_STEP` | `grid.js` | `HeightField` | Identical |
| Walk speed 1.2 m/s, instructions | — | `route.js` | `Route.swift` | Identical (fixtures) |
| Matrices (column-major, translation at 12–14) | `conventions.matrix_from_column_major` | three.js `fromArray` | `matrixFromColumnMajor` | Python-written marker poses read by Swift: marker y = 1.25 m; round trip 6e-16 |
| Pose-set id | `bundle.pose_set_id`; recorded by every stage | — | `build.json` source → `poseSetIsRegisteredARKit` | `poses-check` enforced at report and package |
| Content hash, checksums | `package.py` | `sha256.js` and WebCrypto | `ScenePackages.sha256` | Same packages verified by all three in the harness |

## 3. Other integration requirements

| Requirement | Result |
|---|---|
| Tier 3 (video) kept working | Interface tests PASS (`test_pipeline_entry.py`). A synthetic 8 s video runs frames → features → mapper; COLMAP finds no initial pair on 16 sparse synthetic frames, an honest failure caused by the input. **End-to-end Tier 3 on a real video: NOT RUN.** |
| Safe recovery from GPU failure | PASS (S): BLOCKED, then resume. |
| Deterministic resume | PASS (S): `UNTIL`, then rerun. Unchanged stages are skipped by provenance. |
| Production rejects synthetic, corrupt, gate-failed and incompatible packages | PASS (S): synthetic, gate-failed and tampered in the harness; incompatible contract versions in the M5 tests. |
| Memory and performance observations | Recorded above. Synthetic scale only. |
| Unresolved dependencies | GPU training (no CUDA, no Kaggle login); signing; physical devices; organiser confirmation of the raw-video rule. |

## 4. Two venue rehearsal procedures (M9-B): NOT RUN

The procedures are in [PHYSICAL_TESTING.md](../PHYSICAL_TESTING.md) §M9-B:

- **Rehearsal 1:** full chain at the venue, the day before.
- **Rehearsal 2:** event-day degraded mode: hotspot only, no internet, the GPU path deliberately failed.
