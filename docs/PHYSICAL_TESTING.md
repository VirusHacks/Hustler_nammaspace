# Physical testing: M2-B … M9-B

One guide for every test that needs real hardware, real places or real accounts. **None of these has been run.** All the software they exercise is built and tested on this Mac: synthetic, Simulator and headless-browser evidence, recorded in `docs/milestones/`. A step is PASS only when it was actually performed and its evidence is filed. Otherwise it is FAIL, BLOCKED (with the reason) or NOT RUN. **Never record a shortened, simulated or partial run as a pass.**

**Order.** Each phase builds on the one before:

```
M2-B → M3-B → M4-B → M5-B → M6-B → M7-B → M8-B → M9-B
```

M5-B's hosting part can run earlier with a labelled development scene, if the orchestrator approves.

## 0. Common setup

### Equipment

| Item | Notes |
|---|---|
| LiDAR iPhone (Pro / Pro Max, iOS 17+) | Capture and AR. Verify the capabilities at run time (§0.3). Don't assume them from the model name. |
| The oldest team iPhone | Safari performance (M2-B E5). |
| Mac with Xcode 26.3, USB cable | Builds, transfers, pipeline. |
| GPU trainer | Kaggle CLI logged in (`kaggle config view`), or RunPod/Modal. Needed from M4-B on. |
| Markers | All 12 printed **at 100 %** from `capture-ios/markers/namma-marker-*-150mm.pdf` on matte paper. Measure each with a ruler to ±0.5 mm and enter the width in the app. |
| Tape measure or measuring wheel; painter's tape | Scale checks, 50 m loop, destination error. |
| A second phone or camera | **Backup recording** of every capture (§0.4). |
| Phone hotspot | Offline demo (M5-B, M9-B). |

### Install the app

- **Option A: TestFlight** ([docs/TESTFLIGHT.md](TESTFLIGHT.md)). Owner signing is needed once; after that any team iPhone installs from TestFlight, including a teammate with a Windows laptop.
- **Option B: a development build over USB** from a Mac ([capture-ios/SPIKES.md](../capture-ios/SPIKES.md) §1).

### Capability check (every phone, every session)

Go to Capture › **M2 device diagnostics** › **Device** card. Screenshot it. It must show:

- world tracking ✓;
- scene depth ✓;
- mesh ✓;
- image tracking ✓;
- LiDAR capture ✓;
- the 1920×1440 format available.

A ✗ makes the LiDAR, capture and AR steps BLOCKED on that phone. Record the reason.

### Raw video and the backup recording

The competition's **raw-video rule is not confirmed** with the organisers. Until it is:

- App-recorded HEVC (bundle `video.mov`, M2-B E4) is **not** assumed to satisfy it.
- For **every** capture, a second person films the same walk with an ordinary phone camera: landscape, continuous, no edits, in the phone's original file.
- Name each file `data/<venue>/backup/<zone>-<UTC time>.mov` and list it in the run sheet.
- Never delete or trim originals.

### Evidence rules

| Rule | Detail |
|---|---|
| Where raw data goes | `data/` (git-ignored): exports, bundles, videos. **Never commit raw data**; it contains photos of real places. |
| Where reports go | `docs/milestones/<phase>.md`. Copy only the few cropped screenshots the report needs. |
| What every run sheet records | Phone model and iOS version, app build, date, place, operator, commands run with their exit codes, the files produced, and PASS/FAIL against the criteria below. |

## M2-B: device validation

**Purpose:** confirm the device assumptions: format, streams, CAP-P1/P2/P3, sustained capture, marker and loop drift, raw video, Safari.

**Procedure:** [capture-ios/SPIKES.md](../capture-ios/SPIKES.md) §2–§5, experiments E1–E5. Analyse each export with:

```
python3 scripts/dev/m2_analyze.py data/m2/<folder> --json data/m2/<folder>-analysis.json
```

| Experiment | Pass criteria |
|---|---|
| E1 streams | 1920×1440 format used. RGB, depth 256×192, confidence and mesh all present. Timestamps strictly increasing. |
| E1 CAP-P1/P2/P3 | `redAtContractTL` true on nearly all checks and `redAtAnotherCorner` 0. `normalFacesCamera` true. Projected-corner error with no systematic signed offset. Depth-plane residual about 1 cm or less at 1 m. **A mismatch is escalated, not "fixed".** |
| E2 10-minute sustained | Runs the full 600 s. Thermal never "serious". Memory growth bounded. Camera lock honoured and held at 60 s. A shorter run is a FAIL with the reason. |
| E3 marker + 50 m loop | Drift reported against cluster noise (evidence, not a gate). Tracking interruption recovered and logged. |
| E4 raw video | hevc, 1920×1440, increasing PTS, plays in QuickTime. Plus §0.4. |
| E5 Safari | Median ≥ 30 FPS on the oldest phone with the mobile splat. Interaction checklist complete. |

**Evidence:** `docs/milestones/M2-B.md`, with export folder names, analyser JSON and screenshots.

## M3-B: one physical zone, validated bundle

1. Follow [capture-ios/OPERATOR.md](../capture-ios/OPERATOR.md) for one room of 3–5 minutes:
   - start on marker A and look at it again before finishing;
   - drop POIs at named objects;
   - look at the floor and up the walls.
2. Export and transfer to `data/<venue>/zone-1/` (AirDrop or Finder).
3. Check the bundle:

   ```
   uv run --project pipeline namma bundle-check data/<venue>/zone-1      # expect exit 0 and "OK"
   ```

**Pass:** `bundle-check` exits 0, and the app's QA review shows no failed gate, or the failures are explained.

**Fail:** any checksum, contract or QA error. Recapture; don't edit bundles by hand.

## M4-B: physical bundle reconstruction

**Procedure:** [M4-A.md §13](milestones/M4-A.md).

```
TRAINER=gsplat-kaggle STEPS=30000 CAPTURE=data/<venue>/capture.json ./scripts/reconstruct.sh --bundle data/<venue>/zone-1 <venue>
```

**Pass, all of:**

- tape error < 2 % (`scale.json`);
- held-out PSNR greater than the Tier 3 video run of the same room;
- `pois_report.json` `ok`;
- quality gate `passed` **without** override;
- `namma package --verify scenes/<venue>/v1` exits 0;
- the scene walks correctly in `vite preview`.

## M5-B: hosting, Safari, app library and deep link

**Procedure:** [M5-A.md §12](milestones/M5-A.md). The owner approves and runs the deploy.

**Before deploying:**

```
./scripts/release-check.sh      # expect "release-check (production): OK"
```

**Pass:**

- the URLs open and survive refresh on desktop and iPhone Safari;
- the footer hash equals `build.json`;
- `index.json` is revalidated and the version folder cached;
- rollback works;
- in the app: download, cancel, resume, airplane-mode offline, ZIP import;
- deep link "Navigate in AR" works cold and warm;
- hash and POI mismatches show their messages;
- every step above repeated on the hotspot (`node scripts/dev/static-serve.mjs viewer/dist --host 0.0.0.0 --port 4173`), where **the page must still verify scene.json (JS SHA-256 on plain http)**.

## M6-B: three-zone venue

**Procedure:** [M6-A.md §14](milestones/M6-A.md).

```
EVENT_T0=<epoch seconds when zone-1 reached the Mac> TRAINER=gsplat-kaggle CAPTURE=data/<venue>/capture.json \
  ./scripts/reconstruct.sh --bundle data/<venue>/zone-1 data/<venue>/zone-2 data/<venue>/zone-3 <venue>
```

**Pass:**

- every unit is `registered` in `registration.json`;
- `drift_gate.json` `before.seamResidualM` < 0.05 m;
- `pose_consistency.json` `ok`;
- POIs reachable in all three zones;
- the quality gate passed;
- the package verifies;
- the 15 cm injected copy **fires** the drift gate;
- the uninjected result is recorded honestly, including `localSeamResidualM` (P).

**Expected labels:** none, or `partial` explained. `drift-gate-failed` or `drift-gate-incomplete` means **not production**.

## M7-B: heights, stairs and ramps

**Place:** a space with a step or stairs, a ramp, and if possible a tiered room. **Not** two overlapping walkable levels: they are refused by design.

1. Capture across the level change, walking up and down the stairs or ramp. Then build as in M4-B.
2. Check `height.png` and the report. Platform height should be within ±0.04 m of a tape measurement (2 steps of 0.02 m).
3. In `vite preview ?edit`, draw a **stair area** over the stairs, save, and rebuild:

   ```
   FROM=grid ./scripts/reconstruct.sh --bundle … <venue>
   ```

   **Pass:** grid, height, POIs, tour and views are all rebuilt (stage list shows "ran").
4. **Viewer:**
   - walk up and down; the eye stays 1.2–1.7 m above the floor;
   - Go here to a POI on the upper level; the ribbon follows the steps;
   - Walk me there arrives;
   - without the stair area the climb is blocked; a gentle ramp is walkable without one.

**Pass:** all of the above, plus screenshots. **Fail:** walking through walls or onto unknown space; a floating or buried camera; a route that crosses an unmarked step.

## M8-B: AR navigation acceptance

**Prerequisites:**

- a production or acknowledged package of the venue (M4-B or M6-B) with markers in it. The Navigate screen shows marker and world-map availability.
- the signed app;
- markers still on the walls in the positions captured.

**Run sheet:** 3 routes, each at least 15 m. At least one crosses a zone seam if the venue has zones, and one crosses a level change if M7 applies. Mark each destination's ground point with tape before starting.

For each route, do 3 runs:

1. Stand at the start, the phone in hand. Navigate › choose the destination › **Start AR navigation**.
2. Point the camera at the nearest marker. The app shows "Localised on N marker(s)".
3. Walk the ribbon until the app says you have arrived. **Stop where the phone says "arrived."**
4. **Measure with a tape** from the taped destination point to the point on the floor below the phone. Record it in metres.
5. Close the AR screen. Collect `Documents/navigation/<stamp>-<destination>.json`:
   - Files › Namma Capture › navigation; or
   - Finder › iPhone › Files.

   It records `acceptance.timeToGuidanceS` (ARKit clock, first frame to the first alignment that allows guidance), `arrivedAtS`, replans, tracking losses and localisation events.

**Pass, every run:**

- `timeToGuidanceS` < **10 s**;
- tape distance < **0.5 m**;
- no guidance shown while unlocalised or after an interruption, until re-localised.

**Also exercise and record** (pass = the documented state appears and recovery works):

| Scenario | Expected |
|---|---|
| Cover the camera for 3 s | Paused, then resumes. |
| Background the app | Interrupted, then re-localise. |
| Walk 2 m off the route | Replans within about 1 s. |
| Camera permission denied | The denied screen. |
| "Tap where you are" | Labelled approximate. |
| Airplane mode throughout | Works offline. |

The run log is evidence of timing only. **The app never measures destination error; that is the tape.**

## M9-B: two venue rehearsals

### Rehearsal 1: full chain at the venue, the day before (about 3 h)

1. Run §0 checks on every phone. Charge everything. Print and measure the markers.
2. Tape the markers: two per seam, photographed.
3. Capture all zones, each with a backup recording (§0.4).
4. On the Mac, note `EVENT_T0` when the first bundle arrives. Run `bundle-check` on each zone, then the M6-B command with the real trainer.
5. **Time every stage.** Copy `work/<venue>/venue/timings.txt`. The T+90 refinement deadline must hold.
6. Release, deploy (owner) or serve on the hotspot, and open the scene on two phones and a laptop.
7. Run M8-B on at least one route.
8. **Pass:** a verified package within the event time budget; the hosted or hotspot site works; AR guidance works on one route. **Record** every failure and recovery.

### Rehearsal 2: event-day degraded mode (about 1.5 h)

Use the same venue, with **internet off** (hotspot only) and the GPU path **deliberately unavailable**.

1. Capture one zone. Run with `TRAINER=gsplat-kaggle` and no network.

   **Expected:** BLOCKED (exit 3); everything except the splat is built; no package.
2. Recovery A: serve the **previous verified version** from Rehearsal 1. The scene list's active version is unchanged, and the app's installed package still navigates in airplane mode.
3. Recovery B: restore the network and rerun with the trainer. **Expected:** earlier stages are skipped ("inputs unchanged") and the package is made.
4. Interrupt a run (`UNTIL=fuse` or Ctrl-C), then rerun. **Expected:** it resumes with nothing stale.
5. Kill the app mid-navigation, relaunch, and navigate again. **Expected:** it re-localises and the package is intact.
6. **Pass:** every recovery behaves as above, with times recorded. The same flow is rehearsed automatically on synthetic data by `./scripts/dev/rehearsal.sh <out>` (M9-A), which should be run on the event Mac beforehand. **Expected:** "every outcome matched".

## TestFlight-B: distribution

Follow [docs/TESTFLIGHT.md](TESTFLIGHT.md) §3–§6.

**Pass:**

- the build is processed in App Store Connect (screenshot);
- an internal tester (the teammate) installs it;
- the capability card is screenshotted;
- one capture and one AR navigation run on that phone.

## Troubleshooting

| Symptom | Action |
|---|---|
| Signing or "requires a development team" | The owner selects the team (TESTFLIGHT §3). Don't change global settings. |
| Device card ✗ LiDAR / scene depth | That phone cannot capture: use a Pro model. AR navigation without LiDAR is not supported for acceptance. |
| Marker never detected | Measured width entered? Glare, light, print scale? Hold it 0.5–1.5 m away. AR: does the package list that marker (Navigate screen)? |
| `TL not red` repeatedly (E1) | Possible CAP-P1 mismatch: **escalate**. Don't change conventions. |
| `bundle-check` checksum error | Re-export from the app. Never edit a bundle. |
| `venue-ingest`: zone UNRESOLVED | No shared marker observation. Recapture the seam looking at both seam markers, or accept partial coverage explicitly. |
| `drift_gate` fired-rejected / `drift-gate-failed` | The registered ARKit poses ship as development only. Investigate seams in `report.md`; recapture the worst zone. |
| Build stops at POIs ("unplaced") | Its keyframe is unusable: move or delete the POI in the editor (`pois.manual.json`), or recapture. |
| BLOCKED at training (exit 3) | Trainer login or GPU missing. Fix, then rerun the same command: earlier stages are reused. |
| Thermal "serious" | Stop and let the phone cool. Record it; don't push through. |
| AR "World map matched; look at a marker to confirm" | Expected with refined poses: look at a marker. |
| AR stays "Look at a printed marker…" beyond 10 s | Record it as a FAIL for that run. Check the marker list and light, then retry. |
| Phone can't reach the hotspot preview | Same network; allow the macOS firewall prompt; use the Mac's LAN address, not localhost. |

## Master checklist

| Phase | Status | Evidence file |
|---|---|---|
| M2-B device validation (E1–E5) | NOT RUN | `docs/milestones/M2-B.md` |
| M3-B one physical zone, valid bundle | NOT RUN | `docs/milestones/M3-B.md` |
| M4-B physical reconstruction (tape < 2 %, PSNR > Tier 3, gate passed) | NOT RUN | `docs/milestones/M4-B.md` |
| M5-B hosting, Safari, app library, deep links, hotspot | NOT RUN | `docs/milestones/M5-B.md` |
| M6-B three zones (seam < 5 cm, drift gate fires on injection) | NOT RUN | `docs/milestones/M6-B.md` |
| M7-B stairs/ramp, stair-area rebuild, viewer walking | NOT RUN | `docs/milestones/M7-B.md` |
| M8-B 3 routes × 3 runs: relocalisation < 10 s, error < 0.5 m | NOT RUN | `docs/milestones/M8-B.md` + navigation JSON |
| M9-B rehearsal 1 (full chain) and rehearsal 2 (degraded) | NOT RUN | `docs/milestones/M9-B.md` |
| TestFlight-B upload and teammate install | NOT RUN (owner) | `docs/milestones/TESTFLIGHT-B.md` |
| Raw-video rule confirmed with the organisers | OPEN | — |
