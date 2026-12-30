"""Focused Playwright E2E checks for live drag rendering, fine graticule fade-in, and legend/capital styling."""
from __future__ import annotations

import math
from typing import Any


def verify_capital_squares_and_italic_legend(page: Any) -> dict[str, Any]:
    """Verify National Capitals render as upright squares, cities as circles, and legend explains italics."""
    legend_audit = page.evaluate(
        """() => {
            const legend = document.getElementById('map-legend');
            const cap = document.querySelector('#map-legend .swatch-capital');
            const city = document.querySelector('#map-legend .swatch-city');
            const italic = document.querySelector('#map-legend .swatch-italic');
            const capStyle = cap ? getComputedStyle(cap) : null;
            const cityStyle = city ? getComputedStyle(city) : null;
            const italicStyle = italic ? getComputedStyle(italic) : null;
            return {
                text: legend ? legend.innerText : '',
                capBox: cap ? cap.getBoundingClientRect().toJSON() : null,
                cityBox: city ? city.getBoundingClientRect().toJSON() : null,
                italicBox: italic ? italic.getBoundingClientRect().toJSON() : null,
                capRadius: capStyle ? capStyle.borderRadius : null,
                cityRadius: cityStyle ? cityStyle.borderRadius : null,
                italicFontStyle: italicStyle ? italicStyle.fontStyle : null,
            };
        }"""
    )
    assert legend_audit["capBox"] and legend_audit["capBox"]["width"] > 0, (
        f"Missing .swatch-capital in web legend: {legend_audit}"
    )
    assert legend_audit["capRadius"] in ("0px", "0"), (
        f"National capital swatch should be a square (border-radius 0px), got {legend_audit['capRadius']!r}"
    )
    assert legend_audit["cityBox"] and legend_audit["cityBox"]["width"] > 0, (
        f"Missing .swatch-city in web legend: {legend_audit}"
    )
    assert legend_audit["cityRadius"] == "50%", (
        f"Major city swatch should be a circle (border-radius 50%), got {legend_audit['cityRadius']!r}"
    )
    assert legend_audit["italicBox"] and legend_audit["italicBox"]["width"] > 0, (
        f"Missing .swatch-italic in web legend: {legend_audit}"
    )
    assert legend_audit["italicFontStyle"] == "italic", (
        f"Italic legend swatch is not italicized: {legend_audit['italicFontStyle']!r}"
    )
    legend_text = legend_audit["text"]
    for required in ("National capital", "Major city", "Subnational division, disputed area, or Antarctica"):
        assert required in legend_text, f"Web legend missing required explanation {required!r}: {legend_text!r}"

    marker_audit = page.evaluate(
        """() => {
            const m = window.southUpMap;
            const placesLayer = m.getLayers().getArray().find(l => l.get('id') === 'places');
            const styleFn = placesLayer.getStyle();
            let capChecked = 0;
            let capSquares = 0;
            let cityChecked = 0;
            let cityCircles = 0;
            for (const f of placesLayer.getSource().getFeatures()) {
                const st = styleFn(f, 2000);
                if (!st || !st.getImage) continue;
                const img = st.getImage();
                if (!img) continue;
                const isCap = f.get('WB_CITY_CL') === 'National Capital' || f.get('SCALERANK') === 0;
                if (isCap) {
                    capChecked += 1;
                    if (typeof img.getPoints === 'function' && img.getPoints() === 4) {
                        capSquares += 1;
                    }
                } else {
                    cityChecked += 1;
                    if (img instanceof ol.style.Circle) {
                        cityCircles += 1;
                    }
                }
            }
            const nonLiveLayers = m.getLayers().getArray()
                .filter(l => typeof l.getUpdateWhileInteracting === 'function' && (
                    !l.getUpdateWhileInteracting() || !l.getUpdateWhileAnimating()
                ))
                .map(l => l.get('id'));
            return { capChecked, capSquares, cityChecked, cityCircles, nonLiveLayers };
        }"""
    )
    assert marker_audit["capChecked"] >= 100 and marker_audit["capSquares"] == marker_audit["capChecked"], (
        f"National capitals must use 4-point square RegularShape: {marker_audit}"
    )
    assert marker_audit["cityChecked"] >= 100 and marker_audit["cityCircles"] == marker_audit["cityChecked"], (
        f"Non-capital cities must use Circle markers: {marker_audit}"
    )
    assert not marker_audit["nonLiveLayers"], (
        f"Vector layers missing updateWhileInteracting/updateWhileAnimating: {marker_audit['nonLiveLayers']}"
    )
    return marker_audit


def verify_live_drag_rendering(page: Any, vp_box: dict[str, Any]) -> dict[str, Any]:
    """Verify the map actively renders newly dragged-in regions BEFORE mouse release."""
    # Start zoomed in over open South Atlantic/Pacific ocean directly adjacent to South America (Brazil),
    # then drag far (> 320px, well beyond OL's default 100px renderBuffer) to pull Brazil into view
    # and assert land pixels are rendered on canvas while mouse is still held down.
    prep = page.evaluate(
        """() => {
            const m = window.southUpMap;
            const cLayer = m.getLayers().getArray().find(l => l.get('id') === 'countries');
            const brazil = cLayer.getSource().getFeatures().find(f => f.get('NAME') === 'Brazil');
            const geom = brazil.getGeometry();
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
            const pt = poly.getInteriorPoint().getCoordinates();
            const res = 5000;
            const size = m.getSize();
            // Position initial center so Brazil sits well off the right edge of the viewport (> 250px outside).
            const offsetX = size[0] * 0.72 * res;
            const view = m.getView();
            view.setResolution(res);
            view.setCenter([pt[0] - offsetX, pt[1]]);
            m.renderSync();
            const pxBefore = m.getPixelFromCoordinate([pt[0], pt[1]]);
            return { brazilCoord: [pt[0], pt[1]], pxBefore, size };
        }"""
    )
    page.wait_for_timeout(120)
    assert prep["pxBefore"][0] > prep["size"][0] + 150, (
        f"Setup error: Brazil should start well off-screen right, got pxBefore={prep['pxBefore']} size={prep['size']}"
    )

    start_x = vp_box["x"] + vp_box["width"] * 0.85
    start_y = vp_box["y"] + vp_box["height"] * 0.50
    drag_dx = -vp_box["width"] * 0.65

    page.mouse.move(start_x, start_y)
    page.mouse.down()
    try:
        # Drag Brazil cleanly onto the screen while keeping the pointer held down!
        page.mouse.move(start_x + drag_dx, start_y, steps=18)
        # Allow browser paint frames to execute while still dragging (BEFORE mouse.up).
        mid_drag = page.evaluate(
            """(brazilCoord) => new Promise(resolve => {
                requestAnimationFrame(() => requestAnimationFrame(() => {
                    const m = window.southUpMap;
                    const view = m.getView();
                    const px = m.getPixelFromCoordinate(brazilCoord);
                    const canvases = Array.from(document.querySelectorAll('#map .ol-viewport canvas'));
                    const dpr = window.devicePixelRatio || 1;
                    let sampled = null;
                    let nonTransparent = false;
                    let matchesBrazilLand = false;
                    for (const c of canvases) {
                        const ctx = c.getContext('2d');
                        if (!ctx) continue;
                        const sx = Math.round(px[0] * dpr);
                        const sy = Math.round(px[1] * dpr);
                        if (sx < 0 || sy < 0 || sx >= c.width || sy >= c.height) continue;
                        const data = ctx.getImageData(sx, sy, 1, 1).data;
                        if (data[3] > 200) {
                            nonTransparent = true;
                            sampled = Array.from(data);
                            // Ocean bg is #bcd4e6 (188,212,230) or dark #0e1726 (14,23,38); land fill differs clearly.
                            const isLightOcean = Math.abs(data[0] - 188) < 8 && Math.abs(data[1] - 212) < 8 && Math.abs(data[2] - 230) < 8;
                            const isDarkOcean = Math.abs(data[0] - 14) < 8 && Math.abs(data[1] - 23) < 8 && Math.abs(data[2] - 38) < 8;
                            if (!isLightOcean && !isDarkOcean) {
                                matchesBrazilLand = true;
                                break;
                            }
                        }
                    }
                    resolve({
                        interacting: view.getInteracting(),
                        px,
                        size: m.getSize(),
                        sampled,
                        nonTransparent,
                        matchesBrazilLand,
                    });
                }));
            })""",
            prep["brazilCoord"],
        )
    finally:
        page.mouse.up()

    assert mid_drag["interacting"] is True, f"Expected view.getInteracting()===true before mouse.up: {mid_drag}"
    assert 0 <= mid_drag["px"][0] <= mid_drag["size"][0], (
        f"Brazil was not panned into viewport mid-drag: {mid_drag}"
    )
    assert mid_drag["nonTransparent"] and mid_drag["matchesBrazilLand"], (
        f"Newly panned-in region did not render on canvas during drag before cursor release: {mid_drag}"
    )

    # Restore full world view
    page.evaluate(
        """() => {
            const m = window.southUpMap;
            m.getView().fit(m.getView().getProjection().getExtent(), { size: m.getSize() });
            m.renderSync();
        }"""
    )
    page.wait_for_timeout(120)
    return mid_drag


def verify_fine_graticule_fade_in(page: Any) -> dict[str, Any]:
    """Verify 5-degree and 1-degree graticule lines and border labels smoothly fade in when zoomed in."""
    def inspect_at_res(res: float | None) -> dict[str, Any]:
        return page.evaluate(
            """(targetRes) => {
                const m = window.southUpMap;
                const v = m.getView();
                if (targetRes === null) {
                    v.fit(v.getProjection().getExtent(), { size: m.getSize() });
                } else {
                    v.setCenter([0, 0]);
                    v.setResolution(targetRes);
                }
                m.renderSync();
                const byId = Object.fromEntries(m.getLayers().getArray().map(l => [l.get('id'), l]));
                const g5 = byId.graticules_5;
                const g1 = byId.graticules_1;
                const readTicks = (step) => {
                    const top = Array.from(document.querySelectorAll(`#deg-axis-top .deg-tick[data-step="${step}"]`));
                    const left = Array.from(document.querySelectorAll(`#deg-axis-left .deg-tick[data-step="${step}"]`));
                    const opacities = [...top, ...left].map(el => parseFloat(getComputedStyle(el).opacity));
                    return {
                        topCount: top.length,
                        leftCount: left.length,
                        topLabels: top.map(el => el.textContent.trim()),
                        leftLabels: left.map(el => el.textContent.trim()),
                        minOpacity: opacities.length ? Math.min(...opacities) : 0,
                        maxOpacity: opacities.length ? Math.max(...opacities) : 0,
                    };
                };
                return {
                    res: v.getResolution(),
                    g5Visible: g5 ? g5.getVisible() : false,
                    g5Opacity: g5 ? g5.getOpacity() : -1,
                    g1Visible: g1 ? g1.getVisible() : false,
                    g1Opacity: g1 ? g1.getOpacity() : -1,
                    ticks5: readTicks(5),
                    ticks1: readTicks(1),
                };
            }""",
            res,
        )

    world = inspect_at_res(None)
    assert not world["g5Visible"] and world["g5Opacity"] == 0, f"5-deg layer should be hidden at world zoom: {world}"
    assert not world["g1Visible"] and world["g1Opacity"] == 0, f"1-deg layer should be hidden at world zoom: {world}"
    assert world["ticks5"]["topCount"] == 0 and world["ticks1"]["topCount"] == 0, (
        f"Fine ticks should not show at world zoom: {world}"
    )

    mid5 = inspect_at_res(8000.0)
    assert mid5["g5Visible"] and 0.05 < mid5["g5Opacity"] < 0.95, (
        f"Expected 5-deg graticules mid-fade (0 < opacity < 1) at res=8000: {mid5}"
    )
    assert mid5["ticks5"]["topCount"] > 0 and mid5["ticks5"]["leftCount"] > 0, (
        f"Expected 5-deg border labels mid-fade at res=8000: {mid5}"
    )
    assert 0.05 < mid5["ticks5"]["maxOpacity"] < 0.95, (
        f"Expected 5-deg border labels partial opacity at res=8000: {mid5}"
    )

    full5 = inspect_at_res(4500.0)
    assert full5["g5Visible"] and full5["g5Opacity"] >= 0.99, (
        f"Expected 5-deg graticules at full opacity at res=4500: {full5}"
    )
    assert full5["ticks5"]["topCount"] > 0 and full5["ticks5"]["minOpacity"] >= 0.99, (
        f"Expected 5-deg border labels at full opacity at res=4500: {full5}"
    )
    assert not full5["g1Visible"] and full5["g1Opacity"] == 0, (
        f"1-deg layer should still be hidden at res=4500: {full5}"
    )

    mid1 = inspect_at_res(1900.0)
    assert mid1["g1Visible"] and 0.05 < mid1["g1Opacity"] < 0.95, (
        f"Expected 1-deg graticules mid-fade (0 < opacity < 1) at res=1900: {mid1}"
    )
    assert mid1["ticks1"]["topCount"] > 0 and mid1["ticks1"]["leftCount"] > 0, (
        f"Expected 1-deg border labels mid-fade at res=1900: {mid1}"
    )
    assert 0.05 < mid1["ticks1"]["maxOpacity"] < 0.95, (
        f"Expected 1-deg border labels partial opacity at res=1900: {mid1}"
    )

    full1 = inspect_at_res(900.0)
    assert full1["g1Visible"] and full1["g1Opacity"] >= 0.99, (
        f"Expected 1-deg graticules at full opacity at res=900: {full1}"
    )
    assert full1["ticks1"]["topCount"] > 0 and full1["ticks1"]["minOpacity"] >= 0.99, (
        f"Expected 1-deg border labels at full opacity at res=900: {full1}"
    )

    restored = inspect_at_res(None)
    assert not restored["g5Visible"] and not restored["g1Visible"], (
        f"Fine graticules did not fade back out on zoom out: {restored}"
    )
    return {
        "mid5_opacity": round(mid5["g5Opacity"], 3),
        "full5_ticks_top": full5["ticks5"]["topCount"],
        "mid1_opacity": round(mid1["g1Opacity"], 3),
        "full1_ticks_top": full1["ticks1"]["topCount"],
    }


def _sample_canvas_land(page: Any, coord: list[float]) -> dict[str, Any]:
    return page.evaluate(
        """(targetCoord) => {
            const m = window.southUpMap;
            const px = m.getPixelFromCoordinate(targetCoord);
            const canvases = Array.from(document.querySelectorAll('#map .ol-viewport canvas'));
            const dpr = window.devicePixelRatio || 1;
            let sampled = null;
            let isLand = false;
            for (const c of canvases) {
                const ctx = c.getContext('2d');
                if (!ctx || !px) continue;
                const sx = Math.round(px[0] * dpr);
                const sy = Math.round(px[1] * dpr);
                if (sx < 0 || sy < 0 || sx >= c.width || sy >= c.height) continue;
                const d = ctx.getImageData(sx, sy, 1, 1).data;
                if (d[3] > 200) {
                    sampled = Array.from(d);
                    const isLightOcean = Math.abs(d[0] - 188) < 8 && Math.abs(d[1] - 212) < 8 && Math.abs(d[2] - 230) < 8;
                    const isDarkOcean = Math.abs(d[0] - 14) < 8 && Math.abs(d[1] - 23) < 8 && Math.abs(d[2] - 38) < 8;
                    if (!isLightOcean && !isDarkOcean) {
                        isLand = true;
                        break;
                    }
                }
            }
            return { px, sampled, isLand };
        }""",
        coord,
    )


def verify_infinite_horizontal_scroll(page: Any, vp_box: dict[str, Any]) -> dict[str, Any]:
    """Verify the browser map scrolls infinitely horizontally with wrapped layers, rulers, and hover."""
    meta = page.evaluate(
        """() => {
            const m = window.southUpMap;
            const v = m.getView();
            const proj = v.getProjection();
            const ext = proj.getExtent();
            const cLayer = m.getLayers().getArray().find(l => l.get('id') === 'countries');
            const brazil = cLayer.getSource().getFeatures().find(f => f.get('NAME') === 'Brazil');
            const geom = brazil.getGeometry();
            let poly = geom;
            if (geom.getType() === 'MultiPolygon') {
                poly = geom.getPolygons().reduce((a, b) => (b.getArea() > a.getArea() ? b : a));
            }
            const pt = poly.getInteriorPoint().getCoordinates();
            const nonWrapping = m.getLayers().getArray()
                .filter(l => l.getSource && l.getSource() && l.getSource().getWrapX && !l.getSource().getWrapX())
                .map(l => l.get('id'));
            return {
                isGlobal: proj.isGlobal(),
                worldW: ext[2] - ext[0],
                ext,
                brazilCoord: [pt[0], pt[1]],
                nonWrapping,
            };
        }"""
    )
    assert meta["isGlobal"] is True, f"Projection must be global for infinite horizontal scroll: {meta}"
    assert not meta["nonWrapping"], f"Vector layers missing wrapX=true: {meta['nonWrapping']}"
    world_w = float(meta["worldW"])
    bx, by = meta["brazilCoord"]

    # Drag repeatedly leftward across > 1.25 full world widths and verify X is completely unclamped.
    page.evaluate("() => { const m = window.southUpMap; m.getView().setResolution(16000); m.getView().setCenter([0, 0]); m.renderSync(); }")
    cx = vp_box["x"] + vp_box["width"] * 0.5
    cy = vp_box["y"] + vp_box["height"] * 0.5
    for _ in range(3):
        page.mouse.move(vp_box["x"] + vp_box["width"] * 0.85, cy)
        page.mouse.down()
        page.mouse.move(vp_box["x"] + vp_box["width"] * 0.15, cy, steps=10)
        page.mouse.up()
        page.wait_for_timeout(120)
    center_right = page.evaluate("window.southUpMap.getView().getCenter()")
    assert center_right[0] > world_w * 1.1, (
        f"Horizontal scroll appears clamped on the right: center={center_right}, worldW={world_w}"
    )

    # Verify wrapped world copies (+1 and -1 worldW) render land pixels, degree rulers, and tooltips.
    wrapped_results: dict[str, Any] = {}
    for label, shift in (("plus_1w", world_w), ("minus_1w", -world_w)):
        target_x = bx + shift
        page.evaluate(
            """([tx, ty]) => {
                const m = window.southUpMap;
                m.getView().setResolution(12000);
                m.getView().setCenter([tx, ty]);
                m.renderSync();
            }""",
            [target_x, by],
        )
        page.wait_for_timeout(120)
        actual_center = page.evaluate("window.southUpMap.getView().getCenter()")
        assert abs(actual_center[0] - target_x) < 100.0, (
            f"[{label}] View clamped horizontal center {target_x:.1f} -> {actual_center}"
        )
        sample = _sample_canvas_land(page, [target_x, by])
        assert sample["isLand"], f"[{label}] Wrapped world copy did not render Brazil land pixels: {sample}"
        top_ticks = page.evaluate(
            "Array.from(document.querySelectorAll('#deg-axis-top .deg-tick')).map(el => el.textContent.trim())"
        )
        assert len(top_ticks) >= 3, f"[{label}] Degree border labels missing on wrapped world copy: {top_ticks}"

        # Hover wrapped Brazil at viewport center and confirm tooltip fires on wrapped world copy.
        page.mouse.move(cx, cy)
        page.wait_for_function(
            """() => {
                const tip = document.getElementById('tooltip');
                return tip && getComputedStyle(tip).display !== 'none' && tip.textContent.trim() === 'Brazil';
            }""",
            timeout=5000,
        )
        wrapped_results[label] = {"center_x": round(actual_center[0], 1), "top_ticks": len(top_ticks)}

    # Verify Y remains bounded (cannot scroll infinitely past poles).
    page.evaluate(
        """() => {
            const m = window.southUpMap;
            m.getView().setCenter([0, 5e7]);
            m.renderSync();
        }"""
    )
    clamped_y = float(page.evaluate("window.southUpMap.getView().getCenter()[1]"))
    assert abs(clamped_y) <= abs(float(meta["ext"][3])) + 1.0, (
        f"Vertical pan should stay clamped to polar extent, got y={clamped_y}"
    )

    # Restore initial world fit cleanly.
    page.evaluate(
        """() => {
            const m = window.southUpMap;
            m.getView().fit(m.getView().getProjection().getExtent(), { size: m.getSize() });
            m.renderSync();
        }"""
    )
    page.wait_for_timeout(120)
    return {"dragged_right_x": round(center_right[0], 1), "clamped_y": round(clamped_y, 1), **wrapped_results}


def _dispatch_touch(cdp: Any, event_type: str, points: list[tuple[float, float, int]]) -> None:
    """Dispatch a multi-touch CDP event with stable touch point ids."""
    cdp.send(
        "Input.dispatchTouchEvent",
        {
            "type": event_type,
            "touchPoints": [
                {"x": x, "y": y, "id": touch_id, "radiusX": 10, "radiusY": 10, "force": 1}
                for x, y, touch_id in points
            ],
        },
    )


def _reset_touch_view(page: Any) -> None:
    """Reset the map to a deterministic rotation-free view before a touch gesture."""
    page.evaluate(
        """() => {
            const m = window.southUpMap;
            const v = m.getView();
            v.setRotation(0);
            v.setResolution(16000);
            v.setCenter([0, 0]);
            window.__touchRotationLog = [];
            m.renderSync();
        }"""
    )
    page.wait_for_timeout(80)


def _touch_view_state(page: Any) -> dict[str, Any]:
    """Read current resolution, rotation, and any recorded rotation changes."""
    return page.evaluate(
        """() => {
            const v = window.southUpMap.getView();
            return {
                resolution: v.getResolution(),
                rotation: v.getRotation(),
                rotationLog: window.__touchRotationLog.slice(),
            };
        }"""
    )


def _run_touch_pinch(cdp: Any, page: Any, cx: float, cy: float, start_half: float, end_half: float) -> dict[str, Any]:
    """Perform a two-finger pinch-out or pinch-in gesture around (cx, cy)."""
    _reset_touch_view(page)
    before = _touch_view_state(page)
    steps = 12
    _dispatch_touch(cdp, "touchStart", [(cx - start_half, cy, 1), (cx + start_half, cy, 2)])
    for step in range(1, steps + 1):
        half = start_half + (end_half - start_half) * (step / steps)
        _dispatch_touch(cdp, "touchMove", [(cx - half, cy, 1), (cx + half, cy, 2)])
        page.wait_for_timeout(20)
    _dispatch_touch(cdp, "touchEnd", [])
    page.wait_for_timeout(450)
    after = _touch_view_state(page)
    return {"before": before, "after": after}


def _run_touch_twist(cdp: Any, page: Any, cx: float, cy: float, radius: float, angle: float) -> dict[str, Any]:
    """Perform a constant-radius two-finger twist gesture around (cx, cy)."""
    _reset_touch_view(page)
    before = _touch_view_state(page)
    steps = 24
    _dispatch_touch(cdp, "touchStart", [(cx - radius, cy, 1), (cx + radius, cy, 2)])
    for step in range(1, steps + 1):
        a = angle * (step / steps)
        offset_x = radius * math.cos(a)
        offset_y = radius * math.sin(a)
        _dispatch_touch(
            cdp,
            "touchMove",
            [(cx - offset_x, cy - offset_y, 1), (cx + offset_x, cy + offset_y, 2)],
        )
        page.wait_for_timeout(20)
    _dispatch_touch(cdp, "touchEnd", [])
    page.wait_for_timeout(450)
    after = _touch_view_state(page)
    return {"before": before, "after": after}


def wait_for_theme_transition(page: Any) -> None:
    """Wait until any Day/Night crossfade overlay and DOM theme transitions finish."""
    page.wait_for_function(
        """() => {
            if (document.documentElement.dataset.themeTransition === 'true') return false;
            const overlay = document.querySelector('.theme-crossfade-overlay');
            if (overlay) return false;
            const animations = document.getAnimations ? document.getAnimations() : [];
            return animations.every(a => a.playState !== 'running');
        }""",
        timeout=5000,
    )


def _read_theme_controls(page: Any) -> dict[str, Any]:
    """Read Day/Night button, transition, and data-source link state from the page."""
    return page.evaluate(
        """() => {
            const root = document.documentElement;
            const btn = document.getElementById('theme-toggle');
            const link = document.getElementById('data-source-link');
            const legend = document.getElementById('map-legend');
            const linkRect = link ? link.getBoundingClientRect() : null;
            const legendRect = legend ? legend.getBoundingClientRect() : null;
            return {
                theme: root.dataset.theme,
                transitioning: root.dataset.themeTransition || null,
                optionCount: btn ? btn.querySelectorAll('.theme-option').length : 0,
                activeOption: btn ? ([...btn.querySelectorAll('.theme-option')]
                    .filter(o => parseFloat(getComputedStyle(o).opacity) > 0.9)
                    .map(o => o.classList.contains('theme-option-day') ? 'day' : 'night')
                    .join(',')) : '',
                dialRotation: btn ? (parseFloat(btn.style.getPropertyValue('--dial-rot')) || 0) : 0,
                ariaPressed: btn ? btn.getAttribute('aria-pressed') : null,
                ariaLabel: btn ? btn.getAttribute('aria-label') : null,
                overlayCount: document.querySelectorAll('.theme-crossfade-overlay').length,
                linkTag: link ? link.tagName : null,
                linkHref: link ? link.getAttribute('href') : null,
                linkTarget: link ? link.getAttribute('target') : null,
                linkRel: link ? link.getAttribute('rel') : null,
                linkText: link ? link.textContent.trim() : '',
                linkVisible: Boolean(linkRect && linkRect.width > 0 && linkRect.height > 0),
                linkBottomRight: Boolean(
                    linkRect && legendRect
                    && linkRect.right >= legendRect.left + legendRect.width * 0.75
                    && linkRect.bottom <= legendRect.bottom + 1
                    && linkRect.top >= legendRect.top - 1
                ),
            };
        }"""
    )


def _assert_theme_button(state: dict[str, Any], mode: str) -> None:
    """Assert both dial options exist, the right one is highlighted, ARIA matches."""
    is_night = mode == "night"
    expected_pressed = "true" if is_night else "false"
    action = "day" if is_night else "night"  # label names the action
    assert state["ariaPressed"] == expected_pressed and \
        action in (state["ariaLabel"] or "").lower(), (
            f"Day/Night toggle ARIA state/label incorrect: {state}")
    assert state["optionCount"] == 2, (
        f"Both Day and Night options must always be present: {state}")
    assert state["activeOption"] == mode, (
        f"Expected the {mode!r} option highlighted, got {state['activeOption']!r}")


def _assert_source_link(state: dict[str, Any]) -> str:
    """Assert the bottom-right data citation is a safe, visible link to the World Bank source."""
    expected_href = (
        "https://services.arcgis.com/iQ1dY19aHwbSDYIF/ArcGIS/rest/services/"
        "WB_GAD_Medium_Resolution/FeatureServer"
    )
    assert state["linkTag"] == "A", f"Bottom-right data citation must be a link: {state}"
    assert state["linkHref"] == expected_href, f"Data source citation URL mismatch: {state['linkHref']!r}"
    assert state["linkTarget"] == "_blank" and "noopener" in (state["linkRel"] or ""), (
        f"External data source link should open safely in a new tab: {state}"
    )
    assert "World Bank Official Boundaries" in state["linkText"], (
        f"Data source citation text missing attribution: {state['linkText']!r}"
    )
    assert state["linkVisible"] and state["linkBottomRight"], (
        f"Data source link not visibly positioned at bottom-right of legend: {state}"
    )
    return expected_href


def _click_theme_and_capture_crossfade(page: Any) -> dict[str, Any]:
    """Click the theme toggle and atomically capture the mid-crossfade overlay/animation state."""
    page.click("#theme-toggle")
    handle = page.wait_for_function(
        """() => {
            const overlay = document.querySelector('.theme-crossfade-overlay');
            if (!overlay) return false;
            const opacity = parseFloat(getComputedStyle(overlay).opacity);
            if (!(opacity > 0.02 && opacity < 0.98)) return false;
            const layerTransition = getComputedStyle(document.getElementById('map-legend')).transitionDuration;
            const animations = overlay.getAnimations
                ? overlay.getAnimations().map(a => {
                    const timing = a.effect.getComputedTiming();
                    const frames = a.effect.getKeyframes().map(k => k.opacity);
                    return { duration: timing.duration, frames };
                })
                : [];
            return {
                theme: document.documentElement.dataset.theme,
                transitioning: document.documentElement.dataset.themeTransition,
                activeOption: (() => {
                    const o = [...document.querySelectorAll('#theme-toggle .theme-option')]
                        .find(e => parseFloat(getComputedStyle(e).opacity) > 0.9);
                    return o ? (o.classList.contains('theme-option-day') ? 'day' : 'night') : '';
                })(),
                dialRotation: parseFloat(document.getElementById('theme-toggle').style.getPropertyValue('--dial-rot')) || 0,
                overlayOpacity: opacity,
                overlayWidth: overlay.width,
                overlayHeight: overlay.height,
                animations,
                layerTransition,
            };
        }""",
        timeout=3000,
    )
    return handle.json_value()


def _assert_mid_crossfade(mid: dict[str, Any], expected_theme: str) -> None:
    """Assert a theme click crossfades smoothly instead of switching abruptly."""
    assert mid["theme"] == expected_theme, f"Clicking theme toggle did not reach {expected_theme}: {mid}"
    assert mid["dialRotation"] >= 180, (
        f"Theme dial did not rotate clockwise when switching to "
        f"{expected_theme}: {mid}")
    assert mid["transitioning"] == "true", f"Theme crossfade transition flag not active: {mid}"
    assert 0.02 < mid["overlayOpacity"] < 0.98, (
        f"Theme change did not crossfade through an intermediate opacity: {mid}"
    )
    assert mid["overlayWidth"] > 0 and mid["overlayHeight"] > 0, (
        f"Crossfade snapshot overlay has no rendered pixels: {mid}"
    )
    assert mid["animations"] and any(
        float(a["duration"]) >= 300
        and any(float(f) >= 0.99 for f in a["frames"] if f not in (None, "none"))
        and any(float(f) <= 0.01 for f in a["frames"] if f not in (None, "none"))
        for a in mid["animations"]
    ), f"Crossfade overlay is not animating opacity 1 -> 0: {mid}"
    assert "0.5s" in mid["layerTransition"], (
        f"Legend/UI theme colors should transition smoothly, got {mid['layerTransition']!r}"
    )


def verify_theme_layout_and_curved_labels(page: Any) -> None:
    """Verify dial/compass diameter parity, margins, spacing, and curved labels."""
    audit = page.evaluate(
        """() => {
            const map = document.getElementById('map').getBoundingClientRect();
            const tEl = document.getElementById('theme-toggle'), cEl = document.getElementById('compass-rose'), discEl = document.querySelector('.theme-disc');
            const t = tEl.getBoundingClientRect(), c = cEl.getBoundingClientRect(), disc = discEl.getBoundingClientRect();
            const topWord = [...document.querySelectorAll('.theme-word-top')].find(el => getComputedStyle(el).display !== 'none').getBoundingClientRect();
            const botWord = [...document.querySelectorAll('.theme-word-bottom')].find(el => getComputedStyle(el).display !== 'none').getBoundingClientRect();
            const svg = document.querySelector('#compass-rose svg');
            const ring = svg.querySelector('.cr-ring-outer').getBoundingClientRect();
            const [s, n, e, w] = ['S', 'N', 'E', 'W'].map(k => svg.querySelector(`[data-cardinal="${k}"]`).getBoundingClientRect());
            const words = ['day', 'night'].map(name => {
                const word = document.querySelector(`.theme-word-${name}`);
                const paths = [...(word ? word.querySelectorAll('path') : [])];
                const textPaths = word ? word.querySelectorAll('textPath').length : 0;
                return { isSvg: Boolean(word && word.tagName.toLowerCase() === 'svg'),
                    arcPaths: paths.filter(p => / A /.test(p.getAttribute('d') || '')).length, textPaths };
            });
            const row = document.querySelector('#map-legend .map-legend-row'), legend = document.getElementById('map-legend');
            const hasPulse = Boolean(document.querySelector('.theme-breathe'))
                || (tEl.getAnimations ? tEl.getAnimations({ subtree: true }).some(a => a.animationName === 'theme-dial-breathe') : false);
            return {
                hasPulse, expectedSize: window.innerWidth <= 720 ? 60 : 104,
                dialSize: [tEl.offsetWidth, tEl.offsetHeight, discEl.offsetWidth, discEl.offsetHeight, disc.width, disc.height],
                compassSize: [cEl.offsetWidth, cEl.offsetHeight, c.width, c.height],
                dialMarginRight: map.right - t.right, dialMarginTop: t.top - map.top,
                compassMarginRight: map.right - c.right, compassMarginBottom: map.bottom - c.bottom,
                dialGapTop: topWord.top - disc.top, dialGapBottom: disc.bottom - botWord.bottom,
                compassGaps: [ring.top - s.bottom, n.top - ring.bottom, ring.left - e.right, w.left - ring.right],
                words, legendTransition: legend ? getComputedStyle(legend).transitionDuration : '',
                rowTransition: row ? getComputedStyle(row).transitionDuration : '',
            };
        }"""
    )
    assert not audit["hasPulse"], f"Day/Night dial must not have a pulsing animation: {audit}"
    want = audit["expectedSize"]
    assert all(abs(d - want) <= 0.5 for d in audit["compassSize"] + audit["dialSize"]), (
        f"Day/Night dial and compass rose diameters must both be {want}px: {audit}")
    assert abs(audit["dialMarginRight"] - audit["compassMarginRight"]) <= 2.0, (
        f"Dial right margin must match compass right margin: {audit}")
    assert abs(audit["dialMarginTop"] - audit["compassMarginBottom"]) <= 2.0, (
        f"Dial top margin must match compass bottom margin: {audit}")
    avg = sum(audit["compassGaps"]) / len(audit["compassGaps"])
    for key in ("dialGapTop", "dialGapBottom"):
        assert abs(audit[key] - avg) <= 2.5, f"Dial label spacing must match compass (avg {avg:.2f}): {audit}"
    for word in audit["words"]:
        assert word["isSvg"] and word["textPaths"] >= 2 and word["arcPaths"] >= 2, (
            f"DAY/NIGHT labels must curve along circular textPath arcs: {audit['words']}")
    assert "0.5s" in audit["legendTransition"] and audit["rowTransition"] in ("0s", ""), (
        f"Legend text must inherit the single 0.5s transition (no nested row transition): {audit}")


def _theme_button_box(page: Any) -> dict[str, float]:
    """Layout box of the Day/Night button (must not change with the label)."""
    return page.evaluate("""() => {
        const r = document.getElementById('theme-toggle').getBoundingClientRect();
        return { width: r.width, height: r.height };
    }""")


def _assert_same_button_box(before: dict[str, float], after: dict[str, float], label: str) -> None:
    assert abs(before["width"] - after["width"]) < 0.5 and \
        abs(before["height"] - after["height"]) < 0.5, (
            f"Day/Night button box changed ({label}): {before} -> {after}")


def verify_day_night_crossfade_and_source_link(page: Any) -> dict[str, Any]:
    """Verify Day/Night button labels, smooth theme crossfade, and clickable data source citation."""
    initial = _read_theme_controls(page)
    assert initial["theme"] == "light", f"Expected map to start in day/light theme: {initial}"
    _assert_theme_button(initial, "day")
    expected_href = _assert_source_link(initial)
    initial_box = _theme_button_box(page)
    moon = page.evaluate("""() => {
        const moon = document.querySelector('#theme-toggle .icon-moon');
        const path = moon.querySelector('path');
        return {
            circles: moon.querySelectorAll('circle').length,
            subpaths: (path.getAttribute('d').match(/M/g) || []).length,
        };
    }""")
    assert moon["circles"] == 0 and moon["subpaths"] == 1, (
        f"Moon icon must be a single crescent subpath without an exterior circle: {moon}")

    mid_dark = _click_theme_and_capture_crossfade(page)
    _assert_mid_crossfade(mid_dark, "dark")
    wait_for_theme_transition(page)
    dark = _read_theme_controls(page)
    assert dark["theme"] == "dark" and dark["transitioning"] is None and dark["overlayCount"] == 0, (
        f"Crossfade overlay did not clean up after transition: {dark}"
    )
    _assert_theme_button(dark, "night")
    _assert_same_button_box(initial_box, _theme_button_box(page), "after switching to Night")

    mid_light = _click_theme_and_capture_crossfade(page)
    _assert_mid_crossfade(mid_light, "light")
    wait_for_theme_transition(page)
    restored = _read_theme_controls(page)
    assert restored["theme"] == "light" and restored["overlayCount"] == 0, (
        f"Day/Night toggle did not cleanly return to day theme: {restored}"
    )
    _assert_theme_button(restored, "day")
    _assert_same_button_box(initial_box, _theme_button_box(page), "after switching back to Day")
    rotations = [initial["dialRotation"], dark["dialRotation"], restored["dialRotation"]]
    assert rotations == sorted(rotations) and len(set(rotations)) == 3, (
        f"Theme dial must rotate clockwise every switch (never back): {rotations}")
    return {
        "initial_option": initial["activeOption"],
        "dark_option": dark["activeOption"],
        "mid_crossfade_opacity": round(float(mid_dark["overlayOpacity"]), 3),
        "source_link": expected_href,
    }


def verify_dark_dial_orientation_on_load(browser: Any, url: str, wait_ready: Any) -> dict[str, Any]:
    """Verify a dark-mode load paints the Day/Night dial already rotated with NIGHT on top.

    The theme is applied in <head>, so from the very first dark frame the dial
    must be at 180deg (NIGHT above DAY). A late JS-only rotation would flash the
    upside-down Day orientation while the map initializes.
    """
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    page.add_init_script(
        """(() => {
            window.__dialLog = [];
            const t0 = performance.now();
            const sample = () => {
                const t = Math.round(performance.now() - t0);
                const root = document.documentElement;
                const btn = document.getElementById('theme-toggle');
                const night = document.querySelector('.theme-option-night');
                const day = document.querySelector('.theme-option-day');
                const rot = btn ? getComputedStyle(btn).getPropertyValue('--dial-rot').trim() : '';
                const ny = night ? night.getBoundingClientRect().top : null;
                const dy = day ? day.getBoundingClientRect().top : null;
                window.__dialLog.push([t, root.dataset.theme || '', rot, ny, dy]);
                if (t < 2500) requestAnimationFrame(sample);
            };
            requestAnimationFrame(sample);
        })();"""
    )
    try:
        page.goto(url, wait_until="networkidle", timeout=30000)
        wait_ready(page)
        log = page.evaluate("window.__dialLog")
    finally:
        context.close()

    def rotation_deg(text: str) -> float:
        return float(text.replace("deg", "")) % 360.0 if text else -1.0

    dark_frames = [f for f in log if f[1] == "dark" and f[3] is not None]
    assert dark_frames, f"No dark-theme frame was sampled while loading {url}"
    wrong = [f for f in dark_frames
             if abs(rotation_deg(f[2]) - 180.0) > 0.5 or f[3] >= f[4]]
    assert not wrong, (
        "Day/Night dial flashed the wrong orientation on a dark-mode load "
        f"({len(wrong)} of {len(dark_frames)} dark frames had DAY on top): {wrong[:3]}"
    )
    return {"dark_frames": len(dark_frames), "first_dark_frame_ms": dark_frames[0][0]}


def verify_multi_touch_pinch_without_rotation(browser: Any, url: str, wait_ready: Any) -> dict[str, Any]:
    """Verify multi-touch pinch zooms, while two-finger twist never rotates the map."""
    context = browser.new_context(
        viewport={"width": 1280, "height": 800},
        has_touch=True,
        is_mobile=True,
    )
    page = context.new_page()
    console_errors: list[str] = []
    page_errors: list[str] = []
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: page_errors.append(str(exc)))
    try:
        cdp = context.new_cdp_session(page)
        cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 5})
        page.goto(url, wait_until="networkidle", timeout=30000)
        wait_ready(page)
        max_touch_points = int(page.evaluate("navigator.maxTouchPoints"))
        assert max_touch_points >= 2, f"Multi-touch emulation not active: maxTouchPoints={max_touch_points}"
        structure = page.evaluate(
            """() => {
                const interactions = window.southUpMap.getInteractions().getArray();
                return {
                    pinchRotate: typeof ol.interaction.PinchRotate === 'function' &&
                        interactions.some(i => i instanceof ol.interaction.PinchRotate),
                    dragRotate: typeof ol.interaction.DragRotate === 'function' &&
                        interactions.some(i => i instanceof ol.interaction.DragRotate),
                    count: interactions.length,
                };
            }"""
        )
        assert not structure["pinchRotate"], f"Map still registers PinchRotate interaction: {structure}"
        assert not structure["dragRotate"], f"Map still registers DragRotate interaction: {structure}"
        page.evaluate(
            """() => {
                const v = window.southUpMap.getView();
                v.on('change:rotation', () => window.__touchRotationLog.push(v.getRotation()));
            }"""
        )
        vp_box = page.locator("#map > .ol-viewport").bounding_box()
        assert vp_box and vp_box["width"] > 0 and vp_box["height"] > 0, f"Invalid touch viewport: {vp_box}"
        cx = vp_box["x"] + vp_box["width"] / 2.0
        cy = vp_box["y"] + vp_box["height"] / 2.0

        pinch_in = _run_touch_pinch(cdp, page, cx, cy, 50.0, 150.0)
        assert pinch_in["after"]["resolution"] < pinch_in["before"]["resolution"] * 0.75, (
            f"Two-finger pinch-out did not zoom in: {pinch_in}"
        )
        assert abs(pinch_in["after"]["rotation"]) < 1e-6, f"Pinch changed rotation: {pinch_in}"
        assert all(abs(r) < 1e-6 for r in pinch_in["after"]["rotationLog"]), (
            f"Pinch rotated view transiently: {pinch_in}"
        )

        pinch_out = _run_touch_pinch(cdp, page, cx, cy, 150.0, 50.0)
        assert pinch_out["after"]["resolution"] > pinch_out["before"]["resolution"] * 1.25, (
            f"Two-finger pinch-in did not zoom out: {pinch_out}"
        )
        assert abs(pinch_out["after"]["rotation"]) < 1e-6, f"Pinch-in changed rotation: {pinch_out}"
        assert all(abs(r) < 1e-6 for r in pinch_out["after"]["rotationLog"]), (
            f"Pinch-in rotated view transiently: {pinch_out}"
        )

        twist = _run_touch_twist(cdp, page, cx, cy, 130.0, math.pi / 2.0)
        assert abs(twist["after"]["rotation"]) < 1e-6, (
            f"Two-finger twist rotated the map: {twist}"
        )
        assert all(abs(r) < 1e-6 for r in twist["after"]["rotationLog"]), (
            f"Two-finger twist rotated the map during gesture: {twist}"
        )
        assert not console_errors, f"[touch {url}] console errors: {console_errors}"
        assert not page_errors, f"[touch {url}] page errors: {page_errors}"
        return {
            "max_touch_points": max_touch_points,
            "pinch_in_resolution": [
                round(float(pinch_in["before"]["resolution"]), 1),
                round(float(pinch_in["after"]["resolution"]), 1),
            ],
            "pinch_out_resolution": [
                round(float(pinch_out["before"]["resolution"]), 1),
                round(float(pinch_out["after"]["resolution"]), 1),
            ],
            "twist_rotation": float(twist["after"]["rotation"]),
        }
    finally:
        context.close()


def verify_pinch_zoom_out_stays_covering(browser: Any, url: str, wait_ready: Any) -> dict[str, Any]:
    """Verify an aggressive pinch-out never letterboxes the world vertically.

    OpenLayers' default smooth resolution constraint lets a pinch overshoot past
    minResolution (a rubber-band past the cover resolution), which briefly shows
    empty space above/below the world. Sample every frame during two hard
    pinch-outs (center and near the bottom edge) and require the view to stay
    inside the world extent vertically.
    """
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    page = context.new_page()
    try:
        cdp = context.new_cdp_session(page)
        cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 5})
        page.goto(url, wait_until="networkidle", timeout=30000)
        wait_ready(page)
        vp = page.locator("#map > .ol-viewport").bounding_box()
        assert vp and vp["width"] > 0 and vp["height"] > 0, f"Invalid touch viewport: {vp}"
        page.evaluate(
            """() => {
                window.__letterboxSamples = [];
                const map = window.southUpMap;
                const view = map.getView();
                const world = view.getProjection().getExtent();
                const t0 = performance.now();
                const sample = () => {
                    const extent = view.calculateExtent(map.getSize());
                    const empty = Math.max(0, world[1] - extent[1])
                        + Math.max(0, extent[3] - world[3]);
                    if (empty > 1) {
                        window.__letterboxSamples.push([
                            Math.round(performance.now() - t0),
                            Math.round(empty),
                            Math.round(view.getResolution())
                        ]);
                    }
                    if (performance.now() - t0 < 4000) requestAnimationFrame(sample);
                };
                requestAnimationFrame(sample);
            }"""
        )
        cx = vp["x"] + vp["width"] / 2.0
        for cy in (vp["y"] + vp["height"] / 2.0, vp["y"] + vp["height"] - 40.0):
            _reset_touch_view(page)
            _dispatch_touch(cdp, "touchStart", [(cx - 150, cy, 1), (cx + 150, cy, 2)])
            for step in range(1, 15):
                half = 150 + (5 - 150) * (step / 14)
                _dispatch_touch(cdp, "touchMove", [(cx - half, cy, 1), (cx + half, cy, 2)])
                page.wait_for_timeout(25)
            _dispatch_touch(cdp, "touchEnd", [])
            page.wait_for_timeout(700)
        samples = page.evaluate("window.__letterboxSamples")
        view_state = page.evaluate(
            """() => {
                const map = window.southUpMap;
                const view = map.getView();
                return {
                    resolution: view.getResolution(),
                    extent: view.calculateExtent(map.getSize()),
                    world: view.getProjection().getExtent(),
                };
            }"""
        )
    finally:
        context.close()
    assert not samples, (
        "Pinching out letterboxed the world vertically (empty space above/below): "
        f"{samples[:5]}")
    assert view_state["extent"][1] >= view_state["world"][1] - 1.0 and \
        view_state["extent"][3] <= view_state["world"][3] + 1.0, (
            f"View escaped the world vertically after pinch: {view_state}")
    return {"letterbox_frames": 0,
            "final_resolution": round(float(view_state["resolution"]), 1)}


def verify_viewport_clamping(page: Any, initial_res: float,
                             vp_box: dict[str, Any]) -> None:
    """Zoom-out floor and vertical pan clamp keep the world filling the map."""
    cx = vp_box["x"] + vp_box["width"] / 2.0
    cy = vp_box["y"] + vp_box["height"] / 2.0
    for _ in range(8):
        page.click(".ol-zoom-out")
    page.wait_for_timeout(400)
    floor_res = float(page.evaluate(
        "window.southUpMap.getView().getResolution()"))
    assert floor_res <= initial_res + 1.0, (
        f"Zoom-out exceeded the cover resolution (blank margins): "
        f"{floor_res} > {initial_res}")
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx, cy + 400, steps=12)
    page.mouse.up()
    page.wait_for_timeout(350)
    state = page.evaluate(
        """() => {
            const m = window.southUpMap;
            const v = m.getView();
            return { extent: v.calculateExtent(m.getSize()),
                     world: v.getProjection().getExtent() };
        }"""
    )
    tol = 1.0
    assert state["extent"][1] >= state["world"][1] - tol and \
        state["extent"][3] <= state["world"][3] + tol, (
        f"Vertical pan escaped the world extent: {state}")


def verify_theme_cookie(page: Any) -> None:
    """First-party theme cookie: attributes, write on toggle, reload persistence."""
    cookies = {c["name"]: c for c in page.context.cookies()}
    cookie = cookies.get("south_up_theme")
    assert cookie, "Theme preference cookie was not persisted"
    assert cookie["sameSite"] == "Lax" and cookie["path"] == "/", cookie
    assert cookie["value"] in ("day", "night"), cookie
    page.click("#theme-toggle")
    page.wait_for_function(
        "document.documentElement.dataset.theme === 'dark'", timeout=5000)
    page.reload()
    page.wait_for_function(
        "document.documentElement.dataset.theme === 'dark'", timeout=30000)
    page.click("#theme-toggle")
    page.wait_for_function(
        "document.documentElement.dataset.theme === 'light'", timeout=5000)
