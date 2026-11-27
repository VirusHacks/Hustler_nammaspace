# Capture SOP v2: one phone, one continuous landscape video

Goal: anyone can film a space in about 90 seconds per room, with no 3D skills, and the pipeline turns it into a walkable 3D twin at the right real-world size.

You need: a phone, a tape measure (or laser measure), and the capture form [`docs/capture.template.json`](capture.template.json) (copy it as `capture.json`; a paper note is fine on site, type it in afterwards).

---

## The steps

### 1. Prepare the space (5 min)

1. Turn **all lights on**. Close blinds where direct sun hits the floor or walls.
2. **Mirrors and glass doors:** cover big mirrors with a sheet if you can. Write down every mirror or glass wall/door you can't cover (it goes in `notes`, and may need a blocker later; see "After processing").
3. **Plain walls** (big white walls, empty corridors): stick 4–6 printed A4 sheets with busy patterns at chest height. The software needs texture to track the camera.
4. Clear loose clutter from the **floor**. The floor becomes the walkable map.
5. Nobody walking around, no pets, no TV playing.
6. **Privacy:** put away family photos, documents and anything with names or faces. The model is published on the web.

### 2. Measure on site (5 min)

Write each value down as you go.

1. **Camera height.** Hold the phone exactly as you will while filming (chest height, screen facing you). Ask someone to measure from the floor to the phone's lens, in metres (usually 1.30–1.45 m). This is `cameraHeight`.
2. **Two or three tape measurements** (more is better, at least 2):
   - The main room's **length**: wall to wall, at about 1 m above the floor (above skirting boards and sockets), along a clear wall.
   - The same room's **width**, the other way.
   - One **door width**: the inside of the door frame, at handle height.
3. For each one write a short description someone else could find again, e.g. *"living room, wall to wall, along the window wall"*.

These numbers check (and, if needed, correct) the model's scale. Without them, the scale comes from the camera height alone.

### 3. Set up the phone (2 min)

Settings that matter on every phone: **landscape**, **4K or 1080p at 30 fps**, **exposure and focus locked**, **stabilisation off**, **HDR video off**, **one lens, no zoom**.

**iPhone (Camera app):**
1. Video → **4K 30 fps** (1080p 30 fps if storage is tight).
2. Use the **0.5× ultra-wide lens** if the phone has one, otherwise 1×. Never zoom or switch lenses while recording.
3. Settings → Camera → Record Video → **Enhanced Stabilization off**, **Action Mode off**, **HDR Video off**.
4. Long-press the screen on a mid-brightness wall until **AE/AF LOCK** appears.

**Android (settings names differ by brand):**
1. Camera → Video → resolution **UHD 4K** or **FHD 1080p**, **30 fps** (not 60, not "auto").
2. Use the **ultra-wide** lens if it looks sharp on your phone, otherwise the main 1× lens. Never zoom or switch lenses while recording.
3. Turn off **video stabilisation** ("Video stabilization", "Super steady", "Steady video") and **HDR video** ("HDR10+", "Video HDR").
4. Lock exposure and focus: on Samsung and most phones, **tap and hold** a mid-brightness wall until "AE/AF lock" shows; on Pixel, tap the wall and use the lock icon. If your camera app can't lock them, use the free **Open Camera** app (it has exposure and focus lock).

### 4. Film one continuous video (about 90 s per room)

Hold the phone in **landscape** the whole time. Move at **half walking speed**. Turn slowly: a full 360° should take at least 6 seconds.

For each room:
1. **Loop A, chest height, facing the middle of the room.** Walk along the walls all the way round. Once per room, tilt up about 45° and pan slowly along the ceiling line.
2. **Loop B, chest height, facing the walls.** Same loop, filming the walls and corners from about 1 m away. Prefer sideways and arc moves over walking straight forward.
3. **Loop C, phone above your head, tilted 30–45° down.** Covers the floor next to furniture and table tops. **Note the time on the recording timer when you raise the phone and when you lower it again** (or find the times afterwards by scrubbing the video). These are the `overheadSegments`.
4. **Walk to the next room through the doorway, slowly, still recording**, back at chest height. Pause about 2 s in the doorway, looking through it both ways.

Total: about 60–90 s per room, 3–6 min for a home. Don't stop recording between rooms.

### 5. Check on the spot (1 min)

1. Scrub the video: no motion-blur smears, no lens switches, no exposure jumps, landscape throughout.
2. Every doorway was walked through on camera.
3. If anything failed, re-shoot **the whole video**.

### 6. Hand off

1. Copy the video to the Mac as `data/<scene>/video.mov` (AirDrop, cable or Drive).
2. Fill in `data/<scene>/capture.json` from the template (all values from steps 2 and 4).
3. Check it: `uv run --project pipeline namma capture-check data/<scene>/capture.json`
4. Run: `./scripts/reconstruct.sh data/<scene>/video.mov <scene>` (it finds `capture.json` next to the video).

---

## On-site checklist

- [ ] Lights on, harsh sun blocked
- [ ] Mirrors covered, or listed in notes
- [ ] Texture sheets on plain walls
- [ ] Floor clear, nobody moving, privacy items away
- [ ] Camera height measured: …… m
- [ ] Tape measurement 1: …… m, where: ………………
- [ ] Tape measurement 2: …… m, where: ………………
- [ ] Tape measurement 3: …… m, where: ………………
- [ ] Phone: landscape, 4K/1080p 30 fps, stabilisation off, HDR off, one lens
- [ ] Exposure and focus locked
- [ ] Per room: Loop A (+ ceiling tilt), Loop B, Loop C, doorway
- [ ] Loop C times noted: room 1 …–… s, room 2 …–… s, room 3 …–… s
- [ ] Video scrubbed: sharp, no lens switch, no exposure jump
- [ ] Video + capture.json copied to `data/<scene>/`

---

## The capture.json file

One file per capture, next to the video. The pipeline checks it before doing any work and stops with a clear message if something is missing or implausible.

| Field | Required | Meaning |
|---|---|---|
| `version` | yes | Always `1` |
| `scene` | yes | Short name, e.g. `home`. The viewer URL becomes `?scene=home` |
| `date` | yes | `YYYY-MM-DD` |
| `device` | yes | Phone model and lens, e.g. `"iPhone 15, 0.5x"` |
| `orientation` | yes | `"landscape"` (portrait is accepted with a warning) |
| `cameraHeight` | yes | Step 2.1, metres (0.8–2.0) |
| `measurements` | yes, ≥ 2 | Step 2.2: `{ "id", "description", "metres" }` (0.3–30 m). After the first run, add `"at": [x, z]` and `"axis": "x"` or `"z"` to tell the pipeline where to measure in the model (see below) |
| `overheadSegments` | if Loop C was filmed | `[[start, end], …]` in seconds of video. These frames still build the model but are left out of the scale and eye-height maths |
| `video` | no | File name of the video |
| `blockers` | no | Walls the model missed (glass, mirrors): `{ "rect": [x0, z0, x1, z1] }` or `{ "line": [[x, z], [x, z]], "width": 0.1 }` in metres |
| `scaleCorrection` | no | `true` to rescale the model from the tape measurements (default `false`: check and report only) |
| `cleanMargin` | no | Metres of scene kept beyond the capture; default `"auto"` |
| `notes` | no | Mirrors, glass doors, lighting problems, anything unusual |

Environment variables still win over the file, for one-off runs: `CAM_HEIGHT`, `CLEAN_MARGIN`, `SCALE_CORRECT=1`.

## After processing: locating measurements and fixing missed walls

1. Open the scene with `?debug` (e.g. `http://localhost:5173/?scene=home&debug`). The top-left readout shows your position `x … z …` in metres.
2. **Measurements:** stand in the middle of the measured room (or in the doorway), read `x` and `z`, and add `"at": [x, z]` plus the direction of the measurement: `"axis": "x"` if the tape ran along the x direction (left–right on the minimap), `"z"` if it ran up–down. Then rerun from the check: `FROM=verify ./scripts/reconstruct.sh data/<scene>/video.mov <scene>`. The report shows real vs model length and the % error. Set `"scaleCorrection": true` and rerun the same command to rescale.
3. **Missed walls** (you can walk through glass or into a mirror): read the wall's two end points in the same way, add a `line` blocker, and rerun from the grid: `FROM=grid …`.

---

## Why each rule exists

| Rule | Failure it prevents |
|---|---|
| Landscape only | Portrait sees less of the room per frame, so neighbouring frames overlap less and fewer get registered (seen on the IKEA test clip) |
| AE/AF lock | Flickering colours and mismatched frames |
| One lens, no zoom | The software assumes one camera for the whole video |
| Stabilisation off | Electronic stabilisation crops and warps each frame differently, breaking that one-camera assumption |
| 0.5× ultra-wide | More overlap between frames in tight rooms |
| Texture sheets on plain walls | Featureless walls give nothing to match: holes or rooms split apart |
| Slow turns, sideways moves | Motion blur and pure forward motion lose frames (IKEA 46%, store 2% on first pass) |
| Ceiling tilt in Loop A | Ceilings and tall shelves otherwise come out as streaks and black voids |
| Walk through doorways | Rooms reconstructed as separate, disconnected models |
| **Loop C kept, but its times recorded** | It's the only pass that sees the floor beside furniture and the tops of tables, so without it the walkable map has holes. But the camera is above chest height then, and scale and eye height both assume chest height, so the pipeline must know which frames to leave out. It stays in the same video (a separate clip would not link up) |
| Measured `cameraHeight` | The software has no sense of real size; this gives metres without extra hardware |
| Tape measurements | Prove the scale is right (reported as % error) and fix it if the camera height was off |
| capture.json | Every capture carries its own settings and measurements, so a run can be repeated by anyone |
| No mirrors, glass or people | Fake rooms, see-through walls and floating ghosts |
