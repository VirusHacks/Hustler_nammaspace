#!/usr/bin/env bash
# Phone video -> viewer/public/scenes/NAME/{splat.spz, grid.png, scene.json}
# ARKit zone bundle (M4) -> scenes/VENUE/v<N>/ (versioned scene package); see "ARKit bundles" below.
#
#   ./scripts/reconstruct.sh data/home/video.mov home        # reads data/home/capture.json (docs/SOP.md)
#   ./scripts/reconstruct.sh --video data/home/video.mov home  # the same (the flag is optional)
#   ./scripts/reconstruct.sh --bundle data/campus/zone-1 campus   # one ARKit zone bundle (segments registered, M6)
#   ./scripts/reconstruct.sh --bundle data/campus/zone-1 data/campus/zone-2 data/campus/zone-3 campus   # a venue (M6)
#   CAM_HEIGHT=1.35 ./scripts/reconstruct.sh clip.mp4 test   # no capture.json: camera height from the env
#   CAM_HEIGHT=1.5 DATASET=path/to/colmap_folder ./scripts/reconstruct.sh - myscene   # skip frames + COLMAP
#   ./scripts/reconstruct.sh --check      # only check the external tools and print their versions
#
# Env: CAPTURE=<capture.json> (default: capture.json next to the video) · CAM_HEIGHT (metres; overrides
#      capture.json, required without one) · FORCE=1 redo everything · FROM=<step> redo that step and all after
#      SH_BANDS=3 · STEPS=30000 (Brush training steps) · DATASET=<existing COLMAP folder: images/ + sparse/0/>
#      FRAME_FPS=6 · FRAME_GROUP=3 (keep sharpest of each group) · FRAME_WIDTH=1600
#      CLEAN_MARGIN=auto (default: fit the space COLMAP saw) or metres kept beyond the camera path (old behaviour: 3)
#      KEEP_OUTSIDE=1 (the viewer's splat keeps what lies outside those bounds: views through windows, reflections
#      in a glossy floor; grid and layout still use the bounded copy)
#      NEEDLE_RATIO=20 / FLOATER_NEIGHBOURS=3 (cleanup filters; 0 disables each)
#      BRUSH=tools/brush/brush (Brush binary; scripts/train/kaggle_train.py trains on a Kaggle GPU) · OUT=<scene folder> (default viewer/public/scenes/NAME)
# Python front end with the same options: python3 pipeline.py --help
#      FLOOR_CHECK=0 (continue when the detected floor looks wrong) · SCALE_CORRECT=1/0 (rescale from the tape;
#      default: capture.json scaleCorrection)
#      MIN_OPACITY=0.1 (splats that count as solid in align, grid and layout; default: each step's own, 0.5/0.3;
#      set to 0.1 automatically with BRUSH=scripts/train/kaggle_train.py, whose MCMC floors are semi-transparent)
# Steps: frames features mapper undistort txt train check_frame align clean grid layout verify tour plan views spz spz_mobile
#
# ARKit bundles (--bundle ZONE_DIR VENUE). Work in work/VENUE/ZONE/, staging scene in work/VENUE/ZONE/scene/,
# package in $SCENES_ROOT/VENUE/v<N>/ (default scenes/). Stages (BUNDLE_STEPS below):
#   ingest        validate + classify the bundle (errors stop here), capture QA, keyframe selection (SEGMENTS)
#   colmap        COLMAP text model in V: ARKit poses, per-frame PINHOLE cameras, LiDAR points with z-tested tracks
#   colmap_check  the model read back by COLMAP itself (converter, analyzer, reprojection cost)
#   train         TRAINER=gsplat-kaggle|gsplat-runpod|gsplat-modal|gsplat-local|brush|none (default none: BLOCKED,
#                 the stages that need a splat are skipped and the package is not made)
#   train_gate    automatic quality gate on the trained splat (PSNR vs preview, splat count, loss)
#   fuse align grid pois rooms layout verify tour plan views   geometry, nav and scene files from LiDAR + ARKit
#   clean spz spz_mobile                                       splat cleanup and compression (need a splat)
#   report package
# Venue mode (M6, every SEGMENTS=register run): work in work/VENUE/venue/ (one zone: work/VENUE/ZONE/); VENUE_STEPS:
#   ingest        venue-ingest: every zone validated, every tracking segment registered into V (markers + ICP)
#   refine        COLMAP BA from the registered ARKit poses, in the background while the splat trains (T+90 deadline)
#   drift_gate    waits for it; marker > 8 cm, BA p90 > 8 cm or seam > 5 cm fires; chooses the FINAL pose set
#   final_colmap final_train final_gate   dataset rebuilt from the final poses; splat reused only if trained on them
#   then fuse ... package from the final poses; package refuses inconsistent pose sets (namma poses-check)
# Env (M6): REFINE=colmap|off · REFINE_POSES=<pose set JSON to validate instead of running COLMAP> ·
#      EVENT_T0=<ISO or epoch: T, the first zone on the Mac; default: the venue's first ingest> ·
#      REFINE_DEADLINE_MIN=90 · UNTIL=<stage> (stop after it, exit 4; the next run resumes)
# Env: SPAWN=X,Z[,YAW_DEG] (scene-frame start position when the capture began outside the space, e.g. a doorway)
# Env: SEGMENTS=register|reference|all (register: segments registered like zones, M6; reference/all: the M4 policies)
#      TRAINER · STEPS · CAPTURE=<capture.json with tape measurements; never rescales>
#      PREVIEW=<previous train dir for the PSNR gate> · GATE_OVERRIDE=<reason> (continue past a failed quality gate;
#      the failure and the reason are recorded) · SCENES_ROOT · FROM=<stage> · FORCE=1
# A stage also reruns (with everything after it) when its recorded inputs or configuration changed
# (work/VENUE/ZONE/provenance.jsonl). Exit 3 = finished as far as possible but BLOCKED (e.g. no GPU).
#
# The whole body is inside main(), called on the last line together with exit: bash parses main fully before
# running it and never reads further, so editing this file while a job runs can't crash that job.
set -euo pipefail

ALL_STEPS="frames features mapper undistort txt train check_frame align clean grid layout verify tour plan views spz spz_mobile"
ALL_TOOLS="uv ffmpeg colmap brush splat-transform"
BUNDLE_STEPS="ingest colmap colmap_check train train_gate fuse align grid pois rooms layout verify tour plan views clean spz spz_mobile report package"
# M6 venue mode (every SEGMENTS=register run, one zone or several): refinement in parallel with training, the drift
# gate, then every pose-dependent artefact from the FINAL pose set. BUNDLE_STEPS = the legacy M4 path (reference|all).
VENUE_STEPS="ingest colmap colmap_check refine train train_gate drift_gate final_colmap final_train final_gate fuse align grid pois rooms layout verify tour plan views clean spz spz_mobile report package"

# External tools each step calls (`uv` runs the namma Python stages).
tools_for_step() {
  case $1 in
    frames) echo "uv ffmpeg" ;;
    features | undistort | txt) echo "colmap" ;;
    mapper) echo "colmap uv" ;;
    train) echo "brush" ;;
    spz) echo "splat-transform" ;;
    spz_mobile) echo "splat-transform uv" ;;
    *) echo "uv" ;;
  esac
}

tool_cmd() { if [[ $1 == brush ]]; then echo "$BRUSH"; else echo "$1"; fi; }

tool_found() {
  local cmd
  cmd=$(tool_cmd "$1")
  if [[ $cmd == */* ]]; then [[ -x $cmd ]]; else command -v "$cmd" >/dev/null 2>&1; fi
}

tool_version() {
  local cmd
  cmd=$(tool_cmd "$1")
  case $1 in
    ffmpeg) "$cmd" -version 2>/dev/null | head -1 | cut -d' ' -f1-3 ;;
    colmap) "$cmd" -h 2>/dev/null | grep -m1 -o 'COLMAP [0-9][0-9.]*' ;;
    *) "$cmd" --version 2>&1 | head -1 ;;  # some tools (splat-transform) print it on stderr
  esac || true
}

install_hint() {
  case $1 in
    uv) echo "macOS: brew install uv · Linux: curl -LsSf https://astral.sh/uv/install.sh | sh" ;;
    ffmpeg) echo "macOS: brew install ffmpeg · Linux: sudo apt install ffmpeg" ;;
    colmap) echo "macOS: brew install colmap · Linux: COLMAP 4.x from https://colmap.github.io/install.html (apt often ships 3.x, which uses different flags)" ;;
    brush) echo "Brush v0.3.0 release binary into tools/brush/ (macOS and Linux builds: https://github.com/ArthurBrussee/brush/releases/tag/v0.3.0), or set BRUSH=/path/to/brush" ;;
    splat-transform) echo "macOS and Linux: npm i -g @playcanvas/splat-transform" ;;
  esac
}

# --check: a found/missing table for every tool; exit 1 if any is missing.
check_only() {
  local t missing=0
  printf '%-16s %-8s %s\n' TOOL STATUS "VERSION / HOW TO INSTALL"
  for t in $ALL_TOOLS; do
    if tool_found "$t"; then
      printf '%-16s %-8s %s\n' "$t" found "$(tool_version "$t")"
    else
      printf '%-16s %-8s %s\n' "$t" MISSING "$(install_hint "$t")"
      missing=1
    fi
  done
  echo
  echo "Brush is looked up at BRUSH=$BRUSH. Verified versions and flags: docs/TOOLS.md"
  return $missing
}

# Mirrors step(): a step runs when forced (FORCE=1, or at/after FROM) or when it has no .done marker yet.
steps_to_run() {
  local s forced=$FORCE
  for s in $1; do
    [[ $s == "$FROM" ]] && forced=1
    if [[ $forced == 1 || ! -e "$W/.done_$s" ]]; then echo "$s"; fi
  done
}

# Stop before doing any work if a tool needed by a step that will run is missing.
check_tools() {
  local steps=$1 t s needers failed=0
  for t in $ALL_TOOLS; do
    tool_found "$t" && continue
    needers=""
    for s in $(steps_to_run "$steps") report; do
      [[ " $(tools_for_step "$s") " == *" $t "* ]] && needers="$needers $s"
    done
    [[ -z $needers ]] && continue
    if [[ $failed == 0 ]]; then echo "!! Missing tools, nothing was run:"; fi
    failed=1
    echo "   $t (needed by:$needers)"
    echo "      $(install_hint "$t")"
  done
  if [[ $failed == 1 ]]; then
    echo "   Verified versions and flags: docs/TOOLS.md · full table: ./scripts/reconstruct.sh --check"
    exit 1
  fi
}

# ---- ARKit bundle mode (M4; multi-zone venues and the drift gate: M6) ---------------------------------------------
bundle_main() {
  if [[ $# -lt 2 ]]; then echo "usage: $0 --bundle ZONE_DIR [ZONE_DIR ...] VENUE"; exit 2; fi
  local args=("$@")
  VENUE=${args[$((${#args[@]} - 1))]}
  ZONES=("${args[@]:0:$((${#args[@]} - 1))}")
  local z
  for z in "${ZONES[@]}"; do
    [[ -f $z/manifest.json ]] || { echo "!! $z has no manifest.json: not a capture bundle"; exit 1; }
  done
  NAMMA=(uv run --quiet --project pipeline namma)
  SCENES_ROOT=${SCENES_ROOT:-scenes}
  SEGMENTS=${SEGMENTS:-register}
  TRAINER=${TRAINER:-none}
  STEPS=${STEPS:-30000}
  FORCE=${FORCE:-0}
  FROM=${FROM:-}
  UNTIL=${UNTIL:-}
  CAPTURE=${CAPTURE:-}
  BRUSH=${BRUSH:-tools/brush/brush}
  REFINE=${REFINE:-}
  REFINE_POSES=${REFINE_POSES:-}
  REFINE_DEADLINE_MIN=${REFINE_DEADLINE_MIN:-90}
  # Venue mode (M6): every run with the default SEGMENTS=register, one zone or several, gets the same registration,
  # refinement, drift gate and final-pose stages (D-M6A-R2 M6R2-4). SEGMENTS=reference|all is the legacy M4 path
  # (one zone, no registration, no drift gate), kept for comparison only.
  if [[ $SEGMENTS == register ]]; then
    MODE=venue
    REFINE=${REFINE:-colmap}
  elif [[ ${#ZONES[@]} -gt 1 ]]; then
    echo "!! SEGMENTS=$SEGMENTS: a multi-zone venue always registers its segments"; exit 2
  else
    MODE=zone
    [[ -z $REFINE ]] || { echo "!! REFINE needs SEGMENTS=register (the M4 reference/all policies have no drift gate)"; exit 2; }
  fi
  case $REFINE in "" | colmap | off) ;; *) echo "!! REFINE=$REFINE is not colmap or off"; exit 2 ;; esac
  case $SEGMENTS in register | reference | all) ;; *) echo "!! SEGMENTS=$SEGMENTS is not register, reference or all"; exit 2 ;; esac
  BUNDLE=${ZONES[0]}
  if [[ $MODE == venue ]]; then
    STAGES=$VENUE_STEPS
    if [[ ${#ZONES[@]} -gt 1 ]]; then
      W=${WORK:-work/$VENUE/venue}
    else
      ZONE=$(uv run --quiet --project pipeline python -c "import json,sys; print(json.load(open(sys.argv[1])).get('zone','zone-1'))" "$BUNDLE/manifest.json")
      W=${WORK:-work/$VENUE/$ZONE}
    fi
    BARG=-
  else
    STAGES=$BUNDLE_STEPS
    ZONE=$(uv run --quiet --project pipeline python -c "import json,sys; print(json.load(open(sys.argv[1])).get('zone','zone-1'))" "$BUNDLE/manifest.json")
    W=${WORK:-work/$VENUE/$ZONE}
    BARG=$BUNDLE
  fi
  OUT=${OUT:-$W/scene}
  ING=$W/ingest.json
  DS=$W/dataset
  TR=$W/train
  if [[ $MODE == venue ]]; then FINAL=$W/final.json; DSF=$W/dataset-final; TRF=$W/train-final; else FINAL=$ING; DSF=$DS; TRF=$TR; fi
  for z in $FROM $UNTIL; do
    if [[ " $STAGES " != *" $z "* ]]; then echo "!! FROM/UNTIL=$z is not a bundle stage ($STAGES)"; exit 2; fi
  done
  mkdir -p "$W" "$OUT"
  T0=$(date +%s)
  PREV=$(ls -d "$SCENES_ROOT/$VENUE"/v* 2>/dev/null | sed 's/.*\/v//' | sort -n | tail -1 || true)
  # Grid pinning applies only inside one venue's scene lineage (D-GRID G-5, M5-A). NEW_LINEAGE=1 starts a new lineage:
  # no pinning, and the package records a new lineage id instead of joining the latest version's.
  NEW_LINEAGE=${NEW_LINEAGE:-0}
  PINNED=${PREV:+$SCENES_ROOT/$VENUE/v$PREV/scene.json}
  [[ $NEW_LINEAGE == 1 ]] && PINNED=""
  echo "-- ${#ZONES[@]} zone bundle(s) -> venue $VENUE ($MODE mode${REFINE:+, refinement $REFINE}); work $W; staging $OUT; trainer $TRAINER${PINNED:+; grid pinned to $PINNED}"

  # Declared inputs (files whose change makes a stage stale) and configuration of every stage.
  inputs_of() {
    case $1 in
      ingest) local m=""; for z in "${ZONES[@]}"; do m="$m $z/manifest.json"; done; echo "$m" ;;
      colmap) echo "$ING" ;;
      colmap_check) echo "$DS/sparse/0/cameras.txt $DS/sparse/0/images.txt $DS/sparse/0/points3D.txt" ;;
      refine) echo "$ING $DS/sparse/0/images.txt ${REFINE_POSES}" ;;
      train) echo "$DS/sparse/0/cameras.txt $DS/sparse/0/images.txt $DS/sparse/0/points3D.txt" ;;
      train_gate) echo "$TR/raw.ply $TR/metrics.json" ;;
      drift_gate) echo "$ING $W/registration.json $W/refine/refinement.json" ;;
      final_colmap) echo "$FINAL" ;;
      final_train) echo "$DSF/sparse/0/cameras.txt $DSF/sparse/0/images.txt $DSF/sparse/0/points3D.txt $TR/raw.ply $TR/pose_set.json" ;;
      final_gate) echo "$TRF/raw.ply $TRF/metrics.json" ;;
      fuse) echo "$FINAL" ;;
      align) echo "$W/fused.ply $FINAL" ;;
      grid) echo "$W/fused.ply $W/align.json $OUT/edits.json $TRF/raw.ply ${PINNED}" ;;
      pois) echo "$OUT/grid.png $OUT/height.png $OUT/edits.json $W/align.json $OUT/pois.manual.json $FINAL" ;;
      rooms) echo "$OUT/pois.json $OUT/grid.png" ;;
      layout) echo "$W/fused.ply $OUT/grid.png $DSF/sparse/0/images.txt $W/align.json" ;;
      verify) echo "$OUT/layout.json ${CAPTURE}" ;;
      tour) echo "$DSF/sparse/0/images.txt $W/align.json $OUT/grid.png $OUT/height.png" ;;
      views) echo "$DSF/sparse/0/images.txt $W/align.json" ;;
      plan) echo "$OUT/layout.json $OUT/grid.png $W/align.json" ;;
      clean) echo "$TRF/raw.ply $W/align.json" ;;
      spz | spz_mobile) echo "$W/clean.ply" ;;
      *) echo "" ;;
    esac
  }
  config_of() {
    case $1 in
      ingest) echo "SEGMENTS=$SEGMENTS ZONES=${#ZONES[@]}" ;;
      refine) echo "REFINE=$REFINE" ;;
      train | final_train) echo "TRAINER=$TRAINER STEPS=$STEPS GSPLAT_PROFILE=${GSPLAT_PROFILE:-arkit}" ;;
      align) echo "SPAWN=${SPAWN:-}" ;;
      train_gate | final_gate) echo "GATE_OVERRIDE=${GATE_OVERRIDE:-}" ;;
      *) echo "" ;;
    esac
  }
  # bstep NAME CMD...: runs when forced (FORCE, FROM, or an earlier stage ran because it was stale) or when its
  # provenance says its inputs/config changed; records provenance and seconds afterwards. UNTIL=<stage> stops the
  # run after that stage (exit 4): an interrupted run, resumed by the next call exactly where it stopped.
  bstep() {
    local name=$1 ins cfg
    shift
    [[ $name == "$FROM" ]] && FORCE=1
    ins=$(inputs_of "$name")
    cfg=$(config_of "$name")
    # shellcheck disable=SC2086
    if [[ $FORCE != 1 && -e "$W/.done_$name" ]] && ! "${NAMMA[@]}" provenance stale --work "$W" --step "$name" --inputs $ins --config $cfg; then
      echo "-- $name: done earlier, inputs unchanged (skip)"
    else
      FORCE=1  # every later stage depends on this one's outputs
      echo "== $name"
      rm -f "$W/.done_$name"
      local t
      t=$(date +%s)
      "$@"
      echo "$name $(($(date +%s) - t))" >>"$W/timings.txt"
      touch "$W/.done_$name"
      # shellcheck disable=SC2086
      "${NAMMA[@]}" provenance record --work "$W" --step "$name" --inputs $ins --config $cfg
    fi
    if [[ -n $UNTIL && $name == "$UNTIL" ]]; then
      echo "-- stopped after $name (UNTIL=$UNTIL): rerun without UNTIL to continue"
      exit 4
    fi
  }
  have_splat() { [[ -s ${1:-$TRF}/raw.ply ]]; }
  pose_id() { uv run --quiet --project pipeline python -c "import json,sys; from namma.bundle import pose_set_id; print(pose_set_id(json.load(open(sys.argv[1]))))" "$1"; }

  b_ingest() {
    if [[ $MODE == venue ]]; then
      "${NAMMA[@]}" event-clock --work "$W" --minutes "$REFINE_DEADLINE_MIN" >/dev/null
      "${NAMMA[@]}" venue-ingest "${ZONES[@]}" --venue "$VENUE" --out "$ING" --registration "$W/registration.json"
    else
      "${NAMMA[@]}" bundle-ingest "$BUNDLE" --segments "$SEGMENTS" --out "$ING"
    fi
  }
  b_colmap() {
    local stats=$W/colmap.json
    [[ $MODE == venue ]] && stats=$W/colmap-registered.json
    "${NAMMA[@]}" colmap-model "$BARG" --ingest "$ING" --dataset "$DS" --stats "$stats"
  }
  b_colmap_check() {
    local rc=0
    "${NAMMA[@]}" colmap-verify "$DS/sparse/0" --out "$W/colmap_verify.json" || rc=$?
    if [[ $rc == 3 ]]; then echo "BLOCKED: colmap not installed" >"$W/colmap_check_status.txt"; elif [[ $rc != 0 ]]; then exit "$rc"; else rm -f "$W/colmap_check_status.txt"; fi
  }
  # Refinement runs in the background while the splat trains on the registered ARKit poses (Architecture 5.4); the
  # drift_gate stage waits for it, never beyond the T+90 deadline (refine.py event clock).
  b_refine() {
    rm -rf "$W/refine" && mkdir -p "$W/refine"
    DEADLINE=$("${NAMMA[@]}" event-clock --work "$W" --minutes "$REFINE_DEADLINE_MIN")
    if [[ $REFINE == off ]]; then
      echo '{"version": 1, "status": "disabled", "reason": "REFINE=off"}' >"$W/refine/refinement.json"; return
    fi
    local imp=()
    [[ -n $REFINE_POSES ]] && imp=(--import-poses "$REFINE_POSES")
    nohup "${NAMMA[@]}" refine --ingest "$ING" --dataset "$DS" --out "$W/refine" --deadline "$DEADLINE" ${imp[@]+"${imp[@]}"} \
      >"$W/refine/refine.log" 2>&1 &
    echo $! >"$W/refine/pid"
    echo "-- refinement started in the background (pid $(cat "$W/refine/pid"), deadline $(date -r "${DEADLINE%.*}" '+%H:%M:%S'))"
  }
  # train_into DATASET DIR STATUSFILE: one training run (the M4 trainers), recording the pose set it trained on.
  train_into() {
    local ds=$1 dir=$2 status=$3 rc=0
    rm -rf "$dir" && mkdir -p "$dir"
    case $TRAINER in
      none)
        echo "BLOCKED: no trainer configured (TRAINER=gsplat-kaggle|gsplat-runpod|gsplat-modal|gsplat-local|brush)" | tee "$status"
        return ;;
      gsplat-*)
        python3 scripts/train/gsplat_job.py prepare "$ds" --profile "${GSPLAT_PROFILE:-arkit}" --steps "$STEPS" --out "$dir" >/dev/null
        KAGGLE_NAME="$VENUE-$(basename "$W")" python3 scripts/train/gsplat_job.py run "$dir/job.json" --provider "${TRAINER#gsplat-}" || rc=$? ;;
      pointsplat)
        # M9-A rehearsal only: refused for real captures; labelled; no metrics, so the quality gate cannot pass
        "${NAMMA[@]}" rehearsal-splat "$ds" "$dir" --ingest "$ING" || exit 2 ;;
      brush)
        if [[ ! -x $BRUSH ]]; then
          echo "BLOCKED: Brush not found at $BRUSH" | tee "$status"; return
        fi
        "$BRUSH" "$ds" --total-steps "$STEPS" --max-splats 1500000 --export-every "$STEPS" \
          --export-path "$dir" --export-name raw.ply --eval-every 1000000 >"$dir/brush.log" 2>&1 || rc=$? ;;
      *) echo "!! TRAINER=$TRAINER is not one of none, gsplat-kaggle, gsplat-sagemaker, gsplat-runpod, gsplat-modal, gsplat-local, brush (pointsplat: synthetic rehearsals only)"; exit 2 ;;
    esac
    if [[ $rc == 3 ]]; then
      echo "BLOCKED: $TRAINER is not available on this machine" >"$status"; return
    elif [[ $rc != 0 ]]; then
      echo "FAILED: $TRAINER exited $rc" >"$status"; exit "$rc"
    fi
    if have_splat "$dir"; then
      if [[ $TRAINER == pointsplat ]]; then
        echo "SYNTHETIC rehearsal stand-in: point splat from the dataset's LiDAR points, NOT trained (no metrics; gate cannot pass)" >"$status"
      else
        echo "trained: $TRAINER, $STEPS steps$([[ $TRAINER == brush ]] && echo ' (Brush fallback: no depth supervision, no pose/appearance optimisation)')" >"$status"
      fi
      python3 -c 'import json,sys; s=json.load(open(sys.argv[1])); json.dump({"poseSetId": s.get("poseSetId"), "dataset": sys.argv[2]}, open(sys.argv[3], "w"))' \
        "$(dataset_stats "$ds")" "$ds" "$dir/pose_set.json"
    else
      echo "FAILED: $TRAINER produced no raw.ply" >"$status"; exit 1
    fi
  }
  dataset_stats() { if [[ $1 == "$DS" && $MODE == venue ]]; then echo "$W/colmap-registered.json"; else echo "$W/colmap.json"; fi; }
  b_train() { train_into "$DS" "$TR" "$W/train_status.txt"; }
  gate_on() {
    local dir=$1 rc=0
    if ! have_splat "$dir"; then echo "-- quality gate: no trained splat in $dir (skip)"; return; fi
    python3 scripts/train/gsplat_job.py gate "$dir" ${PREVIEW:+--preview "$PREVIEW"} --out "$dir/gate.json" || rc=$?
    if [[ $rc != 0 && -n ${GATE_OVERRIDE:-} ]]; then
      # Like the app's QA overrides: an explicit reason, recorded; the gate itself stays failed.
      python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["override"]={"reason": sys.argv[2]}; json.dump(d, open(p,"w"), indent=1)' \
        "$dir/gate.json" "$GATE_OVERRIDE"
      echo "!! quality gate FAILED, continuing on GATE_OVERRIDE: $GATE_OVERRIDE (recorded in gate.json, report, build.json)"
    elif [[ $rc != 0 ]]; then
      echo "!! quality gate failed: retrain (see $dir/gate.json), or set GATE_OVERRIDE=<reason> to continue on record"
      exit "$rc"
    fi
  }
  b_train_gate() { gate_on "$TR"; }
  b_drift_gate() {
    local pid deadline
    deadline=$("${NAMMA[@]}" event-clock --work "$W" --minutes "$REFINE_DEADLINE_MIN")
    pid=$(cat "$W/refine/pid" 2>/dev/null || true)
    while [[ -n $pid ]] && kill -0 "$pid" 2>/dev/null; do
      if (($(date +%s) >= ${deadline%.*})); then
        echo "!! T+$REFINE_DEADLINE_MIN deadline reached: stopping the refinement (pid $pid)"
        kill "$pid" 2>/dev/null || true; sleep 1; pkill -P "$pid" 2>/dev/null || true
        break
      fi
      sleep 2
    done
    if [[ ! -f $W/refine/refinement.json && $REFINE != off ]] && (($(date +%s) < ${deadline%.*})); then
      # interrupted run (no live process, no result): refine now, still bounded by the same deadline
      local imp=()
      [[ -n $REFINE_POSES ]] && imp=(--import-poses "$REFINE_POSES")
      echo "-- no refinement result and no running refinement: refining now (deadline unchanged)"
      "${NAMMA[@]}" refine --ingest "$ING" --dataset "$DS" --out "$W/refine" --deadline "$deadline" ${imp[@]+"${imp[@]}"} >>"$W/refine/refine.log" 2>&1 || true
    fi
    [[ -f $W/refine/refine.log ]] && grep '^refine:' "$W/refine/refine.log" | tail -1
    "${NAMMA[@]}" drift-gate --ingest "$ING" --registration "$W/registration.json" --refinement "$W/refine/refinement.json" \
      --deadline "$deadline" --out "$FINAL" --record "$W/drift_gate.json"
  }
  # Every pose-dependent artefact is rebuilt from raw observations with the FINAL poses (Invariant 1): the dataset
  # always; the splat is reused only when it was trained on exactly the final pose set, otherwise retrained.
  b_final_colmap() { "${NAMMA[@]}" colmap-model - --ingest "$FINAL" --dataset "$DSF" --stats "$W/colmap.json"; }
  b_final_train() {
    local want have
    want=$(pose_id "$FINAL")
    have=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("poseSetId"))' "$TR/pose_set.json" 2>/dev/null || echo none)
    if [[ $want == "$have" ]] && have_splat "$TR"; then
      rm -rf "$TRF" && cp -R "$TR" "$TRF"
      echo "reused: the splat in $TR was trained on the final pose set $want" >"$W/train_final_status.txt"
      cat "$W/train_status.txt" >>"$W/train_final_status.txt"
      return
    fi
    echo "-- final pose set $want differs from the training pose set $have: training on the final poses"
    train_into "$DSF" "$TRF" "$W/train_final_status.txt"
  }
  b_final_gate() { gate_on "$TRF"; }
  b_fuse() { "${NAMMA[@]}" fuse "$BARG" --ingest "$FINAL" --out "$W/fused.ply" --stats "$W/fuse.json"; }
  b_align() {
    "${NAMMA[@]}" align-arkit "$BARG" --ingest "$FINAL" --fused "$W/fused.ply" --scene "$OUT/scene.json" \
      --name "$VENUE" --stats "$W/align.json" $([[ ${FLOOR_CHECK:-1} == 0 ]] && echo --skip-floor-check) ${SPAWN:+--spawn "$SPAWN"}
  }
  b_grid() {
    "${NAMMA[@]}" grid-arkit "$BARG" --ingest "$FINAL" --fused "$W/fused.ply" --scene "$OUT/scene.json" \
      --out-png "$OUT/grid.png" --edits "$OUT/edits.json" --pinned "${PINNED:-}" \
      --splat "$(have_splat && echo "$TRF/raw.ply")" --stats "$W/grid.json" --height-out "$W/height/height.png"
  }
  b_pois() {
    "${NAMMA[@]}" pois "$BARG" --ingest "$FINAL" --scene "$OUT/scene.json" --out "$OUT/pois.json" \
      --report "$W/pois_report.json"
    if [[ $MODE == venue ]]; then
      "${NAMMA[@]}" ar-prep --ingest "$FINAL" --registration "$W/registration.json" --scene "$OUT/scene.json" \
        --out "$W/ar.json" --package-dir "$OUT"
    fi
  }
  b_rooms() { "${NAMMA[@]}" rooms --scene "$OUT/scene.json" --pois "$OUT/pois.json" --out "$W/rooms.suggested.json"; }
  b_layout() {
    "${NAMMA[@]}" layout --fused "$W/fused.ply" --scene "$OUT/scene.json" --images "$DSF/sparse/0/images.txt" \
      --out "$OUT/layout.json"
  }
  b_verify() { "${NAMMA[@]}" verify-scale --scene "$OUT/scene.json" --capture "$CAPTURE" --correct 0 --out "$W/scale.json"; }
  b_tour() { "${NAMMA[@]}" tour --images "$DSF/sparse/0/images.txt" --scene "$OUT/scene.json" --out "$OUT/tour.json"; }
  b_plan() { "${NAMMA[@]}" plan --scene "$OUT/scene.json" --out "$OUT/plan.svg"; }
  b_views() {
    "${NAMMA[@]}" views --images "$DSF/sparse/0/images.txt" --cameras "$DSF/sparse/0/cameras.txt" \
      --image-dir "$DSF/images" --scene "$OUT/scene.json" --out-dir "$OUT"
  }
  b_clean() {
    if ! have_splat; then echo "-- clean: no trained splat (skip)"; rm -f "$W/clean.ply"; return; fi
    "${NAMMA[@]}" clean --ply "$TRF/raw.ply" --scene "$OUT/scene.json" --images "$DSF/sparse/0/images.txt" \
      --points3d "$DSF/sparse/0/points3D.txt" --stats "$W/clean.json" --out "$W/clean.ply"
  }
  b_spz() {
    if [[ ! -s $W/clean.ply ]]; then echo "-- spz: no splat (skip)"; rm -f "$OUT/splat.spz"; return; fi
    splat-transform -w -q --spz-version 3 "$W/clean.ply" --filter-nan --filter-harmonics "${SH_BANDS:-3}" "$OUT/splat.spz"
  }
  b_spz_mobile() {
    if [[ ! -s $W/clean.ply ]]; then echo "-- spz_mobile: no splat (skip)"; rm -f "$OUT/splat-mobile.spz"; return; fi
    splat-transform -w -q "$W/clean.ply" -d 500000 "$W/mobile.ply"
    splat-transform -w -q --spz-version 3 "$W/mobile.ply" --filter-nan --filter-harmonics 1 "$OUT/splat-mobile.spz"
    "${NAMMA[@]}" set-mobile-splat --scene "$OUT/scene.json" --url splat-mobile.spz
  }
  b_report() {
    if [[ $MODE == venue ]]; then  # recorded for the report; the package stage checks again before packaging
      "${NAMMA[@]}" poses-check --work "$W" --final "$FINAL" --train "$TRF" --dataset-stats "$W/colmap.json" \
        --out "$W/pose_consistency.json" || true
    fi
    "${NAMMA[@]}" report --work "$W" --scene-dir "$OUT" --out "$W/report.md" >/dev/null && echo "report: $W/report.md"
  }
  b_package() {
    local rc=0
    if [[ $(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("kind",""))' "$FINAL") == venue ]]; then
      # never combine a splat, geometry or POIs built from different pose sets
      "${NAMMA[@]}" poses-check --work "$W" --final "$FINAL" --train "$TRF" --dataset-stats "$W/colmap.json" \
        --out "$W/pose_consistency.json" || { echo "FAILED: pose sets are inconsistent" >"$W/package_status.txt"; exit 1; }
    fi
    "${NAMMA[@]}" package --scene-dir "$OUT" --venue "$VENUE" --scenes-root "$SCENES_ROOT" --work "$W" \
      $([[ $NEW_LINEAGE == 1 ]] && echo --new-lineage) || rc=$?
    if [[ $rc == 3 ]]; then
      echo "BLOCKED: no package (needs a real trained splat)" >"$W/package_status.txt"
    elif [[ $rc != 0 ]]; then
      echo "FAILED" >"$W/package_status.txt"; exit "$rc"
    else
      echo "created: $(ls -d "$SCENES_ROOT/$VENUE"/v* | sort -t v -k2 -n | tail -1)" >"$W/package_status.txt"
    fi
  }

  local s
  for s in $STAGES; do
    bstep "$s" "b_$s"
  done
  echo
  echo "total this run: $((($(date +%s) - T0) / 60)) min (per-step seconds in $W/timings.txt); report: $W/report.md"
  # BLOCKED is a durable state (status files), so a rerun that skips every stage still reports it.
  local f blocked=""
  for f in train_status train_final_status colmap_check_status package_status; do
    if [[ -f $W/$f.txt ]] && grep -q '^BLOCKED' "$W/$f.txt"; then blocked="$blocked ${f%_status}: $(head -1 "$W/$f.txt");"; fi
  done
  if [[ -n $blocked ]]; then
    echo "BLOCKED:$blocked"
    echo "Everything that does not need a trained splat was built in $OUT; no package was made without one."
    return 3
  fi
  echo "package: $(cat "$W/package_status.txt")"
}

main() {
  if [[ $# -gt 2 ]]; then
    echo "!! several zone bundles given: multi-zone registration is M6; M4 reconstructs one zone (--bundle ZONE VENUE)"
    exit 2
  fi
  BUNDLE=${1:?usage: $0 --bundle ZONE_DIR VENUE}
  VENUE=${2:?usage: $0 --bundle ZONE_DIR VENUE}
  [[ -f $BUNDLE/manifest.json ]] || { echo "!! $BUNDLE has no manifest.json: not a capture bundle"; exit 1; }
  NAMMA=(uv run --quiet --project pipeline namma)
  ZONE=$(uv run --quiet --project pipeline python -c "import json,sys; print(json.load(open(sys.argv[1])).get('zone','zone-1'))" "$BUNDLE/manifest.json")
  W=${WORK:-work/$VENUE/$ZONE}
  OUT=${OUT:-$W/scene}
  SCENES_ROOT=${SCENES_ROOT:-scenes}
  SEGMENTS=${SEGMENTS:-reference}
  TRAINER=${TRAINER:-none}
  STEPS=${STEPS:-30000}
  FORCE=${FORCE:-0}
  FROM=${FROM:-}
  CAPTURE=${CAPTURE:-}
  BRUSH=${BRUSH:-tools/brush/brush}
  if [[ -n $FROM && " $BUNDLE_STEPS " != *" $FROM "* ]]; then echo "!! FROM=$FROM is not a bundle stage ($BUNDLE_STEPS)"; exit 2; fi
  mkdir -p "$W" "$OUT"
  T0=$(date +%s)
  PREV=$(ls -d "$SCENES_ROOT/$VENUE"/v* 2>/dev/null | sed 's/.*\/v//' | sort -n | tail -1 || true)
  # Grid pinning applies only inside one venue's scene lineage (D-GRID G-5, M5-A). NEW_LINEAGE=1 starts a new lineage:
  # no pinning, and the package records a new lineage id instead of joining the latest version's.
  NEW_LINEAGE=${NEW_LINEAGE:-0}
  PINNED=${PREV:+$SCENES_ROOT/$VENUE/v$PREV/scene.json}
  [[ $NEW_LINEAGE == 1 ]] && PINNED=""
  echo "-- bundle $BUNDLE -> venue $VENUE, $ZONE; work $W; staging $OUT; trainer $TRAINER${PINNED:+; grid pinned to $PINNED}"

  # Declared inputs (files whose change makes a stage stale) and configuration of every stage.
  inputs_of() {
    case $1 in
      ingest) echo "$BUNDLE/manifest.json" ;;
      colmap) echo "$W/ingest.json" ;;
      colmap_check) echo "$W/dataset/sparse/0/cameras.txt $W/dataset/sparse/0/images.txt $W/dataset/sparse/0/points3D.txt" ;;
      train) echo "$W/dataset/sparse/0/cameras.txt $W/dataset/sparse/0/images.txt $W/dataset/sparse/0/points3D.txt" ;;
      train_gate) echo "$W/train/raw.ply $W/train/metrics.json" ;;
      fuse) echo "$W/ingest.json" ;;
      align) echo "$W/fused.ply $W/ingest.json" ;;
      grid) echo "$W/fused.ply $W/align.json $OUT/edits.json $W/train/raw.ply ${PINNED}" ;;
      pois) echo "$OUT/grid.png $OUT/height.png $OUT/edits.json $W/align.json $OUT/pois.manual.json $W/ingest.json" ;;
      rooms) echo "$OUT/pois.json $OUT/grid.png" ;;
      layout) echo "$W/fused.ply $OUT/grid.png" ;;
      verify) echo "$OUT/layout.json ${CAPTURE}" ;;
      tour) echo "$W/dataset/sparse/0/images.txt $W/align.json $OUT/grid.png $OUT/height.png" ;;
      views) echo "$W/dataset/sparse/0/images.txt $W/align.json" ;;
      plan) echo "$OUT/layout.json $OUT/grid.png" ;;
      clean) echo "$W/train/raw.ply $W/align.json" ;;
      spz | spz_mobile) echo "$W/clean.ply" ;;
      *) echo "" ;;
    esac
  }
  config_of() {
    case $1 in
      ingest) echo "SEGMENTS=$SEGMENTS" ;;
      train) echo "TRAINER=$TRAINER STEPS=$STEPS GSPLAT_PROFILE=${GSPLAT_PROFILE:-arkit}" ;;
      align) echo "SPAWN=${SPAWN:-}" ;;
      train_gate) echo "GATE_OVERRIDE=${GATE_OVERRIDE:-}" ;;
      *) echo "" ;;
    esac
  }
  # bstep NAME CMD...: runs when forced (FORCE, FROM, or an earlier stage ran because it was stale) or when its
  # provenance says its inputs/config changed; records provenance and seconds afterwards.
  bstep() {
    local name=$1 ins cfg
    shift
    [[ $name == "$FROM" ]] && FORCE=1
    ins=$(inputs_of "$name")
    cfg=$(config_of "$name")
    # shellcheck disable=SC2086
    if [[ $FORCE != 1 && -e "$W/.done_$name" ]] && ! "${NAMMA[@]}" provenance stale --work "$W" --step "$name" --inputs $ins --config $cfg; then
      echo "-- $name: done earlier, inputs unchanged (skip)"
      return
    fi
    FORCE=1  # every later stage depends on this one's outputs
    echo "== $name"
    local t
    t=$(date +%s)
    "$@"
    echo "$name $(($(date +%s) - t))" >>"$W/timings.txt"
    touch "$W/.done_$name"
    # shellcheck disable=SC2086
    "${NAMMA[@]}" provenance record --work "$W" --step "$name" --inputs $ins --config $cfg
  }
  have_splat() { [[ -s $W/train/raw.ply ]]; }

  b_ingest() { "${NAMMA[@]}" bundle-ingest "$BUNDLE" --segments "$SEGMENTS" --out "$W/ingest.json"; }
  b_colmap() { "${NAMMA[@]}" colmap-model "$BUNDLE" --ingest "$W/ingest.json" --dataset "$W/dataset" --stats "$W/colmap.json"; }
  b_colmap_check() {
    local rc=0
    "${NAMMA[@]}" colmap-verify "$W/dataset/sparse/0" --out "$W/colmap_verify.json" || rc=$?
    if [[ $rc == 3 ]]; then echo "BLOCKED: colmap not installed" >"$W/colmap_check_status.txt"; elif [[ $rc != 0 ]]; then exit "$rc"; else rm -f "$W/colmap_check_status.txt"; fi
  }
  b_train() {
    rm -rf "$W/train" && mkdir -p "$W/train"
    local rc=0
    case $TRAINER in
      none)
        echo "BLOCKED: no trainer configured (TRAINER=gsplat-kaggle|gsplat-runpod|gsplat-modal|gsplat-local|brush)" | tee "$W/train_status.txt"
        return ;;
      gsplat-*)
        python3 scripts/train/gsplat_job.py prepare "$W/dataset" --profile "${GSPLAT_PROFILE:-arkit}" --steps "$STEPS" --out "$W/train" >/dev/null
        KAGGLE_NAME="$VENUE-$ZONE" python3 scripts/train/gsplat_job.py run "$W/train/job.json" --provider "${TRAINER#gsplat-}" || rc=$? ;;
      brush)
        if [[ ! -x $BRUSH ]]; then
          echo "BLOCKED: Brush not found at $BRUSH" | tee "$W/train_status.txt"; return
        fi
        "$BRUSH" "$W/dataset" --total-steps "$STEPS" --max-splats 1500000 --export-every "$STEPS" \
          --export-path "$W/train" --export-name raw.ply --eval-every 1000000 >"$W/train/brush.log" 2>&1 || rc=$? ;;
      *) echo "!! TRAINER=$TRAINER is not one of none, gsplat-kaggle, gsplat-sagemaker, gsplat-runpod, gsplat-modal, gsplat-local, brush (pointsplat: synthetic rehearsals only)"; exit 2 ;;
    esac
    if [[ $rc == 3 ]]; then
      echo "BLOCKED: $TRAINER is not available on this machine" >"$W/train_status.txt"; return
    elif [[ $rc != 0 ]]; then
      echo "FAILED: $TRAINER exited $rc" >"$W/train_status.txt"; exit "$rc"
    fi
    if have_splat; then
      echo "trained: $TRAINER, $STEPS steps$([[ $TRAINER == brush ]] && echo ' (Brush fallback: no depth supervision, no pose/appearance optimisation)')" >"$W/train_status.txt"
    else
      echo "FAILED: $TRAINER produced no raw.ply" >"$W/train_status.txt"; exit 1
    fi
  }
  b_train_gate() {
    if ! have_splat; then echo "-- train_gate: no trained splat (skip)"; return; fi
    local rc=0
    python3 scripts/train/gsplat_job.py gate "$W/train" ${PREVIEW:+--preview "$PREVIEW"} --out "$W/train/gate.json" || rc=$?
    if [[ $rc != 0 && -n ${GATE_OVERRIDE:-} ]]; then
      # Like the app's QA overrides: an explicit reason, recorded; the gate itself stays failed.
      python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["override"]={"reason": sys.argv[2]}; json.dump(d, open(p,"w"), indent=1)' \
        "$W/train/gate.json" "$GATE_OVERRIDE"
      echo "!! quality gate FAILED, continuing on GATE_OVERRIDE: $GATE_OVERRIDE (recorded in gate.json, report, build.json)"
    elif [[ $rc != 0 ]]; then
      echo "!! quality gate failed: retrain (see $W/train/gate.json), or set GATE_OVERRIDE=<reason> to continue on record"
      exit "$rc"
    fi
  }
  b_fuse() { "${NAMMA[@]}" fuse "$BUNDLE" --ingest "$W/ingest.json" --out "$W/fused.ply" --stats "$W/fuse.json"; }
  b_align() {
    "${NAMMA[@]}" align-arkit "$BUNDLE" --ingest "$W/ingest.json" --fused "$W/fused.ply" --scene "$OUT/scene.json" \
      --name "$VENUE" --stats "$W/align.json" $([[ ${FLOOR_CHECK:-1} == 0 ]] && echo --skip-floor-check) ${SPAWN:+--spawn "$SPAWN"}
  }
  b_grid() {
    "${NAMMA[@]}" grid-arkit "$BUNDLE" --ingest "$W/ingest.json" --fused "$W/fused.ply" --scene "$OUT/scene.json" \
      --out-png "$OUT/grid.png" --edits "$OUT/edits.json" --pinned "${PINNED:-}" \
      --splat "$(have_splat && echo "$W/train/raw.ply")" --stats "$W/grid.json" --height-out "$W/height/height.png"
  }
  b_pois() {
    "${NAMMA[@]}" pois "$BUNDLE" --ingest "$W/ingest.json" --scene "$OUT/scene.json" --out "$OUT/pois.json" \
      --report "$W/pois_report.json"
  }
  b_rooms() { "${NAMMA[@]}" rooms --scene "$OUT/scene.json" --pois "$OUT/pois.json" --out "$W/rooms.suggested.json"; }
  b_layout() {
    "${NAMMA[@]}" layout --fused "$W/fused.ply" --scene "$OUT/scene.json" --images "$W/dataset/sparse/0/images.txt" \
      --out "$OUT/layout.json"
  }
  b_verify() { "${NAMMA[@]}" verify-scale --scene "$OUT/scene.json" --capture "$CAPTURE" --correct 0 --out "$W/scale.json"; }
  b_tour() { "${NAMMA[@]}" tour --images "$W/dataset/sparse/0/images.txt" --scene "$OUT/scene.json" --out "$OUT/tour.json"; }
  b_plan() { "${NAMMA[@]}" plan --scene "$OUT/scene.json" --out "$OUT/plan.svg"; }
  b_views() {
    "${NAMMA[@]}" views --images "$W/dataset/sparse/0/images.txt" --cameras "$W/dataset/sparse/0/cameras.txt" \
      --image-dir "$W/dataset/images" --scene "$OUT/scene.json" --out-dir "$OUT"
  }
  b_clean() {
    if ! have_splat; then echo "-- clean: no trained splat (skip)"; rm -f "$W/clean.ply"; return; fi
    "${NAMMA[@]}" clean --ply "$W/train/raw.ply" --scene "$OUT/scene.json" --images "$W/dataset/sparse/0/images.txt" \
      --points3d "$W/dataset/sparse/0/points3D.txt" --stats "$W/clean.json" --out "$W/clean.ply"
  }
  b_spz() {
    if [[ ! -s $W/clean.ply ]]; then echo "-- spz: no splat (skip)"; rm -f "$OUT/splat.spz"; return; fi
    splat-transform -w -q --spz-version 3 "$W/clean.ply" --filter-nan --filter-harmonics "${SH_BANDS:-3}" "$OUT/splat.spz"
  }
  b_spz_mobile() {
    if [[ ! -s $W/clean.ply ]]; then echo "-- spz_mobile: no splat (skip)"; rm -f "$OUT/splat-mobile.spz"; return; fi
    splat-transform -w -q "$W/clean.ply" -d 500000 "$W/mobile.ply"
    splat-transform -w -q --spz-version 3 "$W/mobile.ply" --filter-nan --filter-harmonics 1 "$OUT/splat-mobile.spz"
    "${NAMMA[@]}" set-mobile-splat --scene "$OUT/scene.json" --url splat-mobile.spz
  }
  b_report() {
    if [[ $MODE == venue ]]; then  # recorded for the report; the package stage checks again before packaging
      "${NAMMA[@]}" poses-check --work "$W" --final "$FINAL" --train "$TRF" --dataset-stats "$W/colmap.json" \
        --out "$W/pose_consistency.json" || true
    fi
    "${NAMMA[@]}" report --work "$W" --scene-dir "$OUT" --out "$W/report.md" >/dev/null && echo "report: $W/report.md"
  }
  b_package() {
    local rc=0
    "${NAMMA[@]}" package --scene-dir "$OUT" --venue "$VENUE" --scenes-root "$SCENES_ROOT" --work "$W" \
      $([[ $NEW_LINEAGE == 1 ]] && echo --new-lineage) || rc=$?
    if [[ $rc == 3 ]]; then
      echo "BLOCKED: no package (needs a real trained splat)" >"$W/package_status.txt"
    elif [[ $rc != 0 ]]; then
      echo "FAILED" >"$W/package_status.txt"; exit "$rc"
    else
      echo "created: $(ls -d "$SCENES_ROOT/$VENUE"/v* | sort -t v -k2 -n | tail -1)" >"$W/package_status.txt"
    fi
  }

  local s
  for s in $BUNDLE_STEPS; do
    bstep "$s" "b_$s"
  done
  echo
  echo "total this run: $((($(date +%s) - T0) / 60)) min (per-step seconds in $W/timings.txt); report: $W/report.md"
  # BLOCKED is a durable state (status files), so a rerun that skips every stage still reports it.
  local f blocked=""
  for f in train_status colmap_check_status package_status; do
    if [[ -f $W/$f.txt ]] && grep -q '^BLOCKED' "$W/$f.txt"; then blocked="$blocked ${f%_status}: $(cat "$W/$f.txt");"; fi
  done
  if [[ -n $blocked ]]; then
    echo "BLOCKED:$blocked"
    echo "Everything that does not need a trained splat was built in $OUT; no package was made without one."
    return 3
  fi
  echo "package: $(cat "$W/package_status.txt")"
}

main() {
  ROOT="$(cd "$(dirname "$0")/.." && pwd)"
  cd "$ROOT"
  BRUSH=${BRUSH:-tools/brush/brush}
  [[ $(basename "$BRUSH") == kaggle_train.py ]] && MIN_OPACITY=${MIN_OPACITY:-0.1}
  if [[ ${1:-} == --check ]]; then
    check_only
    return
  fi
  if [[ ${1:-} == --bundle ]]; then
    shift
    bundle_main "$@"
    return
  fi
  [[ ${1:-} == --video ]] && shift  # `--video VIDEO NAME` = the positional form

  VIDEO=${1:?usage: CAM_HEIGHT=1.35 $0 VIDEO NAME   (or: $0 --check)}
  NAME=${2:?usage: CAM_HEIGHT=1.35 $0 VIDEO NAME   (or: $0 --check)}
  # Capture metadata (docs/SOP.md): CAPTURE=path, else capture.json next to the video. Env vars override its values.
  CAPTURE=${CAPTURE:-}
  if [[ -z $CAPTURE && $VIDEO != - && -e "$(dirname "$VIDEO")/capture.json" ]]; then
    CAPTURE="$(dirname "$VIDEO")/capture.json"
  fi
  if [[ -z $CAPTURE && -z ${CAM_HEIGHT:-} ]]; then
    echo "!! no capture.json next to the video and no CAM_HEIGHT: fill in docs/capture.template.json (docs/SOP.md)"
    echo "   or set CAM_HEIGHT to the phone height above the floor while filming, in metres"
    exit 1
  fi
  FORCE=${FORCE:-0}
  FROM=${FROM:-}
  SH_BANDS=${SH_BANDS:-3}
  STEPS=${STEPS:-30000}

  W="work/$NAME"
  OUT=${OUT:-viewer/public/scenes/$NAME}  # pipeline.py --out sets OUT
  NAMMA=(uv run --quiet --project pipeline namma)
  if [[ -n $CAPTURE ]] && tool_found uv; then  # without uv, check_tools below says so
    echo "-- capture metadata: $CAPTURE"
    "${NAMMA[@]}" capture-check "$CAPTURE" --name "$NAME" || { echo "!! fix $CAPTURE first, nothing was run"; exit 1; }
  fi
  if [[ -n "${DATASET:-}" ]]; then
    check_tools "${ALL_STEPS#frames features mapper undistort }"
  else
    check_tools "$ALL_STEPS"
  fi
  [[ -n ${CAM_HEIGHT:-} ]] && echo "-- camera height: ${CAM_HEIGHT} m from CAM_HEIGHT${CAPTURE:+ (overrides capture.json)}"
  mkdir -p "$W" "$OUT"
  T0=$(date +%s)

  # step NAME CMD...: skipped when work/NAME/.done_<step> exists, unless forced; logs seconds to timings.txt.
  step() {
    local name=$1
    shift
    [[ $name == "$FROM" ]] && FORCE=1
    if [[ -e "$W/.done_$name" && $FORCE != 1 ]]; then
      echo "-- $name: done earlier (skip)"
      return
    fi
    echo "== $name"
    local t
    t=$(date +%s)
    "$@"
    echo "$name $(($(date +%s) - t))" >>"$W/timings.txt"
    touch "$W/.done_$name"
  }

  # Frame sampling (defaults suit a 3–6 min SOP capture; raise FRAME_FPS for short clips).
  do_frames() {
    "${NAMMA[@]}" frames "$VIDEO" "$W/images" --extract-fps "${FRAME_FPS:-6}" --group "${FRAME_GROUP:-3}" \
      --width "${FRAME_WIDTH:-1600}" --capture "$CAPTURE" --manifest "$W/frames.json"
  }

  do_features() {
    rm -f "$W/db.db"
    colmap feature_extractor --database_path "$W/db.db" --image_path "$W/images" \
      --ImageReader.single_camera 1 --ImageReader.camera_model OPENCV --FeatureExtraction.use_gpu 0
    colmap sequential_matcher --database_path "$W/db.db" --FeatureMatching.use_gpu 0 \
      --SequentialMatching.overlap 20 --SequentialMatching.quadratic_overlap 1
  }

  do_mapper() {
    rm -rf "$W/sparse" && mkdir -p "$W/sparse"
    colmap mapper --database_path "$W/db.db" --image_path "$W/images" --output_path "$W/sparse"
    if ! "${NAMMA[@]}" check-colmap "$W/sparse" --images "$W/images" >"$W/model.txt"; then
      echo "!! retrying with the exhaustive matcher (slower, links rooms better)"
      colmap exhaustive_matcher --database_path "$W/db.db" --FeatureMatching.use_gpu 0
      rm -rf "$W/sparse_ex" && mkdir -p "$W/sparse_ex"
      colmap mapper --database_path "$W/db.db" --image_path "$W/images" --output_path "$W/sparse_ex"
      "${NAMMA[@]}" check-colmap "$W/sparse_ex" --images "$W/images" >"$W/model.txt"
    fi
  }

  do_undistort() {
    rm -rf "$W/dataset"
    colmap image_undistorter --image_path "$W/images" --input_path "$(tail -1 "$W/model.txt")" \
      --output_path "$W/dataset" --output_type COLMAP
    mkdir -p "$W/dataset/sparse/0"
    mv "$W/dataset/sparse/"*.bin "$W/dataset/sparse/0/"
  }

  do_txt() {
    rm -rf "$W/sparse_txt" && mkdir -p "$W/sparse_txt"
    colmap model_converter --input_path "$DS/sparse/0" --output_path "$W/sparse_txt" --output_type TXT
  }

  do_train() {
    "$BRUSH" "$DS" --total-steps "$STEPS" --max-splats 1500000 --export-every "$STEPS" \
      --export-path "$W" --export-name raw.ply --eval-every 1000000 >"$W/brush.log" 2>&1
    [[ -s "$W/raw.ply" ]] || { echo "!! Brush produced no $W/raw.ply (see $W/brush.log)"; exit 1; }
  }

  min_opacity() { [[ -n ${MIN_OPACITY:-} ]] && echo --min-opacity "$MIN_OPACITY"; }

  do_check_frame() { "${NAMMA[@]}" check-frame --ply "$W/raw.ply" --points3d "$W/sparse_txt/points3D.txt"; }

  do_align() {
    "${NAMMA[@]}" align --images "$W/sparse_txt/images.txt" --ply "$W/raw.ply" --cam-height "${CAM_HEIGHT:-}" \
      --capture "$CAPTURE" --frames "$W/frames.json" --stats "$W/align.json" \
      --scene "$OUT/scene.json" --splat-url splat.spz --name "$NAME" $([[ ${FLOOR_CHECK:-1} == 0 ]] && echo --skip-floor-check) $(min_opacity)
  }

  do_clean() {
    "${NAMMA[@]}" clean --ply "$W/raw.ply" --scene "$OUT/scene.json" --images "$W/sparse_txt/images.txt" \
      --points3d "$W/sparse_txt/points3D.txt" --capture "$CAPTURE" --margin "${CLEAN_MARGIN:-}" \
      --needle-ratio "${NEEDLE_RATIO:-20}" --floater-neighbours "${FLOATER_NEIGHBOURS:-3}" \
      --stats "$W/clean.json" --removed "$W/removed.ply" --overlay "$W/filters.png" --out "$W/clean.ply" \
      $([[ ${KEEP_OUTSIDE:-0} == 1 ]] && echo --visual-out "$W/visual.ply")
  }

  do_grid() {
    "${NAMMA[@]}" grid --ply "$W/clean.ply" --scene "$OUT/scene.json" --images "$W/sparse_txt/images.txt" \
      --capture "$CAPTURE" --frames "$W/frames.json" --stats "$W/grid.json" --gaps "$W/gaps.png" \
      --out-png "$OUT/grid.png" $(min_opacity)
  }

  do_layout() {
    "${NAMMA[@]}" layout --ply "$W/clean.ply" --scene "$OUT/scene.json" --images "$W/sparse_txt/images.txt" \
      --frames "$W/frames.json" --capture "$CAPTURE" --out "$OUT/layout.json" $(min_opacity)
  }

  # Tape measurements vs model. A scale correction changes scene.json, so clean, grid and layout are redone.
  do_verify() {
    "${NAMMA[@]}" verify-scale --scene "$OUT/scene.json" --capture "$CAPTURE" --correct "${SCALE_CORRECT:-}" \
      --out "$W/scale.json"
    if grep -q '"applied": true' "$W/scale.json"; then
      echo "-- scale corrected from the tape: redoing clean, grid and layout"
      do_clean
      do_grid
      do_layout
      "${NAMMA[@]}" verify-scale --scene "$OUT/scene.json" --capture "$CAPTURE" --correct 0 --out "$W/scale.json"
    fi
  }

  do_views() {
    "${NAMMA[@]}" views --images "$W/sparse_txt/images.txt" --cameras "$W/sparse_txt/cameras.txt" \
      --image-dir "$DS/images" --scene "$OUT/scene.json" --out-dir "$OUT"
  }

  do_plan() { "${NAMMA[@]}" plan --scene "$OUT/scene.json" --out "$OUT/plan.svg"; }

  do_tour() {
    "${NAMMA[@]}" tour --images "$W/sparse_txt/images.txt" --scene "$OUT/scene.json" --out "$OUT/tour.json"
  }

  # SPZ v3 (gzip): Spark 2.3.1 cannot read splat-transform's default v4.
  # The splat the viewer shows: the bounded clean.ply, or with KEEP_OUTSIDE=1 the copy that keeps window views.
  splat_ply() { if [[ ${KEEP_OUTSIDE:-0} == 1 ]]; then echo "$W/visual.ply"; else echo "$W/clean.ply"; fi; }

  do_spz() { splat-transform -w -q --spz-version 3 "$(splat_ply)" --filter-nan --filter-harmonics "$SH_BANDS" "$OUT/splat.spz"; }

  # Phone variant: 500k Gaussians, SH band 1 (decimate must be the last action, with a .ply output).
  do_spz_mobile() {
    splat-transform -w -q "$(splat_ply)" -d 500000 "$W/mobile.ply"
    splat-transform -w -q --spz-version 3 "$W/mobile.ply" --filter-nan --filter-harmonics 1 "$OUT/splat-mobile.spz"
    "${NAMMA[@]}" set-mobile-splat --scene "$OUT/scene.json" --url splat-mobile.spz
  }

  if [[ -n "${DATASET:-}" ]]; then
    DS=$DATASET
    echo "-- using existing COLMAP dataset $DS (frames + COLMAP skipped)"
  else
    DS="$W/dataset"
    step frames do_frames
    step features do_features
    step mapper do_mapper
    step undistort do_undistort
  fi
  step txt do_txt
  step train do_train
  step check_frame do_check_frame
  step align do_align
  step clean do_clean
  step grid do_grid
  step layout do_layout
  step verify do_verify
  step tour do_tour
  step plan do_plan
  step views do_views
  step spz do_spz
  step spz_mobile do_spz_mobile

  "${NAMMA[@]}" report --work "$W" --scene-dir "$OUT" --out "$W/report.md" >/dev/null  # always refreshed

  echo
  echo "Scene ready: $OUT  (report: $W/report.md, coverage: $OUT/coverage.png)"
  uv run --quiet --project pipeline python -c "from namma.ply_io import read_splats; print(f'gaussians: {len(read_splats(\"$(splat_ply)\")):,}')"
  echo "splat.spz: $(du -h "$OUT/splat.spz" | cut -f1) · phone: $(du -h "$OUT/splat-mobile.spz" | cut -f1)"
  echo "total this run: $((($(date +%s) - T0) / 60)) min (per-step seconds in $W/timings.txt)"
  echo "view: cd viewer && npm run dev, then open http://localhost:5173/?scene=$NAME"
}

main "$@"; exit $?  # one line: bash never reads past it, even if this file was edited mid-run
