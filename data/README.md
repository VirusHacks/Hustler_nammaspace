# data/

Local capture inputs, git-ignored (only this README is committed).

- Tier 3 (phone video, existing pipeline): `data/<name>/video.mov` + `capture.json` (template: `docs/capture.template.json`, rules: `docs/SOP.md`).
- ARKit zone bundles (from M3/M4): `data/<venue>/zone-<n>/` as written by the NammaCapture app. The bundle layout is defined by `shared/schemas/bundle-manifest.schema.json`; a synthetic example lives in `shared/fixtures/arkit/synthetic-zone-1/`.

Intermediate pipeline output goes to `work/<name>/` (also git-ignored).
