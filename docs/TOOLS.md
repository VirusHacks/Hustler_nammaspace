# Verified toolchain (MacBook Pro, Apple Silicon)

Each command was checked against the tool's `--help` on this machine. If a tool is upgraded and a flag changes, update this file first.

**Check what's installed:** `./scripts/reconstruct.sh --check` prints a found/missing table with versions and install hints. A normal run does the same check first and stops before extracting any frames if a tool needed by a step that will run is missing.

**Linux (untested by us):** `sudo apt install ffmpeg`, uv via `curl -LsSf https://astral.sh/uv/install.sh | sh`, COLMAP **4.x** from https://colmap.github.io/install.html (distro packages are often 3.x, which use the old `SiftExtraction.*` flag names), the Linux build of Brush v0.3.0 from its release page (set `BRUSH=` to its path), and `npm i -g @playcanvas/splat-transform`.

## ffmpeg (Homebrew)

```bash
ffmpeg -loglevel error -i VIDEO -vf "fps=6,scale=1600:-2" -q:v 2 OUT/%06d.jpg
```
Auto-rotation of portrait video is on by default; keep it.

## COLMAP 4.2.1 (Homebrew, built **without GPU**)

COLMAP 4 renamed `SiftExtraction.use_gpu` / `SiftMatching.use_gpu` to `FeatureExtraction.use_gpu` / `FeatureMatching.use_gpu`.

```bash
colmap feature_extractor --database_path DB --image_path IMAGES \
  --ImageReader.single_camera 1 --ImageReader.camera_model OPENCV \
  --FeatureExtraction.use_gpu 0
colmap sequential_matcher --database_path DB --FeatureMatching.use_gpu 0 \
  --SequentialMatching.overlap 20 --SequentialMatching.quadratic_overlap 1
colmap exhaustive_matcher --database_path DB --FeatureMatching.use_gpu 0      # fallback
colmap mapper --database_path DB --image_path IMAGES --output_path SPARSE
colmap image_undistorter --image_path IMAGES --input_path SPARSE/N \
  --output_path DATASET --output_type COLMAP
colmap model_converter --input_path DATASET/sparse/0 --output_path TXT_DIR --output_type TXT
```
`image_undistorter` writes `DATASET/images` and `DATASET/sparse/*.bin`; move the `.bin` files into `DATASET/sparse/0/` for Brush.
Speed option for Round 3: `colmap global_mapper` (GLOMAP, now built into COLMAP 4) takes the same database/image/output arguments as `mapper`.

## Brush v0.3.0 (`tools/brush/brush`, git-ignored)

Install: download `brush-app-aarch64-apple-darwin.tar.xz` from https://github.com/ArthurBrussee/brush/releases/tag/v0.3.0, check the `.sha256` (`65b26313…a1048c`), extract to `tools/brush/`, `xattr -dr com.apple.quarantine tools/brush`, symlink `tools/brush/brush → brush-app-aarch64-apple-darwin/brush_app`.

```bash
tools/brush/brush DATASET --total-steps 30000 --max-splats 1500000 \
  --export-every 30000 --export-path OUTDIR --export-name raw.ply --eval-every 100000
```
- `DATASET` is a COLMAP folder (`images/` + `sparse/0/`).
- `--max-splats 1500000` enforces the spec's Gaussian budget during training.
- `--max-resolution` (default 1920) caps the training image size.
- `--sh-degree` defaults to 3.

## OpenSplat (fallback, not built)

Build only if `namma check-frame` fails for Brush output. Steps from https://github.com/pierotofy/OpenSplat:
```bash
brew install cmake opencv pytorch
git clone https://github.com/pierotofy/OpenSplat tools/OpenSplat && cd tools/OpenSplat && mkdir build && cd build
cmake -DCMAKE_PREFIX_PATH=$(brew --prefix pytorch) .. && make -j$(sysctl -n hw.logicalcpu)
./opensplat DATASET -n 30000 -o OUT.ply      # keeps the input frame; never pass --center
```

## Kaggle GPU training (optional): gsplat 1.5.3 on a Kaggle T4, via Kaggle CLI 2.2.4

For a higher-fidelity splat than the Mac can train in reasonable time. `scripts/train/kaggle_train.py` stands in for Brush:
```bash
pip install kaggle && kaggle config view          # logged in: shows your username (token in ~/.kaggle/)
BRUSH=scripts/train/kaggle_train.py KEEP_OUTSIDE=1 python3 pipeline.py --video data/house/video.mp4 \
  --out viewer/public/scenes/<venue> --cam-height 1.2 --train-steps 30000
```
- Uploads `images/` + `sparse/0/` as a **private** Kaggle dataset (skipped when the same files are already there),
  pushes a **private** GPU kernel (`scripts/train/kaggle/train_gsplat.py`), waits, and downloads `raw.ply`, held-out
  scores (`metrics.json`) and photo|render pairs (`renders/`) into `work/<name>/kaggle/`.
- Kaggle kernels have no Vulkan, so Brush can't run there; the kernel uses gsplat's reference trainer
  (`examples/simple_trainer.py mcmc`, cap 1 M Gaussians) with `--no-normalize-world-space`, so the PLY stays in
  COLMAP's frame. On 2 GPUs it trains the published model and a held-out copy (every 8th frame) in parallel.
- MCMC leaves most of a plain floor or wall as semi-transparent splats, so with this trainer the pipeline uses
  `MIN_OPACITY=0.1` (set automatically) for align, grid and layout instead of 0.5/0.3.
- Measured on "House Interior Video 4K.mp4" (184 frames, 1920 px): 30,000 steps in 76 min on a T4 (84 min with
  install); held-out PSNR 33.37 dB, SSIM 0.971, LPIPS 0.087, vs Brush 7,000 steps on the Mac: 28.87 dB, 0.932.

## splat-transform 3.10.3 (`npm i -g @playcanvas/splat-transform`)

```bash
splat-transform --spz-version 3 IN.ply --filter-nan --filter-harmonics 3 OUT.spz   # v3 = gzip; Spark 2.3.1 cannot read the default v4
```
Also useful later: `-F/--filter-floaters`, `-B/--filter-box`, `--stats`.

## uv 0.13.6 (Homebrew) · node (Homebrew)

## Multi-zone venues (M6): `./scripts/reconstruct.sh --bundle ZONE_1 ZONE_2 ... VENUE`

- The first zone is the reference (V). `venue-ingest` validates every zone and the venue, registers every tracking
  segment (markers, then Open3D point-to-plane ICP with measured overlap and conditioning, then a free-space check)
  and writes `ingest.json` (registered ARKit pose set) + `registration.json`. Single zones use the same registration
  for their segments (`SEGMENTS=register`, default; `reference|all` keep the M4 policies).
- **COLMAP 4.2.1 refinement** (`refine`, in the background while training runs): `feature_extractor` →
  `spatial_matcher` (database pose priors, pair selection only) → `point_triangulator --Mapper.fix_existing_frames 1`
  → `bundle_adjuster` (intrinsics fixed) → `model_aligner` (Sim(3) onto the registered camera centres; scale outside
  1 ± 0.01 rejected). **`bundle_adjuster` has no pose-prior term in 4.2.1**: the BA is initialised from ARKit, not
  constrained by it (escalated, D-M6A E-M6A-1). The installed capabilities are probed and recorded on every run.
- **Drift gate** (`drift_gate`): marker > 8 cm, BA p90 > 8 cm or seam > 5 cm fires; refined poses are used only if
  valid and not worse; `EVENT_T0` / `REFINE_DEADLINE_MIN` (90) set the T+90 hard stop; `REFINE=off` skips COLMAP;
  `REFINE_POSES=<json>` validates an externally computed pose set instead. `UNTIL=<stage>` stops after a stage.
- `namma poses-check` refuses a package whose splat, dataset, geometry, grid or POIs come from different pose sets.

## ARKit bundles (M4): `./scripts/reconstruct.sh --bundle ZONE_DIR VENUE`

- **Open3D 0.20** (pipeline dependency, installed by `uv sync`): TSDF fusion uses the tensor voxel-block grid
  (`open3d.t.geometry.VoxelBlockGrid`, CPU). The legacy `ScalableTSDFVolume` integrates nothing with Open3D 0.20 on
  Apple Silicon (checked: a dense `UniformTSDFVolume` given the same frames does), so it is not used.
- **COLMAP 4.2.1** is used only to *check* the ARKit model (`namma colmap-verify`: `model_converter`,
  `model_analyzer`, and a points-only `bundle_adjuster` run on a scratch copy whose initial cost is COLMAP's
  reprojection error of our observations). No SfM runs on ARKit input; the ARKit poses are never re-estimated.
- **Training** (`TRAINER=`): `gsplat-kaggle|gsplat-runpod|gsplat-modal|gsplat-local` go through
  `scripts/train/gsplat_job.py` (profile `arkit`: MCMC + `--depth-loss --pose-opt --app-opt`,
  `--no-normalize-world-space`; held-out copy every 8th frame). `brush` is the offline Metal fallback (no depth
  supervision, no pose or appearance optimisation; labelled as such in the report). `none` (default) = BLOCKED:
  geometry, grid, POIs and scene files are still built, no package is made.
  ```bash
  python3 scripts/train/gsplat_job.py prepare work/VENUE/zone-1/dataset --profile arkit --steps 30000 --out JOB
  python3 scripts/train/gsplat_job.py run JOB/job.json --provider kaggle      # or local on a CUDA host
  python3 scripts/train/gsplat_job.py gate JOB --preview PREVIEW_JOB          # automatic quality gate
  ```
