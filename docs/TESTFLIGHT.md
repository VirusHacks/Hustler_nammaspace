# TestFlight: audit, builds and distribution instructions

**Status (updated 1 Dec 2026, 11:54):** after the owner selected the team (`33LB3DU38Q`) and accepted the agreements, **build 0.2 (1) was archived, signed and uploaded: Upload succeeded** ([TESTFLIGHT-B.md](milestones/TESTFLIGHT-B.md)). Processing, tester installation and on-device checks are pending. The audit below is unchanged. (Earlier the same day, signing and upload were BLOCKED because no team was configured.)

The steps below need the **owner**: the Apple Developer Program account holder or an Admin / App Manager. Nobody should create accounts, buy memberships or change global signing settings on the owner's behalf.

## 1. Project audit (`capture-ios/NammaCapture.xcodeproj`, target NammaCapture)

| Item | Value | Result |
|---|---|---|
| Bundle id | `space.namma.NammaCaptureDiagnostics` | OK. Register it in the owner's account (§3). If it is taken, the owner picks another and changes it in the target. |
| Display name | Namma Capture | OK |
| Team | *(empty)* | **Owner:** select it in Signing & Capabilities. This is a per-project setting; don't commit it. |
| Signing | Automatic | OK |
| Version / build | `MARKETING_VERSION` 0.2 / `CURRENT_PROJECT_VERSION` 1 | OK for the first upload. **Every upload needs a higher build number** (§4). |
| Minimum iOS / devices | 17.0 / iPhone and iPad | OK. LiDAR, ARKit and world tracking are checked at run time; a device without them shows the unsupported state. |
| App icon | **Added:** `Resources/Assets.xcassets/AppIcon` (1024 px, RGB, no alpha; an original design), `ASSETCATALOG_COMPILER_APPICON_NAME = AppIcon` | Was missing, and upload validation would have failed. Fixed. |
| Camera usage | "…to scan a venue and to guide you to a destination in AR…" | **Updated:** the old text described only device tests. |
| Local network usage | Downloads packages from the Mac's preview over the hotspot | OK |
| ATS | `NSAllowsLocalNetworking` only | OK: every other host needs HTTPS. |
| URL scheme | `nammacapture://navigate?...` | OK (M5-A deep links) |
| Privacy manifest | **Added:** `Resources/PrivacyInfo.xcprivacy`. No tracking and no collected data. Required-reason APIs from a source audit: UserDefaults CA92.1; system boot time 35F9.1; file timestamps C617.1; disk space E174.1 and 85F4.1 | Was missing. Fixed. |
| Export compliance | **Added:** `ITSAppUsesNonExemptEncryption = NO`. The app only hashes (SHA-256) and uses Apple's HTTPS. | Fixed. The owner confirms the answer in App Store Connect if asked. |
| File sharing | `UIFileSharingEnabled` and `LSSupportsOpeningDocumentsInPlace` | Kept: diagnostics, bundles and navigation run logs are collected through Files and Finder. |
| DEBUG hooks | `SyntheticUIStates` and the launch arguments `-NammaTab`, `-NammaImportZip`, `-NammaSelfOpenURL`, `-NammaDownloadDelay`, `-NammaAutoDownload` are all inside `#if DEBUG` | **Verified in the binaries:** 0 of these strings in the Release binary; 8 in the Debug build (control). |

## 2. Builds on this Mac (Xcode 26.3)

| Build | Command | Result |
|---|---|---|
| Release, Simulator | `xcodebuild -project NammaCapture.xcodeproj -scheme NammaCapture -configuration Release -destination 'generic/platform=iOS Simulator' build` | **PASS** |
| Release, device (unsigned) | `… -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build` | **PASS** |
| Archive (unsigned) | `… -archivePath NammaCapture.xcarchive CODE_SIGNING_ALLOWED=NO archive` | **PASS** |
| Archive (signed) | Same without `CODE_SIGNING_ALLOWED=NO` | **BLOCKED:** "Signing for NammaCapture requires a development team"; `security find-identity -v -p codesigning` reports 0 identities |
| Validate / upload | Organizer or `xcodebuild -exportArchive` | **BLOCKED:** no signing, no App Store Connect access, no authorisation to upload |
| Tests | Host `swift test`; Simulator `xcodebuild test` (iPhone 17 Pro) | **PASS:** 146/146 each |

The bundle was inspected with `plutil -p`. It contains:

- `CFBundleIconName = AppIcon` and `Assets.car`;
- `PrivacyInfo.xcprivacy`;
- `ITSAppUsesNonExemptEncryption = 0`;
- `MinimumOSVersion = 17.0`;
- the 12 marker images.

## 3. One-time owner setup

1. **Membership.** TestFlight needs a paid **Apple Developer Program** membership; a free Personal Team cannot upload. If there is none, stop: this is the owner's decision.
2. **Xcode account.** Xcode › Settings › Accounts › + › sign in with the owner's Apple ID.
3. **Team.** Open `capture-ios/NammaCapture.xcodeproj` › target **NammaCapture** › **Signing & Capabilities** › choose the Team and keep **Automatically manage signing**. Xcode registers the bundle id. If it is taken, change the suffix (for example `space.namma.<team>.NammaCapture`). Don't commit the team or the bundle id change.
4. **App Store Connect record.** Go to [appstoreconnect.apple.com](https://appstoreconnect.apple.com) › Apps › **+ New App**:
   - platform iOS;
   - name **Namma Capture**, or a unique variant;
   - primary language;
   - the bundle id from step 3;
   - any SKU, for example `namma-capture`.

## 4. Each upload

1. **Bump the build number.** Target › General › Build: 2, 3, … Change the version only for a new release.
2. **Archive.** Choose **Any iOS Device (arm64)** as the destination, then **Product › Archive**. The command-line equivalent is:
   ```
   cd capture-ios
   xcodebuild -project NammaCapture.xcodeproj -scheme NammaCapture -configuration Release \
     -destination 'generic/platform=iOS' -archivePath build/NammaCapture.xcarchive -allowProvisioningUpdates archive
   ```
3. **Validate.** Organizer › select the archive › **Validate App** › App Store Connect. Fix anything it reports.
4. **Upload.** **Distribute App** › **TestFlight & App Store**, or **TestFlight Internal Only** › Upload. The command-line equivalent uses an `ExportOptions.plist` with `method = app-store-connect`, `destination = upload` and `teamID = <owner team>`:
   ```
   xcodebuild -exportArchive -archivePath build/NammaCapture.xcarchive -exportOptionsPlist ExportOptions.plist \
     -exportPath build/export -allowProvisioningUpdates
   ```
5. **Wait for processing** (minutes to about an hour). In App Store Connect › TestFlight the build shows **Ready to Submit** or **Ready to Test**. The export-compliance question is already answered by the Info.plist key.
6. **Evidence.** Record the build number, the upload time and a screenshot of the TestFlight build list in `docs/milestones/TESTFLIGHT-B.md`. Without that screenshot, do not report an upload as done.

## 5. Testers: internal vs external

| | Internal testers | External testers |
|---|---|---|
| Who | Up to 100 people who are **users of the App Store Connect team** (role Admin, App Manager, Developer, Marketing, …) | Up to 10,000 people with just an email address, or a public link |
| Review | None: builds are available as soon as they are processed | The **first build of each version needs TestFlight Beta App Review** (usually about a day). Needs "What to Test", a feedback email, and a privacy policy URL if asked. |
| Set up | Users and Access › invite the teammate › TestFlight › Internal Testing › + group › add them | TestFlight › External Testing › + group › add testers or enable the public link › submit the build for review |
| Best for | The team, including the teammate below | Judges or visitors at the event |

## 6. Installing on the teammate's iPhone 18 Pro Max

No Mac is needed on the teammate's side. A Windows laptop cannot build the app, but TestFlight installs it directly on the phone.

1. The owner adds the teammate as an **internal tester**, or as an external tester once Beta App Review has passed (§5).
2. On the iPhone, install **TestFlight** from the App Store and sign in with the Apple ID the invitation was sent to.
3. Open the invitation email, or the public link, on the iPhone. Tap **View in TestFlight**, then **Accept**, then **Install**.
4. Launch **Namma Capture** and allow camera access when asked.
5. **Verify the capabilities at run time; don't assume them from the model name.** Capture tab › **M2 device diagnostics** › the **Device** card must show:
   - world tracking ✓;
   - scene depth ✓;
   - mesh ✓;
   - image tracking ✓;
   - LiDAR capture ✓;
   - "1920×1440 format available".

   Take a screenshot for the run sheet. If any of these is ✗, report it: that phone cannot do the LiDAR capture or AR steps.
6. Builds expire after 90 days, and TestFlight offers updates automatically.

**Alternative without TestFlight:** someone with a Mac installs a development build over USB ([capture-ios/SPIKES.md](../capture-ios/SPIKES.md) §1). This needs the phone in Developer Mode and the device registered to the team.
