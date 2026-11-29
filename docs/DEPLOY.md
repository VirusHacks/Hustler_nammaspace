# Deploying the viewer and scene packages (static only)

The site is `viewer/dist`, which contains the viewer and its scene packages. The Round 2 production deployment serves bedroom v5. [Static hosting contract](decisions/M0-CONTRACTS.md) · [Round 2 viewer](https://hustlers-namma-space.vercel.app/)

## What gets deployed

| Path | Source | Cache (vercel.json) |
|---|---|---|
| `/`, `/index.html` | viewer build | `no-cache` (always revalidated) |
| `/assets/*` | viewer build (content-hashed names) | 1 year, immutable |
| `/scenes/index.json` | `viewer/public/scenes/index.json`, filtered for the channel | `no-cache`: a rollback is visible on the next load |
| `/scenes/<venue>/v<N>/*` | `scenes/<venue>/v<N>/` (immutable packages) | 1 year, immutable |
| `/scenes/<name>/*` (legacy) | `viewer/public/scenes/<name>/` | 1 hour + stale-while-revalidate (unchanged) |

Every file must be < 100 MB and the mobile splat ≤ 15 MB; the build refuses anything else.

## 1. Publish a package version

`./scripts/reconstruct.sh --bundle ...` makes `scenes/<venue>/v<N>/` (immutable). Publish it in the scene list:

```bash
uv run --project pipeline namma release publish --venue <venue> --version <N>              # production
uv run --project pipeline namma release publish --venue <venue> --version <N> --channel development   # labelled dev
uv run --project pipeline namma release status
```

Production refuses synthetic, gate-failed, gate-overridden and gate-unknown packages. A partial capture (an UNRESOLVED zone or segment, unpublished capture POIs, or unknown coverage) needs `--accept-partial "<reason>"` and stays labelled "Partial capture" everywhere. The index is written atomically, only after the package passes every check.

## 2. Validate the release (no deployment)

```bash
./scripts/release-check.sh                       # production: index + packages, build, built site, local HTTP check
CHANNEL=development ./scripts/release-check.sh   # a labelled development site (never deploy it)
```

It runs `namma release validate`, `vite build` (the scene-packages plugin re-verifies every copied file), `namma release validate --dist viewer/dist`, and `scripts/dev/hosting-check.mjs`, which serves the site over HTTP at `/` and `/namma/` with vercel.json's headers. It checks direct URLs, refresh, MIME types, cache headers, package bytes, leaked development packages and the absence of editor endpoints.

## 3. Deploy (owner approval required)

- **Vercel** (vercel.json is ready): `vercel deploy --prod` from the repo root after `release-check.sh` passes. The build command is `npm run build --prefix viewer` and the output is `viewer/dist`.
- **GitHub Pages / any static host:** upload `viewer/dist` as is. The site works under a sub-path (all URLs are relative). Configure the cache headers from the table above if the host allows it.
- **Smoke-test the URL** on a laptop and a phone (M5-B).

## 4. Roll back

```bash
uv run --project pipeline namma release rollback --venue <venue> [--to <N>] --reason "<why>"
./scripts/release-check.sh && <deploy>
```

Only `active` in the index changes; no package is touched. Old versions stay deployed, so `?scene=<venue>&v=<N>` links keep working.

## 5. Offline: the team hotspot

```bash
./scripts/release-check.sh                                   # builds viewer/dist
node scripts/dev/static-serve.mjs viewer/dist --host 0.0.0.0 --port 4173
```

Open `http://<mac address>:4173/` on phones joined to the hotspot. This server applies the same headers as vercel.json and accepts GET/HEAD only. In the iOS app, set Scenes → Viewer address to the same URL to download packages over the hotspot (plain http on the local network is allowed). Over plain http the browser has no WebCrypto, so the viewer hashes scene.json with its own tested JavaScript SHA-256 (M6-A): scene.json is still checked against build.json, and the build.json content hash against the index.

## 6. In the iOS app

- **Scenes:** set the viewer address; the list, downloads (progress, cancel, resume, retry) and ZIP import (Files / AirDrop) are here. Installed packages work offline.
- **Explore:** opens the viewer in Safari.
- **Navigate:** "Navigate in AR" on a place card in iPhone Safari opens the app with `nammacapture://navigate?scene=…&poi=…&v=…&hash=…`. The app installs the exact version if needed and shows the destination. **AR guidance is not in this build (M8).**
