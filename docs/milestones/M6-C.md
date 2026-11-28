# M6 corrections (M6-C): final core development

**Status:** the M6 corrections are **complete (software, synthetic evidence)**. Full M6 is **NOT complete**: M6-B, the physical three-zone venue, has not been run. Date: 1 Dec 2026.

**Authority.** The orchestrator rulings on D-M6A are recorded as **D-M6A-R2** (M6R2-1…7) in [M0-CONTRACTS.md](../decisions/M0-CONTRACTS.md). The decisions taken here are **D-M6C** (M6C-1…5); the integration corrections found later are **D-M9A**.

**Classifications.** PASS · FAIL · BLOCKED · NOT RUN · DEFERRED. **(S)** marks synthetic evidence (generated venues rendered by ray casting, real COLMAP 4.2.1 / pycolmap 4.2.1 / Open3D runs). **(P)** marks a provisional parameter.

## 1. Rulings recorded: PASS

D-M6A-R2 records the following:

- **Approved:**
  - gravity-preserving registration;
  - segment recovery;
  - pose-set identity;
  - rebuild-on-change;
  - the T+90 fallback;
  - the HTTP integrity fix.
- **Provisional:** ICP, the free-space contradiction rule, and CAP-P1/P2/P3.
- **The corrections below.**

## 2. A confirmed scale inconsistency cannot be bypassed: PASS (S)

`zones.py` marks a unit as a **scale suspect** when one of its edges was rejected for scale and it has no accepted edge backed by two or more markers (M6C-1). A scale suspect cannot register through any other edge, so it stays UNRESOLVED, is reported and is excluded.

- **Test:** the `scale-1.03` scenario. Zone-3 is built at 1.03× and offers an alternate one-marker edge. It is now unresolved.
- **Before the fix,** zone-3 registered through the alternate edge.
- **Evidence:** [`registration-scenarios.json`](M6-C-evidence/registration-scenarios.json).

## 3. Single zone = multi-zone semantics: PASS (S)

Every `SEGMENTS=register` run uses the same 25 venue stages (M6C-2): refine, drift gate, final COLMAP, final train and final gate. This holds for a single zone too.

- A single zone keeps its work folder at `work/VENUE/ZONE`.
- `SEGMENTS=reference|all` keeps the 20-stage legacy path.
- **Superseded test:** the M4 rerun stage count changed from 20 to 25. The change is recorded in the test with the ruling.

## 4. Production blocks unresolved quality violations: PASS (S)

There are two new release labels (M6C-3), implemented in Python, JS and Swift and in the shared index fixture (3 new cases):

| Label | Set when the drift gate is… | Effect |
|---|---|---|
| `drift-gate-failed` | `fired-fallback` or `fired-rejected` | Development only. |
| `drift-gate-incomplete` | `incomplete` or `timeout` | Production needs an explicit acknowledgement. |

Partial-coverage reporting is kept: the index coverage block carries `zones`, `unresolvedZones` and `unresolvedUnits`.

**Tests:** `test_m6c_release.py` (8), plus the viewer and Swift index tests.

## 5. E-M6A-1: prior-constrained bundle adjustment — investigated; adapter integrated; not useful on synthetic data: PASS (investigation)

**Probe.** COLMAP 4.2.1's CLI `bundle_adjuster` has no pose-prior term. `pycolmap==4.2.1`, the official binding of the same approved COLMAP, exposes `create_pose_prior_bundle_adjuster`.

**The adapter, `refine.pycolmap_prior_ba` (M6C-4):**

- It feeds **genuine position priors**: the registered ARKit camera centres, with isotropic covariance σ² (σ = 0.05 m, P).
- Intrinsics are fixed.
- The gauge is set by the priors.
- The metric Sim(3) check runs afterwards. Scale must stay within 1 ± 0.01.
- `refinement.json` records the prior residual block count. The method is labelled `colmap-prior-ba` / constrained **only when that count is greater than 0**.
- Unconstrained BA and imported ground truth are never labelled as constrained BA.
- There is no custom Ceres.

**Real runs (S):**

| Venue | Scale | Marker residual: before → after | Seam p90: before → after | Gate | Poses shipped |
|---|---|---|---|---|---|
| Clean, 47 images | 1.0004 | 0.9 → **42 mm** | 1.2 → 26 mm | not-fired | registered ARKit |
| 15 cm drift on zone-2 | 0.9999 | 2.1 → **59 mm** | 143 → 130 mm | **fired-rejected** | registered ARKit |

- At 640×480 the clean run still worsens: marker residual 29 mm, BA p90 3.4 cm.
- **Conclusion.** The adapter is a genuine prior-constrained BA. On these synthetic renders it makes geometry worse, and it does not remove injected drift. The gate rejects it every time, so ARKit-registered poses ship.
- **This is not evidence that BA is useless on real captures:** synthetic textures and the ray-cast renderer limit feature quality. It remains behind the gate (P).
- **Evidence:** [`prior-ba-*`](M6-C-evidence/).

## 6. Localised and temporal drift diagnostics: PASS (S), trigger provisional

- **Per-keyframe seam residuals:** p90 with normal agreement, walls and floors measured separately. The run records the worst keyframe for each seam.
- **Supplemental trigger `localSeamResidualM` > 0.05 m (P, M6C-5):** the worst run of 3 consecutive keyframes.
- **Unchanged:** the global marker, BA p90 and seam triggers (> 8 cm, > 8 cm and > 5 cm).

Evaluation:

| Scenario | Local signal | Fires? |
|---|---|---|
| Clean | ≤ 0.8 cm | no (correct) |
| Abrupt 15 cm drift | 14.3 cm | yes (the global seam trigger also fires) |
| Gradual ramp in zone-2 | 5.4 cm | yes |
| Gradual ramp in zone-3 | 4.8 cm | **no (missed)**: recorded, not tuned to fit |
| 1 cm marker noise; sparse overlap | below limit | no |

## 7. Every accepted pose change rebuilds all dependent artefacts: PASS (S)

- **Pose-set identity.** `poseSetId` is recorded by fuse, align, grid/height, POIs, tour and views. `poses-check` refuses a package whose artefacts disagree.
- **A fix found in final development:** the legacy single-bundle path's `pois` and `tour` stages did not declare `height.png` or `edits.json` as inputs. They do now.
- The stage runner already reruns every stage after the first stale one. `test_changed_input_reruns_its_stage_and_everything_after` now asserts that pois, rooms, layout, tour, plan and views all rerun after an edit.

## 8. Tests

| File | Tests |
|---|---|
| `test_m6_units.py` | 22 |
| `test_m6_venue.py` | 20, including gradual drift |
| `test_m6_pipeline.py` | 9 |
| `test_m6c_release.py` | 8 |

Shared index fixture: 3 new cases.

## 9. Still open

| Item | Status |
|---|---|
| M6-B: three real zones, seam < 5 cm, drift gate on real data | **NOT RUN** (physical; procedure in [PHYSICAL_TESTING.md](../PHYSICAL_TESTING.md)) |
| Prior BA on real captures | NOT RUN |
| Gradual-drift detection in zone-3 | Known miss (P) |
