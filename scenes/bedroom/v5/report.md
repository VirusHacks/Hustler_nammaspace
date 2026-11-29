# Reconstruction report: bedroom (ARKit bundle)

## Input

| | |
|---|---|
| Bundle | `data/bedroom/zone-1` |
| Venue / zone | bedroom / zone-1 |
| Created | 2026-12-01T11:31:26Z |
| Device | iPhone15,2 |
| Manifest sha256 | `15c346bac0594a1f073b703514f063ce96c0cbce0a91ef71aba2bcef9488083c` |
| Keyframes | 157 recorded, **157 used** (segment policy `all`, reference segment 2) |
| Markers / POIs | 0 observations / 0 dropped |

⚠️ Several segments are used WITHOUT registration (policy `all`): segment registration is M6.

## Capture QA (all limits provisional, P)

| Gate | Measured | Limit | Result |
|---|---|---|---|
| trackingNormal | 0.9932 | 0.9 | pass |
| depthAvailability | 0.9936 | 0.9 | pass |
| highConfidence | 0.753 | 0.5 | pass |
| keyframeGaps | 10.967 | 5.0 | **FAIL** |
| markerObservations | 0 | 1 | **FAIL** |
| markerRevisit | 0 | 1 | **FAIL** |

Phone-side end-of-zone gates (capture_log.csv): keyframes pass, tracking pass, depth pass, depthConfidence pass, frameGaps FAIL, droppedWork FAIL, marker FAIL, thermal pass, duration pass

Operator overrides: gate=frameGaps; measured=5%; limit=≤ 2%; reason=Fast; gate=droppedWork; measured=268; limit=0; reason=Fast; gate=marker; measured=0 observation(s); limit=≥ 1; reason=Fast

Findings:

- [warning] `frames.jsonl:kf_0042`: no depth/confidence: used for images only, not for fusion or LiDAR tracks
- [warning] `qa:keyframeGaps`: measured 10.967, limit 5.0 (P): longest gap kf_0262 -> kf_0263
- [warning] `qa:markerObservations`: measured 0, limit 1 (P): markers seen: none
- [warning] `qa:markerRevisit`: measured 0, limit 1 (P): markers seen again >= 30 s later: none
- [warning] `capture_log.csv:qa_gate:frameGaps`: failed on the phone: gate=frameGaps passed=false measured=5% limit=≤ 2% (P)
- [warning] `capture_log.csv:qa_gate:droppedWork`: failed on the phone: gate=droppedWork passed=false measured=268 limit=0 (P)
- [warning] `capture_log.csv:qa_gate:marker`: failed on the phone: gate=marker passed=false measured=0 observation(s) limit=≥ 1 (P)

## Metric consistency

- Scale: **1 (ARKit metric)**; no rescaling is ever applied to ARKit input.
- Markers: none observed in the used keyframes.
- Tape error: **not measured** (no tape measurements supplied: capture.json `measurements`).

## COLMAP model (ARKit poses, LiDAR tracks)

- 157 images, one PINHOLE camera each; poses = the final pose set `arkit-2d75acf87905459c` (no SfM).
- LiDAR points: 158,316 with tracks of >= 2 keyframes (mean 9.335), from 360,075 high-confidence samples (168,592 after the 0.02 m voxel filter).
- Rejected observations: behind 12,485,887, outside 11,016,083, lowConfidence 733,562, occluded 504,561, disoccluded 91,385, depthEdge 99,846, noDepth 22,274
- COLMAP check: model_converter ok; analyzer {'Cameras': 157.0, 'Registered images': 157.0, 'Points': 158316.0, 'Observations': 1477951.0, 'Mean track length': 9.335449}; reprojection cost computed by COLMAP **8.76e-05 px**; cross-reference problems 0.

## Geometry (Open3D TSDF) and alignment

- Open3D VoxelBlockGrid TSDF (CPU): 156 keyframes, 5,741,994 high-confidence depth pixels, voxel 0.02 m, truncation 0.08 m, max depth 4.0 m -> 199,213 vertices, 383,551 triangles (`fused.ply`, metres, frame V).
- Floor (lowest supported surface): y = -1.4968 m in V, tilt 0.126° (measured, not corrected: ARKit is gravity-aligned); yaw 3.871° from wall normals (strength 0.66); eye height 1.535 m; floor check ok.

## Walkable grid

| Metric | Value |
|---|---|
| cellSize | 0.05 |
| source | fused LiDAR (TSDF), 2.5D floor field (M7) |
| walkableM2 | 6.59 |
| areas | 2 |
| floorMeasuredM2 | 12.38 |
| multiLevelCellsM2 | 0.63 |
| bandSeenFreeM2 | 12.95 |
| obstacleM2 | 3.1 |
| splatBlockedM2 | 1.185 |
| splatEvidence | used |
| unknownBlockedM2 | 22.13 |
| heightRangeM | [-0.02, 0.757] |
| heightOrigin | -0.02 |
| heightStep | 0.02 |
| pinned | True |
| walkedSegments | 154 |
| blockers | 1 |
| clears | 0 |
| stairAreas | 0 |
| poseSetId | arkit-2d75acf87905459c |
| boundsProblems | [] |
| heightField | {'written': 'work/bedroom/zone-1/scene/height.png', 'origin': -0.02, 'step': 0.02} |

## POI reachability

| POI | Source | Reachable | Approach distance | Clearance |
|---|---|---|---|---|
| study-table | None | yes | 0.339 m | 0.304 m |
| bed | None | yes | 0.376 m | 0.300 m |
| bedside-table | None | yes | 1.019 m | 0.300 m |
| wall-shelf | None | yes | 0.959 m | 0.300 m |
| wardrobe | None | yes | 0.323 m | 0.300 m |
| door | None | yes | 0.382 m | 0.300 m |
| bedroom | None | yes | 0.000 m | 0.461 m |

7 of 7 required POIs reachable.

## Training (gsplat 1.5.3 simple_trainer, MCMC, video profile)

- Status: **trained: gsplat-kaggle, 30000 steps**
- Held-out PSNR / SSIM / LPIPS: PSNR 22.19 dB, SSIM 0.739, LPIPS 0.330 (every eighth image, 58 min of GPU training).
- Quality gate: **passed** (heldoutPsnr unavailable: no held-out metrics; splatCount pass: 1,000,000 Gaussians (band 50,000-1,500,000, P); loss pass: median loss of the last 5240 values 0.0480 vs best window 0.0480)

## Assets

- splat.spz / phone: 19.0 MB / 9.9 MB (budgets: every file < 100 MB, phone splat <= 15 MB)

## Not measured in this run

- tape error (no tape measurements)
- PSNR vs the COLMAP-only reconstruction of the same space (needs a real capture of a space that was also filmed for the video pipeline)
- BA drift-gate signals (no refinement in this mode: REFINE= or several zones run it)
- zone-seam residual (only one registration unit, or no measurable overlap)

## Per-step seconds (last run of each step)

| Step | Seconds |
|---|---|
| ingest | 1 |
| colmap | 7 |
| colmap_check | 9 |
| train | 10380 |
| train_gate | 2 |
| fuse | 8 |
| align | 1 |
| grid | 10 |
| pois | 0 |
| rooms | 1 |
| layout | 1 |
| verify | 0 |
| tour | 0 |
| plan | 1 |
| views | 1 |
| clean | 7 |
| spz | 4 |
| spz_mobile | 6 |
| report | 0 |
| package | 1 |
