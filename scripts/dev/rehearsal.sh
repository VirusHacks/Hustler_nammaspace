#!/usr/bin/env bash
# M9-A automated integration / rehearsal harness (SYNTHETIC inputs, clearly labelled; no device, no GPU).
#
#   ./scripts/dev/rehearsal.sh OUT_DIR            # OUT_DIR must not exist yet; everything is written inside it
#   BROWSER="/Applications/Brave Browser.app/Contents/MacOS/Brave Browser" ./scripts/dev/rehearsal.sh OUT_DIR
#
# Normal chain: Swift-engine capture -> bundle validation -> 3-zone venue (generated) -> multi-zone registration ->
# COLMAP prior BA + drift gate -> TSDF -> alignment -> 2.5D grid/height/POIs -> quality gates -> immutable package ->
# release (development; production must refuse) -> static viewer build -> hosting check -> browser integrity smoke ->
# native ZIP import + AR route planning (Swift). The splat is the SYNTHETIC rehearsal stand-in (TRAINER=pointsplat,
# not trained), so the package is labelled synthetic + gate-failed/overridden and is development-only by design.
# Injected failures: corrupted bundle, missing markers, disconnected zone, GPU unavailable then resumed, interrupted
# run resumed, T+90 refinement timeout, tampered package. Each step records expected vs actual exit code and seconds
# in OUT_DIR/results.jsonl; OUT_DIR/summary.md is the table. Exit 0 only when every outcome matched.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
OUT=${1:?usage: $0 OUT_DIR}
[[ -e $OUT ]] && { echo "!! $OUT exists: give a new folder"; exit 2; }
mkdir -p "$OUT/logs"
OUT=$(cd "$OUT" && pwd)
RES=$OUT/results.jsonl
NAMMA=(uv run --quiet --project pipeline namma)
PY=(uv run --quiet --project pipeline python)
BROWSER=${BROWSER:-/Applications/Brave Browser.app/Contents/MacOS/Brave Browser}
VENUE=rehearsal-hall
FAILED=0

# step NAME EXPECTED_RC DESCRIPTION -- command...
step() {
  local name=$1 expect=$2 desc=$3
  shift 4
  local t0 rc
  t0=$(python3 -c 'import time; print(time.time())')
  "$@" >"$OUT/logs/$name.log" 2>&1
  rc=$?
  python3 - "$RES" "$name" "$expect" "$rc" "$t0" "$desc" <<'EOF'
import json, sys, time
res, name, expect, rc, t0, desc = sys.argv[1:]
ok = (expect == "any") or (int(rc) in [int(x) for x in expect.split("|")])
with open(res, "a") as f:
    f.write(json.dumps({"step": name, "description": desc, "expected": expect, "rc": int(rc), "ok": ok,
                        "seconds": round(time.time() - float(t0), 1)}) + "\n")
print(f"{'PASS' if ok else 'FAIL'} {name}: rc {rc} (expected {expect}) {time.time() - float(t0):.1f}s  {desc}")
EOF
  [[ $(tail -1 "$RES") == *'"ok": true'* ]] || FAILED=1
}

gen_venue() {  # gen_venue DIR KWARGS_JSON
  "${PY[@]}" -c "import sys, json; sys.path.insert(0, 'pipeline'); import tests.venue_scene as V; from pathlib import Path
V.build_venue(Path(sys.argv[1]), pois=V.DEFAULT_POIS, **json.loads(sys.argv[2]))" "$1" "$2"
}
zones() { echo "$1/zone-1 $1/zone-2 $1/zone-3"; }
run_venue() {  # run_venue BUNDLES WORK SCENES [ENV=...]
  local b=$1 w=$2 s=$3; shift 3
  env WORK="$w" SCENES_ROOT="$s" "$@" bash scripts/reconstruct.sh --bundle $(zones "$b") $VENUE
}

echo "== M9-A rehearsal harness -> $OUT (SYNTHETIC)"
# --- normal chain ------------------------------------------------------------------------------------------------
step capture 0 "Swift capture engine exports a synthetic zone bundle; the pipeline's bundle-check accepts it" -- \
  bash scripts/dev/m3a_e2e.sh
step generate 0 "generate a 3-zone synthetic venue (known transforms, markers, obstacles, cross-zone POIs)" -- \
  gen_venue "$OUT/bundles" '{}'
for z in 1 2 3; do
  step "bundle-check-zone-$z" 0 "zone-$z bundle validation (manifest, checksums, contracts)" -- "${NAMMA[@]}" bundle-check "$OUT/bundles/zone-$z"
done
EVENT_T0=$(date +%s)
step reconstruct 0 "full venue pipeline with COLMAP prior BA, drift gate, stand-in splat, package (development-only)" -- \
  /usr/bin/time -l env WORK="$OUT/work" SCENES_ROOT="$OUT/scenes" TRAINER=pointsplat EVENT_T0="$EVENT_T0" \
  GATE_OVERRIDE="SYNTHETIC M9-A rehearsal: stand-in splat, not trained" bash scripts/reconstruct.sh --bundle $(zones "$OUT/bundles") $VENUE
step package-verify 0 "the immutable package re-verifies (checksums, content hash, contracts)" -- \
  "${NAMMA[@]}" package --verify "$OUT/scenes/$VENUE/v1"
cp viewer/public/scenes/index.json "$OUT/index.json"
step release-production 1 "production release refuses the synthetic, gate-overridden package (index unchanged)" -- \
  "${NAMMA[@]}" release publish --index "$OUT/index.json" --scenes-root "$OUT/scenes" --venue $VENUE --version 1
step release-development 0 "development release publishes it with its labels" -- \
  "${NAMMA[@]}" release publish --index "$OUT/index.json" --scenes-root "$OUT/scenes" --venue $VENUE --version 1 \
  --channel development --accept-partial "SYNTHETIC rehearsal"
step viewer-build 0 "development viewer build with the rehearsal index (packages re-verified by the build)" -- \
  bash -c "cd viewer && NAMMA_SCENE_INDEX='$OUT/index.json' NAMMA_SCENES_ROOT='$OUT/scenes' NAMMA_SCENE_CHANNEL=development npx vite build --outDir '$OUT/dist' --emptyOutDir"
PORT=4197
node scripts/dev/static-serve.mjs "$OUT/dist" --port $PORT --base /namma/ >"$OUT/logs/static-serve.log" 2>&1 &
SERVE=$!
sleep 1
step hosting-check 0 "static hosting rules (cache, MIME, sub-path, refresh, no editor endpoint)" -- \
  node scripts/dev/hosting-check.mjs "$OUT/dist" --source-index "$OUT/index.json" --out "$OUT/hosting.json"
if [[ -x $BROWSER ]]; then
  step browser-integrity 0 "browser loads the venue on a plain-http LAN origin; tampering refused (JS SHA-256)" -- \
    node scripts/dev/viewer-smoke.mjs "$BROWSER" "$OUT/smoke" m6-insecure "http://namma-hotspot.test:$PORT/namma/" $VENUE
else
  echo '{"step": "browser-integrity", "description": "no browser at $BROWSER", "expected": "0", "rc": -1, "ok": false, "notRun": true, "seconds": 0}' >>"$RES"
  echo "NOT RUN browser-integrity (no browser)"
fi
kill $SERVE 2>/dev/null
step native-import 0 "Swift: import the package ZIP into a fresh app store, verify, load, route to every destination" -- \
  bash -c "cd capture-ios && NAMMA_REHEARSAL_ZIP='$OUT/scenes/scene-$VENUE-v1.zip' NAMMA_REHEARSAL_OUT='$OUT/native.json' swift test --filter RehearsalPackageTests"

# --- injected failures ----------------------------------------------------------------------------------------------
cp -R "$OUT/bundles" "$OUT/corrupt"
printf '\x00' | dd of="$OUT/corrupt/zone-2/keyframes/kf_0003.jpg" bs=1 seek=200 count=1 conv=notrunc 2>/dev/null
step fail-corrupt-bundle 1 "a corrupted keyframe (checksum mismatch) stops venue-ingest; nothing is reconstructed" -- \
  "${NAMMA[@]}" venue-ingest $(zones "$OUT/corrupt") --out "$OUT/corrupt-ingest.json" --registration "$OUT/corrupt-reg.json"
gen_venue "$OUT/nomarker" '{"markers": {"zone-3": []}}' >/dev/null 2>&1
step fail-missing-markers 1 "zone-3 without markers stays UNRESOLVED; its POI cannot be placed: the POI gate fails the build" -- \
  run_venue "$OUT/nomarker" "$OUT/nomarker-work" "$OUT/nomarker-scenes" TRAINER=none REFINE=off
mkdir -p "$OUT/nomarker-work/scene"
echo '{"version": 1, "pois": [{"id": "cabinet", "deleted": true}]}' >"$OUT/nomarker-work/scene/pois.manual.json"
step recover-missing-markers 3 "recovery: the operator removes the unplaceable POI (pois.manual.json tombstone); the rest builds (BLOCKED: no trainer)" -- \
  run_venue "$OUT/nomarker" "$OUT/nomarker-work" "$OUT/nomarker-scenes" TRAINER=none REFINE=off
gen_venue "$OUT/disconnected" '{"markers": {"zone-3": ["namma-marker-G"]}}' >/dev/null 2>&1
step fail-disconnected-zone 0 "a zone sharing no marker is ingested as UNRESOLVED (reported, excluded)" -- \
  bash -c "'${NAMMA[0]}' ${NAMMA[*]:1} venue-ingest $(zones "$OUT/disconnected") --out '$OUT/disc-ingest.json' --registration '$OUT/disc-reg.json' && grep -q '\"zone-3/s0\"' '$OUT/disc-ingest.json' && python3 -c \"import json,sys; i=json.load(open('$OUT/disc-ingest.json')); sys.exit(0 if i['selection']['unresolvedUnits']==['zone-3/s0'] else 1)\""
step fail-gpu-unavailable 3 "GPU trainer unavailable (no Kaggle login / CUDA): BLOCKED, everything else built, no package" -- \
  run_venue "$OUT/bundles" "$OUT/gpu-work" "$OUT/gpu-scenes" TRAINER=gsplat-kaggle REFINE=off
step recover-gpu-unavailable 0 "resume with another trainer: earlier stages are reused, the package is made" -- \
  run_venue "$OUT/bundles" "$OUT/gpu-work" "$OUT/gpu-scenes" TRAINER=pointsplat REFINE=off GATE_OVERRIDE="SYNTHETIC M9-A rehearsal"
step fail-interrupted 4 "an interrupted run (stopped after fuse)" -- \
  run_venue "$OUT/bundles" "$OUT/int-work" "$OUT/int-scenes" TRAINER=none REFINE=off UNTIL=fuse
step recover-interrupted 3 "resumes from align with nothing stale (BLOCKED: no trainer)" -- \
  run_venue "$OUT/bundles" "$OUT/int-work" "$OUT/int-scenes" TRAINER=none REFINE=off
cat >"$OUT/slow-colmap" <<EOF
#!/bin/sh
for a in "\$@"; do [ "\$a" = -h ] && exec $(command -v colmap) "\$@"; done
[ "\$1" = help ] && exec $(command -v colmap) "\$@"
sleep 600
EOF
chmod +x "$OUT/slow-colmap"
step fail-t90-timeout 4 "refinement still running at the T+90 deadline: timeout, registered ARKit poses kept, never a pass" -- \
  run_venue "$OUT/bundles" "$OUT/t90-work" "$OUT/t90-scenes" TRAINER=none COLMAP="$OUT/slow-colmap" \
  EVENT_T0="$(date +%s)" REFINE_DEADLINE_MIN=0.15 UNTIL=drift_gate
step check-t90-timeout 0 "the gate record says timeout / incomplete and the final pose set is the registered one" -- \
  python3 -c "import json,sys; d=json.load(open('$OUT/t90-work/drift_gate.json'))['decision']; f=json.load(open('$OUT/t90-work/final.json')); i=json.load(open('$OUT/t90-work/ingest.json')); sys.exit(0 if d['status'] in ('timeout','fired-fallback') and d['final']=='arkit-registered' and f['poseSet']['id']==i['poseSet']['id'] else 1)"
mkdir -p "$OUT/tampered" && cp -R "$OUT/scenes/$VENUE/v1" "$OUT/tampered/v1" && chmod -R u+w "$OUT/tampered/v1"
printf '\x00' | dd of="$OUT/tampered/v1/grid.png" bs=1 seek=60 count=1 conv=notrunc 2>/dev/null
step fail-tampered-package 1 "a tampered package file is refused by package verification" -- \
  "${NAMMA[@]}" package --verify "$OUT/tampered/v1"

# --- summary -----------------------------------------------------------------------------------------------------
python3 - "$OUT" <<'EOF'
import json, re, sys
from pathlib import Path
out = Path(sys.argv[1])
rows = [json.loads(l) for l in (out / "results.jsonl").read_text().splitlines()]
rss = re.search(r"(\d+)\s+maximum resident set size", (out / "logs/reconstruct.log").read_text())
timings = (out / "work/timings.txt").read_text().split("\n") if (out / "work/timings.txt").exists() else []
native = json.loads((out / "native.json").read_text()) if (out / "native.json").exists() else None
lines = ["# M9-A rehearsal harness results (SYNTHETIC inputs)", "",
         "| Step | Expected rc | rc | Result | Seconds | What |", "|---|---|---|---|---|---|"]
for r in rows:
    lines.append(f"| {r['step']} | {r['expected']} | {r['rc']} | {'NOT RUN' if r.get('notRun') else ('PASS' if r['ok'] else 'FAIL')} | {r['seconds']} | {r['description']} |")
lines += ["", f"Peak resident memory of the full venue run: {int(rss.group(1)) / 1e6:.0f} MB" if rss else "Peak memory: n/a",
          "", "Stage seconds (full venue run): " + ", ".join(t.replace(" ", " ") for t in timings if t.strip())]
if native:
    lines += ["", f"Native: imported {native['venue']} v{native['version']} ({native['contentHash'][:12]}) in {native['importSeconds']:.2f} s; "
              f"labels {native['labels']}; {native['destinations']} destinations, routes: " +
              ", ".join(f"{r['id']} {r['status']} {r.get('distanceM', 0):.1f} m" for r in native["routes"]) +
              f"; AR data problems: {native['arProblems']}"]
(out / "summary.md").write_text("\n".join(lines) + "\n")
print("\n".join(lines))
EOF
echo
[[ $FAILED == 0 ]] && echo "rehearsal: every outcome matched" || echo "rehearsal: at least one outcome did NOT match"
exit $FAILED
