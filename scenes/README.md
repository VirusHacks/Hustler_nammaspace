# scenes/

Versioned, immutable scene packages: `scenes/<venue>/v<N>/` (+ `scenes/scene-<venue>-v<N>.zip`, git-ignored), written by `pipeline/namma/package.py` at the end of `./scripts/reconstruct.sh --bundle`. A version is created only from a real trained splat, with every POI reachable and every file within the hosting budgets. `build.json` lists every file with its sha256, the content hash, the scene lineage (`lineage`: grid pinning applies only within one lineage) and the capture coverage. Check one with `uv run --project pipeline namma package --verify scenes/<venue>/v<N>`.

**Distribution (M5-A).** A package reaches the site only after `namma release publish` lists it in the one scene index, `viewer/public/scenes/index.json` (served at `/scenes/index.json`). The viewer build copies the listed versions into `dist/scenes/`. Rollback moves the index's `active` pointer and never touches a package. Procedure: [docs/DEPLOY.md](../docs/DEPLOY.md).

No package has been committed yet: no real capture exists (M2-B/M4-B). The video pipeline still writes unversioned scenes to `viewer/public/scenes/<name>/` (unchanged Round 1 behaviour).
