#!/usr/bin/env python3
"""Playwright CI regression test for graticule label stability while panning without zooming."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "out" / "web"

PAN_STABILITY_VIEWPORTS: tuple[tuple[str, int, int], ...] = (
    ("mobile_portrait", 390, 844),
    ("mobile_landscape", 640, 480),
    ("tablet", 768, 1024),
    ("desktop", 1280, 800),
)

TARGET_RESOLUTIONS: tuple[tuple[str, float | None], ...] = (
    ("cover", None),
    ("polar_25k", 25000.0),
    ("mid_14k", 14000.0),
    ("fade5_8500", 8500.0),
    ("full5_5000", 5000.0),
    ("fade1_1900", 1900.0),
    ("full1_1000", 1000.0),
)

_PAN_AUDIT_JS = """([targets, edgeMarginPx, stepCount]) => {
    const m = window.southUpMap;
    const v = m.getView();
    const ext = v.getProjection().getExtent();
    const worldW = ext[2] - ext[0];
    const size = m.getSize();
    const minRes = v.getResolutionForZoom(v.getMaxZoom());
    const maxRes = v.getResolutionForZoom(v.getMinZoom());

    const byId = Object.fromEntries(m.getLayers().getArray().map(l => [l.get('id'), l]));
    const allMers = [];
    const allPars = [];
    const seenMer = new Set();
    const seenPar = new Set();
    for (const [id, step] of [['graticules', 15], ['graticules_5', 5], ['graticules_1', 1]]) {
        const layer = byId[id];
        if (!layer || !layer.getSource) continue;
        for (const f of layer.getSource().getFeatures()) {
            const dir = f.get('direction');
            const deg = Math.round(Number(f.get('degrees')));
            const pt = f.getGeometry().getFirstCoordinate();
            if (dir === 'meridian' && !seenMer.has(deg)) {
                seenMer.add(deg);
                allMers.push({ deg, step, x: pt[0] });
            } else if (dir === 'parallel' && !seenPar.has(deg)) {
                seenPar.add(deg);
                allPars.push({ deg, step, y: pt[1] });
            }
        }
    }

    const readAxisKeys = (axisId) => {
        const keys = [];
        for (const el of document.querySelectorAll(`#${axisId} .deg-tick`)) {
            keys.push(`${el.dataset.step}:${el.dataset.deg}`);
        }
        return keys;
    };

    const summaries = [];
    const failures = [];

    for (const [label, requestedRes] of targets) {
        const rawRes = requestedRes === null ? maxRes : requestedRes;
        if (rawRes > maxRes + 1.0 || rawRes < minRes - 1.0) continue;
        v.setResolution(rawRes);
        const res = v.getResolution();
        const halfH = (size[1] * res) / 2.0;
        const minY = ext[1] + halfH;
        const maxY = ext[3] - halfH;
        const ySpan = Math.max(0, maxY - minY);

        const seenLon = new Map();
        const seenLat = new Map();
        const lonFlips = [];
        const latFlips = [];
        const axisMismatches = [];
        let maxLonLabels = 0;
        let maxLatLabels = 0;
        let seenFineTicks = false;

        // Sweep across horizontal (including 180-deg seam) and vertical (including polar) pans.
        for (let s = 0; s < stepCount; s += 1) {
            const cx = (s * res * 23) + (s >= stepCount / 2 ? worldW * 0.5 : 0);
            let cy = 0;
            if (ySpan > 0) {
                if (s < 4) {
                    // Near southern high latitudes (top edge)
                    cy = maxY - s * res * 13;
                } else if (s < 8) {
                    // Near northern high latitudes (bottom edge)
                    cy = minY + (s - 4) * res * 13;
                } else {
                    const frac = (s - 8) / Math.max(1, stepCount - 9);
                    cy = minY + ySpan * frac;
                }
                cy = Math.min(maxY, Math.max(minY, cy));
            }
            v.setCenter([cx, cy]);
            m.renderSync();

            const curRes = v.getResolution();
            if (Math.abs(curRes - res) > 1e-4) {
                failures.push({ label, reason: 'resolution_drifted', expected: res, actual: curRes, step: s });
                break;
            }
            const c = v.getCenter();
            const topKeys = readAxisKeys('deg-axis-top');
            const botKeys = readAxisKeys('deg-axis-bottom');
            const leftKeys = readAxisKeys('deg-axis-left');
            const rightKeys = readAxisKeys('deg-axis-right');

            if (topKeys.join('|') !== botKeys.join('|')) {
                axisMismatches.push({ axis: 'lon', step: s, top: topKeys, bottom: botKeys });
            }
            if (leftKeys.join('|') !== rightKeys.join('|')) {
                axisMismatches.push({ axis: 'lat', step: s, left: leftKeys, right: rightKeys });
            }

            const topSet = new Set(topKeys);
            const leftSet = new Set(leftKeys);
            maxLonLabels = Math.max(maxLonLabels, topKeys.length);
            maxLatLabels = Math.max(maxLatLabels, leftKeys.length);
            if ([...topKeys, ...leftKeys].some(k => !k.startsWith('15:'))) {
                seenFineTicks = true;
            }

            for (const item of allMers) {
                const k = Math.round((c[0] - item.x) / worldW);
                const px = (item.x + k * worldW - c[0]) / res + size[0] * 0.5;
                if (px >= edgeMarginPx && px <= size[0] - edgeMarginPx) {
                    const key = `${item.step}:${item.deg}`;
                    const labeled = topSet.has(key);
                    if (seenLon.has(key) && seenLon.get(key) !== labeled) {
                        lonFlips.push({ key, step: s, px: Math.round(px), was: seenLon.get(key), now: labeled });
                    }
                    seenLon.set(key, labeled);
                }
            }

            for (const item of allPars) {
                const px = (c[1] - item.y) / res + size[1] * 0.5;
                if (px >= edgeMarginPx && px <= size[1] - edgeMarginPx) {
                    const key = `${item.step}:${item.deg}`;
                    const labeled = leftSet.has(key);
                    if (seenLat.has(key) && seenLat.get(key) !== labeled) {
                        latFlips.push({ key, step: s, px: Math.round(px), was: seenLat.get(key), now: labeled });
                    }
                    seenLat.set(key, labeled);
                }
            }
        }

        if (lonFlips.length || latFlips.length || axisMismatches.length) {
            failures.push({
                label,
                res: Math.round(res),
                lonFlips: lonFlips.slice(0, 5),
                latFlips: latFlips.slice(0, 5),
                axisMismatches: axisMismatches.slice(0, 3),
            });
        }
        summaries.push({
            label,
            res: Math.round(res),
            maxLonLabels,
            maxLatLabels,
            seenFineTicks,
        });
    }

    return { size, minRes: Math.round(minRes), maxRes: Math.round(maxRes), summaries, failures };
}"""

_READ_LIVE_FRAME_JS = """(edgeMarginPx) => {
    const m = window.southUpMap;
    const v = m.getView();
    const ext = v.getProjection().getExtent();
    const worldW = ext[2] - ext[0];
    const size = m.getSize();
    const res = v.getResolution();
    const c = v.getCenter();
    const byId = Object.fromEntries(m.getLayers().getArray().map(l => [l.get('id'), l]));
    const topSet = new Set(Array.from(document.querySelectorAll('#deg-axis-top .deg-tick')).map(e => `${e.dataset.step}:${e.dataset.deg}`));
    const leftSet = new Set(Array.from(document.querySelectorAll('#deg-axis-left .deg-tick')).map(e => `${e.dataset.step}:${e.dataset.deg}`));
    const lonStates = {};
    const latStates = {};
    for (const [id, step] of [['graticules', 15], ['graticules_5', 5], ['graticules_1', 1]]) {
        const layer = byId[id];
        if (!layer || !layer.getSource) continue;
        for (const f of layer.getSource().getFeatures()) {
            const dir = f.get('direction');
            const deg = Math.round(Number(f.get('degrees')));
            const pt = f.getGeometry().getFirstCoordinate();
            const key = `${step}:${deg}`;
            if (dir === 'meridian' && !(key in lonStates)) {
                const k = Math.round((c[0] - pt[0]) / worldW);
                const px = (pt[0] + k * worldW - c[0]) / res + size[0] * 0.5;
                if (px >= edgeMarginPx && px <= size[0] - edgeMarginPx) {
                    lonStates[key] = topSet.has(key);
                }
            } else if (dir === 'parallel' && !(key in latStates)) {
                const px = (c[1] - pt[1]) / res + size[1] * 0.5;
                if (px >= edgeMarginPx && px <= size[1] - edgeMarginPx) {
                    latStates[key] = leftSet.has(key);
                }
            }
        }
    }
    return { res, lonStates, latStates };
}"""


def _verify_live_mouse_drag_pan(page: Any, vp_name: str, target_res: float = 1900.0) -> None:
    """Drag the map with the mouse at constant zoom and assert graticule labels stay stable mid-drag."""
    vp_box = page.locator("#map > .ol-viewport").bounding_box()
    assert vp_box and vp_box["width"] > 0 and vp_box["height"] > 0, (
        f"[{vp_name}] invalid map viewport box during mouse-drag pan check: {vp_box}"
    )
    page.evaluate(
        """(res) => {
            const m = window.southUpMap;
            const v = m.getView();
            const ext = v.getProjection().getExtent();
            v.setResolution(res);
            const halfH = (m.getSize()[1] * v.getResolution()) / 2.0;
            v.setCenter([0, ext[3] - halfH - 50000]);
            m.renderSync();
        }""",
        target_res,
    )
    page.wait_for_timeout(80)

    seen_lon: dict[str, bool] = {}
    seen_lat: dict[str, bool] = {}
    start_x = vp_box["x"] + vp_box["width"] * 0.72
    start_y = vp_box["y"] + vp_box["height"] * 0.30
    end_x = vp_box["x"] + vp_box["width"] * 0.28
    end_y = vp_box["y"] + vp_box["height"] * 0.70

    base_res = float(page.evaluate("window.southUpMap.getView().getResolution()"))
    page.mouse.move(start_x, start_y)
    page.mouse.down()
    try:
        for frac in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):
            cur_x = start_x + (end_x - start_x) * frac
            cur_y = start_y + (end_y - start_y) * frac
            page.mouse.move(cur_x, cur_y, steps=3)
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => r()))")
            snap = page.evaluate(_READ_LIVE_FRAME_JS, 6)
            assert abs(float(snap["res"]) - base_res) < 1e-3, (
                f"[{vp_name}] drag pan unexpectedly changed resolution: {base_res} -> {snap['res']}"
            )
            for key, labeled in snap["lonStates"].items():
                if key in seen_lon:
                    assert seen_lon[key] == labeled, (
                        f"[{vp_name}] live-drag longitude graticule {key} flickered {seen_lon[key]} -> {labeled}"
                    )
                seen_lon[key] = labeled
            for key, labeled in snap["latStates"].items():
                if key in seen_lat:
                    assert seen_lat[key] == labeled, (
                        f"[{vp_name}] live-drag latitude graticule {key} flickered {seen_lat[key]} -> {labeled}"
                    )
                seen_lat[key] = labeled
    finally:
        page.mouse.up()
    page.wait_for_timeout(120)
    assert len(seen_lon) >= 2 and len(seen_lat) >= 2, (
        f"[{vp_name}] live-drag pan did not sample enough graticules: lon={len(seen_lon)} lat={len(seen_lat)}"
    )


def _verify_viewport_pan_stability(
    browser: Any,
    url: str,
    wait_ready: Any,
    targets: list[list[Any]],
    vp_name: str,
    width: int,
    height: int,
) -> dict[str, Any]:
    context = browser.new_context(viewport={"width": width, "height": height})
    page = context.new_page()
    console_errors: list[str] = []
    page_errors: list[str] = []

    def on_console(msg: Any) -> None:
        if msg.type == "error":
            console_errors.append(msg.text)

    def on_pageerror(exc: Any) -> None:
        page_errors.append(str(exc))

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    try:
        page.goto(url, wait_until="networkidle", timeout=30000)
        wait_ready(page)
        audit = page.evaluate(_PAN_AUDIT_JS, [targets, 6, 14])
        assert not audit["failures"], (
            f"[{vp_name} {width}x{height}] graticule labels flickered or mismatched during pan: "
            f"{audit['failures']}"
        )
        assert len(audit["summaries"]) >= 5, (
            f"[{vp_name} {width}x{height}] too few zoom levels tested: {audit['summaries']}"
        )
        for item in audit["summaries"]:
            assert item["maxLonLabels"] >= 2 and item["maxLatLabels"] >= 2, (
                f"[{vp_name} {width}x{height}] unexpectedly sparse graticule labels at {item}"
            )
            if item["label"] in ("full5_5000", "fade1_1900", "full1_1000"):
                assert item["seenFineTicks"], (
                    f"[{vp_name} {width}x{height}] expected fine graticule ticks at {item}"
                )

        _verify_live_mouse_drag_pan(page, vp_name, target_res=1900.0)
        assert not console_errors, f"[{vp_name} {width}x{height}] console errors: {console_errors}"
        assert not page_errors, f"[{vp_name} {width}x{height}] page errors: {page_errors}"
        return {
            "viewport": [width, height],
            "zooms_checked": len(audit["summaries"]),
        }
    finally:
        context.close()


def verify_graticule_pan_stability(
    browser: Any,
    url: str,
    wait_ready: Any,
) -> dict[str, Any]:
    """Assert graticule labels never flicker or switch across pan steps at mobile, tablet, and desktop viewports."""
    viewport_results: dict[str, Any] = {}
    targets = [[name, res] for name, res in TARGET_RESOLUTIONS]

    for vp_name, width, height in PAN_STABILITY_VIEWPORTS:
        viewport_results[vp_name] = _verify_viewport_pan_stability(
            browser, url, wait_ready, targets, vp_name, width, height
        )

    return {"ok": True, "viewports": viewport_results}


def _default_wait_ready(page: Any) -> None:
    page.wait_for_selector("#map > .ol-viewport canvas", state="visible", timeout=20000)
    page.wait_for_function(
        """() => {
            const m = window.southUpMap;
            if (!m || !m.getSize() || m.getSize()[0] <= 0) return false;
            return document.querySelectorAll('#deg-axis-top .deg-tick').length > 0;
        }""",
        timeout=30000,
    )


def main() -> None:
    url = os.environ.get("MAP_FRAME_URL") or (WEB_DIR / "map-frame.html").resolve().as_uri()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            summary = verify_graticule_pan_stability(browser, url, _default_wait_ready)
            print(json.dumps(summary))
        finally:
            browser.close()


if __name__ == "__main__":
    main()
