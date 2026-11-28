# Final core development: M6 corrections → M7-A → M8-A → M9-A → TestFlight

**Status:** all feasible core software work is **complete and verified on this Mac** (1 Dec 2026). **The system is NOT physically validated.** Every real-device, real-venue, GPU-training, hosting and signing gate is NOT RUN or BLOCKED (§6, §8). M10 is excluded.

**Classifications:** PASS · FAIL · BLOCKED · NOT RUN · DEFERRED.

| Evidence tag | Meaning |
|---|---|
| **SW** | Software tests |
| **S** | Synthetic data: generated venues, real COLMAP, pycolmap and Open3D runs |
| **Sim** | iOS Simulator |
| **B** | Headless Brave on this Mac |
| **Phys** | Physical device or venue. **None exists yet.** |

**Reports:** [M6-C](milestones/M6-C.md) · [M7-A](milestones/M7-A.md) · [M8-A](milestones/M8-A.md) · [M9-A](milestones/M9-A.md) · [TESTFLIGHT](TESTFLIGHT.md) · [PHYSICAL_TESTING](PHYSICAL_TESTING.md).

**Decisions:** D-M6A-R2, D-M6C, D-M7A, D-M8A and D-M9A in [M0-CONTRACTS.md](decisions/M0-CONTRACTS.md).

## 1. Completed modules and milestone status

| Milestone | Software | Physical | Main modules |
|---|---|---|---|
| M6 corrections | **PASS** (SW, S) | M6-B NOT RUN | See below. |
| M7-A 2.5D | **PASS** (SW, S, B) | M7-B NOT RUN | See below. |
| M8-A native AR navigation | **PASS** (SW, Sim build; injected AR) | M8-B NOT RUN | See below. |
| M9-A integration | **PASS** (S, B, SW) | M9-B NOT RUN | See below. |
| TestFlight preparation | **PASS** (audit, Release builds, unsigned archive) | Signing and upload **BLOCKED** | See below. |

**M6 corrections:**

- `zones.py`: scale suspects, per-keyframe seams, local window;
- `refine.py`: pycolmap prior-BA adapter, supplemental trigger;
- `release.py` and JS/Swift: drift labels;
- one venue path for every `SEGMENTS=register` run;
- height rebuild-on-change.

**M7-A 2.5D:**

- `grid25d.py`, `height.png` active;
- `nav.py` step rule and WEB-10 footprint;
- viewer floor-follow, step rule, ribbon, minimap and editor stairs;
- height-aware POIs, tour and views.

**M8-A native AR navigation:**

- `NammaNavigation`: `Height`, `AStar`, `Route`, `Relocalizer`, `ARRoute`, `SceneNavigation`, `NavigationRunLog`;
- app `ARNavigationView` and the Navigate start button.

**M9-A integration:**

- `scripts/dev/rehearsal.sh` (24 steps);
- `namma rehearsal-splat` (labelled stand-in);
- `RehearsalPackageTests`;
- the cross-language audit;
- 4 integration bugs fixed.

**TestFlight preparation:** app icon, `PrivacyInfo.xcprivacy`, export-compliance key, updated camera text, DEBUG exclusion verified.

## 2. Test totals, actual results and screenshots

| Suite | Baseline at start | Final | Result |
|---|---|---|---|
| Python (pytest) | 539 | **585** | PASS, 0 failed (main repo and isolated copy) |
| JavaScript (Vitest) | 474 | **483** | PASS (main and isolated copy) |
| Typecheck (tsc), production build | clean | clean | PASS |
| Swift host (`swift test`) | 121 | **146** | PASS (main and isolated copy); 1 env-gated suite skipped by design |
| Swift Simulator (`xcodebuild test`, iPhone 17 Pro) | 121 | **146** | PASS |
| Production browser smoke | 54 | 54/54 | PASS (B) |
| M5 versioned-scene smoke | 26 | 26/26 | PASS (B), rebuilt from current code |
| M6 plain-http integrity smoke | 8 | 8/8 | PASS (B) |
| M7 2.5D movement smoke | — | 7/7 | PASS (B) |
| Editor smoke | 4 | 4/4 | PASS (B). The demo scene was restored byte-identical afterwards. |
| M2 analyser self-test | 12 | 12/12 | PASS (synthetic analyser check only) |
| `release-check.sh` (production) | — | OK; hosting 35/35 | PASS |
| M9-A rehearsal harness | — | **24/24** | PASS (S); three runs, last on final code |

### 2.1 Isolated copy

The isolated copy was made with rsync, excluding `node_modules`, `.venv`, `.build`, `dist`, `.git`, `tools`, `work` and `data`. It was installed with `uv sync --frozen` and `npm ci`.

- JS 483, typecheck, build and Swift 146: **PASS**.
- Python 585: **PASS**.
- The copy has no references to the old repository.

**Old repository:** 1078 files with identical size and mtime, HEAD `b1c12e7`, and identical status and refs. **Unchanged: PASS.**

**Screenshots** (all B or Sim; none physical):

- [M7-A-screens/](milestones/M7-A-screens/): route up the stairs, arrival on the platform, manual climb;
- [M9-A-rehearsal/](milestones/M9-A-rehearsal/): venue loaded on a plain-http LAN origin; tampered package refused;
- [M6-A-screens/](milestones/M6-A-screens/).

No AR-camera screenshot exists: the Simulator cannot run ARKit world tracking.

## 3. End-to-end integration and failure-recovery evidence (S)

**Normal chain, 13/13 PASS:**

- Swift capture export → bundle checks → 3-zone venue registration → prior BA and drift gate → TSDF, 2.5D grid and height → POIs → package;
- **production release refused** (synthetic, gate-failed) → development release → viewer build → hosting check;
- plain-http browser load with tampering refused;
- **Swift**: ZIP import and verify, routes to all destinations, marker relocalisation (6e-16), guided walk to arrival.

**Injected failures, 11/11 PASS:**

- corrupted bundle;
- zone without markers, recovered with a POI tombstone;
- disconnected zone;
- GPU unavailable: BLOCKED, then resumed with another trainer;
- interrupted run, resumed deterministically;
- T+90 timeout: registered poses kept, never a pass;
- tampered package.

**Timings and memory:** full venue run 50–67 s, peak RSS 619–979 MB.

**Integration bugs the harness found, all fixed and tested:**

1. The stand-in splat passed the training gate.
2. Markers were not packaged without a world map (M9A-1).
3. An unplaced POI could not be resolved through `pois.manual.json`.
4. Legacy `pois`/`tour` did not declare their height inputs.

**Tier 3 (video):** interface tests PASS. A synthetic run reaches the COLMAP mapper and fails honestly: no initial pair on 16 sparse synthetic frames. **End-to-end Tier 3 on a real video: NOT RUN.**

## 4. BA, drift, height and native navigation parity

| Item | Result |
|---|---|
| Prior-constrained BA (E-M6A-1) | **PASS (investigation, S).** A genuine pycolmap 4.2.1 pose-prior BA: real priors, σ 0.05 m, fixed intrinsics, prior gauge, Sim(3) check. It **worsens** synthetic geometry: clean marker residual 0.9 → 42 mm. On a 15 cm drift it gives `fired-rejected`. ARKit-registered poses ship. Usefulness on real data: NOT RUN. |
| Drift triggers 8/8/5 cm | Unchanged. PASS (S). |
| Supplemental local trigger (P) | Clean ≤ 0.8 cm, no fire. Abrupt drift fires. Gradual zone-2 fires (5.4 cm). **Gradual zone-3 missed (4.8 cm)**: recorded, not tuned. |
| Scale inconsistency cannot bypass | PASS (S) |
| Height field | PASS (S): flat, ramp, legal and illegal stairs, tiers, overhead shelf, unknown, overlapping levels refused, unrepresentable refused. |
| Step and footprint parity Python / JS / Swift | **PASS:** 19/19 shared fixtures, exact paths, bit-identical costs. The WEB-10 property test never collides. |
| Native relocalisation and guidance | PASS (injected): markers, conflicts, world map vs refined pose set, tap fallback, loss and interruption, replan (1.5 m, 1 s), arrival. |

## 5. Release, archive and TestFlight status

| Step | Status |
|---|---|
| Project audit: bundle id, version 0.2 (1), target, icon, permissions, privacy manifest, export compliance, URL scheme | **PASS.** Icon, privacy manifest and export key added; camera text updated. |
| Release excludes DEBUG hooks | **PASS:** 0 hook strings in the Release binary; 8 in Debug (control). |
| Release Simulator build | **PASS** |
| Release device build (unsigned) | **PASS** (arm64) |
| Archive | Unsigned **PASS**; signed **BLOCKED**: no team, 0 identities |
| Validation and upload | **PASS (later the same day):** after the owner set up signing and authorised the upload, build 0.2 (1) was uploaded; App Store Connect replied "Upload succeeded" ([TESTFLIGHT-B](milestones/TESTFLIGHT-B.md)). Processing and installation are still to be confirmed. |
| Web hosting deploy | **BLOCKED** (owner approval, M5-B). `release-check` OK locally. |

## 6. Remaining hardware, GPU, signing and hosting blockers

- **Hardware:** no LiDAR iPhone connected. This blocks M2-B (CAP-P1/P2/P3 still provisional), M3-B, M7-B, M8-B and the teammate install check.
- **GPU:** no CUDA and no Kaggle login, so every real package is BLOCKED at training. Brush 0.3.0 fails on small synthetic datasets (M7A-3). Only the labelled stand-in exists.
- **Signing:** no Apple Developer team or identity on this Mac.
- **Hosting:** Vercel deploy not run; it needs the owner.
- **Raw video:** the organisers have not confirmed the raw-video rule. Backup recordings are required (PHYSICAL_TESTING §0.4).

## 7. Exact owner actions to distribute and test

1. **Signing and TestFlight:** [TESTFLIGHT.md](TESTFLIGHT.md) §3–§5.
   1. Paid Developer Program (owner's decision).
   2. Xcode › Accounts.
   3. Select the team on the target; don't commit it.
   4. Create the App Store Connect app record.
   5. Bump the build, Archive, Validate, Upload.
   6. Add internal testers.
   7. Screenshot the processed build.
2. **Teammate (Windows laptop, iPhone 18 Pro Max):** add them as an internal tester, then they install via the TestFlight app and verify the Device capability card (TESTFLIGHT §6). They cannot build from Windows.
3. **GPU:** `kaggle` CLI login on the Mac (`kaggle config view`), or RunPod/Modal credentials. Never paste credentials into the repository.
4. **Hosting:** approve and run `vercel deploy --prod` after `./scripts/release-check.sh` (DEPLOY.md).
5. **Physical gates:** run [PHYSICAL_TESTING.md](PHYSICAL_TESTING.md) in order, M2-B → M9-B. Before each venue day, run `./scripts/dev/rehearsal.sh <dir>` on the event Mac.
6. **Organisers:** confirm the raw-video rule.

## 8. Outstanding provisional decisions and physical acceptance gates

**Provisional, for orchestrator review:**

- ICP parameters and acceptance; the free-space contradiction rule; CAP-P1/P2/P3 (M6R2-2);
- the prior-BA adapter, kept behind the gate (M6C-4);
- the supplemental local trigger of 5 cm over 3 keyframes, with a known gradual-drift miss (M6C-5);
- Brush failure, recorded (M7A-3);
- relocalisation order and confidence (M8A-2);
- guidance constants 1.5 m / 1 s / 0.4 m (M8A-3);
- the AR `worldFromArkit` convention (M6A-15, P).

**Proposed and awaiting ratification:**

- M6C-1…3, M7A-1/2, M8A-1;
- **M9A-1**: markers packaged without world maps, which corrects M6A-15;
- M9A-2 and M9A-3.

**Physical acceptance gates, all NOT RUN:**

- **M2-B** device validation;
- **M3-B** one-zone bundle;
- **M4-B**: tape < 2 %, PSNR > Tier 3, gate passed;
- **M5-B** hosting, Safari, deep links, hotspot;
- **M6-B**: three zones, seam < 5 cm, drift gate fires on injection;
- **M7-B** stairs and ramps;
- **M8-B**: relocalisation < 10 s and destination error < 0.5 m on 3 routes × 3 runs (run logs from `Documents/navigation/`, error by tape);
- **M9-B** two venue rehearsals;
- **TestFlight-B** upload and teammate install.

The complete system is **not** physically validated and must not be described as such until all of these pass.

---

## Execution checklist (completed)

- [x] M6: rulings recorded; scale bypass closed; single = multi-zone semantics; production refuses drift failures; prior-BA investigated and adapter gated; local drift diagnostics and trigger (P); rebuild-on-change including height
- [x] M7-A: height pipeline; Python/JS/Swift step rule; WEB-10 footprint; viewer; editor stairs and FROM=grid; height-aware artefacts; tests and browser screenshots
- [x] M8-A: Height/AStar/Route/Relocalizer/ARRoute/SceneNavigation; UI states; injectable providers; host and Simulator tests; builds; run log for M8-B
- [x] M9-A: interface/transform/identifier audit; rehearsal harness (normal + 11 injected failures, timings); two rehearsal procedures
- [x] TestFlight: audit; DEBUG exclusion; Release Simulator and device builds; unsigned archive — [B] signed archive, validation, upload (owner)
- [x] Docs: PHYSICAL_TESTING.md, TESTFLIGHT.md, M6-C/M7-A/M8-A/M9-A reports, this report
- [x] Final verification: all suites, smokes, builds, release check, harness; isolated copy; old repository unchanged
