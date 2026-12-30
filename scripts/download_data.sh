#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

UPDATE_CHECKSUMS="${UPDATE_CHECKSUMS:-0}"
mkdir -p data

python3 scripts/download_data.py

files=(
  data/wb_adm0_countries.geojson
  data/wb_disputed_areas.geojson
  data/wb_adm0_boundaries.geojson
  data/wb_adm1_subdivisions.geojson
  data/wb_adm1_boundaries.geojson
  data/wb_places.geojson
  data/wb_graticules_15.geojson
  data/vendor/ol.css
  data/vendor/ol.js
)

if [[ "$UPDATE_CHECKSUMS" == "1" || ! -f data/checksums.sha256 ]]; then
  LC_ALL=C sha256sum "${files[@]}" > data/checksums.sha256
  echo "Generated data/checksums.sha256"
fi

sha256sum -c data/checksums.sha256
