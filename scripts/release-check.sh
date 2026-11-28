#!/usr/bin/env bash
# Release validation (M5-A): everything a static deployment must satisfy, without deploying anything.
#
#   ./scripts/release-check.sh                 production: committed index + scenes/ -> viewer/dist
#   CHANNEL=development ./scripts/release-check.sh      labelled development build (never deploy it)
#   NAMMA_SCENE_INDEX=... NAMMA_SCENES_ROOT=... OUT=... ./scripts/release-check.sh   another index / package root
#
# Steps: 1 index + every listed package (checksums, references, required files, budgets, gates, lineage)
#        2 viewer build with the scene-packages plugin (copies only what the channel may deploy, re-verified)
#        3 the built site against the index (deployed index, package bytes, no leaked development packages,
#          no editor endpoint, relative asset paths, file sizes)
#        4 local static hosting over HTTP with vercel.json headers, at / and under /namma/ (hosting-check.mjs)
# Exit 0 = releasable. Deployment itself (vercel / GitHub Pages) needs the owner's account and approval.
set -euo pipefail
cd "$(dirname "$0")/.."
CHANNEL=${CHANNEL:-production}
INDEX=${NAMMA_SCENE_INDEX:-viewer/public/scenes/index.json}
ROOT=${NAMMA_SCENES_ROOT:-scenes}
OUT=${OUT:-viewer/dist}
NAMMA=(uv run --quiet --project pipeline namma)

echo "== 1/4 index and packages ($CHANNEL)"
"${NAMMA[@]}" release validate --channel "$CHANNEL" --index "$INDEX" --scenes-root "$ROOT"
echo "== 2/4 viewer build -> $OUT"
(cd viewer && NAMMA_SCENE_CHANNEL="$CHANNEL" NAMMA_SCENE_INDEX="$(cd .. && realpath "$INDEX")" \
  NAMMA_SCENES_ROOT="$(cd .. && realpath "$ROOT")" npx vite build --outDir "$(cd .. && mkdir -p "$OUT" && realpath "$OUT")" --emptyOutDir \
  | grep -E "scene-packages|index-.*\.js")
echo "== 3/4 built site"
"${NAMMA[@]}" release validate --channel "$CHANNEL" --index "$INDEX" --scenes-root "$ROOT" --dist "$OUT"
echo "== 4/4 local static hosting (vercel.json headers, / and /namma/)"
node scripts/dev/hosting-check.mjs "$OUT" --source-index "$INDEX" | tail -1
echo "release-check ($CHANNEL): OK. Deploy only with the owner's approval (docs/DEPLOY.md)."
