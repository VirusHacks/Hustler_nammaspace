# TestFlight-B: first upload

**Status:** upload **PASS**; processing **PASS** (Ready to Submit, 12:02). Tester install and on-device checks are **pending**.

## Build

| Item | Value |
|---|---|
| Date | 1 Dec 2026, 11:53–11:54 (local) |
| App | Namma Capture, `space.namma.NammaCaptureDiagnostics`, team `33LB3DU38Q` |
| Version / build | 0.2 (1) |
| Toolchain | Xcode 26.3, iOS 26.2 SDK, Release configuration |
| Signing | Automatic; distribution signing done by Xcode at export with `-allowProvisioningUpdates` |

## Commands and evidence

1. Archive: `xcodebuild … -configuration Release -destination 'generic/platform=iOS' -allowProvisioningUpdates archive` → **ARCHIVE SUCCEEDED**.
2. Export and upload: `xcodebuild -exportArchive …`, using an ExportOptions plist with method `app-store-connect`, destination `upload`, team `33LB3DU38Q` and the app's own build number. The tool reported:
   - "Upload succeeded";
   - "Uploaded package is processing";
   - **EXPORT SUCCEEDED**.

## Apple's warning (not an error)

The app was built with the iOS 26.2 SDK. From April 2027, uploads must use the iOS 27 SDK (Xcode 27). This does not affect the current TestFlight build.

## Still to record (owner)

- [x] Processed: App Store Connect › TestFlight showed build 0.2 (1) **Ready to Submit**, expiring in 90 days (12:02). The team retains the screenshot locally. Tester group assignment was pending.
- [ ] Internal tester (the teammate) added and installed.
- [ ] Device capability card screenshot from the teammate's iPhone.
- [ ] One capture and one AR navigation run on that phone (PHYSICAL_TESTING.md).

## Build 0.2 (2): 1 Dec 2026, 15:52

**Upload: PASS.** App Store Connect replied "Upload succeeded" and "Uploaded package is processing" (EXPORT SUCCEEDED). It is the same app record, `space.namma.NammaCaptureDiagnostics`.

### What changed since build 1

The first real-device capture (2:37, 457 keyframes, 2 POIs) ended with "Bundle not created … CaptureFailure error 8":

- One record failed its contract check.
- The check failure was re-wrapped as a generic write error, so the real reason was lost.
- The whole zone was abandoned.

The capture was not recovered, because the phone was replaced. Build 2 changes three things:

- **A contract-rejected frame, marker or POI is skipped and logged instead of ending the capture.**
  - The log event is `record_rejected` with the exact reason.
  - A rejected frame's image and depth files are removed.
  - The review notes count the skipped records.
- **Real storage failures are still fatal, but now keep their real message.** They are logged as `write_error`.
- **A rejected POI shows "could not be saved" at drop time.**

Tests: `aRejectedRecordIsSkippedAndLoggedNotFatal` plus the full Swift suite, 147/147.

**Open:** the root cause of the rejected record. The next device capture's `capture_log.csv` (`record_rejected` lines) will show it.

### Upload incident

The first export attempt for build 2 failed with "Error Downloading App Information". The project's bundle id had been changed locally to `space.namma.NammaCapture`, for which no App Store Connect app exists. On the owner's decision it was reverted to `space.namma.NammaCaptureDiagnostics`, re-archived and uploaded.

## Build 0.2 (3): 1 Dec 2026, 17:30

**Upload: PASS.** App Store Connect replied "Upload succeeded" and "Uploaded package is processing" (EXPORT SUCCEEDED). It is the same app record, `space.namma.NammaCaptureDiagnostics`, team `33LB3DU38Q`.

**Release audit of the archive:**
- `PrivacyInfo.xcprivacy` and `Assets.car` (app icon) present;
- 0 DEBUG launch-argument strings in the binary;
- bundle id and build number confirmed in the archive's Info.plist.

### Root cause of the build 1 "error 8", found in the second real capture

The bedroom bundle's capture log shows 107 lines of the form `record_rejected kfNNNN: transform: not an affine column-major matrix`. On device, ARKit camera transforms carry float noise in the bottom row (not exactly 0, 0, 0, 1), and the frame contract compared them exactly.

Build 3 fixes it in two places:
- `CaptureSession.columnMajor` writes the bottom row as exactly 0, 0, 0, 1 (ARKit transforms are rigid);
- `FrameRecord.affineTolerance` and `pipeline/namma/contracts.py` accept noise of 1e-4 or less.

Test: `deviceFloatNoiseInTheBottomRowIsAcceptedButARealProjectionIsNot`. Swift 148/148.

**Processing and tester availability:** the owner needs to confirm both in App Store Connect › TestFlight.
