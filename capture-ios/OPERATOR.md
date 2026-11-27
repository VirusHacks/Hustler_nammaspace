# Namma Capture: operator guide

How to install the app, run the M2 device diagnostics, capture one zone and get the bundle onto the Mac. You don't need to read any code.

> **Status.** The app has been built and tested with synthetic data only. Your first real capture is also its first real test. Report anything odd (screenshots plus the bundle's `capture_log.csv`).

## 1. Install (once)

1. On the Mac, open **Xcode › Settings › Accounts › +** and sign in with your Apple ID. A free Personal Team works.
2. Open `capture-ios/NammaCapture.xcodeproj`. Select target **NammaCapture**, then **Signing & Capabilities**, and choose your **Team**. If Xcode reports the bundle ID as taken, change its last part locally and don't commit that change.
3. Connect the iPhone by cable and unlock it. Tap **Trust**. Turn on **Settings › Privacy & Security › Developer Mode**; the phone restarts.
4. In Xcode, pick the iPhone as the run destination and press **Run** (▶).
5. With a free team, the first launch is blocked. Go to **Settings › General › VPN & Device Management**, trust your certificate, and open **Namma Capture** again.

You need a **LiDAR iPhone** (Pro or Pro Max) on iOS 17 or later. The setup screen checks this itself.

## 2. Run the M2 device diagnostics first

On the setup screen, tap **M2 device diagnostics** at the bottom. Follow [SPIKES.md](SPIKES.md) §3–§4: experiments E1–E4, the measured marker, the 10-minute run and the 50 m loop. Tap **‹ Capture** to return. Diagnostics and capture never run at the same time.

## 3. Prepare a zone

1. **Print** the markers you need from `capture-ios/markers/` (`namma-marker-A-150mm.pdf` … `namma-marker-L-150mm.pdf`, 12 distinct designs) at 100 %. Use each id only once per venue. **Measure** each black border edge to edge with a ruler, in mm. Tape marker A flat at chest height where the zone starts; place further markers at seams and entrances (SOP).
2. In the app, fill in:
   - **Venue**: lowercase letters, digits and dashes, e.g. `main-building`.
   - **Zone**: `zone-1`, `zone-2`, …
   - Under **Reference markers**, switch on every marker you taped up (A is on by default) and enter each one's **measured width** in mm. The app uses your measurements, not 150 mm; a switched-on marker without a plausible width blocks Start.
3. Check the **Checklist**: LiDAR supported, camera permission, storage, venue/zone, marker measured. **Start capture** stays disabled until all are green.
4. Keep **Record raw video** on. Also film the zone with a second phone's Camera app as a backup; the competition's raw-video rule is not yet confirmed for app recordings.

## 4. Capture

1. Tap **Start capture**. Allow the camera when asked.
2. Hold still for a few seconds while the pill shows **Tracking**. The app settles exposure, then locks it; tap **(i)** to see "Camera lock".
3. Look at the **marker** for ~3 s ("Marker visible").
4. Walk the zone **slowly**, under 5 minutes, overlapping ≥ 3 m into neighbouring zones. Watch the warnings:

   | Warning | Do this |
   |---|---|
   | Tracking limited | Slow down; point at textured surfaces until it says Tracking |
   | Move more slowly | Walk slower (provisional 1 m/s limit) |
   | Insufficient depth / Low depth confidence | Get closer (under ~5 m); avoid glass, mirrors, black surfaces |
   | Marker not observed | Look at the marker |
   | Thermal rest required | The capture pauses. Let the phone cool, then Resume |
   | Storage low | Finish soon; free space before the next zone |

5. **Drop POI:** aim the centre reticle at a sign or object and tap **Drop POI**. Type a name (e.g. "Main whiteboard"), optionally a category, then tap **Save POI**. Capture continues while you type. If it says depth is unreliable, move closer or aim at a matte part.
6. **Pause / Resume** whenever you need to. After a phone call or switching apps the capture stays paused; point at an area you already captured, then tap **Resume**.
7. Before finishing, look at the marker again.
8. Tap **Finish**. If a quality gate failed (e.g. no marker seen), the **Finish zone** sheet lists it. Either tap **Keep capturing** and fix it, or type a reason and tap **Override**. Overrides are written to the bundle log; they don't hide the failure.

## 5. Review and export

1. **Finalising bundle…** takes a few seconds to a minute.
2. **Bundle ready** means the bundle passed the same validation as the Mac's `namma bundle-check`. "Bundle not created" or "cancelled" means the data was kept as an *incomplete capture*. It is not a bundle; delete it from the setup screen when you no longer need it.
3. Tap **Continue to export**, then **Prepare .zip for sharing**, then **Share bundle (.zip)**. **AirDrop** it to the Mac.
4. On the Mac, unzip into `data/<venue>/zone-<n>/` and check it:

   ```bash
   cd pipeline && uv run namma bundle-check ../data/<venue>/zone-<n>
   ```

5. Tap **Start another zone**; the zone number goes up by one.

You can also reach the bundle folders in **Files › On My iPhone › Namma Capture › captures**, or in Finder when the phone is connected.

## 6. What a bundle contains

| File | Content |
|---|---|
| `keyframes/kf_NNNN.jpg` | Sharp keyframes, native landscape |
| `depth/kf_NNNN.f32`, `.conf` | LiDAR depth (metres) and confidence of the same frame |
| `frames.jsonl` | Pose, intrinsics, time, tracking and segment for every keyframe |
| `markers.jsonl` | Marker observations (at keyframes) |
| `pois.jsonl` | Your POIs, tied to their keyframe |
| `mesh.ply` | ARKit mesh (hints only) |
| `worldmap.arworldmap` | ARKit world map, for AR later |
| `video.mov` | Raw HEVC video; its time = ARKit time − t0 (`video_start` in the log) |
| `capture_log.csv` | Every event: settings, segments, camera lock read-back, warnings, gates, overrides |
| `manifest.json` | Counts, sizes and SHA-256 of every file; anything missing is listed under `omitted` with the reason |

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| "LiDAR capture supported" is red | This phone has no LiDAR, or the 1920×1440 format is missing. The message lists the formats; report it. |
| Camera permission denied | Settings › Privacy & Security › Camera › Namma Capture |
| Start stays disabled | Fix every red checklist item; the marker width must be within 50 % of 150 mm |
| "Keyframes dropped" | The phone can't keep up; walk slower. Report the count from the review screen |
| Bundle not created | Note the message; the data is kept as an incomplete capture. Send `capture_log.csv` from Files |
