# shared/: cross-platform contracts and fixtures

Python (pytest), JavaScript (Vitest) and Swift (Swift Testing) all read these files directly. No platform keeps its own copy of the expected results.

Approved decisions behind these contracts and fixtures: [docs/decisions/M0-CONTRACTS.md](../docs/decisions/M0-CONTRACTS.md).

## schemas/ (JSON Schema 2020-12, the authority for every contract)

| Schema | File it describes | Written by → read by |
|---|---|---|
| `scene.schema.json` | `scene.json`, version 1. New v1.1 keys are optional (`height`, `pois`, `edits`, `nav`, `ar`, `quality`) and unknown keys are allowed. | pipeline → viewer, app |
| `grid.schema.json` | `grid.json`, the existing RLE occupancy grid derived from `grid.png` | pipeline → viewer |
| `pois.schema.json` | `pois.json`, the built POIs with stable slug IDs; rooms/zones carry an optional `polygon` (D-ROOM) | pipeline → viewer, app |
| `pois-manual.schema.json` | `pois.manual.json`, editor overrides | viewer editor → pipeline |
| `edits.schema.json` | `edits.json`: blockers, clears, stair areas | viewer editor → pipeline |
| `bundle-manifest.schema.json` | zone bundle `manifest.json` | app → pipeline |
| `frame.schema.json`, `marker-observation.schema.json`, `capture-poi.schema.json` | one line each of `frames.jsonl`, `markers.jsonl`, `pois.jsonl` | app → pipeline |

Grid and height metadata are the `grid` and `height` blocks of `scene.schema.json`.

## fixtures/

| Folder | What | Generator |
|---|---|---|
| `contracts/cases.json` | 71 valid and invalid documents, each with the expected error path (incl. D-ROOM polygons) | hand-written |
| `contracts/poi-merge.json` | 12 POI merge-precedence scenarios (override, delete, rebuild, add, duplicates, invalid) | hand-written (D-POI) |
| `contracts/grid-lineage.json` | 7 pinned-bounding-box cases | hand-written (D-GRID) |
| `arkit/synthetic-zone-1/` | **SYNTHETIC** zone bundle. Not captured on a device. | `arkit/generate.py` |
| `reprojection/expected.json` | known-answer pixels for the ARKit → COLMAP test | `arkit/generate.py` |
| `navigation/` | 19 grid fixtures (`*.json` + `*.grid.png` [+ `*.height.png`]), expected A* paths, clearance values; approved rules in `RULES.md` | `navigation/generate.py` |
| `height/` | height.png decoding fixtures and 18 step-rule edge cases (incl. stair entry/exit) | `navigation/generate.py` |

Both generators are deterministic: the pytest suite regenerates them and compares the output. They import nothing from `pipeline/`, `viewer/` or `capture-ios/`. To rebuild:

```bash
uv run --project pipeline python shared/fixtures/arkit/generate.py
uv run --project pipeline python shared/fixtures/navigation/generate.py
```
