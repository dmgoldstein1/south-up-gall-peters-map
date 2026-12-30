SHELL := /bin/bash
.DEFAULT_GOAL := all

QT_QPA_PLATFORM ?= offscreen
XDG_RUNTIME_DIR ?= /tmp/runtime-$(shell id -u)
CRS := $(shell bash -c '. scripts/crs.env && printf "%s" "$$CRS"')

export QT_QPA_PLATFORM
export XDG_RUNTIME_DIR
export CRS

.PHONY: all data reproject color assets labels render web verify manifest test ci-check clean distclean cloudflare-stage cloudflare-dry-run cloudflare-deploy

all: manifest

data:
	@mkdir -p logs
	@set -o pipefail; ./scripts/download_data.sh 2>&1 | tee logs/data.log

reproject: data
	@mkdir -p logs "$(XDG_RUNTIME_DIR)" && chmod 700 "$(XDG_RUNTIME_DIR)"
	@set -o pipefail; ( \
		if python3 scripts/reproject_cache.py verify; then \
			echo "Using cached reprojected+colored layers (verified out/.color.sha256)"; \
		else \
			rm -f out/.color.sha256; \
			source scripts/crs.env && ./scripts/reproject.sh; \
		fi \
	) 2>&1 | tee logs/reproject.log

color: reproject
	@mkdir -p logs
	@set -o pipefail; ( \
		if python3 scripts/reproject_cache.py verify; then \
			echo "Using cached colored countries (verified out/.color.sha256)"; \
		else \
			python3 scripts/color_countries.py && python3 scripts/reproject_cache.py write; \
		fi \
	) 2>&1 | tee logs/color.log

assets:
	@mkdir -p logs
	@set -o pipefail; (python3 scripts/generate_compass_rose.py && python3 scripts/generate_legend_graphic.py && QT_QPA_PLATFORM=offscreen python3 scripts/generate_draft_watermark.py) 2>&1 | tee logs/assets.log

labels: color assets
	@mkdir -p logs "$(XDG_RUNTIME_DIR)" && chmod 700 "$(XDG_RUNTIME_DIR)"
	@set -o pipefail; ( \
		if python3 scripts/build_cache.py labels verify; then \
			echo "Using cached placed labels (verified out/.labels.sha256)"; \
		else \
			rm -f out/.labels.sha256 .cache/render/.render.sha256; \
			python3 scripts/place_labels.py && python3 scripts/build_cache.py labels write; \
		fi \
	) 2>&1 | tee logs/labels.log

render: labels
	@mkdir -p logs "$(XDG_RUNTIME_DIR)" && chmod 700 "$(XDG_RUNTIME_DIR)"
	@set -o pipefail; ( \
		if python3 scripts/build_cache.py render verify; then \
			echo "Using cached rendered print maps (verified .cache/render/.render.sha256)"; \
		else \
			rm -f .cache/render/.render.sha256; \
			source scripts/crs.env && python3 scripts/render_map.py && python3 scripts/build_cache.py render write; \
		fi \
	) 2>&1 | tee logs/render.log

web: color
	@mkdir -p logs
	@set -o pipefail; ( \
		if python3 scripts/build_cache.py web verify; then \
			echo "Using cached web bundle (verified out/.web.sha256)"; \
		else \
			rm -f out/.web.sha256; \
			python3 scripts/prepare_web_data.py && python3 scripts/build_frame.py && python3 scripts/build_cache.py web write; \
		fi \
	) 2>&1 | tee logs/web.log

verify: render web
	@mkdir -p logs
	@set -o pipefail; python3 scripts/verify.py 2>&1 | tee logs/verify.log

manifest: verify
	@mkdir -p logs
	@set -o pipefail; ./scripts/manifest.sh 2>&1 | tee logs/manifest.log

test: web
	@mkdir -p logs
	@set -o pipefail; .venv/bin/python scripts/test_frame.py 2>&1 | tee logs/test.log

ci-check:
	@python3 scripts/ci_quality_gate.py
	@if command -v ruff >/dev/null 2>&1; then ruff check .; fi
	@if command -v shellcheck >/dev/null 2>&1; then find . -type f -name '*.sh' -not -path './.git/*' -exec shellcheck {} +; fi
	@if command -v hadolint >/dev/null 2>&1; then find . -type f \( -name 'Dockerfile' -o -name 'Dockerfile.*' -o -name '*.Dockerfile' \) -not -path './.git/*' -exec hadolint {} +; fi
	@$(MAKE) verify manifest test
	@python3 scripts/check_committed_deliverables.py prebuild

# Cloudflare Workers Static Assets deploy through the ESXi credential broker.
# Requires out/web/ and assets/ (make web assets) plus a granted
# cloudflare_zone capability and a broker agent file.
cloudflare-stage: web assets
	@python3 scripts/stage_cloudflare.py

cloudflare-dry-run: cloudflare-stage
	@python3 scripts/deploy_cloudflare_broker.py --dry-run

cloudflare-deploy: cloudflare-stage
	@python3 scripts/deploy_cloudflare_broker.py

clean:
	rm -rf out logs .cache/render

distclean: clean
	rm -rf data/*.geojson data/vendor
