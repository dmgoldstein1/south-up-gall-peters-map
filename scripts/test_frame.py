#!/usr/bin/env python3
"""Black-box Playwright acceptance tests for the South-Up Gall-Peters web frame."""
from __future__ import annotations

import functools
import http.server
import json
import os
import socketserver
import sys
import threading
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "out" / "web"
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from country_names import get_expected_variants
from test_frame_checks import (
    verify_capital_squares_and_italic_legend,
    verify_dark_dial_orientation_on_load,
    verify_day_night_crossfade_and_source_link,
    verify_fine_graticule_fade_in,
    verify_infinite_horizontal_scroll,
    verify_live_drag_rendering,
    verify_multi_touch_pinch_without_rotation,
    verify_pinch_zoom_out_stays_covering,
    verify_theme_cookie,
    verify_theme_layout_and_curved_labels,
    verify_viewport_clamping,
    wait_for_theme_transition,
)
from test_graticule_pan_stability import verify_graticule_pan_stability
from themes import THEMES

REQUIRED_DISK_ASSETS = (
    "map-frame.html",
    "vendor/ol.css",
    "vendor/ol.js",
    "data/extent.json",
    "data/countries.geojson",
    "data/disputed.geojson",
    "data/adm0_boundaries.geojson",
    "data/graticules.geojson",
    "data/places.geojson",
    "data/subdivisions_lines.geojson",
    "data/subdivision_labels.geojson",
    "data/extent.js",
    "data/countries.js",
    "data/disputed.js",
    "data/adm0_boundaries.js",
    "data/graticules.js",
    "data/places.js",
    "data/subdivisions_lines.js",
    "data/subdivision_labels.js",
)
REQUIRED_JS_MODE_ASSETS = (
    "map-frame.html",
    "vendor/ol.css",
    "vendor/ol.js",
    "data/extent.js",
    "data/countries.js",
    "data/disputed.js",
    "data/adm0_boundaries.js",
    "data/graticules.js",
    "data/places.js",
    "data/subdivisions_lines.js",
    "data/subdivision_labels.js",
)
REQUIRED_FETCH_FALLBACK_ASSETS = (
    "data/extent.json",
    "data/countries.geojson",
    "data/disputed.geojson",
    "data/adm0_boundaries.geojson",
    "data/graticules.geojson",
    "data/places.geojson",
    "data/subdivisions_lines.geojson",
    "data/subdivision_labels.geojson",
)
PARITY_LAYER_IDS = (
    "graticules",
    "countries",
    "disputed",
    "subdivisions_lines",
    "adm0_boundaries",
    "subdivision_labels",
    "places",
)
REQUIRED_CONTROLS = (
    ".ol-zoom-in",
    ".ol-zoom-out",
    ".ol-zoomslider",
    ".ol-scale-metric",
    ".ol-scale-imperial",
    "#deg-axis-top",
    "#deg-axis-bottom",
    "#deg-axis-left",
    "#deg-axis-right",
)

EXPECTED_LON_LABELS = [
    "180°", "165°E", "150°E", "135°E", "120°E", "105°E", "90°E", "75°E", "60°E", "45°E", "30°E", "15°E",
    "0°",
    "15°W", "30°W", "45°W", "60°W", "75°W", "90°W", "105°W", "120°W", "135°W", "150°W", "165°W",
]
EXPECTED_LAT_LABELS = [
    "90°S", "75°S", "60°S", "45°S", "30°S", "15°S",
    "0°",
    "15°N", "30°N", "45°N", "60°N", "75°N", "90°N",
]


class QuietHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Serve static files cleanly without noisy request logging on stdout/stderr."""

    def log_message(self, format: str, *args: Any) -> None:  # pylint: disable=redefined-builtin
        return


class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def start_static_server(directory: Path) -> tuple[ThreadedHTTPServer, threading.Thread, str]:
    handler = functools.partial(QuietHTTPRequestHandler, directory=str(directory))
    server = ThreadedHTTPServer(("127.0.0.1", 0), handler)
    host, port = server.server_address[:2]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://{host}:{port}/map-frame.html"


def wait_for_map_ready(page: Any) -> None:
    page.wait_for_selector("#map > .ol-viewport", state="visible", timeout=20000)
    page.wait_for_selector("#map > .ol-viewport canvas", state="visible", timeout=20000)
    page.wait_for_function(
        """() => {
            const m = window.southUpMap;
            if (!m) return false;
            const size = m.getSize();
            if (!size || size[0] <= 0 || size[1] <= 0) return false;
            const view = m.getView();
            if (!view || view.getResolution() === undefined) return false;
            const layers = m.getLayers().getArray();
            if (layers.length < 3) return false;
            return layers.every(layer => {
                const src = layer.getSource && layer.getSource();
                return src && src.getState() === 'ready' && src.getFeatures().length > 0;
            });
        }""",
        timeout=30000,
    )
    # Allow one render frame to settle after all vector layers finish loading.
    page.evaluate(
        """() => new Promise(resolve => {
            const m = window.southUpMap;
            let done = false;
            const finish = () => { if (!done) { done = true; resolve(); } };
            m.once('rendercomplete', finish);
            m.renderSync();
            setTimeout(finish, 1000);
        })"""
    )


def wait_for_resolution_change(page: Any, initial_res: float, comparator: str, timeout_ms: int = 5000) -> float:
    deadline = time.monotonic() + timeout_ms / 1000.0
    last_res = initial_res
    while time.monotonic() < deadline:
        last_res = page.evaluate("window.southUpMap.getView().getResolution()")
        if comparator == "lt" and last_res < initial_res - 1e-6:
            break
        if comparator == "gt" and last_res > initial_res + 1e-6:
            break
        page.wait_for_timeout(100)
    # Wait briefly for any ongoing OL zoom animation to finish.
    page.wait_for_timeout(350)
    return float(page.evaluate("window.southUpMap.getView().getResolution()"))


def verify_viewport_load(browser: Any, url: str, width: int, height: int) -> dict[str, Any]:
    is_file = url.startswith("file://")
    context = browser.new_context(viewport={"width": width, "height": height})
    page = context.new_page()
    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []
    request_failures: list[str] = []
    external_requests: list[str] = []
    seen_assets: dict[str, int] = {}

    def on_console(msg: Any) -> None:
        if msg.type == "error":
            console_errors.append(msg.text)

    def on_request(req: Any) -> None:
        if is_file and not req.url.startswith("file://"):
            external_requests.append(req.url)

    def on_response(resp: Any) -> None:
        if resp.status >= 400:
            http_errors.append(f"{resp.status} {resp.url}")
        clean_url = resp.url.split("?", 1)[0]
        for asset in REQUIRED_JS_MODE_ASSETS:
            if clean_url.endswith(("/" + asset, asset)):
                seen_assets[asset] = resp.status

    page.on("console", on_console)
    page.on("pageerror", lambda exc: page_errors.append(str(exc)))
    page.on("request", on_request)
    page.on("response", on_response)
    page.on("requestfailed", lambda req: request_failures.append(f"{req.url}: {req.failure}"))

    try:
        page.goto(url, wait_until="networkidle", timeout=30000)
        try:
            wait_for_map_ready(page)
        except Exception as exc:
            raise AssertionError(
                f"[{url} {width}x{height}] map did not become ready ({exc}); "
                f"console_errors={console_errors} page_errors={page_errors} "
                f"http_errors={http_errors} request_failures={request_failures} "
                f"external_requests={external_requests} seen_assets={seen_assets}"
            ) from exc

        assert not console_errors, f"[{url} {width}x{height}] console errors: {console_errors}"
        assert not page_errors, f"[{url} {width}x{height}] page errors: {page_errors}"
        assert not http_errors, f"[{url} {width}x{height}] HTTP >= 400 responses: {http_errors}"
        assert not request_failures, f"[{url} {width}x{height}] failed requests: {request_failures}"
        assert not external_requests, f"[{url} {width}x{height}] non-file:// requests on file:// load: {external_requests}"

        if not is_file:
            missing_assets = [a for a in REQUIRED_JS_MODE_ASSETS if seen_assets.get(a) != 200]
            assert not missing_assets, (
                f"[{url} {width}x{height}] missing or non-200 required assets {missing_assets}; seen={seen_assets}"
            )

        vp_box = page.locator("#map > .ol-viewport").bounding_box()
        canvas_box = page.locator("#map > .ol-viewport canvas").first.bounding_box()
        assert vp_box and vp_box["width"] > 0 and vp_box["height"] > 0, (
            f"[{width}x{height}] invalid .ol-viewport bounding box: {vp_box}"
        )
        assert canvas_box and canvas_box["width"] > 0 and canvas_box["height"] > 0, (
            f"[{width}x{height}] invalid canvas bounding box: {canvas_box}"
        )

        for selector in REQUIRED_CONTROLS:
            loc = page.locator(selector)
            assert loc.count() >= 1, f"[{width}x{height}] missing control {selector}"
            box = loc.first.bounding_box()
            assert box and box["width"] > 0 and box["height"] > 0, (
                f"[{width}x{height}] control {selector} has non-positive bounding box: {box}"
            )

        compass_box = page.locator("#compass-rose").bounding_box()
        assert compass_box and compass_box["width"] > 0 and compass_box["height"] > 0, (
            f"[{width}x{height}] #compass-rose missing or has non-positive bounding box: {compass_box}"
        )
        compass_orient = page.evaluate(
            """() => {
                const pos = {};
                for (const dir of ['S', 'N', 'E', 'W']) {
                    const el = document.querySelector(`#compass-rose text[data-cardinal="${dir}"]`);
                    if (!el) return { ok: false, missing: dir };
                    const r = el.getBoundingClientRect();
                    pos[dir] = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
                }
                return {
                    ok: pos.S.y < pos.N.y && pos.E.x < pos.W.x,
                    pos
                };
            }"""
        )
        assert compass_orient.get("ok"), f"[{width}x{height}] compass rose orientation check failed: {compass_orient}"
        verify_theme_layout_and_curved_labels(page)

        view_state = page.evaluate(
            """() => {
                const m = window.southUpMap;
                const v = m.getView();
                return {
                    center: v.getCenter(),
                    zoom: v.getZoom(),
                    resolution: v.getResolution(),
                    viewExtent: v.calculateExtent(m.getSize()),
                    projExtent: v.getProjection().getExtent()
                };
            }"""
        )
        cx, cy = view_state["center"]
        world_ext = view_state["projExtent"]
        view_ext = view_state["viewExtent"]
        assert abs(cx) < 1.0 and abs(cy) < 1.0, (
            f"[{width}x{height}] expected initial view center near [0, 0], got {view_state['center']}"
        )
        tol = 1.0
        # New framing rule: the map fills the container with no blank
        # margins. Vertical letterboxing is forbidden (the view must stay
        # inside the world extent); horizontal overflow wraps around the
        # world, so width is unconstrained.
        assert (
            view_ext[1] >= world_ext[1] - tol
            and view_ext[3] <= world_ext[3] + tol
        ), f"[{width}x{height}] initial view letterboxes vertically: {view_ext} vs world {world_ext}"

        return {
            "context": context,
            "page": page,
            "console_errors": console_errors,
            "page_errors": page_errors,
            "http_errors": http_errors,
            "request_failures": request_failures,
            "external_requests": external_requests,
            "vp_box": vp_box,
            "view_state": view_state,
        }
    except Exception:
        context.close()
        raise


def get_country_screen_point(page: Any, country_name: str) -> dict[str, Any]:
    point_info = page.evaluate(
        """(targetName) => {
            const m = window.southUpMap;
            const vpRect = m.getViewport().getBoundingClientRect();
            const layers = m.getLayers().getArray();
            // Find the polygon layer containing the target country feature.
            let foundFeat = null;
            for (const layer of layers) {
                const src = layer.getSource && layer.getSource();
                if (!src) continue;
                for (const f of src.getFeatures()) {
                    const name = f.get('NAME') || f.get('ADMIN');
                    const geom = f.getGeometry();
                    if (name === targetName && geom &&
                        (geom.getType() === 'Polygon' || geom.getType() === 'MultiPolygon')) {
                        foundFeat = f;
                        break;
                    }
                }
                if (foundFeat) break;
            }
            if (!foundFeat) return { ok: false, reason: 'feature not found' };

            const geom = foundFeat.getGeometry();
            let poly = geom;
            if (geom.getType() === 'MultiPolygon') {
                let bestArea = -1;
                for (const p of geom.getPolygons()) {
                    const area = p.getArea();
                    if (area > bestArea) {
                        bestArea = area;
                        poly = p;
                    }
                }
            }
            const interior = poly.getInteriorPoint().getCoordinates();
            const pixel = m.getPixelFromCoordinate([interior[0], interior[1]]);
            if (!pixel) return { ok: false, reason: 'pixel conversion failed' };
            return {
                ok: true,
                name: foundFeat.get('NAME') || foundFeat.get('ADMIN'),
                coord: [interior[0], interior[1]],
                pixel,
                clientX: vpRect.left + pixel[0],
                clientY: vpRect.top + pixel[1]
            };
        }""",
        country_name,
    )
    assert point_info.get("ok"), f"Could not locate interior point for {country_name}: {point_info}"
    return point_info


def verify_web_wikipedia_labels(page: Any) -> dict[str, Any]:
    """Verify Wikipedia-derived web label naming, ALL CAPS sovereigns, color harmony, and decluttering."""
    web_audit = page.evaluate(
        """() => {
            const m = window.southUpMap;
            const worldRes = m.getView().getResolution();
            const detailRes = 3000;
            const layers = m.getLayers().getArray();
            const byId = Object.fromEntries(layers.map(l => [l.get('id'), l]));
            const nonDecluttered = ['country_labels', 'disputed_labels', 'places', 'subdivision_labels']
                .filter(id => !byId[id] || !byId[id].getDeclutter());
            const cLabels = byId.country_labels;
            const styleFn = cLabels.getStyle();
            const detailByName = {};
            const worldByName = {};
            const memberNames = [];
            const memberSeen = new Set();
            const outsideAnchor = [];
            const labelColors = new Set();
            const normText = (s) => String(s || '').replace(/\\s+/g, ' ').trim();

            for (const f of cLabels.getSource().getFeatures()) {
                const name = f.get('NAME') || '';
                if (!name) continue;
                const status = f.get('WB_STATUS') || '';
                const isMember = status === 'Member State';
                if (isMember && !memberSeen.has(name)) {
                    memberSeen.add(name);
                    memberNames.push(name);
                }
                const stD = styleFn(f, detailRes);
                if (stD) {
                    const txt = stD.getText && stD.getText() ? normText(stD.getText().getText()) : '';
                    if (txt && isMember) {
                        if (!detailByName[name]) detailByName[name] = [];
                        detailByName[name].push(txt);
                    }
                    if (txt) {
                        const fill = stD.getText().getFill && stD.getText().getFill();
                        if (fill && fill.getColor()) {
                            labelColors.add(String(fill.getColor()).toLowerCase());
                        }
                    }
                    const ptGeom = typeof stD.getGeometry === 'function' ? stD.getGeometry() : null;
                    const pt = ptGeom && ptGeom.getCoordinates ? ptGeom.getCoordinates() : null;
                    const poly = f.getGeometry();
                    if (!pt || !poly || !poly.intersectsCoordinate(pt)) {
                        outsideAnchor.push(name);
                    }
                }
                const stW = styleFn(f, worldRes);
                if (isMember && stW && stW.getText && stW.getText()) {
                    const txtW = normText(stW.getText().getText());
                    if (txtW) {
                        if (!worldByName[name]) worldByName[name] = [];
                        worldByName[name].push(txtW);
                    }
                }
            }
            return {
                memberNames,
                detailByName,
                worldByName,
                nonDecluttered,
                outsideAnchor,
                labelColors: Array.from(labelColors).sort(),
            };
        }"""
    )

    member_names: list[str] = web_audit["memberNames"]
    assert len(member_names) >= 190, f"Too few member states: {len(member_names)}"

    missing_detail: list[str] = []
    wrong_variant_detail: list[str] = []
    non_uppercase_sovereigns: list[str] = []
    for wb_name in sorted(member_names):
        variants = set(get_expected_variants(wb_name, "Member State"))
        rendered = web_audit["detailByName"].get(wb_name) or []
        if not rendered:
            missing_detail.append(wb_name)
            continue
        if not any(txt in variants for txt in rendered):
            wrong_variant_detail.append(f"{wb_name}: got {rendered}, expected one of {sorted(variants)}")
        for txt in rendered:
            if txt != txt.upper():
                non_uppercase_sovereigns.append(f"{wb_name} -> {txt!r}")

    assert not missing_detail, f"Web map missing country label style for Member States: {missing_detail[:10]}"
    assert not wrong_variant_detail, (
        f"Web map country display names mismatch Wikipedia ruleset: {wrong_variant_detail[:10]}"
    )
    assert not non_uppercase_sovereigns, (
        f"Web map sovereign labels not ALL CAPS: {non_uppercase_sovereigns[:10]}"
    )

    key_world = (
        "Islamic Republic of Iran",
        "Argentina",
        "Democratic Republic of Congo",
        "Arab Republic of Egypt",
        "Germany",
        "United Kingdom",
        "Brazil",
        "Australia",
        "China",
        "United States of America",
        "Russian Federation",
        "India",
        "South Africa",
    )
    missing_world: list[str] = []
    for wb_name in key_world:
        variants = set(get_expected_variants(wb_name, "Member State"))
        rendered = web_audit["worldByName"].get(wb_name) or []
        if not any(txt in variants for txt in rendered):
            missing_world.append(f"{wb_name} (got {rendered}, expected {sorted(variants)})")
    assert not missing_world, f"Web map missing world-zoom Wikipedia country labels: {missing_world}"

    assert not web_audit["nonDecluttered"], (
        f"Web text layers missing declutter=true: {web_audit['nonDecluttered']}"
    )
    assert not web_audit["outsideAnchor"], (
        f"Web country label anchors outside own polygon: {web_audit['outsideAnchor'][:10]}"
    )

    label_colors = set(web_audit["labelColors"])
    assert len(label_colors) >= 4, f"Expected >= 4 harmonized web country label colors, got {sorted(label_colors)}"
    forbidden_reds = {str(THEMES["light"]["disputed_line"]).lower(), str(THEMES["dark"]["disputed_line"]).lower()}
    assert not (label_colors & forbidden_reds), (
        f"Web country label colors violate red exclusivity: {sorted(label_colors & forbidden_reds)}"
    )
    return {
        "member_states": len(member_names),
        "harmonized_label_colors": len(label_colors),
    }


def _verify_borders_and_themes(page: Any, vp_box: dict[str, Any]) -> None:
    """Verify docked legend swatches, disputed hover, 4-border degree axes, centered header, and light/dark themes."""
    legend_box = page.locator("#map-legend").bounding_box()
    assert legend_box and legend_box["width"] > 0 and legend_box["height"] > 0, (
        f"Desktop #map-legend not visible: {legend_box}"
    )
    assert legend_box["y"] >= vp_box["y"] + vp_box["height"] - 1.0, (
        f"#map-legend overlaps map viewport: legend={legend_box}, viewport={vp_box}"
    )
    for swatch_sel in (
        "#map-legend .swatch-solid",
        "#map-legend .swatch-disputed",
        "#map-legend .swatch-dotted",
        "#map-legend .swatch-ndlsa",
        "#map-legend .swatch-subdiv",
        "#map-legend .swatch-capital",
        "#map-legend .swatch-city",
        "#map-legend .swatch-italic",
    ):
        sbox = page.locator(swatch_sel).bounding_box()
        assert sbox and sbox["width"] > 0 and sbox["height"] > 0, (
            f"Web legend graphical swatch {swatch_sel} not visibly rendered: {sbox}"
        )

    ws_pt = get_country_screen_point(page, "Western Sahara")
    page.mouse.move(ws_pt["clientX"], ws_pt["clientY"])
    page.wait_for_function(
        """() => {
            const tip = document.getElementById('tooltip');
            if (!tip) return false;
            const style = window.getComputedStyle(tip);
            return style.display !== 'none' && tip.textContent.includes('Western Sahara');
        }""",
        timeout=5000,
    )
    ws_tip = page.locator("#tooltip").inner_text().strip()
    assert "Western Sahara" in ws_tip and "Disputed" in ws_tip, (
        f"Unexpected disputed area tooltip for Western Sahara: {ws_tip!r}"
    )

    border_audit = page.evaluate(
        """() => {
            const mapRect = document.getElementById('map').getBoundingClientRect();
            const readAxis = (id, axis) => {
                const el = document.getElementById(id);
                const rect = el.getBoundingClientRect();
                const items = Array.from(el.querySelectorAll('.deg-tick')).map(t => {
                    const r = t.getBoundingClientRect();
                    return { text: t.textContent.trim(), x: r.left + r.width / 2, y: r.top + r.height / 2 };
                });
                items.sort((a, b) => axis === 'x' ? a.x - b.x : a.y - b.y);
                return { rect: { x: rect.left, y: rect.top, width: rect.width, height: rect.height }, labels: items.map(i => i.text) };
            };
            return {
                mapRect: { x: mapRect.left, y: mapRect.top, width: mapRect.width, height: mapRect.height },
                top: readAxis('deg-axis-top', 'x'),
                bottom: readAxis('deg-axis-bottom', 'x'),
                left: readAxis('deg-axis-left', 'y'),
                right: readAxis('deg-axis-right', 'y'),
            };
        }"""
    )
    mrect = border_audit["mapRect"]
    # Infinite horizontal scroll may show wrapped neighbor 15-deg meridians on wide viewports;
    # verify the full 24-label South-Up cycle appears contiguously in exact cyclic order.
    cyclic_lon = EXPECTED_LON_LABELS * 3
    for axis_name in ("top", "bottom"):
        lbls = border_audit[axis_name]["labels"]
        assert len(lbls) >= len(EXPECTED_LON_LABELS), (
            f"{axis_name} border degree labels too short: {lbls}"
        )
        found_cycle = any(
            cyclic_lon[i : i + len(lbls)] == lbls for i in range(len(EXPECTED_LON_LABELS))
        )
        assert found_cycle, f"{axis_name} border degree labels out of South-Up cyclic order: {lbls}"
        assert set(EXPECTED_LON_LABELS).issubset(set(lbls)), (
            f"{axis_name} border missing 15-deg longitude labels: {set(EXPECTED_LON_LABELS) - set(lbls)}"
        )
    assert border_audit["left"]["labels"] == EXPECTED_LAT_LABELS, (
        f"Left border degree labels mismatch: {border_audit['left']['labels']}"
    )
    assert border_audit["right"]["labels"] == EXPECTED_LAT_LABELS, (
        f"Right border degree labels mismatch: {border_audit['right']['labels']}"
    )
    assert border_audit["top"]["rect"]["y"] + border_audit["top"]["rect"]["height"] <= mrect["y"] + 1.0
    assert border_audit["bottom"]["rect"]["y"] >= mrect["y"] + mrect["height"] - 1.0
    assert border_audit["left"]["rect"]["x"] + border_audit["left"]["rect"]["width"] <= mrect["x"] + 1.0
    assert border_audit["right"]["rect"]["x"] >= mrect["x"] + mrect["width"] - 1.0

    header_box = page.locator(".map-header").bounding_box()
    assert header_box and header_box["width"] > 0, f"Missing .map-header box: {header_box}"
    header_cx, map_cx = header_box["x"] + header_box["width"] / 2.0, mrect["x"] + mrect["width"] / 2.0
    assert abs(header_cx - map_cx) <= 4.0, f".map-header not centered: {header_cx:.1f} vs {map_cx:.1f}"
    hint_audit = page.evaluate("""() => {
        const m = window.southUpMap, v = m.getView(), h = document.getElementById('title-zoom-hint');
        const parts = [...document.querySelectorAll('.map-title .title-part')], hr = h.getBoundingClientRect(), lr = parts[parts.length - 1].getBoundingClientRect();
        const atWorld = { text: h.textContent, hidden: h.hidden, onOwnLine: hr.width > 0 && hr.top >= lr.bottom - 1 };
        const savedCenter = v.getCenter().slice(), savedRes = v.getResolution(), size = m.getSize(), layers = m.getLayers().getArray();
        const feats = layers.find(l => l.get('id') === 'countries').getSource().getFeatures(), clabels = layers.find(l => l.get('id') === 'country_labels');
        const zimF = feats.find(f => f.get('NAME') === 'Zimbabwe'), zim = zimF.get('LABEL_ANCHOR');
        const zimSweep = [6500, 5500, 4500, 3500].map(r => {
            v.setCenter(zim); v.setResolution(r); m.renderSync();
            const drawn = new Set(clabels.getRenderer().frameState.declutter['true'].all().map(it => it.value)), hw = size[0] * r / 2, hh = size[1] * r / 2;
            const anyUndrawn = feats.some(f => f.get('IS_PRIMARY_ADMIN') !== 0 && f.get('IS_TERRITORY') !== 1 && f.get('LABEL_ANCHOR') && Math.abs(f.get('LABEL_ANCHOR')[0] - zim[0]) <= hw && Math.abs(f.get('LABEL_ANCHOR')[1] - zim[1]) <= hh && !drawn.has(f));
            return { r, hidden: h.hidden, zimDrawn: drawn.has(zimF), anyUndrawn };
        });
        const zimOk = zimSweep.some(s => !s.zimDrawn) && zimSweep.some(s => s.zimDrawn && !s.anyUndrawn) && zimSweep.every(s => s.hidden === !s.anyUndrawn);
        v.setCenter([0, -2000000]); v.setResolution(1500); m.renderSync(); const atZoomIn = h.hidden;
        v.setCenter(savedCenter); v.setResolution(savedRes); m.renderSync(); return { atWorld, zimSweep, zimOk, atZoomIn, atRestore: h.hidden };
    }""")
    assert hint_audit["atWorld"] == {"text": "Zoom in To See All Country Names", "hidden": False, "onOwnLine": True} and hint_audit["zimOk"] and hint_audit["atZoomIn"] and not hint_audit["atRestore"], f"Title zoom hint mismatch: {hint_audit}"
    verify_day_night_crossfade_and_source_link(page)
    verify_theme_layout_and_curved_labels(page)
    read_brazil = "() => { const m = window.southUpMap, l = m.getLayers().getArray().find(x => x.get('id') === 'countries'); return l.getStyle()(l.getSource().getFeatures().find(x => x.get('NAME') === 'Brazil'), m.getView().getResolution()).getFill().getColor(); }"
    light_bg, light_brazil = page.evaluate("getComputedStyle(document.getElementById('map')).backgroundColor"), page.evaluate(read_brazil)
    page.click("#theme-toggle")
    page.wait_for_function("() => document.documentElement.dataset.theme === 'dark'", timeout=5000)
    wait_for_theme_transition(page)
    dark_bg, dark_brazil = page.evaluate("getComputedStyle(document.getElementById('map')).backgroundColor"), page.evaluate(read_brazil)
    assert dark_bg != light_bg, f"Dark mode did not change #map ocean color: {light_bg} -> {dark_bg}"
    assert dark_brazil != light_brazil, (
        f"Dark mode did not change country fill color: {light_brazil} -> {dark_brazil}"
    )
    dark_legend_box = page.locator("#map-legend").bounding_box()
    assert dark_legend_box and dark_legend_box["y"] >= vp_box["y"] + vp_box["height"] - 1.0, (
        f"Dark mode #map-legend overlapped map viewport: {dark_legend_box} vs {vp_box}"
    )
    verify_web_wikipedia_labels(page)

    for mode_name in ("dark", "light"):
        if mode_name == "light":
            page.click("#theme-toggle")
            page.wait_for_function("() => document.documentElement.dataset.theme === 'light'", timeout=5000)
            wait_for_theme_transition(page)
        swatch_colors = page.evaluate(
            """() => {
                const cs = (sel, prop) => getComputedStyle(document.querySelector(sel))[prop];
                return {
                    solid: cs('#map-legend .swatch-solid', 'borderTopColor'),
                    disputed: cs('#map-legend .swatch-disputed', 'borderTopColor'),
                    dotted: cs('#map-legend .swatch-dotted', 'borderTopColor'),
                    ndlsa: cs('#map-legend .swatch-ndlsa', 'borderTopColor'),
                    subdiv: cs('#map-legend .swatch-subdiv', 'borderTopColor'),
                    compassS: cs('#compass-rose text[data-cardinal="S"]', 'fill'),
                };
            }"""
        )
        red_col = swatch_colors["disputed"]
        others = {k: v for k, v in swatch_colors.items() if k != "disputed"}
        reused = [k for k, v in others.items() if v == red_col]
        assert not reused, f"[{mode_name}] Red color {red_col} reused for {reused}: {swatch_colors}"
        assert len(set(swatch_colors.values())) == len(swatch_colors), (
            f"[{mode_name}] Distinct legend/compass meanings share a color: {swatch_colors}"
        )

    if page.url.startswith("http"):
        verify_theme_cookie(page)


def _verify_style_audit(page: Any) -> None:
    """Verify neighbor-distinct country colors, subdivisions, disputed features, and font hierarchy."""
    style_audit = page.evaluate(
        """() => {
            const m = window.southUpMap;
            const res = m.getView().getResolution();
            const layers = m.getLayers().getArray();
            const byId = {};
            for (const l of layers) {
                const id = l.get('id');
                if (id) byId[id] = l;
            }
            const countriesLayer = byId.countries;
            const disputedLayer = byId.disputed;
            const adm0BoundariesLayer = byId.adm0_boundaries;
            const placesLayer = byId.places;
            const countryLabelsLayer = byId.country_labels;
            const subdivisionsLinesLayer = byId.subdivisions_lines;
            const subdivisionLabelsLayer = byId.subdivision_labels;
            const parsePx = (fontStr) => {
                const match = String(fontStr || '').match(/([0-9]+(?:\\.[0-9]+)?)px/);
                return match ? parseFloat(match[1]) : null;
            };

            const countryColorByName = {};
            const uniqueColors = new Set();
            const cStyleFn = countriesLayer.getStyle();
            for (const f of countriesLayer.getSource().getFeatures()) {
                const name = f.get('NAME') || f.get('ADMIN');
                const st = typeof cStyleFn === 'function' ? cStyleFn(f, res) : cStyleFn;
                const color = st && st.getFill() ? st.getFill().getColor() : null;
                if (color) {
                    uniqueColors.add(color);
                    if (name) countryColorByName[name] = color;
                }
            }

            const collectFonts = (layer) => {
                const sizes = [];
                const fn = layer.getStyle();
                for (const f of layer.getSource().getFeatures()) {
                    const st = typeof fn === 'function' ? fn(f, 2000) : fn;
                    if (st && st.getText()) {
                        const px = parsePx(st.getText().getFont());
                        if (px !== null) sizes.push(px);
                    }
                }
                return sizes;
            };
            const countryFontSizes = collectFonts(countryLabelsLayer);
            const cityFontSizes = collectFonts(placesLayer);
            const subdivisionFontSizes = collectFonts(subdivisionLabelsLayer);

            const neighborPairs = [
                ['Brazil', 'Argentina'], ['Brazil', 'Peru'],
                ['France', 'Germany'], ['France', 'Spain'],
                ['China', 'India'], ['United States of America', 'Canada'],
                ['United States of America', 'Mexico'], ['South Africa', 'Namibia'],
            ];
            const neighborCollisions = [];
            for (const [a, b] of neighborPairs) {
                if (!countryColorByName[a] || !countryColorByName[b] || countryColorByName[a] === countryColorByName[b]) {
                    neighborCollisions.push([a, b, countryColorByName[a], countryColorByName[b]]);
                }
            }

            const disputedLineCount = adm0BoundariesLayer
                .getSource()
                .getFeatures()
                .filter(f => f.get('IS_DISPUTED') === 1).length;

            return {
                uniqueColorCount: uniqueColors.size,
                neighborCollisions,
                minCountryFontPx: countryFontSizes.length ? Math.min(...countryFontSizes) : null,
                maxCountryFontPx: countryFontSizes.length ? Math.max(...countryFontSizes) : null,
                countryLabelCount: countryFontSizes.length,
                minCityFontPx: cityFontSizes.length ? Math.min(...cityFontSizes) : null,
                maxCityFontPx: cityFontSizes.length ? Math.max(...cityFontSizes) : null,
                cityLabelCount: cityFontSizes.length,
                subdivisionLineCount: subdivisionsLinesLayer.getSource().getFeatures().length,
                subdivisionLabelCount: subdivisionFontSizes.length,
                maxSubdivisionFontPx: subdivisionFontSizes.length ? Math.max(...subdivisionFontSizes) : null,
                disputedAreaCount: disputedLayer.getSource().getFeatures().length,
                adm0BoundaryCount: adm0BoundariesLayer.getSource().getFeatures().length,
                disputedLineCount,
            };
        }"""
    )
    assert style_audit["uniqueColorCount"] >= 4, f"Expected >= 4 country colors, got {style_audit}"
    assert not style_audit["neighborCollisions"], f"Neighbor color collisions: {style_audit['neighborCollisions']}"
    assert style_audit["countryLabelCount"] > 0 and style_audit["cityLabelCount"] > 0, (
        f"Missing country or city labels: {style_audit}"
    )
    assert style_audit["minCountryFontPx"] > style_audit["maxCityFontPx"], (
        f"Country font size ({style_audit['minCountryFontPx']}px) not larger than "
        f"city font size ({style_audit['maxCityFontPx']}px)"
    )
    assert style_audit["subdivisionLineCount"] > 1000 and style_audit["subdivisionLabelCount"] > 100, (
        f"Missing political subdivision lines/labels: {style_audit}"
    )
    assert style_audit["minCountryFontPx"] > style_audit["maxSubdivisionFontPx"], (
        f"Country font size ({style_audit['minCountryFontPx']}px) not larger than "
        f"subdivision font size ({style_audit['maxSubdivisionFontPx']}px)"
    )
    assert style_audit["disputedAreaCount"] >= 20 and style_audit["disputedLineCount"] >= 30, (
        f"Missing World Bank disputed areas/borders: {style_audit}"
    )


def get_layer_feature_counts(page: Any) -> dict[str, int]:
    """Return exact feature counts for all 7 vector data layers."""
    return page.evaluate(
        """(layerIds) => {
            const byId = Object.fromEntries(
                window.southUpMap.getLayers().getArray().map(l => [l.get('id'), l])
            );
            const counts = {};
            for (const id of layerIds) {
                const l = byId[id];
                counts[id] = l && l.getSource ? l.getSource().getFeatures().length : -1;
            }
            return counts;
        }""",
        list(PARITY_LAYER_IDS),
    )


def _verify_interactions(page: Any, vp_box: dict[str, Any], initial_res: float, initial_zoom: float) -> dict[str, Any]:
    """Verify zoom buttons, wheel zoom, drag pan, dynamic degree updates, dual scales and removed widgets."""
    page.click(".ol-zoom-in")
    res_zoom_in = wait_for_resolution_change(page, initial_res, "lt")
    zoom_in_level = float(page.evaluate("window.southUpMap.getView().getZoom()"))
    assert res_zoom_in < initial_res, f".ol-zoom-in did not decrease resolution: {initial_res} -> {res_zoom_in}"
    assert zoom_in_level > initial_zoom, f".ol-zoom-in did not increase zoom: {initial_zoom} -> {zoom_in_level}"

    # Verify 4-border degree rulers dynamically update when zoomed in (fewer ticks visible than full world)
    zoomed_top_count = int(page.evaluate("document.querySelectorAll('#deg-axis-top .deg-tick').length"))
    assert 0 < zoomed_top_count < len(EXPECTED_LON_LABELS), (
        f"Expected zoomed-in #deg-axis-top to dynamically update (<{len(EXPECTED_LON_LABELS)}), got {zoomed_top_count}"
    )

    page.click(".ol-zoom-out")
    res_zoom_out = wait_for_resolution_change(page, res_zoom_in, "gt")
    zoom_out_level = float(page.evaluate("window.southUpMap.getView().getZoom()"))
    assert res_zoom_out > res_zoom_in, f".ol-zoom-out did not increase resolution: {res_zoom_in} -> {res_zoom_out}"
    assert zoom_out_level < zoom_in_level, f".ol-zoom-out did not decrease zoom: {zoom_in_level} -> {zoom_out_level}"

    cx = vp_box["x"] + vp_box["width"] / 2.0
    cy = vp_box["y"] + vp_box["height"] / 2.0
    before_wheel_res = float(page.evaluate("window.southUpMap.getView().getResolution()"))
    before_wheel_zoom = float(page.evaluate("window.southUpMap.getView().getZoom()"))
    page.mouse.move(cx, cy)
    page.mouse.wheel(0, -240)
    after_wheel_res = wait_for_resolution_change(page, before_wheel_res, "lt")
    after_wheel_zoom = float(page.evaluate("window.southUpMap.getView().getZoom()"))
    assert after_wheel_res < before_wheel_res, f"Wheel zoom did not decrease res: {before_wheel_res} -> {after_wheel_res}"
    assert after_wheel_zoom > before_wheel_zoom, f"Wheel zoom did not increase zoom: {before_wheel_zoom} -> {after_wheel_zoom}"

    page.click(".ol-zoom-in")
    page.wait_for_timeout(400)

    center_before = page.evaluate("window.southUpMap.getView().getCenter()")
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx + 180, cy + 110, steps=12)
    page.mouse.up()
    page.wait_for_timeout(350)
    center_after = page.evaluate("window.southUpMap.getView().getCenter()")
    delta_x = abs(center_after[0] - center_before[0])
    delta_y = abs(center_after[1] - center_before[1])
    assert delta_x > 1e4 or delta_y > 1e4, f"Drag pan did not move center: {center_before} -> {center_after}"

    assert page.locator(".ol-full-screen").count() == 0, (
        "FullScreen control must not be rendered")
    assert page.evaluate(
        "document.getElementById('map-stage').contains(document.querySelector('.draft-watermark'))"
    ), "DRAFT watermark must live inside #map-stage"

    assert page.locator(".ol-overviewmap").count() == 0, (
        "Overview/minimap widget must not be present")
    metric_box = page.locator(".ol-scale-metric-inner").first.bounding_box()
    imperial_box = page.locator(".ol-scale-imperial-inner").first.bounding_box()
    assert metric_box and metric_box["width"] > 0, f"Metric scale invalid: {metric_box}"
    assert imperial_box and imperial_box["width"] > 0, f"Imperial scale invalid: {imperial_box}"
    metric_text = page.locator(".ol-scale-metric-inner").first.inner_text()
    imperial_text = page.locator(".ol-scale-imperial-inner").first.inner_text()
    assert "km" in metric_text, f"Metric scale missing km: {metric_text!r}"
    assert "mi" in imperial_text or "ft" in imperial_text, (
        f"Imperial scale missing mi/ft: {imperial_text!r}")

    page.evaluate(
        """() => {
            const m = window.southUpMap;
            const ext = m.getView().getProjection().getExtent();
            m.getView().fit(ext, { size: m.getSize() });
            m.renderSync();
        }"""
    )
    page.wait_for_timeout(200)

    verify_viewport_clamping(page, initial_res, vp_box)

    hovered_countries: dict[str, str] = {}
    for target_country in ("Brazil", "Australia"):
        pt = get_country_screen_point(page, target_country)
        page.mouse.move(pt["clientX"], pt["clientY"])
        page.wait_for_function(
            """(expected) => {
                const tip = document.getElementById('tooltip');
                if (!tip) return false;
                const style = window.getComputedStyle(tip);
                return style.display !== 'none' && tip.textContent.trim() === expected;
            }""",
            arg=target_country,
            timeout=5000,
        )
        tip_box = page.locator("#tooltip").bounding_box()
        tip_text = page.locator("#tooltip").inner_text().strip()
        assert tip_box and tip_box["width"] > 0 and tip_box["height"] > 0, f"#tooltip missing for {target_country}"
        assert tip_text == target_country, f"Expected tooltip '{target_country}', got '{tip_text}'"
        hovered_countries[target_country] = tip_text

    return {
        "zoom_in_resolution": res_zoom_in,
        "zoom_out_resolution": res_zoom_out,
        "wheel_resolution": after_wheel_res,
        "pan_center_delta": [round(delta_x, 1), round(delta_y, 1)],
                "hovered_countries": hovered_countries,
    }


def verify_mode_full_suite(browser: Any, url: str, mode_label: str) -> dict[str, Any]:
    """Run complete desktop, ?theme=dark, and responsive verification for a URL (file:// or http://)."""
    session = verify_viewport_load(browser, url, 1280, 800)
    context = session["context"]
    page = session["page"]
    try:
        initial_res = float(session["view_state"]["resolution"])
        initial_zoom = float(session["view_state"]["zoom"])
        layer_counts = get_layer_feature_counts(page)
        interactions = _verify_interactions(page, session["vp_box"], initial_res, initial_zoom)
        drag_render = verify_live_drag_rendering(page, session["vp_box"])
        infinite_scroll = verify_infinite_horizontal_scroll(page, session["vp_box"])
        fine_graticules = verify_fine_graticule_fade_in(page)
        _verify_style_audit(page)
        capital_legend = verify_capital_squares_and_italic_legend(page)
        verify_web_wikipedia_labels(page)
        _verify_borders_and_themes(page, session["vp_box"])

        assert not session["console_errors"], f"[{mode_label}] console errors: {session['console_errors']}"
        assert not session["page_errors"], f"[{mode_label}] page errors: {session['page_errors']}"
        assert not session["http_errors"], f"[{mode_label}] HTTP >= 400 errors: {session['http_errors']}"
        assert not session["request_failures"], f"[{mode_label}] failed requests: {session['request_failures']}"
        assert not session["external_requests"], f"[{mode_label}] non-file:// requests: {session['external_requests']}"
    finally:
        context.close()

    # Verify ?theme=dark query parameter initializes directly in dark mode
    dark_url = f"{url}&theme=dark" if "?" in url else f"{url}?theme=dark"
    dark_session = verify_viewport_load(browser, dark_url, 1280, 800)
    try:
        theme_val = dark_session["page"].evaluate("document.documentElement.dataset.theme")
        assert theme_val == "dark", f"[{mode_label}] ?theme=dark initialized as {theme_val!r}"
        verify_web_wikipedia_labels(dark_session["page"])
    finally:
        dark_session["context"].close()
    dial_guard = verify_dark_dial_orientation_on_load(
        browser, dark_url, wait_for_map_ready)

    # Responsive narrow (640x480) and smartphone (390x844) viewport checks
    mobile_res, mobile_center = None, None
    for rw, rh in ((640, 480), (390, 844)):
        mobile_session = verify_viewport_load(browser, url, rw, rh)
        try:
            wait_for_theme_transition(mobile_session["page"])
            verify_theme_layout_and_curved_labels(mobile_session["page"])
            if rw == 640:
                mobile_res, mobile_center = mobile_session["view_state"]["resolution"], mobile_session["view_state"]["center"]
            mobile_ticks = int(mobile_session["page"].evaluate(
                "document.querySelectorAll('#deg-axis-top .deg-tick').length"))
            assert 0 < mobile_ticks < len(EXPECTED_LON_LABELS), (
                f"[{mode_label} {rw}x{rh}] degree labels were not decimated: {mobile_ticks}")
        finally:
            mobile_session["context"].close()

    touch_summary = verify_multi_touch_pinch_without_rotation(browser, url, wait_for_map_ready)
    pinch_cover = verify_pinch_zoom_out_stays_covering(browser, url, wait_for_map_ready)

    return {
        "ok": True,
        "mode": mode_label,
        "url": url,
        "desktop_viewport": [1280, 800],
        "initial_resolution": initial_res,
        "layer_feature_counts": layer_counts,
        **interactions,
        "live_drag_render_ok": bool(drag_render.get("matchesBrazilLand")),
        "infinite_horizontal_scroll": infinite_scroll,
        "fine_graticules": fine_graticules,
        "capital_markers": capital_legend,
        "dark_query_ok": True,
        "dark_dial_orientation": dial_guard,
        "responsive_viewport": [640, 480],
        "responsive_resolution": mobile_res,
        "responsive_center": mobile_center,
        "multi_touch": touch_summary,
        "pinch_zoom_out_cover": pinch_cover,
    }


def verify_http_fetch_fallback(browser: Any, http_url: str, expected_counts: dict[str, int]) -> dict[str, Any]:
    """Verify HTTP fetch() fallback loads extent.json and all 7 .geojson files cleanly when data/*.js are absent."""
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []
    request_failures: list[str] = []
    seen_fallback: dict[str, int] = {}

    page.route(
        "**/data/*.js",
        lambda route: route.fulfill(status=200, content_type="application/javascript", body=""),
    )
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: page_errors.append(str(exc)))
    page.on("requestfailed", lambda req: request_failures.append(f"{req.url}: {req.failure}"))

    def on_response(resp: Any) -> None:
        if resp.status >= 400:
            http_errors.append(f"{resp.status} {resp.url}")
        clean_url = resp.url.split("?", 1)[0]
        for asset in REQUIRED_FETCH_FALLBACK_ASSETS:
            if clean_url.endswith(("/" + asset, asset)):
                seen_fallback[asset] = resp.status

    page.on("response", on_response)
    try:
        page.goto(http_url, wait_until="networkidle", timeout=30000)
        wait_for_map_ready(page)
        counts = get_layer_feature_counts(page)
        assert not console_errors, f"[http-fallback] console errors: {console_errors}"
        assert not page_errors, f"[http-fallback] page errors: {page_errors}"
        assert not http_errors, f"[http-fallback] HTTP >= 400 errors: {http_errors}"
        assert not request_failures, f"[http-fallback] failed requests: {request_failures}"
        missing = [a for a in REQUIRED_FETCH_FALLBACK_ASSETS if seen_fallback.get(a) != 200]
        assert not missing, f"[http-fallback] missing fetch() assets: {missing}; seen={seen_fallback}"
        assert counts == expected_counts, (
            f"[http-fallback] feature count mismatch: fallback={counts} vs expected={expected_counts}"
        )
        return {"ok": True, "mode": "http_fetch_fallback", "layer_feature_counts": counts}
    finally:
        context.close()


def run_tests() -> None:
    map_url = os.environ.get("MAP_FRAME_URL")
    server: ThreadedHTTPServer | None = None
    file_url: str | None = None

    if not map_url:
        for rel in REQUIRED_DISK_ASSETS:
            path = WEB_DIR / rel
            if not path.is_file() or path.stat().st_size == 0:
                raise FileNotFoundError(f"Required web asset missing or empty: {path}")
        file_url = (WEB_DIR / "map-frame.html").resolve().as_uri()
        server, _thread, map_url = start_static_server(WEB_DIR)

    try:
        with sync_playwright() as p:
            launch_args = ["--no-proxy-server"] if server is not None else []
            browser = p.chromium.launch(headless=True, args=launch_args)
            try:
                http_summary = verify_mode_full_suite(browser, map_url, "http")
                print(json.dumps(http_summary))

                if file_url is not None:
                    file_summary = verify_mode_full_suite(browser, file_url, "file")
                    assert file_summary["layer_feature_counts"] == http_summary["layer_feature_counts"], (
                        f"Layer feature count mismatch between file:// and http://: "
                        f"file={file_summary['layer_feature_counts']} vs http={http_summary['layer_feature_counts']}"
                    )
                    print(json.dumps(file_summary))

                    fallback_summary = verify_http_fetch_fallback(
                        browser, map_url, http_summary["layer_feature_counts"]
                    )
                    print(json.dumps(fallback_summary))

                pan_stability_summary = verify_graticule_pan_stability(
                    browser, map_url, wait_for_map_ready
                )
                print(json.dumps(pan_stability_summary))
            finally:
                browser.close()
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    try:
        run_tests()
    except Exception as exc:  # noqa: BLE001 - top-level CLI test runner formats all failures cleanly
        print(f"TEST FAILURE: {exc}", file=sys.stderr)
        sys.exit(1)
