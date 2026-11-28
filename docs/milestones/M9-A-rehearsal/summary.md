# M9-A rehearsal harness results (SYNTHETIC inputs)

| Step | Expected rc | rc | Result | Seconds | What |
|---|---|---|---|---|---|
| capture | 0 | 0 | PASS | 6.8 | Swift capture engine exports a synthetic zone bundle; the pipeline's bundle-check accepts it |
| generate | 0 | 0 | PASS | 2.0 | generate a 3-zone synthetic venue (known transforms, markers, obstacles, cross-zone POIs) |
| bundle-check-zone-1 | 0 | 0 | PASS | 0.6 | zone-1 bundle validation (manifest, checksums, contracts) |
| bundle-check-zone-2 | 0 | 0 | PASS | 0.5 | zone-2 bundle validation (manifest, checksums, contracts) |
| bundle-check-zone-3 | 0 | 0 | PASS | 0.5 | zone-3 bundle validation (manifest, checksums, contracts) |
| reconstruct | 0 | 0 | PASS | 67.1 | full venue pipeline with COLMAP prior BA, drift gate, stand-in splat, package (development-only) |
| package-verify | 0 | 0 | PASS | 0.3 | the immutable package re-verifies (checksums, content hash, contracts) |
| release-production | 1 | 1 | PASS | 0.4 | production release refuses the synthetic, gate-overridden package (index unchanged) |
| release-development | 0 | 0 | PASS | 0.3 | development release publishes it with its labels |
| viewer-build | 0 | 0 | PASS | 1.5 | development viewer build with the rehearsal index (packages re-verified by the build) |
| hosting-check | 0 | 0 | PASS | 0.1 | static hosting rules (cache, MIME, sub-path, refresh, no editor endpoint) |
| browser-integrity | 0 | 0 | PASS | 7.1 | browser loads the venue on a plain-http LAN origin; tampering refused (JS SHA-256) |
| native-import | 0 | 0 | PASS | 2.8 | Swift: import the package ZIP into a fresh app store, verify, load, route to every destination |
| fail-corrupt-bundle | 1 | 1 | PASS | 0.8 | a corrupted keyframe (checksum mismatch) stops venue-ingest; nothing is reconstructed |
| fail-missing-markers | 1 | 1 | PASS | 26.5 | zone-3 without markers stays UNRESOLVED; its POI cannot be placed: the POI gate fails the build |
| recover-missing-markers | 3 | 3 | PASS | 12.5 | recovery: the operator removes the unplaceable POI (pois.manual.json tombstone); the rest builds (BLOCKED: no trainer) |
| fail-disconnected-zone | 0 | 0 | PASS | 2.9 | a zone sharing no marker is ingested as UNRESOLVED (reported, excluded) |
| fail-gpu-unavailable | 3 | 3 | PASS | 39.0 | GPU trainer unavailable (no Kaggle login / CUDA): BLOCKED, everything else built, no package |
| recover-gpu-unavailable | 0 | 0 | PASS | 33.4 | resume with another trainer: earlier stages are reused, the package is made |
| fail-interrupted | 4 | 4 | PASS | 23.4 | an interrupted run (stopped after fuse) |
| recover-interrupted | 3 | 3 | PASS | 22.4 | resumes from align with nothing stale (BLOCKED: no trainer) |
| fail-t90-timeout | 4 | 4 | PASS | 17.8 | refinement still running at the T+90 deadline: timeout, registered ARKit poses kept, never a pass |
| check-t90-timeout | 0 | 0 | PASS | 0.0 | the gate record says timeout / incomplete and the final pose set is the registered one |
| fail-tampered-package | 1 | 1 | PASS | 0.3 | a tampered package file is refused by package verification |

Peak resident memory of the full venue run: 979 MB

Stage seconds (full venue run): ingest 9, colmap 2, colmap_check 4, refine 1, train 1, train_gate 0, drift_gate 17, final_colmap 1, final_train 1, final_gate 0, fuse 1, align 2, grid 9, pois 2, rooms 0, layout 2, verify 0, tour 0, plan 0, views 0, clean 1, spz 0, spz_mobile 0, report 0, package 0

Native: imported rehearsal-hall v1 (61597a6f449e) in 0.07 s; labels ['synthetic', 'gate-failed', 'gate-overridden']; 3 destinations, routes: whiteboard ok 4.5 m, pillar-sign ok 6.0 m, cabinet ok 11.6 m; AR data problems: ['No ARWorldMap in this package: world-map relocalisation is unavailable']
