# South-Up Gall–Peters World Map (World Bank Official Boundaries)

**Why did I make this?** The real question is, why hasn't anybody made it yet? I was inspired years ago by [this *West Wing* clip](https://www.youtube.com/watch?v=UPaca-SrvEk) and keep looking occasionally to see if that style of map is available. One day, I realized that I could make it myself, or rather, have an AI agent make it. I'm not a programmer, and I'm absolutely not a cartographer, but I've prodded mostly Gemini Neon, with support from a few lesser Gemini models and some other models available in OpenCode Go, and together we made this:

Reproducible, headless QGIS pipeline that converts pinned **World Bank Official Boundaries (`WB_GAD`)** and **World Bank Capitals & Cities** data (CC BY 4.0) plus mathematical 15° graticules into print and interactive south-up Gall–Peters equal-area world maps (central meridian `+11.5°E` so the map seam runs cleanly through the Bering Strait at `168.5°W`), featuring explicit **Disputed / Non-Determined Legal Status Areas (NDLSA)**, categorized disputed borders (`Solid`, `Tightly Dashed`, `Dashed`, `Dotted`), neighbor- and maritime-repelled country colors, first-level political subdivisions, hierarchical upright typography, a `DRAFT` watermark, and a south-up compass rose:

- `out/south-up-gall-peters.svg` & `out/south-up-gall-peters-dark.svg` — light and dark 36 × 24 in (`914.4 × 609.6 mm`) landscape pure-vector world maps (`0` `<image>` elements, `<text>` labels reading upright left-to-right with pixel-exact native `paint-order="stroke fill"` halos, Southern Hemisphere at the top via true 180° rotation, 8-point south-up compass rose, non-overlapping 8-row graphical legend, pure-vector glyph-outline `DRAFT` watermark, neighbor-distinct 7-color country palette, 45° vector-hatched Disputed / Non-Determined Legal Status Areas, dashed/dotted disputed borders, and dashed internal Admin-1 political subdivision boundaries & labels)
- `out/south-up-gall-peters.pdf` & `out/south-up-gall-peters-dark.pdf` — light and dark 1-page, 300 DPI print companions (`2592 × 1728 pts`)
- `out/preview.png` & `out/preview-dark.png` — light and dark 96 DPI (`3456 × 2304 px`) raster previews
- `out/web/map-frame.html` + `out/web/vendor/{ol.css,ol.js}` + `out/web/data/{countries,disputed,adm0_boundaries,graticules,places,subdivisions_lines,subdivision_labels}.{geojson,js}` + `out/web/data/extent.{json,js}` + `out/web/data/overview.json` — standalone offline-capable OpenLayers 10.6.1 interactive web map (opens directly via `file://` with zero CORS/network requests OR serves over HTTP / `<iframe>` / Cloudflare Workers Static Assets with progressive overview-to-full LOD loading) featuring a live **Day / Night mode curved-label dial** in the top-right corner (`?theme=light` / `?theme=dark`) that crossfades between modes and persists in a first-party cookie (`south_up_theme`), a dynamic `'Zoom in To See All Country Names'` subtitle driven by OpenLayers' live declutter tree, clickable World Bank data source citation, infinite horizontal world scrolling (`wrapX: true`), pan/zoom, touch pinch zoom with two-finger rotation disabled, zoom slider, stacked km + mi scale lines, a `DRAFT` watermark, south-up compass rose in the bottom-right corner, live 4-border degree rulers with progressive 5° and 1° graticule fade-in on zoom, docked non-overlapping 8-item graphical legend bar, country & disputed-area hover tooltips, neighbor-distinct country colors, hatched NDLSA regions, disputed border lines, Admin-1 borders/labels, and decluttered Wikipedia-style color-harmonized country > city > subdivision typography

World Bank Official Boundaries (`WB_GAD`) are licensed under Creative Commons Attribution 4.0 (CC BY 4.0, World Bank Development Data Group / Cartography Unit). Pipeline code is licensed under the MIT License (`LICENSE`).

## Pinned Inputs & Dependencies

| Component | Source / Pin | Notes |
| --- | --- | --- |
| World Bank Official Boundaries (`WB_GAD_Medium_Resolution`) | ArcGIS FeatureServer `iQ1dY19aHwbSDYIF/WB_GAD_Medium_Resolution` (`EPSG:4326`, `geometryPrecision=4`) | Layers: `[0] WB_GAD_ADM0_Bdys` (452 international & disputed borders with `Style`), `[1] WB_GAD_ADM1_Bdys` (5,788 internal Admin-1 lines), `[4] WB_GAD_ADM1` (3,513 Admin-1 subdivisions; 3,442 named features across 197 countries/territories), `[5] WB_GAD_ADM0` (262 countries/territories), `[6] WB_GAD_Disputes` (34 polygons: Antarctica + 33 Disputed / NDLSA areas). SHA-256 digests are pinned in `data/checksums.sha256` (note: ArcGIS REST endpoints are floating upstream URLs, so `data/checksums.sha256` guards against silent upstream drift). |
| World Bank Capitals & Cities (`WB_GAD_Capitals_CIties_Labels`) | ArcGIS FeatureServer `iQ1dY19aHwbSDYIF/WB_GAD_Capitals_CIties_Labels` | Layers: `[4] Capitals` (193), `[5] Cities - XL` (401), `[6] Cities - LG` (2,517) → `3,111` deduplicated places in `data/wb_places.geojson`. |
| 15° Graticules | Generated deterministically in `scripts/download_data.py` & `scripts/reproject.py` | 38 WGS84 lines in `data/wb_graticules_15.geojson`; `scripts/reproject.py` generates exact projected 15° Gall–Peters graticules (`37` unique lines under `+lon_0=11.5`, omitting duplicate `-180°`). |
| Gall–Peters CRS | `+proj=cea +lon_0=11.5 +lat_ts=45 +datum=WGS84 +units=m +no_defs` | Single source of truth in `scripts/crs.env` (read by `scripts/reproject.sh`, `scripts/render_map.py`, `scripts/themes.py`, and injected into `out/web/map-frame.html` by `scripts/build_frame.py`). |
| QGIS & PyQGIS | Recorded in `environment/toolchain.txt` & `ci/Dockerfile.qgis` | Local dev host (`Ubuntu 26.04.1 LTS`, `QGIS 3.40.15-Bratislava`) and CI container (`ubuntu:24.04`). |
| OpenLayers | `10.6.1` vendored locally (`data/vendor/` → `out/web/vendor/`) | `ol.css` and `ol.js` copied locally into `out/web/vendor/` (zero external CDN requests; pinned in `data/checksums.sha256`). |
| Fonts | `fonts-dejavu-core` (`DejaVu Sans`) | Verified via `fc-match "DejaVu Sans"`. |
| Browser test suite | Python `playwright` + Chromium in `.venv/` (CI: `ci/Dockerfile.playwright`) | Used by `make test` (`scripts/test_frame.py`, `scripts/test_frame_checks.py`, `scripts/test_graticule_pan_stability.py`). |

## Toolchain & Setup

1. Install required OS packages (Ubuntu/Debian):

```bash
sudo apt-get update
sudo apt-get install -y \
  qgis python3-qgis python3-gdal python3-venv \
  gdal-bin proj-bin libxml2-utils poppler-utils \
  curl xvfb fonts-dejavu-core libqt5svg5
```

2. Create `.venv` for Playwright browser testing (optional unless running `make test`):

```bash
python3 -m venv .venv
.venv/bin/pip install --upgrade pip playwright
.venv/bin/python -m playwright install --with-deps chromium
```

3. Headless Qt environment variables (`Makefile` exports these automatically):

```bash
export QT_QPA_PLATFORM=offscreen
export XDG_RUNTIME_DIR="/tmp/runtime-$(id -u)"
mkdir -p "$XDG_RUNTIME_DIR" && chmod 700 "$XDG_RUNTIME_DIR"
```

Exact installed package, OS, kernel, PROJ, GDAL/OGR, Python, Playwright, font, and CI container versions are recorded in `environment/toolchain.txt`.

## Quick Start & Pipeline Stages

Run the full pipeline from `/workspaces/upside_down_map` (or run `make distclean && make all` to re-download all 7 pinned World Bank layers and vendored OpenLayers from scratch):

```bash
make clean && make all
```

`make all` executes the full chain: `data` → `reproject` → `color` + `assets` → `labels` → `render` & `web` → `verify` → `manifest`, capturing per-stage stdout/stderr in gitignored `logs/<stage>.log` (archived as 30-day CI artifacts on every GitLab pipeline).

| Target | Script(s) | Inputs | Outputs | Log |
| --- | --- | --- | --- | --- |
| `data` | `scripts/download_data.sh`, `scripts/download_data.py` | World Bank ArcGIS REST (`WB_GAD_Medium_Resolution`, `WB_GAD_Capitals_CIties_Labels`), OpenLayers `10.6.1`, + mathematical 15° graticules | `data/wb_*.geojson` (7 files), `data/vendor/ol.{css,js}`, verifies `data/checksums.sha256` | `logs/data.log` |
| `reproject` | `scripts/reproject.sh`, `scripts/reproject.py`, `scripts/reproject_cache.py` | `data/wb_*.geojson` + `scripts/crs.env` | `out/*_gallpeters.geojson` (7 validated seam-split & 180°-welded layers) | `logs/reproject.log` |
| `color` | `scripts/color_countries.py`, `scripts/themes.py`, `scripts/reproject_cache.py` | `out/countries_gallpeters.geojson` | Adds deterministic `MAP_COLOR_ID`, `MAP_COLOR_HEX`, `MAP_COLOR_HEX_DARK` (`0` hard border conflicts) + `out/.color.sha256` | `logs/color.log` |
| `assets` | `scripts/generate_compass_rose.py`, `scripts/generate_legend_graphic.py`, `scripts/generate_draft_watermark.py`, `scripts/themes.py` | `scripts/themes.py` | Light & dark `assets/compass-rose-south-up*.svg`, `assets/legend-swatches*.svg`, `assets/draft-watermark*.svg` (6 vector SVGs) | `logs/assets.log` |
| `labels` | `scripts/place_labels.py`, `scripts/label_geom.py`, `scripts/label_io.py`, `scripts/country_names.py`, `scripts/build_cache.py` | `out/*_gallpeters.geojson`, `scripts/themes.py`, `scripts/generate_legend_graphic.py` | `out/country_labels_placed.geojson`, `out/country_callouts.geojson`, `out/country_callout_dots.geojson`, `out/places_labels_placed.geojson`, `out/places_markers_placed.geojson`, `out/subdivisions_labels_placed.geojson`, `out/label_placement_report.json` + `out/.labels.sha256` | `logs/labels.log` |
| `render` | `scripts/render_map.py`, `scripts/build_cache.py` | `out/*_gallpeters.geojson`, `out/*_placed.geojson`, `assets/*.svg`, `scripts/crs.env` | Light & dark `out/south-up-gall-peters*.{svg,pdf}`, `out/preview*.png` + `.cache/render/.render.sha256` | `logs/render.log` |
| `web` | `scripts/prepare_web_data.py`, `scripts/build_frame.py`, `scripts/country_names.py`, `scripts/build_cache.py` | `out/*_gallpeters.geojson`, `data/vendor/ol.*`, `templates/map-frame.html`, `scripts/crs.env` | `out/web/map-frame.html`, `out/web/vendor/ol.{css,js}`, `out/web/data/*.{geojson,js}` (7 layers), `extent.{json,js}`, `overview.json` + `out/.web.sha256` | `logs/web.log` |
| `verify` | `scripts/verify.py`, `scripts/verify_web.py`, `scripts/expected_text.py`, `scripts/label_rules.py`, `scripts/label_audit.py` | Light & dark print + web outputs + `assets/legend-swatches*.svg` | `out/verification.json` | `logs/verify.log` |
| `manifest` | `scripts/manifest.sh` | All 27 deliverables | `out/manifest.all.sha256` (27 entries), `out/manifest.deterministic.sha256` (20 entries) | `logs/manifest.log` |
| `test` | `scripts/test_frame.py`, `scripts/test_frame_checks.py`, `scripts/test_graticule_pan_stability.py` | `out/web/` + `.venv/` Playwright | Headless Chromium interaction & cartographic assertions (`http://`, `file://`, fetch fallback, pan stability) | `logs/test.log` |
| `ci-check` | `scripts/ci_quality_gate.py`, `scripts/check_committed_deliverables.py` | Repo + `out/` + `assets/` | Runs local static quality gate, Ruff/ShellCheck/Hadolint (if installed), `verify`, `manifest`, `test`, and committed-deliverable/asset checks | — |
| `cloudflare-stage` | `scripts/stage_cloudflare.py` | `out/web/`, `assets/compass-rose-south-up.svg`, `cloudflare/{_headers,404.html,robots.txt}` | Gitignored `out/cloudflare/` progressive-LOD deploy bundle + `.stage-manifest.json` (content-hashed `overview.<sha8>.json` & `data/full/*.<sha8>.json`, computed inline-script CSP hashes) | — |
| `cloudflare-dry-run` / `cloudflare-deploy` | `scripts/deploy_cloudflare_broker.py` | `out/cloudflare/` + broker agent token (`esxi-broker-agent.yaml`) | Deploys static assets + `_headers` config, DNS (`AAAA 100::`), Worker routes, redirects, zone settings, and HTML cache purge to `https://www.cartographersforsocialequality.org` via the ESXi credential broker | — |
| `clean` | — | — | Removes `out/`, `logs/`, and `.cache/render/` (preserves `data/*.geojson` and `data/checksums.sha256`) | — |
| `distclean` | — | — | Runs `clean` and removes `data/*.geojson` and `data/vendor/` (preserves `data/checksums.sha256`) | — |

## Cartographic Design & Disputed-Border Representation

1. **Multi-perspective / Non-Determined Legal Status Areas (`WB_GAD_Disputes` & `WB_GAD_ADM0_Bdys`) with exclusive semantic colors**:
   - **Red (`#b22222` light / `#ff5c5c` dark) is reserved exclusively for Disputed / Line of Control borders** (`Tightly Dashed` and `Dashed` segments in `WB_GAD_ADM0_Bdys`).
   - **Undetermined / maritime dotted borders** use distinct **cobalt / sky blue** (`#1d6fa5` light / `#38bdf8` dark).
   - **Non-Determined Legal Status Areas (33 NDLSA polygons)** — including Western Sahara, Jammu & Kashmir / India–Pakistan, Aksai Chin / China–India, Arunachal Pradesh, Golan Heights, West Bank and Gaza, UN Buffer Zone in Cyprus, Abyei, Ilemi Triangle, Falkland Islands, South Georgia & South Sandwich Islands, Kuril Islands, Dokdo, Senkaku, Spratly, and Paracels Islands — render with distinct **warm amber / gold 45° diagonal hatching** (`#b45309` on `#f5eedc` light; `#f59e0b` on `#302617` dark). Antarctica renders in pale ice-lavender `#e1e7f0` (light) / slate-blue `#2d3c54` (dark).
   - **Solid international borders** render in charcoal (`#3d3428` light) / silver-slate (`#cbd5e1` dark); **Admin-1 subnational borders** use muted stone/slate thin dashes; **National capitals** use squares and **Major cities** use circles.
   - Hovering any disputed polygon on the interactive map displays `<Area Name> — Disputed / Non-Determined Legal Status Area`, and both print (SVG/PDF/PNG) and web maps include matching non-overlapping **8-row graphical legends** (international boundary, disputed/LoC border, undetermined/maritime border, NDLSA hatch, Admin-1 border, national capital square, major city circle, and italic typography key).
2. **Neighbor-distinct 7-color political palette with maritime repulsion (`scripts/color_countries.py`)**:
   - Computes exact OGR/GEOS polygon adjacency across all 262 World Bank Admin-0 features (`327` hard border pairs within `1 km`, plus `3,040` distance-weighted maritime/regional repulsion edges within `1,600 km` and at least `K = 6` nearest neighbors for isolated islands) and solves a deterministic DSATUR coloring with greedy local-search polish over a 7-color palette (`36–40` countries per color, `0` hard border conflicts, zero Iceland/North Atlantic maritime collisions), shared identically between QGIS and OpenLayers.
3. **First-level political subdivisions (`WB_GAD_ADM1` & `WB_GAD_ADM1_Bdys`)**:
   - Raw World Bank Admin-1 dataset contains `3,513` polygons and `5,788` internal boundary lines, yielding `3,442` named subdivision labels across `197` countries/territories (including 51 US states/DC, 13 Canadian provinces & territories, 89 Russian federal subjects, Brazilian & Australian states, Chinese provinces, Indian states, German Länder, French regions, Mexican states, etc.).
4. **4-tier print label solver & hierarchical upright typography (countries > NDLSA > cities > subdivisions)**:
   - **Print (`scripts/place_labels.py`, SVG/PDF/PNG):** Collision-free 4-tier placement (`interior`, `coastal`, `compact`, `callout` ≤ 25 leaders with `0` overlaps and `0` leader crossings). Countries `4.6–14.0 pt` bold (`19–58 px` at 300 DPI) in 7 color-harmonized tones > major NDLSA `4.0 pt` amber italic (`17 px`, `#92400e`/`#fbbf24`) > Cities `3.4 pt` regular (`14 px`) > Subdivisions `2.8 pt` italic (`12 px`).
   - **Interactive web map (`templates/map-frame.html`):** Decluttered top-down priority — Countries `10.5–16 px` bold in 7 color-harmonized tones > Antarctica `15.5 px` bold italic > NDLSA `9.5 px` amber italic > Cities `9.5 px` regular > Subdivisions `8.5 px` italic.
5. **South-up 8-point compass rose, native SVG text halos, & deliberate print vs. web styling**:
   - Print maps embed the 180°-rotated compass rose (**S** top in deep indigo `#2c3e75` / periwinkle `#818cf8`, **N** bottom, **E** left, **W** right) generated by `scripts/generate_compass_rose.py` (also used as Cloudflare's `/favicon.svg`), on a clean white print ocean (`#ffffff` light / `#0e1726` dark) with glyph-outline `DRAFT` watermarks (`scripts/generate_draft_watermark.py`).
   - The interactive web map intentionally uses a light-blue ocean in Day mode (`#bcd4e6`, dark `#0e1726`) and high-contrast slate/cobalt CSS tokens for its inline compass rose in `templates/map-frame.html`.
   - `fix_svg_text_halos()` in `scripts/render_map.py` converts all QGIS pre-baked `<path>` text buffers to native SVG `paint-order="stroke fill"` directly on each `<text>` element so text halos align pixel-for-pixel in every browser and viewer.

## Reproducibility & Audit Verification

Verify clean-room deterministic reproduction starting from fresh World Bank downloads:

```bash
make distclean && make all
cp out/manifest.deterministic.sha256 /tmp/run1.sha256
make clean && make all
diff -u /tmp/run1.sha256 out/manifest.deterministic.sha256
```

An empty `diff -u` (exit code `0`) confirms byte-for-byte reproducibility for all 20 deterministic web deliverables (`out/web/map-frame.html`, `out/web/vendor/ol.{css,js}`, `out/web/data/{countries,disputed,adm0_boundaries,graticules,places,subdivisions_lines,subdivision_labels}.{geojson,js}`, `out/web/data/extent.{json,js}`, `out/web/data/overview.json`). Run the headless browser interaction & cartographic test suite via:

```bash
make test
```

## GitLab CI/CD, Committed Deliverables & Cloudflare Deployment

All **27** final rendered deliverables — light & dark print maps (`out/south-up-gall-peters*.{svg,pdf}`, `out/preview*.png`), `out/verification.json`, both SHA-256 manifests (`out/manifest.{all,deterministic}.sha256`), and the complete offline-capable static webpage (`out/web/map-frame.html`, `out/web/vendor/`, `out/web/data/` including `overview.json`) — plus the **6** generated vector SVG assets in `assets/` are tracked in Git on every Merge Request and included on `main` when merged. Intermediate projected GeoJSONs (`out/*_gallpeters.geojson`, `out/label_placement_report.json`), build logs (`logs/`), caches (`.cache/`), and Cloudflare staging (`out/cloudflare/`) remain gitignored.

`.gitlab-ci.yml` runs the complete build, freshness verification, determinism diff, static quality/security scans, and Playwright browser E2E test suite automatically on Merge Request creation/updates (`merge_request_event`) and pushes to `main`:

- **`build_and_verify`** (`ubuntu:24.04` with headless QGIS/GDAL): runs `scripts/check_committed_deliverables.py prebuild` (asserting all 27 deliverables, 2 manifests, and 6 generated `assets/*.svg` files are tracked in Git and match committed manifests), rebuilds with `make all`, verifies `data/checksums.sha256` and both `out/manifest.*.sha256` files, runs `scripts/check_committed_deliverables.py postbuild` (asserting byte-for-byte freshness of all 20 deterministic `out/web/` files and all 6 generated `assets/*.svg` files, plus matching `out/verification.json` cartographic/layout/SVG-fill metrics), runs a clean deterministic rebuild diff, and publishes `out/` + `logs/` as 30-day CI artifacts.
- **`playwright_browser_tests`** (`mcr.microsoft.com/playwright/python:v1.52.0-noble`): consumes `out/web/` from `build_and_verify` and executes `scripts/test_frame.py` on `1280×800` and `640×480` viewports (zoom/pan/viewport clamping, infinite horizontal scroll, live drag rendering, progressive 5°/1° graticule fade-in & pan stability, stacked km + mi scale lines, country & NDLSA tooltips, live declutter-driven title zoom hint, Day ↔ Night curved-dial crossfade with cookie persistence, clickable data source citation, docked non-overlapping 8-item legend, distinct-color graphical swatches, compass orientation, and multi-touch pinch zoom without two-finger rotation).
- **Parallel MR quality & security gates**: `python_quality_gate` (`scripts/ci_quality_gate.py`), `mr_code_quality_python` (Ruff), `mr_lint_shell` (ShellCheck), `mr_lint_dockerfile` (Hadolint), and `mr_trivy_fs_scan` (Trivy).
- **`deploy_cloudflare_production`** (`main` manual job, or locally via `make cloudflare-stage && make cloudflare-deploy`): stages a progressive-LOD bundle (`scripts/stage_cloudflare.py` — content-hashed `overview.<sha8>.json`, `data/full/*.<sha8>.json`, vendored OpenLayers, and exact inline-script CSP hashes in `_headers`) and deploys to `https://www.cartographersforsocialequality.org` through the ESXi credential broker (`scripts/deploy_cloudflare_broker.py`).

## Historical Design Artifacts

`south-up-gall-peters-qgis-instructions.html` in the repository root is preserved as a historical seed design artifact from the project's initial prototype (which originally proposed Natural Earth `v5.1.2` and `+lon_0=0`). The authoritative, active pipeline is documented above and implemented in `Makefile` and `scripts/`.

## Opening Locally (`file://`) & Embedding the Web Frame

`out/web/map-frame.html` is fully self-contained using vendored OpenLayers 10.6.1 (`out/web/vendor/`) and classic JS data wrappers (`out/web/data/*.js`), so you can open it directly from disk with zero web server or internet access:

```bash
# Open directly in your browser (supports ?theme=light and ?theme=dark):
xdg-open out/web/map-frame.html   # Linux
open out/web/map-frame.html       # macOS
```

You can also serve the entire `out/web/` directory over HTTP (retaining full `.geojson` / `extent.json` `fetch()` fallback compatibility) and embed it with an `<iframe>`:

```bash
python3 -m http.server 8000 --directory out/web
```

Embed with an `<iframe>`:

```html
<iframe
  src="/maps/south-up/map-frame.html"
  title="South-up Gall–Peters world map (World Bank Official Boundaries)"
  style="width:100%;height:70vh;border:0"
  loading="lazy"
  allowfullscreen>
</iframe>
```
