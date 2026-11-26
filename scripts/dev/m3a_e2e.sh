#!/usr/bin/env bash
# M3-A synthetic end-to-end check: the Swift capture engine writes a SYNTHETIC zone bundle (manifest synthetic: true,
# world map and video omitted, never fabricated) and the Python pipeline's `namma bundle-check` validates it.
# Usage: scripts/dev/m3a_e2e.sh [out-dir]   (default: a fresh temporary folder)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-$(mktemp -d)/m3a-e2e}"
rm -rf "$OUT"; mkdir -p "$OUT"
(cd "$ROOT/capture-ios" && NAMMA_E2E_OUT="$OUT" swift test --filter fullCaptureProducesAValidSyntheticBundle 2>&1 | grep -E "Test run with|✘")
BUNDLE="$(find "$OUT" -mindepth 1 -maxdepth 1 -type d | head -1)"
[ -n "$BUNDLE" ] || { echo "no bundle exported"; exit 1; }
(cd "$ROOT/pipeline" && uv run --frozen namma bundle-check "$BUNDLE")
(cd "$ROOT/pipeline" && uv run --frozen python -c "
import sys; from plyfile import PlyData
p = PlyData.read(sys.argv[1]); print('mesh.ply (plyfile):', p['vertex'].count, 'vertices,', p['face'].count, 'faces,', 'binary' if not p.text else 'ascii')
" "$BUNDLE/mesh.ply")
