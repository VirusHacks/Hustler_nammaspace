# M2 device spikes: procedures and results

The M2 experiments that need a physical LiDAR iPhone (ARKit capture) and a physical iPhone (mobile Safari). The diagnostic app and the Mac-side analyser are ready. **No physical experiment has been run yet.** Each result section below says BLOCKED and gives the reason.

Result terms: **PASS**, **FAIL**, **BLOCKED**, **NOT RUN**, **DEFERRED**. A result is filled in only from an actual run, and the export folder that produced it is cited. The 1-pixel synthetic threshold applies to the known-answer tests only. It is **not** a real-world marker accuracy target.

---

## 0. What you need

| Item | Notes |
|---|---|
| A **LiDAR** iPhone (Pro / Pro Max) on iOS 17 or later | ARKit support alone does not imply LiDAR. The app checks `sceneDepth` and mesh support at run time and shows them on the Device card. |
| The **oldest** team iPhone (any model) | Used for the Safari test. It can be the same phone. |
| A Mac with Xcode 26.3 (already installed) | Plus a USB cable. |
| An Apple ID added in Xcode | A free Personal Team is enough for local installs. No TestFlight. |
| The printed marker | [markers/namma-marker-A-150mm.pdf](markers/namma-marker-A-150mm.pdf), printed at **100 % / actual size**, on matte paper, flat (taped to a wall or board). |
| A ruler or calliper, and a tape measure or measuring wheel | For the marker width and the 50 m loop length. |
| FFmpeg / ffprobe on the Mac | Already present (`/opt/homebrew/bin/ffprobe`). |

## 1. Device setup (owner actions)

1. **Xcode account.** Open Xcode, then **Settings › Accounts › +** and sign in with your Apple ID.
2. **Signing.** Open `capture-ios/NammaCapture.xcodeproj`. Select target **NammaCapture**, then **Signing & Capabilities**. Choose your Team and keep automatic signing on. If Xcode says the bundle ID is unavailable, change `space.namma.NammaCaptureDiagnostics` to a unique suffix locally. **Don't commit** the team or bundle change.
3. **Phone.** Connect the cable and unlock the phone. Tap **Trust This Computer**.
4. **Developer Mode.** Go to **Settings › Privacy & Security › Developer Mode** (it appears after step 3 and one Xcode run attempt). Turn it on; the phone restarts. Confirm.
5. **Run.** In Xcode, select the iPhone as the destination and press **Run**. With a free team the first launch is refused: go to **Settings › General › VPN & Device Management**, trust your developer certificate, and run again.
6. **Camera permission.** The app asks the first time you press Start. It asks only for the camera; the app never requests microphone access.

Command-line alternative after step 2: `xcrun devicectl list devices` shows the phone. `xcodebuild -project NammaCapture.xcodeproj -scheme NammaCapture -destination 'platform=iOS,name=<phone name>' -allowProvisioningUpdates build` builds it. Xcode's Run button is simpler.

## 2. The diagnostic app

**Since M3-A** the app opens on the production capture setup screen. Reach these experiments with **M2 device diagnostics** at the bottom of that screen, and go back with **‹ Capture**. The experiments, exports and analyser are unchanged.

![simulator](../docs/milestones/M2-screens/simulator-diagnostics.jpg)

The image is a **Simulator** screenshot of the unsupported-device path, not a device. Cards:

- **Device:** model id, iOS version, capability badges (world tracking, scene depth, smoothed depth, mesh, image tracking, camera control, LiDAR capture), whether the approved 1920×1440 format exists, every video format, and free storage.
- **Session:** state, format, RGB and depth sizes, frame rate, frames and gaps, dropped samples and queue depth, duration, tracking, thermal, memory, mesh anchors, marker observations and the last marker check, camera lock, and video frames.
- **Experiment:** picker (*Streams & conventions*, *10-minute sustained*, *Marker & 50 m loop*, *Raw video*), the **measured marker width (mm)** field, the *Show mesh* toggle, **Start / Stop & export**, and **Export** (share sheet).

Every run writes one folder, `Documents/diagnostics/<UTC stamp>-<experiment>/`:

| File | Content |
|---|---|
| `manifest.json` | `format: "namma-diagnostic-export"`. This is **not a capture bundle**: it never claims to be one, and `namma bundle-check` is not applicable. It lists every file with SHA-256, the device report and notes. |
| `capability.json`, `config.json` | Device capabilities and every video format, plus the configuration actually used: format, sceneDepth on, smoothed depth off, mesh, measured marker width and sampling. |
| `frames.jsonl` | **Every** ARFrame: seq, ARKit timestamp, column-major camera→world transform, that frame's intrinsics [fx, fy, cx, cy], RGB, depth and confidence sizes and availability, tracking state and reason, exposure. |
| `samples.jsonl`, `samples/NNNNNNN.jpg`, `.depth.f32`, `.conf.u8` | One sampled frame every 30 frames (60 in the sustained run), plus every 10th frame while a marker is tracked. Depth is raw little-endian float32 metres, row-major. Confidence is uint8 0/1/2. Every file is copied from the **same** ARFrame as its record. |
| `markers.jsonl`, `marker-checks.jsonl` | ARImageAnchor pose and size, and the corners predicted three ways: through NammaCore `CameraModel`, through ARKit `projectPoint`, and as detected by Vision. Also the CAP-P1/P2 colour/axis checks and the CAP-P3 depth-plane residuals. |
| `mesh.jsonl` | Mesh anchor add / update / remove: id, vertex and face counts, buffer format and stride, transform, and the first vertex in local and world coordinates. |
| `metrics.jsonl` | **Every 1 s**, including bad periods: frames, dropped samples, queue depth, processing latency, memory footprint, thermal state, battery, tracking, mesh counts. |
| `timing.json`, `tracking-transitions.json`, `discontinuities.json`, `summary.json` | Written on Stop. |
| `camera-control.json`, `camera-control-60s.json` | Sustained run only. Exposure, focus and white balance before the lock request, read back after it, and again 60 s later. |
| `video.mov`, `video-stats.json` | Raw-video run only. |

### Getting the export onto the Mac

Store exports in `data/m2/<folder>/`. `data/` is git-ignored: **never commit exports**. They contain photos of real places and device details.

- **Finder:** select the iPhone in the sidebar, open **Files**, then **Namma Capture**, and drag `diagnostics/<folder>` to `data/m2/`.
- **Share sheet:** tap **Export** in the app and AirDrop the zip to the Mac. Unzip it into `data/m2/`.
- **Command line:** `xcrun devicectl device copy from --device <device id from 'xcrun devicectl list devices'> --domain-type appDataContainer --domain-identifier space.namma.NammaCaptureDiagnostics --source Documents/diagnostics --destination data/m2/`

### Analysing

```bash
python3 scripts/dev/m2_analyze.py data/m2/<folder> --json data/m2/<folder>-analysis.json
```

The script prints timing, streams, resources, camera control, reprojection, CAP-P1/P2/P3 evidence, loop drift against observation noise, tracking events, the mesh local→world check and the ffprobe video check. Missing data is reported as "absent", never filled in. `--selftest` checks the analyser on synthetic data only.

## 3. The marker

- **Print** `markers/namma-marker-A-150mm.pdf` at 100 % (disable "fit to page"). The black square should measure 150 mm.
- **Measure** the outer black border edge-to-edge with a ruler, in both directions, to ±0.5 mm. Use the 100 mm scale bar to check the printer's scaling.
- **Enter** the measured width in the app's *Marker width (measured, mm)* field before every marker experiment. ARKit is given this value, not the nominal 150 mm, and `config.json` records whether a measured value was entered.
- **Mount** it flat on a wall at chest height, in good, even light, with no glare.
- The print has a **red triangle in its top-left corner only**. This is what lets the app check corner order (CAP-P1) automatically.

## 4. Experiment procedures

### E1: Streams and conventions (M2.2, M2.3; CAP-P1, P2, P3). About 5 minutes.

1. Pick *Streams & conventions*, enter the marker width, and press **Start**.
2. Walk slowly for 30 s so the mesh builds.
3. Point at the marker from about 1 m: straight on, then from 30–45° left, right, above and below. Then from 0.5 m and 2 m. Hold each view for about 3 s. Include views where the marker is **near the image edges**, not only the centre.
4. Tilt the phone so the marker appears rotated in the image (about 30°, then 90°).
5. Press **Stop & export**.

Evidence:

- **Approved format:** `config.json` shows `1920x1440@<fps>`, and `frames.jsonl` image size is 1920×1440. If the format is missing, the app records the available formats and does **not** substitute another one silently.
- **Simultaneous streams:** RGB, depth 256×192 (expected, not assumed), confidence of the same size, and mesh events, all present in the same session.
- **Synchronisation:** timestamps strictly increasing; gaps measured. Each sample's files and record come from one ARFrame.
- **CAP-P1:** `redAtContractTL` true on nearly all checks, and `redAtAnotherCorner` 0.
- **CAP-P2:** `normalFacesCamera` true (+y comes out of the print). `plusXIsImageRight` true when the phone is held upright to the print. Also check one sample JPG with the projected corners, as a diagram.
- **CAP-P3:**
  - `arkitProjectPointVsCameraModel` errors ≈ 0 px (pixel origin and K convention).
  - Detected vs predicted corner errors small, with **no systematic signed offset**. An offset of about 0.5 px suggests an origin error; a growing radial pattern suggests a K-scaling error.
  - Depth-plane residual median of a few millimetres up to about 1 cm at 1 m (depth-K scaling 1920×1440 → 256×192).

### E2: 10-minute sustained capture (M2.4). About 12 minutes.

1. Charge to 80 % or more. Remove the phone case if it has one, and note the room temperature.
2. Pick *10-minute sustained* and press **Start**. After about 3 s the app locks exposure, focus and white balance and reads them back.
3. Walk slowly through representative indoor space for the whole run. The run **stops itself at 600 s**.
4. If the phone overheats, tracking fails or the app stops, export anyway. **Report the failure as it happened.** Never report a shorter run as a 10-minute pass.

Evidence:

- `timing.json`: frames, average / median / p5 FPS, interval distribution, gaps.
- `metrics.jsonl`: thermal transitions, memory start / max / last and growth, battery first and last, queue depth, latency, dropped samples.
- `camera-control*.json`: whether locking was honoured, and whether it still held at 60 s.

### E3: Marker and 50 m loop, plus tracking interruption (M2.5). About 10 minutes.

1. **Measure the route** before starting: an indoor loop of about 50 m that returns to the marker. Use a measuring wheel or tape, or sum measured segment lengths. Record the method.
2. Pick *Marker & 50 m loop*, enter the marker width, and press **Start**.
3. Look at the marker for about 5 s from about 1 m (the start cluster).
4. Walk the loop at normal pace and keep the camera forward. If you place more markers along the route, look at each for about 3 s.
5. Return and look at the start marker again for about 5 s, from about the same spot (the return cluster).
6. **Tracking interruption,** where it is safe: cover the camera with your palm for about 3 s, then uncover it, and look at the marker again. Separately, do a fast shake of about 1 s.
7. Press **Stop & export**.

Evidence (analyser `drift`, `tracking`, `markers`):

- Translation drift in metres and rotation drift in degrees between the first and last marker clusters. Compare this against each cluster's `noiseP95M`; drift counts only where it clearly exceeds the noise.
- Tracking transitions (`normal` → `limited(reason)` → `normal`) and interruptions.
- Discontinuities: tracking recovered, and pose jumps over 0.10 m. These are the two M3 segment-split triggers.
- Device-level drift is not the same as the pipeline's registration and bundle-adjustment thresholds. Report it as evidence only.

### E4: Raw video (M2.6). About 2 minutes.

1. Pick *Raw video* and press **Start**. Walk slowly for 60 s, then press **Stop & export**.
2. Check with the analyser's `video` section, or directly:

   ```bash
   ffprobe -v error -show_entries stream=codec_name,width,height,nb_frames,duration:stream_side_data -of json data/m2/<folder>/video.mov
   ```

Expect:

- Codec `hevc`.
- 1920×1440, landscape-native, the sensor orientation the bundle contract uses.
- Strictly increasing PTS, taken from ARFrame timestamps.
- Duration ≈ recorded time.
- The file plays in QuickTime.
- Session FPS and thermal close to the E1 values (compare `timing.json`).

App-recorded video is **not** assumed to satisfy the competition's raw-video requirement until the organisers confirm it. Keep the independent phone-camera backup recording that the architecture recommends.

### E5: Physical mobile Safari (M2.7). About 15 minutes per phone.

1. On the Mac (same Wi-Fi as the phone):

   ```bash
   cd viewer && npm run build && npx vite preview --host --port 4179
   ```

   Note the `Network:` URL it prints.

2. On the phone, open `http://<Network address>:4179/?scene=<your venue>&debug`, then `?scene=demo&debug`. Record the phone's model and iOS version (**Settings › General › About**).
3. Use the top-left debug line: `NN fps · med NN · p5 NN (frames) · N gaussians · load N.N s`.
   - **med/p5** are the median and 5th-percentile FPS since load. They are computed from frame times; idle render-on-demand gaps are excluded.
   - **load** is the time from navigation start until the scene is ready.
   - Reload the page before each measurement, then **move continuously for 60 s** (joystick plus drag). Then read the line and take a screenshot (side + volume up).
4. Optional details: connect the phone to the Mac and enable **Settings › Safari › Advanced › Web Inspector**. In Mac Safari, open **Develop ›** (your phone) **›** (the page) and run `namma.frameStats.summary()` (full frame-time histogram), `namma.frameStats.reset()` and `namma.loadMs`.
5. Interaction checklist (your venue):
   - joystick, drag, tap-to-walk, collision at walls;
   - search (typing with the on-screen keyboard), select a result, fly-to;
   - POI card, room selection;
   - **Go here** → route ribbon, HUD and minimap route → **Walk me there** → arrival → **End route**;
   - switch to demo; check the safe areas (notch and home bar).
   - Optionally record the screen (Control Centre › Screen Recording) for one search-to-arrival run.
6. **Target:** median ≥ 30 FPS on the **oldest** phone with the mobile splat. If it's lower, don't change assets, renderer or settings. Note the scene, the FPS and the view, and report.

Store screenshots in `data/m2/safari/` first. Copy only the few needed for the report into `docs/milestones/M2-screens/`, cropped to remove anything private.

## 5. Troubleshooting

| Symptom | Fix |
|---|---|
| "No account for team" / signing errors | Add the Apple ID (§1 step 1) and pick the Team on the target. |
| "Developer Mode disabled" | §1 step 4. |
| App icon greyed out / "Untrusted Developer" | **Settings › General › VPN & Device Management › Trust**. |
| Device card shows LiDAR capture ✗ | This phone has no LiDAR; E1–E4 need a Pro model. E5 still works. |
| "1920×1440 format not available" | Report the format list from `capability.json`. Do not pick another format. |
| Marker never detected | Check the measured width, the light and glare, and the print scaling. Hold it 0.5–1.5 m away. |
| `TL not red ✗` repeatedly | Escalate to the orchestrator: a possible CAP-P1 mismatch. Don't change the contract. |
| Thermal "serious" | Stop and let the phone cool (architecture QA gate). Report it. |
| Safari page reloads by itself | Likely memory pressure. Record which scene and when, and report it. |
| Phone can't reach the preview URL | Use the same Wi-Fi, allow the incoming connection in the macOS firewall prompt, and use the `Network:` address, not `localhost`. |

## 6. Results

None of these were executed. The software is built and tested; the physical runs await the owner (§1).

| Experiment | Result | Reason / export |
|---|---|---|
| Device inventory | **BLOCKED** | No iPhone connected (`xcrun devicectl list devices`: "No devices found"). |
| Signing | **BLOCKED** | 0 code-signing identities on this Mac; no Apple ID in Xcode. |
| E1 approved format / simultaneous streams / sync | **BLOCKED** | No LiDAR device. |
| E1 CAP-P1 / CAP-P2 / CAP-P3 | **BLOCKED** | No LiDAR device. All three remain **provisional**. |
| E1 real-world reprojection | **BLOCKED** | No LiDAR device. |
| E2 camera control | **BLOCKED** | No LiDAR device. |
| E2 10-minute sustained, thermal, memory | **BLOCKED** | No LiDAR device. |
| E3 marker conventions, 50 m loop drift | **BLOCKED** | No LiDAR device; marker not yet printed or measured. |
| E3 tracking interruption | **BLOCKED** | No LiDAR device. |
| E4 raw video | **BLOCKED** | No LiDAR device. |
| E5 Safari performance (oldest phone) | **BLOCKED** | No physical iPhone available. |
| E5 Safari interactions | **BLOCKED** | No physical iPhone available. |
| App compiles (Simulator, device SDK) | **PASS** | `xcodebuild` BUILD SUCCEEDED for both. |
| Unit tests, macOS host and iOS Simulator | **PASS** | 33/33 on each. |
| Unsupported-device handling (Simulator) | **PASS** | Screenshot above: the simulator warning plus every capability ✗ and "not available". By code, Start is disabled when world tracking is unsupported; it was not tapped in the Simulator. |
| Analyser self-test (synthetic) | **PASS** | `m2_analyze.py --selftest`, 12/12. This checks the analyser only. |
