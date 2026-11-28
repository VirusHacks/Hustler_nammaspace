# M5-A: static distribution, scene library and AR handoff (hardware-independent)

**Status: M5-A COMPLETE (software and available automated verification); full M5 NOT complete. Awaiting orchestrator review.** Date: 30 Nov 2026.

**Scope.** This milestone adds:

- versioned static scene distribution: the index, immutable packages, release and rollback, validation;
- the viewer's version resolution, integrity checks, footer, version picker and "Navigate in AR" link;
- static hosting configuration, a local hosting server and a release check;
- the native scene package library (download, import, verify, install, offline);
- the Capture · Scenes · Navigate app structure and deep-link resolution.

**Not in scope, and not claimed:**

- **Nothing was deployed.** No account, credentials or push.
- **No real package exists.** All package evidence uses labelled synthetic development packages:
  - the genuine M4-A Brush/gate-overridden `synthetic-room` v1, plus a labelled test repackaging as v2;
  - test packages built inside the tests;
  - one committed synthetic fixture made by the real packager.
- **No physical Safari or iPhone run.** That is M5-B.
- **No AR navigation.** That is M8.
- M2-B, M3-B and M4-B remain mandatory.

**Classifications.** PASS · FAIL · BLOCKED · NOT RUN · DEFERRED. **(S)** marks evidence from synthetic or development packages; **(Sim)** marks the iOS Simulator.

## 1. Baseline: PASS

| Check | Result |
|---|---|
| Python | 452 |
| JavaScript | 394 |
| Swift | 79 |
| Browser smoke | 54/54 |
| Analyser | 12/12 |
| Typecheck, build (`index-ywmxa8nP.js`) | PASS |
| Old repository vs the M4-A after-snapshot | identical (1078 files) |

## 2. M4-A decisions: recorded

The ruling is recorded as **D-M4A-R** in [M0-CONTRACTS.md](../decisions/M0-CONTRACTS.md).

**Flagged instead of ratified,** because the ruling does not mention them:

- M4A-2: QA thresholds;
- M4A-5: `align_arkit`;
- M4A-7: height field written to the work folder only;
- M4A-9: POI placement and the reachability gate;
- M4A-10: rooms;
- M4A-11: the specific gate band and divergence rule;
- M4A-12: packaging rules;
- M4A-13: report-only tape check;
- M4A-14: Open3D.

**One ambiguity:** "binary packaging approved" could mean M4A-12 (versioned package + zip) or binary PLY (already M3A-2).

**How the ruling is applied:**

| Ruling | Implementation |
|---|---|
| Reference segments | Reported as coverage; partial captures are labelled. |
| Gate-overridden packages | Can never be production. |
| Grid pinning | Per lineage only. |

## 3. Implemented modules

| Module | Status | What it does |
|---|---|---|
| `shared/schemas/scene-index.schema.json`, `shared/fixtures/contracts/scene-index.json` (17 contract cases, 4 production views, 13 resolutions) | new | One index contract for Python, JS and Swift, with shared problem codes. |
| `shared/fixtures/contracts/deep-links.json` (7 build, 21 parse cases) | new | Deep-link format and identifier rules for the viewer and the app. |
| `shared/fixtures/packages/` (`generate.py`, `tiny-room/v1`, `scene-tiny-room-v1.zip`) | new | SYNTHETIC package made by the real packager (deterministic); the app's ZIP reader is tested on it. |
| `pipeline/namma/release.py` | new | `namma release publish` / `rollback` / `validate [--dist]` / `status`. Labels, channels, production refusals, partial acknowledgement, lineage checks, atomic locked index writes, built-site checks. |
| `pipeline/namma/package.py` | extended | Venue-id check, `lineage` in build.json, `--new-lineage`, `provenance.coverage`. **Fixed:** `--verify` no longer demands `--scene-dir/--venue` (the documented command failed before). |
| `scripts/reconstruct.sh` | extended | `NEW_LINEAGE=1` (pinning off, new lineage). |
| `viewer/src/core/scene-index.js` | new | Pure: contract checks, production view, `resolveScene`. |
| `viewer/src/core/scene-config.js` | extended | `openScene({scene, v})`, `SceneLoadError` (codes, links, retry), `chooseSplatUrl`, no-cache index fetch. `parseSceneIndex` now validates fully; the old messages are kept. |
| `viewer/src/ui/build-info.js` | new | Footer (scene · version · content hash, labels) and scene/version picker. |
| `viewer/src/ui/ar-handoff.js` | new | Deep-link builder and parser; iOS + versioned scenes only; missing AR data stated. |
| `viewer/src/core/main.js`, `ui/hud.js`, `ui/info-card.js`, `core/spatial.js`, `index.html`, `styles/navigation.css` | extended | Loading stages and bytes, actionable errors with retry, footer, AR link on place cards. |
| `viewer/build/scene-packages.js`, `vite.config.js` | new / extended | Dev: serves versioned packages read-only. Build: production/development view; copies and re-verifies packages (sha256, sizes, content hash, budgets, unlisted files); writes the deployed index. |
| `vercel.json`, `.vercelignore` | extended | Cache and MIME rules (D-M5A-10); zips not uploaded. |
| `scripts/dev/static-serve.mjs`, `scripts/dev/hosting-check.mjs`, `scripts/release-check.sh` | new | Local static hosting with vercel.json headers (also the hotspot server), HTTP integration check, one-command release validation. |
| `scripts/dev/viewer-smoke.mjs` | extended | New `m5` mode (26 checks); `prod` and `editor` modes unchanged. |
| `capture-ios/NammaCapture/Library/` (SwiftPM target `NammaLibrary`) | new | `SceneIndex.swift`, `ScenePackages.swift` (verifier, POI-3 merge, store, downloader), `ZipArchive.swift`, `DeepLinks.swift` (parser + `DestinationResolver`), `SceneLibrary.swift` (model). Foundation, CryptoKit and Compression only; **no new dependency**. |
| `UI/Screens/LibraryScreen.swift`, `UI/Screens/NavigateScreen.swift` | new | Scenes and Navigate tabs. |
| `App/NammaCaptureApp.swift`, `App/AppModel.swift`, `Info.plist`, `project.pbxproj` | extended | TabView (Capture · Scenes · Navigate); full-screen capture and diagnostics unchanged; `.onOpenURL`; URL scheme; ATS local networking; DEBUG Simulator hooks. |
| `docs/DEPLOY.md` | new | Publish, validate, deploy (owner approval), roll back, hotspot. |

## 4. Static scene distribution: PASS (S)

**Index.** There is one index: `viewer/public/scenes/index.json`, served at `/scenes/index.json` (D-M5A-1).

- Legacy entries are unchanged. `demo` gained `"synthetic": true`.
- Versioned entries hold `active` + `versions[]` + `history[]`.
- The committed index has no versioned entries: there is no real package to publish.

**Publish.**

- verify_package (checksums, unlisted files, content hash);
- identity (venue and version);
- required files; production also needs the mobile splat, grid, POIs and report.md;
- budgets re-checked from build.json (each file < 100 MB, mobile splat ≤ 15 MB);
- labels from provenance;
- production refusals; lineage grid equality.

Then an atomic write (temporary file + `os.replace`) under an exclusive lock file. A refused publish leaves the index byte-identical (tested).

**Scratch run on the genuine M4-A synthetic package**, using a copy of the index (not the committed file):

```
publish synthetic-room v1 (production)   -> refused: synthetic, gate-failed, gate-overridden (exit 1, index unchanged)
publish synthetic-room v1 --channel development -> development [synthetic, gate-failed, gate-overridden, coverage-unknown], 4ac93cc93bc8
publish synthetic-room v2 --channel development -> development [...], d79911165d43   (v2 = labelled test repackaging: one POI label changed)
validate (production)  -> OK; "not deployed in production: synthetic-room"
rollback --venue synthetic-room --reason "rollback evidence" -> active v1 (packages unchanged); later rolled forward to v2
```

`coverage-unknown` is correct here. This package predates coverage records and is in fact partial (`kf_0004` limited, `kf_0005` in segment 1), and it is never treated as complete.

**Rollback evidence (pytest).**

- Over v1–v3: bytes **and mtimes** of every package file are identical before and after two rollbacks.
- History records from/to/reason.
- Rolling back to an unlisted version is refused.
- Rolling back onto a tampered package is refused, with the index unchanged.

**Corruption and gates (pytest).** Each case below is refused at release:

- a changed file;
- a missing required file;
- an unlisted extra file;
- a file over 100 MB or a mobile splat over 15 MB;
- failed, overridden or unknown gates;
- missing provenance (treated as synthetic);
- partial or unknown coverage without `--accept-partial`;
- a venue that is not a slug;
- a collision with a legacy folder.

**Lineage (pytest).**

- v2 joins `campus/L1` with `parent: 1` and `gridPinned: true`.
- A changed grid origin is refused with "--new-lineage".
- `--new-lineage` starts `campus/L2`, and the next version pins to it.
- Release validation catches a mislabelled lineage.

## 5. Web viewer: PASS (S, headless Chromium/Brave 158)

The M5 smoke ran against a **development build served under the `/namma/` sub-path** by `static-serve.mjs`: **26/26 PASS**.

| Area | Checks |
|---|---|
| Loading | Bare URL opens the legacy default, footer "unversioned" + Synthetic + Development build. `?scene=` opens the active v2; footer shows `v2 · d79911165d43` with Development, Synthetic, gate labels. |
| Assets | Desktop fetches `v2/splat.spz`. All package requests stay under `/namma/`. |
| Navigation | Search + fly-to card (no AR link on desktop); Go here plans an A* route with ribbon; walk-me-there arrives. |
| Versions | `?v=1` pins v1 ("not active", Older version) and shows v1's own POI label. The picker lists all versions and switches by page load. Refresh keeps the version. No console errors. |
| Failures | Unknown version → published versions; malformed `v` refused; unknown scene → scene list. A build.json with the wrong hash → `hash-mismatch` + retry. A missing build.json → `package-incomplete` + retry + other versions. A splat download failure → `splat-failed` + retry. |
| Phone | Emulated iPhone fetches `v2/splat-mobile.spz`. The POI card offers `nammacapture://navigate?scene=synthetic-room&poi=main-whiteboard&v=2&hash=d799…` and says the version has no AR data. No horizontal overflow; footer below the search box. Legacy `r1-sample` on iPhone: no AR link. |

**Existing behaviour:**

- **Production smoke: 54/54** on the final bundle `index-D82mks8c.js`: demo, r1-sample, M1 navigation, mobile, no editor in production.
- **Editor smoke: 4/4.** The demo editor files it modifies were backed up and restored byte-identical.

**Unit tests:**

- every shared index, view and resolution case;
- `openScene`: active and pinned versions, relative URLs only, legacy and local-only scenes, unknown version, scene or not-versioned, index down, hash mismatch, tampered scene.json, missing build.json;
- desktop/mobile splat choice; footer and picker;
- build plugin: deploy plan, tampering, extra files, 15 MB mobile budget, content-hash rule identical to Python's;
- deep-link fixture (build, parse, round trip); handoff availability (iPhone, iPadOS, desktop, Android, legacy); place-card markup.

Screenshots:

- [web-m5-version-picker.jpg](M5-A-screens/web-m5-version-picker.jpg)
- [web-m5-mobile-ar-card.jpg](M5-A-screens/web-m5-mobile-ar-card.jpg)

**Found and fixed during the M5 smoke:**

- On phones the footer overlapped the search box. It now sits as one line below it, with all labels in the picker.
- An unknown scene without `?v=` reported a generic error. It now reports `unknown-scene` with the scene list.

**Rendering, collision and navigation algorithms are unchanged.**

## 6. Static hosting: PASS locally; Vercel NOT RUN

| Run | Result |
|---|---|
| `./scripts/release-check.sh` on the committed index (production) | **OK**: index valid → build → `release validate --dist` OK → hosting check **35/35** at `/` and `/namma/` |
| Production build from the scratch index (synthetic-room is development only) | hosting check **39/39**; `synthetic-room/v1/` and `v2/` are **404**; `release validate --dist` OK |
| Development build from the scratch index | hosting check **47/47**: every file of both packages served byte-exact, immutable and correctly typed |
| `release validate` (production) against the **development** dist | **fails as intended**: development packages deployed, index differs |

**What the hosting check covers:**

- `index.html`: `no-cache` and relative asset paths;
- direct URL and refresh for `?scene=demo`, `?scene=<venue>&v=<N>` and `index.html?…#@…`;
- `/namma` → 308 to `/namma/`;
- `assets/*`: immutable, `text/javascript` / `text/css`, no editor endpoint string;
- `scenes/index.json`: `no-cache`, `application/json`;
- legacy `scene.json`: 1 h;
- `.spz`: `application/octet-stream`; `.md`: `text/markdown`;
- POST to `/__namma/editor/save` → 405; `/__namma/editor/files` → 404; path traversal → 404.

The dev server serves versioned packages read-only. An unknown version or a traversal attempt gets Vite's HTML fallback, never file contents.

**Vercel itself: NOT RUN** (no deployment allowed). The `source` patterns use path-to-regexp groups with a negative lookahead (the form Vercel documents). Precedence between overlapping rules is avoided by making the cache rules non-overlapping. Both points are verified only by the local server, which implements the same subset.

## 7. Native scene package library: PASS (host + Sim)

**Swift: 121 tests** (79 + 42 new), passing on the macOS host **and** the iOS Simulator (iPhone 17 Pro, iOS 26.3.1). Three repeated host runs were stable.

| Area | Tests |
|---|---|
| Shared fixtures | All 17 index cases + views + resolutions; all 21 deep-link parse cases + build round trip; all 12 POI-3 merge scenarios (the Swift merge matches the viewer and the pipeline). |
| ZIP safety | Stored + deflate extract byte-exact. Refused: 9 traversal and odd-name variants, symlink and FIFO entries, case-insensitive duplicates, a file used as a folder, encryption, method 12, ZIP64, entry/total/count limits. A zip bomb (inflates past its declared size), a bad CRC or a local/central name mismatch stop extraction and leave nothing behind. Not-a-zip is refused. **The real packager's zip imports and verifies, and its POIs merge** (`old-sign` deleted, `exit-door` added). |
| Store | Install moves (not copies). Listing, verify, delete. Corrupt, missing, extra, wrong-identity and symlinked packages refused with nothing installed. **An installed valid version is never replaced** (identical → no-op; different content → conflict, original intact); only a damaged one is. Mobile-splat budget. A wrapped zip folder is accepted; a tampered zip installs nothing and leaves staging empty. Recovery discards interrupted installs and week-old partials and keeps recent partials. |
| Downloads (URLProtocol host) | Progress reaches the total. Two transient 503s are retried (3 requests). A 404 is not retried and installs nothing. A server file not matching build.json fails after 3 tries. A build.json differing from the index is refused. **Cancel mid-transfer keeps finished files; resume does not re-request them.** The index is fetched, validated and cached; an invalid index is refused. Viewer URL rules. |
| Resolution | Exact installed version ready offline. Missing → download with size. Installed different content → `contentMismatch` (never a silent substitute). Another installed version is never used. Unpublished version, unknown scene, unknown POI, legacy scene. No-version links: fresh active version, or an explicit choice offline. A cached index offers a download but never says "unpublished". |
| Model | Pending destination survives an app restart; a malformed link replaces nothing. Link → missing → download → ready, then still ready offline after relaunch. A failed download leaves the installed version intact and reports why. |

## 8. Native UI and deep links: PASS (Sim)

All screenshots below are **real Simulator screenshots** of the Debug build. The app downloaded from `static-serve.mjs` on the Mac over HTTP: the development site, and for the failure case a copy with one file removed.

| # | Screenshot | Shows |
|---|---|---|
| 01 | [scenes-online](M5-A-screens/01-scenes-online-simulator-real.jpg) | Scenes tab, online list, labels, download size, Explore in Safari. |
| 02 | [system-open-prompt](M5-A-screens/02-system-open-prompt-simulator-real.jpg) | iOS "Open in Namma Capture?" for `simctl openurl`: the URL scheme is registered. |
| 03 | [link-needs-package](M5-A-screens/03-link-needs-package-simulator-real.jpg) | Link delivered by iOS → "Scene package needed", Download (344 KB), Import. |
| 04 | [downloading](M5-A-screens/04-downloading-simulator-real.jpg) | After an app restart: destination kept, download in progress with Cancel. |
| 05 | [destination-ready](M5-A-screens/05-destination-ready-simulator-real.jpg) | Installed and verified; exact version from the link; labels; "No AR data"; **AR navigation: not available (M8)**. |
| 06–07 | [offline-navigate](M5-A-screens/06-offline-navigate-ready-simulator-real.jpg), [offline-scenes](M5-A-screens/07-offline-scenes-simulator-real.jpg) | Server stopped: the destination is still ready; Scenes shows the cached list, labelled offline. |
| 08–11 | [link errors](M5-A-screens/08-11-link-errors-simulator-real.jpg) | Wrong content hash → "Different content"; unknown POI; unpublished v9 → "Use the active v2 instead"; malformed link → error, previous destination kept. |
| 12–13 | [import ok](M5-A-screens/12-import-ok-simulator-real.jpg), [import refused](M5-A-screens/13-import-refused-simulator-real.jpg) | The real packager's zip imported; a `../escape.txt` zip refused. Nothing was installed and no `escape.txt` exists anywhere in the container. |
| 14 | [download failed](M5-A-screens/14-download-failed-simulator-real.jpg) | `HTTP 404 for report.md`: Retry/Import offered; installed v2 untouched; partial download kept. |
| 15–16 | [capture tab](M5-A-screens/15-capture-tab-simulator-real.jpg), [diagnostics](M5-A-screens/16-diagnostics-simulator-real.jpg) | M3-A capture setup unchanged (Navigate badged); M2 diagnostics unchanged. |

**How links were delivered:**

- `xcrun simctl openurl` always shows the iOS confirmation (02).
- macOS UI scripting needs an Accessibility grant that is not available here (the attempt hung and was stopped).
- So links were delivered with the DEBUG hook `-NammaSelfOpenURL`: the app calls `UIApplication.open`, iOS routes the link back as a `UIOpenURLAction`, and `.onOpenURL` handles it. The simulator log shows SpringBoard sending and NammaCapture receiving `UIOpenURLAction`.
- **Not exercised:** the first launch triggered *only* by an external link. Every hook-driven link arrived while the app was launching or running. **Persistence across a full restart is shown** (03 → 04: the app was terminated and relaunched with the destination kept).
- The true external cold-launch tap goes to M5-B.

**Builds:**

- Simulator build: **PASS**, 0 warnings in app and library sources.
- Unsigned device build (`CODE_SIGNING_ALLOWED=NO`): **PASS**.

During capture, the live screen and diagnostics stay full screen without the tab bar. A link arriving then is kept, and the Navigate tab is badged.

## 9. Test totals and regressions: PASS

| Suite | Baseline | After M5-A |
|---|---|---|
| Python (pytest) | 452 | **490** (+38 release) |
| JavaScript (Vitest) | 394 | **464** (+37 distribution, +33 handoff) |
| Swift (host and iOS Simulator) | 79 | **121** (+42 library) |
| Browser smoke (production) | 54 | **54/54** |
| Browser smoke `m5` (development build, `/namma/`) | — | **26/26** |
| Editor smoke | 4 | **4/4** |
| Analyser | 12 | **12/12** |
| Typecheck / build | PASS | PASS (`index-D82mks8c.js`) |
| Simulator / unsigned device builds | PASS | PASS |
| `m3a_e2e.sh` | OK | OK |
| `release-check.sh` / hosting checks | — | OK / 35, 39, 47 all passing |

**No existing test, fixture or assertion was changed or weakened.**

- Existing files touched only by additions: the viewer index (`synthetic: true` on demo) and `viewer-smoke.mjs` (new mode, an optional Fetch hook defaulting to the old 404 behaviour, a more detailed error line).
- `scene-index.test.js` and `contracts.test.js` pass unchanged.
- **Test fixes, all in my own new tests:** pois.json written without sorted keys (identical packages differed), a stub path prefix, a race-prone cancel test (now a delayed response), a smoke check that read `window.namma` without `?debug`, a walk check run after the destination was already reached, and port 4190 (blocked by browsers' Fetch standard).

## 10. Old repository and independence

**Old repository: PASS.** The after-snapshot equals the before-snapshot and the M4-A one: 1078 files, HEAD `b1c12e7…`, status and refs unchanged.

**New repository:**

- 0 commits, 0 remotes;
- no symlinks outside git-ignored build folders;
- no old-repository paths in code.

**Isolation copy: PASS.** A copy without `node_modules`, `.venv`, `.build`, `dist`, `.git`, `tools` or `work` was installed from the lock files (`uv sync --frozen`, `npm ci`):

| Check | Result |
|---|---|
| Python | 490 |
| Vitest | 464 |
| Typecheck | clean |
| Bundle | `index-D82mks8c.js` (identical) |
| Swift | 121 |
| `release-check.sh` | OK (hosting 35/35) |

## 11. Remaining blockers and open points

1. **M5-B (physical):** a hosted scene, desktop and iPhone Safari, iPhone package install and the deep-link tap. Procedure: §12.
2. **No production package exists** (needs M2-B → M4-B). A production release of a real venue has therefore not been exercised beyond tests.
3. **D-M5A-1…15** need review. The most important:
   - the single-index interpretation (1);
   - the deep-link `v`/`hash` extension (8);
   - the partial-capture acknowledgement (3, 5);
   - the cache rules (10).
4. **D-M4A items not covered by the ruling** (§2), including the meaning of "binary packaging".
5. **Vercel header behaviour** is verified only by the local equivalent server.
6. **No SubtleCrypto on plain-http LAN:** the hotspot preview skips the scene.json hash check (the build.json hash is still compared).
7. **Navigate needs AR data** (`ar` block, world maps) that no package has yet; M8 implements guidance.
8. Carried over: Brush failure and gsplat execution unresolved; CAP-P1/P2/P3 provisional; raw-video eligibility unconfirmed.

## 12. M5-B verification instructions

**Prerequisites:**

- owner approval and a hosting account;
- an approved scene. A production release needs a real package from M4-B; until then only a **labelled development** site may be hosted, if the orchestrator approves that;
- a signed app on an iPhone; a laptop; the Mac on the same hotspot for the offline part.

**Steps:**

1. **Release:**
   ```
   namma release publish --venue <v> --version <N>
   ./scripts/release-check.sh
   ```
   Keep the output.
2. **Deploy** (owner): `vercel deploy --prod` (or upload `viewer/dist`). Record the URL and the deployment id.
3. **Desktop Safari** (and Chrome):
   - open `<url>`, `<url>?scene=<v>` and `<url>?scene=<v>&v=<N>`; refresh;
   - the footer hash equals `build.json`;
   - WASD, search, Go here, walk me there;
   - the DevTools network tab shows `index.json` revalidated and the version folder cached (immutable).
4. **iPhone Safari:** mobile splat loads (Web Inspector), touch joystick works, the footer sits below the search box.
5. **Rollback:** publish v<N+1>, deploy, roll back, deploy. On reload the site shows v<N> without clearing caches, and the `v<N+1>` link still opens.
6. **App:**
   - set Scenes → Viewer address to `<url>`; the list loads; download v<N> (progress), cancel, resume;
   - turn on airplane mode; relaunch; the package is offline-ready;
   - delete and re-download; import the `scene-<v>-v<N>.zip` via AirDrop/Files.
7. **Deep link:**
   - in iPhone Safari, open a place card → **Navigate in AR** → iOS prompt → Open;
   - test both **cold** (app killed) and **warm**;
   - with the package missing: Download → the destination becomes "ready" for the exact version;
   - repeat with the package installed in airplane mode;
   - edit the link's `hash` → "Different content"; edit `poi` → "not in v<N>".
8. **Hotspot:** `node scripts/dev/static-serve.mjs viewer/dist --host 0.0.0.0 --port 4173`; repeat steps 3, 4, 6 and 7 against `http://<mac>:4173/`.
9. Record everything in `docs/milestones/M5-B.md` with screen recordings.

## 13. Exit criteria

| Criterion | Status |
|---|---|
| M4-A ruling recorded; uncovered decisions flagged | PASS |
| scenes/index.json, immutable versions, package URLs, content hashes, rollback | PASS (S) |
| Atomic, validated index updates; previous versions and lineage preserved | PASS (S) |
| Corrupt, incomplete, gate-failed, over-budget packages rejected for production; development labelled | PASS (S) |
| Viewer: version resolution, sub-paths, desktop/mobile splat, progress, actionable errors, footer, labels, existing navigation, AR metadata handling | PASS (S, headless browser) |
| Static hosting config, release validation, local hosting (subpath, refresh, MIME, cache, editor absent) | PASS locally; Vercel NOT RUN |
| Native library: index, downloads, progress, cancel, retry, ZIP import, safe extraction, verification, atomic install, listing, deletion, offline, recovery | PASS (host + Sim) |
| Native UI: Capture · Scenes · Navigate; Explore in Safari; AR clearly unavailable | PASS (Sim) |
| Deep links: validation, warm/after-restart handling, missing package, unavailable version, unknown POI, malformed, offline, version mismatch | PASS (Sim); external cold-launch tap → M5-B |
| Regressions, Simulator tests, unsigned device build, browser smoke | PASS |
| Old repository unchanged; new repository independent | PASS |
| Hosted URL on desktop and phone Safari; iPhone install and handoff | **NOT RUN (M5-B)** |
| **Full M5** | **NOT complete** |

**M5-A is complete as software. M5 is not complete.** Stopping here for orchestrator review. M6 has not been started.

## Files

**Created:**

- `shared/schemas/scene-index.schema.json`
- `shared/fixtures/contracts/{scene-index,deep-links}.json`
- `shared/fixtures/packages/` (generator, `tiny-room/v1`, zip)
- `pipeline/namma/release.py`, `pipeline/tests/test_m5_release.py`
- viewer: `viewer/src/core/scene-index.js`, `viewer/src/ui/{ar-handoff,build-info}.js`, `viewer/build/scene-packages.js`, `viewer/tests/m5-{distribution,ar-handoff}.test.js`
- scripts: `scripts/dev/{static-serve,hosting-check}.mjs`, `scripts/release-check.sh`
- iOS: `capture-ios/NammaCapture/Library/*.swift` (5), `capture-ios/NammaCapture/UI/Screens/{Library,Navigate}Screen.swift`, `capture-ios/NammaCaptureTests/Library{Tests,TestSupport}.swift`
- docs: `docs/DEPLOY.md`, `docs/milestones/M5-A.md`, `M5-A-screens/` (15 jpg)

**Modified:**

- pipeline: `pipeline/namma/{package,cli}.py`, `scripts/reconstruct.sh`
- viewer: `viewer/{vite.config.js,jsconfig.json,index.html}`, `viewer/src/core/{main,scene-config,spatial}.js`, `viewer/src/ui/{hud,info-card}.js`, `viewer/src/styles/navigation.css`, `viewer/public/scenes/index.json`
- hosting and smoke: `vercel.json`, `.vercelignore`, `scripts/dev/viewer-smoke.mjs`
- iOS: `capture-ios/{Package.swift,README.md}`, `NammaCapture/{Info.plist,App/AppModel.swift,App/NammaCaptureApp.swift}`, `NammaCapture.xcodeproj/project.pbxproj`
- docs: `docs/decisions/M0-CONTRACTS.md`, `docs/VIEWER.md`, `README.md`, `scenes/README.md`

**Not modified:** Architecture v1.1; existing schemas and fixtures; existing tests; rendering, collision and navigation code; the capture engine; diagnostics.
