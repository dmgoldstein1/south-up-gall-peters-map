#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

all=(
  out/south-up-gall-peters.svg
  out/south-up-gall-peters.pdf
  out/preview.png
  out/south-up-gall-peters-dark.svg
  out/south-up-gall-peters-dark.pdf
  out/preview-dark.png
  out/verification.json
  out/web/map-frame.html
  out/web/vendor/ol.css
  out/web/vendor/ol.js
  out/web/data/countries.geojson
  out/web/data/disputed.geojson
  out/web/data/adm0_boundaries.geojson
  out/web/data/graticules.geojson
  out/web/data/places.geojson
  out/web/data/subdivisions_lines.geojson
  out/web/data/subdivision_labels.geojson
  out/web/data/extent.json
  out/web/data/countries.js
  out/web/data/disputed.js
  out/web/data/adm0_boundaries.js
  out/web/data/graticules.js
  out/web/data/places.js
  out/web/data/subdivisions_lines.js
  out/web/data/subdivision_labels.js
  out/web/data/extent.js
  out/web/data/overview.json
)

deterministic=(
  out/web/map-frame.html
  out/web/vendor/ol.css
  out/web/vendor/ol.js
  out/web/data/countries.geojson
  out/web/data/disputed.geojson
  out/web/data/adm0_boundaries.geojson
  out/web/data/graticules.geojson
  out/web/data/places.geojson
  out/web/data/subdivisions_lines.geojson
  out/web/data/subdivision_labels.geojson
  out/web/data/extent.json
  out/web/data/countries.js
  out/web/data/disputed.js
  out/web/data/adm0_boundaries.js
  out/web/data/graticules.js
  out/web/data/places.js
  out/web/data/subdivisions_lines.js
  out/web/data/subdivision_labels.js
  out/web/data/extent.js
  out/web/data/overview.json
)

for f in "${all[@]}"; do
  if [[ ! -s "$f" ]]; then
    echo "ERROR: missing or empty deliverable for manifest: $f" >&2
    exit 1
  fi
done

LC_ALL=C sha256sum "${all[@]}" | LC_ALL=C sort -k2 > out/manifest.all.sha256
LC_ALL=C sha256sum "${deterministic[@]}" | LC_ALL=C sort -k2 > out/manifest.deterministic.sha256

echo "wrote out/manifest.all.sha256 ($(wc -l < out/manifest.all.sha256) entries) and out/manifest.deterministic.sha256 ($(wc -l < out/manifest.deterministic.sha256) entries)"
