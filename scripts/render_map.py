#!/usr/bin/env python3
"""Render light and dark south-up Gall-Peters World Bank maps to SVG, PDF, and PNG with PyQGIS."""
import atexit
import json
import math
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET  # nosec B405 - parses only locally generated QGIS SVGs

# Ensure headless Qt defaults before importing/initializing QgsApplication.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if not os.environ.get("XDG_RUNTIME_DIR"):
    runtime_dir = tempfile.mkdtemp(prefix=f"qgis-runtime-{os.getuid()}-")
    atexit.register(shutil.rmtree, runtime_dir, ignore_errors=True)
    os.environ["XDG_RUNTIME_DIR"] = runtime_dir
else:
    os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700, exist_ok=True)

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsFillSymbol,
    QgsLayoutExporter,
    QgsLayoutItemLabel,
    QgsLayoutItemMap,
    QgsLayoutItemPicture,
    QgsLayoutItemPolyline,
    QgsLayoutMeasurement,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsLinePatternFillSymbolLayer,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsNullSymbolRenderer,
    QgsPalLayerSettings,
    QgsPrintLayout,
    QgsProject,
    QgsProperty,
    QgsRectangle,
    QgsRendererCategory,
    QgsRuleBasedLabeling,
    QgsRuleBasedRenderer,
    QgsSimpleFillSymbolLayer,
    QgsSimpleLineSymbolLayer,
    QgsSingleSymbolRenderer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsUnitTypes,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QPointF, Qt
from qgis.PyQt.QtGui import QColor, QFont, QPolygonF

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from generate_legend_graphic import (
    LEGEND_FOOTER_TEXT_Y_MM,
    LEGEND_H_MM,
    LEGEND_ITALIC_ROW_Y_MM,
    LEGEND_ITALIC_SWATCH_TEXT,
    LEGEND_ROWS,
    LEGEND_W_MM,
)
from label_geom import (
    CAPITAL_MARKER_OUTLINE_MM,
    CAPITAL_MARKER_SIZE_MM,
    CITY_MARKER_OUTLINE_MM,
    CITY_MARKER_SIZE_MM,
)
from themes import (
    PRINT_COMPASS_CX_MM,
    PRINT_COMPASS_CY_MM,
    PRINT_LEGEND_X_MM,
    PRINT_LEGEND_Y_MM,
    PRINT_MAP_W_MM,
    PRINT_MAP_X_MM,
    PRINT_MAP_Y_MM,
    PRINT_PAGE_H_MM,
    PRINT_PAGE_W_MM,
    THEMES,
)

PROJ = os.environ.get("CRS")
if not PROJ:
    sys.stderr.write("ERROR: CRS environment variable is not set; source scripts/crs.env\n")
    sys.exit(1)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "out")


def load_layer(project, name, path, crs):
    layer = QgsVectorLayer(path, name, "ogr")
    if not layer.isValid():
        raise RuntimeError(f"Cannot load valid OGR layer: {path}")
    layer.setCrs(crs)
    project.addMapLayer(layer)
    return layer


def configure_placed_country_labels(layer, theme):
    """Render solver-placed country, territory, Antarctica, and NDLSA labels with color harmony and tracking."""
    root_rule = QgsRuleBasedLabeling.Rule(QgsPalLayerSettings())
    ml_enum = getattr(Qgis, "LabelMultiLineAlignment", None)
    ml_center = ml_enum.Center if ml_enum is not None else QgsPalLayerSettings.MultiCenter
    color_field = "TEXT_COLOR_DARK" if theme["name"] == "dark" else "TEXT_COLOR_LIGHT"

    def _make_pinned_pal(bold, italic, fallback_hex, buf_mm, priority):
        pal = QgsPalLayerSettings()
        pal.fieldName = "NAME_WRAPPED"
        pal.placement = Qgis.LabelPlacement.OverPoint
        pal.upsidedownLabels = Qgis.UpsideDownLabelHandling.FlipUpsideDownLabels
        pal.priority = priority
        pal.multilineAlign = ml_center
        pal.multilineHeight = 1.0
        ps = pal.placementSettings()
        ps.setOverlapHandling(Qgis.LabelOverlapHandling.AllowOverlapAtNoCost)
        pal.setPlacementSettings(ps)

        ddp = pal.dataDefinedProperties()
        ddp.setProperty(QgsPalLayerSettings.Property.Size, QgsProperty.fromField("FONT_PT"))
        ddp.setProperty(QgsPalLayerSettings.Property.Color, QgsProperty.fromField(color_field))
        ddp.setProperty(QgsPalLayerSettings.Property.PositionX, QgsProperty.fromField("POS_X_M"))
        ddp.setProperty(QgsPalLayerSettings.Property.PositionY, QgsProperty.fromField("POS_Y_M"))
        ddp.setProperty(QgsPalLayerSettings.Property.Hali, QgsProperty.fromValue("Center"))
        ddp.setProperty(QgsPalLayerSettings.Property.Vali, QgsProperty.fromValue("Half"))
        pal.setDataDefinedProperties(ddp)

        fmt = QgsTextFormat()
        font = QFont("DejaVu Sans")
        font.setBold(bold)
        font.setItalic(italic)
        fmt.setFont(font)
        fmt.setSize(6.0)
        fmt.setColor(QColor(fallback_hex))

        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(buf_mm)
        buf.setColor(QColor(str(theme["halo"])))
        fmt.setBuffer(buf)
        pal.setFormat(fmt)
        return pal

    country_pal = _make_pinned_pal(True, False, str(theme["country_text"]), 0.48, 10)
    antarctica_pal = _make_pinned_pal(True, True, str(theme["antarctica_text"]), 0.48, 10)
    ndlsa_pal = _make_pinned_pal(False, True, str(theme["ndlsa_text"]), 0.38, 9)

    root_rule.appendChild(
        QgsRuleBasedLabeling.Rule(country_pal, 0, 0, '"IS_BOLD" = 1 AND "IS_ITALIC" = 0', "placed_countries")
    )
    root_rule.appendChild(
        QgsRuleBasedLabeling.Rule(antarctica_pal, 0, 0, '"IS_BOLD" = 1 AND "IS_ITALIC" = 1', "placed_antarctica")
    )
    root_rule.appendChild(
        QgsRuleBasedLabeling.Rule(ndlsa_pal, 0, 0, '"IS_BOLD" = 0 AND "IS_ITALIC" = 1', "placed_ndlsa")
    )

    layer.setLabelsEnabled(True)
    layer.setLabeling(QgsRuleBasedLabeling(root_rule))
    layer.triggerRepaint()


def configure_placed_simple_labels(layer, theme, pt_size, color_key, buf_mm, italic=False, priority=4):
    """Render solver-placed city or subdivision labels at exact collision-free coordinates."""
    pal = QgsPalLayerSettings()
    pal.fieldName = "NAME"
    pal.placement = Qgis.LabelPlacement.OverPoint
    pal.upsidedownLabels = Qgis.UpsideDownLabelHandling.FlipUpsideDownLabels
    pal.priority = priority
    ps = pal.placementSettings()
    ps.setOverlapHandling(Qgis.LabelOverlapHandling.AllowOverlapAtNoCost)
    pal.setPlacementSettings(ps)

    ddp = pal.dataDefinedProperties()
    ddp.setProperty(QgsPalLayerSettings.Property.PositionX, QgsProperty.fromField("POS_X_M"))
    ddp.setProperty(QgsPalLayerSettings.Property.PositionY, QgsProperty.fromField("POS_Y_M"))
    ddp.setProperty(QgsPalLayerSettings.Property.Hali, QgsProperty.fromValue("Center"))
    ddp.setProperty(QgsPalLayerSettings.Property.Vali, QgsProperty.fromValue("Half"))
    pal.setDataDefinedProperties(ddp)

    fmt = QgsTextFormat()
    font = QFont("DejaVu Sans")
    font.setItalic(italic)
    fmt.setFont(font)
    fmt.setSize(pt_size)
    fmt.setColor(QColor(str(theme[color_key])))

    buf = QgsTextBufferSettings()
    buf.setEnabled(True)
    buf.setSize(buf_mm)
    buf.setColor(QColor(str(theme["halo"])))
    fmt.setBuffer(buf)
    pal.setFormat(fmt)

    root_rule = QgsRuleBasedLabeling.Rule(QgsPalLayerSettings())
    root_rule.appendChild(QgsRuleBasedLabeling.Rule(pal, 0, 0, "", "placed_simple"))
    layer.setLabelsEnabled(True)
    layer.setLabeling(QgsRuleBasedLabeling(root_rule))
    layer.triggerRepaint()


def build_disputed_renderer(theme):
    """Pure-vector symbology for Antarctica and World Bank Non-Determined Legal Status Areas."""
    root_rule = QgsRuleBasedRenderer.Rule(None)

    ant_sym = QgsFillSymbol.createSimple({
        "color": str(theme["antarctica_fill"]),
        "outline_color": str(theme["antarctica_outline"]),
        "outline_width": "0.14",
        "outline_width_unit": "MM",
    })
    root_rule.appendChild(QgsRuleBasedRenderer.Rule(ant_sym, 0, 0, '"IS_ANTARCTICA" = 1', "Antarctica"))

    disp_sym = QgsFillSymbol()
    disp_sym.deleteSymbolLayer(0)

    base_fill = QgsSimpleFillSymbolLayer.create({
        "color": str(theme["ndlsa_fill"]),
        "outline_color": str(theme["ndlsa_accent"]),
        "outline_width": "0.18",
        "outline_width_unit": "MM",
        "outline_style": "dash",
    })
    disp_sym.appendSymbolLayer(base_fill)

    hatch = QgsLinePatternFillSymbolLayer()
    hatch.setLineAngle(45.0)
    hatch.setDistance(1.6)
    hatch.setDistanceUnit(Qgis.RenderUnit.Millimeters)
    hatch_line = QgsLineSymbol.createSimple({
        "color": str(theme["ndlsa_accent"]),
        "width": "0.14",
        "width_unit": "MM",
    })
    hatch.setSubSymbol(hatch_line)
    disp_sym.appendSymbolLayer(hatch)

    root_rule.appendChild(
        QgsRuleBasedRenderer.Rule(disp_sym, 0, 0, '"IS_ANTARCTICA" = 0', "Disputed / NDLSA")
    )
    return QgsRuleBasedRenderer(root_rule)


def build_adm0_boundaries_renderer(theme):
    """Official World Bank WB_GAD_ADM0_Bdys line symbology by Style attribute.

    Red (disputed_line) is reserved exclusively for Disputed / Line of Control borders.
    Undetermined / maritime dotted borders use a distinct cobalt/sky-blue hue.
    """
    solid_col = str(theme["adm0_solid"])
    disp_col = str(theme["disputed_line"])
    undet_col = str(theme["undetermined_line"])
    specs = [
        (
            "Solid",
            {
                "color": solid_col,
                "width": "0.24",
                "width_unit": "MM",
                "line_style": "solid",
            },
            "International boundary (Solid)",
        ),
        (
            "Tightly Dashed",
            {
                "color": disp_col,
                "width": "0.26",
                "width_unit": "MM",
                "line_style": "dash",
                "use_custom_dash": "1",
                "customdash": "0.9;0.55",
                "customdash_unit": "MM",
            },
            "Disputed / Line of Control (Tightly Dashed)",
        ),
        (
            "Dashed",
            {
                "color": disp_col,
                "width": "0.26",
                "width_unit": "MM",
                "line_style": "dash",
                "use_custom_dash": "1",
                "customdash": "1.8;1.0",
                "customdash_unit": "MM",
            },
            "Disputed boundary (Dashed)",
        ),
        (
            "Dotted",
            {
                "color": undet_col,
                "width": "0.28",
                "width_unit": "MM",
                "line_style": "dot",
                "use_custom_dash": "1",
                "customdash": "0.35;0.75",
                "customdash_unit": "MM",
            },
            "Undetermined / maritime boundary (Dotted)",
        ),
    ]
    categories = [
        QgsRendererCategory(val, QgsLineSymbol.createSimple(props), label)
        for val, props, label in specs
    ]
    return QgsCategorizedSymbolRenderer("WB_STYLE", categories)


def add_compass_rose(layout, theme, cx_mm=856.0, cy_mm=103.0, size_mm=58.0):
    """Add a pure-vector south-up compass rose (S top, N bottom, E left, W right)."""
    rose_svg = os.path.join(ROOT, "assets", str(theme["compass_svg"]))
    if not os.path.isfile(rose_svg):
        raise RuntimeError(f"Missing compass rose SVG asset: {rose_svg}")

    pic = QgsLayoutItemPicture(layout)
    pic.setMode(QgsLayoutItemPicture.FormatSVG)
    pic.setPicturePath(rose_svg)
    pic.setResizeMode(QgsLayoutItemPicture.Zoom)
    pic.attemptMove(QgsLayoutPoint(cx_mm - size_mm / 2.0, cy_mm - size_mm / 2.0, QgsUnitTypes.LayoutMillimeters))
    pic.attemptResize(QgsLayoutSize(size_mm, size_mm, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(pic)

    label_specs = [
        ("S", cx_mm, cy_mm - 26.8, 16.0, str(theme["compass_label_south"])),
        ("N", cx_mm, cy_mm + 24.5, 13.0, str(theme["compass_label_other"])),
        ("E", cx_mm - 24.5, cy_mm, 13.0, str(theme["compass_label_other"])),
        ("W", cx_mm + 24.8, cy_mm, 13.0, str(theme["compass_label_other"])),
    ]
    box_w, box_h = 12.0, 10.0
    for text, lx, ly, pt_size, color_hex in label_specs:
        lbl = QgsLayoutItemLabel(layout)
        lbl.setText(text)
        fmt = QgsTextFormat()
        font = QFont("DejaVu Sans")
        font.setBold(True)
        fmt.setFont(font)
        fmt.setSize(pt_size)
        fmt.setColor(QColor(color_hex))
        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(0.8)
        buf.setColor(QColor(str(theme["halo"])))
        fmt.setBuffer(buf)
        lbl.setTextFormat(fmt)
        lbl.setHAlign(Qt.AlignHCenter)
        lbl.setVAlign(Qt.AlignVCenter)
        lbl.attemptMove(QgsLayoutPoint(lx - box_w / 2.0, ly - box_h / 2.0, QgsUnitTypes.LayoutMillimeters))
        lbl.attemptResize(QgsLayoutSize(box_w, box_h, QgsUnitTypes.LayoutMillimeters))
        layout.addLayoutItem(lbl)


def add_graphical_legend(layout, theme, x_mm=PRINT_LEGEND_X_MM, y_mm=PRINT_LEGEND_Y_MM):
    """Add a pure-vector graphical legend box with matching swatches and text labels."""
    legend_svg = os.path.join(ROOT, "assets", str(theme["legend_svg"]))
    if not os.path.isfile(legend_svg):
        raise RuntimeError(f"Missing legend swatches SVG asset: {legend_svg}")

    pic = QgsLayoutItemPicture(layout)
    pic.setMode(QgsLayoutItemPicture.FormatSVG)
    pic.setPicturePath(legend_svg)
    pic.setResizeMode(QgsLayoutItemPicture.Stretch)
    pic.attemptMove(QgsLayoutPoint(x_mm, y_mm, QgsUnitTypes.LayoutMillimeters))
    pic.attemptResize(QgsLayoutSize(LEGEND_W_MM, LEGEND_H_MM, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(pic)

    halo_hex = str(theme["halo"])

    def _add_label(
        text,
        lx,
        ly,
        lw,
        lh,
        pt_size,
        color_hex,
        bold=False,
        italic=False,
        halign=Qt.AlignLeft,
    ):
        lbl = QgsLayoutItemLabel(layout)
        lbl.setText(text)
        fmt = QgsTextFormat()
        font = QFont("DejaVu Sans")
        font.setBold(bold)
        font.setItalic(italic)
        fmt.setFont(font)
        fmt.setSize(pt_size)
        fmt.setColor(QColor(color_hex))
        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(0.45)
        buf.setColor(QColor(halo_hex))
        fmt.setBuffer(buf)
        lbl.setTextFormat(fmt)
        lbl.setHAlign(halign)
        lbl.setVAlign(Qt.AlignVCenter)
        lbl.attemptMove(QgsLayoutPoint(lx, ly, QgsUnitTypes.LayoutMillimeters))
        lbl.attemptResize(QgsLayoutSize(lw, lh, QgsUnitTypes.LayoutMillimeters))
        layout.addLayoutItem(lbl)

    _add_label("MAP LEGEND", x_mm + 5.0, y_mm + 2.2, 114.0, 7.2, 8.5, str(theme["legend_title"]), bold=True)
    for row_y, label_text in LEGEND_ROWS:
        _add_label(label_text, x_mm + 24.5, y_mm + row_y - 3.0, 96.0, 6.0, 6.8, str(theme["legend_text"]), bold=False)
    _add_label(
        LEGEND_ITALIC_SWATCH_TEXT,
        x_mm + 5.0,
        y_mm + LEGEND_ITALIC_ROW_Y_MM - 3.0,
        16.0,
        6.0,
        6.8,
        str(theme["subdivision_text"]),
        bold=False,
        italic=True,
        halign=Qt.AlignHCenter,
    )
    _add_label(
        "Data: World Bank Official Boundaries (WB_GAD, CC BY 4.0)",
        x_mm + 5.0,
        y_mm + LEGEND_FOOTER_TEXT_Y_MM,
        114.0,
        6.5,
        5.8,
        str(theme["legend_muted"]),
        bold=False,
    )


def format_degree_label(direction, deg_val):
    """Format a graticule meridian or parallel degree value (e.g. 165°E, 0°, 180°, 75°S, 90°N)."""
    deg_int = round(float(deg_val))
    if direction == "meridian":
        if deg_int == 0:
            return "0°"
        if abs(deg_int) == 180:
            return "180°"
        return f"{deg_int}°E" if deg_int > 0 else f"{abs(deg_int)}°W"
    # parallel
    if deg_int == 0:
        return "0°"
    return f"{abs(deg_int)}°S" if deg_int < 0 else f"{deg_int}°N"


def add_border_degree_annotations(
    layout,
    theme,
    graticules_geojson_path,
    map_x_mm,
    map_y_mm,
    map_w_mm,
    map_h_mm,
    gx_min,
    gx_max,
    gy_min,
    gy_max,
):
    """Add outward tick marks and upright degree labels along all four borders for every graticule increment."""
    with open(graticules_geojson_path, encoding="utf-8") as fh:
        fc = json.load(fh)

    meridians = []
    parallels = []
    for feat in fc.get("features") or []:
        props = feat.get("properties") or {}
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") or []
        if not coords:
            continue
        first_pt = coords[0]
        if not isinstance(first_pt, list) or len(first_pt) < 2:
            continue
        direction = props.get("direction")
        deg = props.get("degrees")
        if deg is None:
            continue
        if direction == "meridian":
            meridians.append((float(deg), float(first_pt[0])))
        elif direction == "parallel":
            parallels.append((float(deg), float(first_pt[1])))

    mx_center = (gx_min + gx_max) / 2.0
    my_center = (gy_min + gy_max) / 2.0
    scale_x = map_w_mm / (gx_max - gx_min)
    scale_y = map_h_mm / (gy_max - gy_min)

    tick_len_mm = 2.0
    tick_color = str(theme["border_frame"])
    label_color = str(theme["degree_label"])
    halo_hex = str(theme["halo"])

    def _add_tick(x1, y1, x2, y2):
        poly = QPolygonF([QPointF(x1, y1), QPointF(x2, y2)])
        item = QgsLayoutItemPolyline(poly, layout)
        sym = QgsLineSymbol.createSimple({
            "color": tick_color,
            "width": "0.28",
            "width_unit": "MM",
            "line_style": "solid",
        })
        item.setSymbol(sym)
        layout.addLayoutItem(item)

    def _add_deg_label(text, lx, ly, lw, lh, halign, valign):
        lbl = QgsLayoutItemLabel(layout)
        lbl.setText(text)
        fmt = QgsTextFormat()
        font = QFont("DejaVu Sans")
        font.setBold(False)
        fmt.setFont(font)
        fmt.setSize(7.5)
        fmt.setColor(QColor(label_color))
        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(0.35)
        buf.setColor(QColor(halo_hex))
        fmt.setBuffer(buf)
        lbl.setTextFormat(fmt)
        lbl.setHAlign(halign)
        lbl.setVAlign(valign)
        lbl.setMarginX(0.0)
        lbl.setMarginY(0.0)
        lbl.attemptMove(QgsLayoutPoint(lx, ly, QgsUnitTypes.LayoutMillimeters))
        lbl.attemptResize(QgsLayoutSize(lw, lh, QgsUnitTypes.LayoutMillimeters))
        layout.addLayoutItem(lbl)

    # Top and bottom borders: longitude increments (south-up: 180° left -> 165°E .. 0° .. 165°W -> 180° right)
    lon_box_w, lon_box_h = 16.0, 5.5
    top_y = map_y_mm
    bot_y = map_y_mm + map_h_mm
    for deg, mx in sorted(meridians, key=lambda item: -item[0]):
        px = map_x_mm + map_w_mm / 2.0 - (mx - mx_center) * scale_x
        text = format_degree_label("meridian", deg)
        # Top border tick & label
        _add_tick(px, top_y, px, top_y - tick_len_mm)
        _add_deg_label(
            text,
            px - lon_box_w / 2.0,
            top_y - tick_len_mm - lon_box_h - 0.5,
            lon_box_w,
            lon_box_h,
            Qt.AlignHCenter,
            Qt.AlignBottom,
        )
        # Bottom border tick & label
        _add_tick(px, bot_y, px, bot_y + tick_len_mm)
        _add_deg_label(
            text,
            px - lon_box_w / 2.0,
            bot_y + tick_len_mm + 0.5,
            lon_box_w,
            lon_box_h,
            Qt.AlignHCenter,
            Qt.AlignTop,
        )

    # Left and right borders: latitude increments (south-up: 90°S top -> 75°S .. 0° .. 75°N -> 90°N bottom)
    lat_box_w, lat_box_h = 14.5, 5.4
    left_x = map_x_mm
    right_x = map_x_mm + map_w_mm
    for deg, my in sorted(parallels, key=lambda item: item[0]):
        py = map_y_mm + map_h_mm / 2.0 + (my - my_center) * scale_y
        text = format_degree_label("parallel", deg)
        # Left border tick & label
        _add_tick(left_x, py, left_x - tick_len_mm, py)
        _add_deg_label(
            text,
            left_x - tick_len_mm - 0.7 - lat_box_w,
            py - lat_box_h / 2.0,
            lat_box_w,
            lat_box_h,
            Qt.AlignRight,
            Qt.AlignVCenter,
        )
        # Right border tick & label
        _add_tick(right_x, py, right_x + tick_len_mm, py)
        _add_deg_label(
            text,
            right_x + tick_len_mm + 0.7,
            py - lat_box_h / 2.0,
            lat_box_w,
            lat_box_h,
            Qt.AlignLeft,
            Qt.AlignVCenter,
        )


def fix_svg_text_halos(svg_path, halo_hex):
    """Replace QGIS's pre-baked glyph <path> buffers with native SVG text halos."""
    svg_ns = "http://www.w3.org/2000/svg"
    xlink_ns = "http://www.w3.org/1999/xlink"
    ET.register_namespace("", svg_ns)
    ET.register_namespace("xlink", xlink_ns)

    target_halo = halo_hex.lower()
    tree = ET.parse(svg_path)  # nosec B314  # nosemgrep: bandit.B314 - parses only locally generated QGIS SVGs
    root = tree.getroot()
    ns = {"svg": svg_ns}
    parent_map = {child: parent for parent in root.iter() for child in parent}

    converted = 0
    to_remove = []
    seen_remove = set()

    for text_el in root.findall(".//svg:text", ns):
        p = parent_map.get(text_el)
        if p is None:
            continue
        gp = parent_map.get(p)
        if gp is None:
            continue
        children = list(gp)
        idx = children.index(p)
        tf = p.get("transform")

        halo_group = None
        for k in range(idx - 1, max(-1, idx - 80), -1):
            cand = children[k]
            if (
                (cand.get("stroke") or "").lower() == target_halo
                and (cand.get("fill") or "").lower() == target_halo
                and cand.get("transform") == tf
                and len(list(cand)) >= 1
                and all(c.tag == f"{{{svg_ns}}}path" for c in cand)
            ):
                halo_group = cand
                break

        if halo_group is not None:
            sw = halo_group.get("stroke-width") or "6"
            text_el.set("stroke", halo_hex)
            text_el.set("stroke-width", sw)
            text_el.set("stroke-linejoin", "round")
            text_el.set("stroke-linecap", "round")
            text_el.set("paint-order", "stroke fill")
            ff = text_el.get("font-family")
            if ff == "DejaVu Sans":
                text_el.set("font-family", "DejaVu Sans, sans-serif")
            if id(halo_group) not in seen_remove:
                seen_remove.add(id(halo_group))
                to_remove.append((gp, halo_group))
            converted += 1

    for gp, halo_group in to_remove:
        gp.remove(halo_group)

    tmp_path = svg_path + ".tmp"
    tree.write(tmp_path, encoding="utf-8", xml_declaration=True)
    os.replace(tmp_path, svg_path)
    print(f"Converted {converted} SVG text halos ({halo_hex}) in {os.path.basename(svg_path)}")


def build_places_marker_renderer(theme):
    """Render National Capitals as crisp squares and major cities as circles."""
    cap_sym = QgsMarkerSymbol.createSimple({
        "name": "square",
        "color": str(theme["city_dot"]),
        "outline_color": str(theme["city_dot_ring"]),
        "outline_width": f"{CAPITAL_MARKER_OUTLINE_MM:g}",
        "outline_width_unit": "MM",
        "size": f"{CAPITAL_MARKER_SIZE_MM:g}",
        "size_unit": "MM",
    })
    city_sym = QgsMarkerSymbol.createSimple({
        "name": "circle",
        "color": str(theme["city_dot"]),
        "outline_color": str(theme["city_dot_ring"]),
        "outline_width": f"{CITY_MARKER_OUTLINE_MM:g}",
        "outline_width_unit": "MM",
        "size": f"{CITY_MARKER_SIZE_MM:g}",
        "size_unit": "MM",
    })
    categories = [
        QgsRendererCategory(1, cap_sym, "National capital"),
        QgsRendererCategory(0, city_sym, "Major city"),
    ]
    return QgsCategorizedSymbolRenderer("IS_CAPITAL", categories)


def build_callout_renderer(theme):
    """Build an ultra-thin Wikipedia-style muted hairline leader renderer (0.15 mm core over slim halo)."""
    callout_sym = QgsLineSymbol()
    callout_sym.deleteSymbolLayer(0)
    callout_halo = QgsSimpleLineSymbolLayer.create({
        "color": str(theme["halo"]),
        "width": "0.36",
        "width_unit": "MM",
        "line_style": "solid",
        "capstyle": "round",
    })
    callout_core = QgsSimpleLineSymbolLayer.create({
        "color": str(theme["callout_line"]),
        "width": "0.15",
        "width_unit": "MM",
        "line_style": "solid",
        "capstyle": "round",
    })
    callout_sym.appendSymbolLayer(callout_halo)
    callout_sym.appendSymbolLayer(callout_core)
    return QgsSingleSymbolRenderer(callout_sym)


def _add_print_title(layout, theme, map_x_mm, map_w_mm):
    """Add centered south-up map title banner to print layout."""
    title = QgsLayoutItemLabel(layout)
    title.setText("SOUTH IS UP - GALL-PETERS EQUAL-AREA WORLD")
    title_fmt = QgsTextFormat()
    title_font = QFont("DejaVu Sans")
    title_font.setBold(True)
    title_fmt.setFont(title_font)
    title_fmt.setSize(18)
    title_fmt.setColor(QColor(str(theme["title_text"])))
    title_buf = QgsTextBufferSettings()
    title_buf.setEnabled(True)
    title_buf.setSize(1.0)
    title_buf.setColor(QColor(str(theme["halo"])))
    title_fmt.setBuffer(title_buf)
    title.setTextFormat(title_fmt)
    title.setHAlign(Qt.AlignHCenter)
    title.setVAlign(Qt.AlignVCenter)
    title.attemptMove(QgsLayoutPoint(map_x_mm, 6.0, QgsUnitTypes.LayoutMillimeters))
    title.attemptResize(QgsLayoutSize(map_w_mm, 13.0, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(title)


def add_draft_watermark(layout, theme, map_x_mm, map_y_mm, map_w_mm, map_h_mm):
    """Stamp a large diagonal DRAFT watermark over the map area (all exports).

    The asset is pure glyph-outline vector paths, so SVG/PDF/PNG exports
    carry graphics rather than text and the label-legibility audits stay
    meaningful.
    """
    mark_svg = os.path.join(ROOT, "assets", str(theme["watermark_svg"]))
    if not os.path.isfile(mark_svg):
        raise RuntimeError(f"Missing DRAFT watermark SVG asset: {mark_svg}")
    mark = QgsLayoutItemPicture(layout)
    mark.setMode(QgsLayoutItemPicture.FormatSVG)
    mark.setPicturePath(mark_svg)
    # Stretch fills the item rect exactly (Zoom mis-scales physical-unit
    # SVGs in QGIS 3.40). Keep the asset's 2635:557 viewBox aspect.
    mark.setResizeMode(QgsLayoutItemPicture.Stretch)
    mark.setFrameEnabled(False)
    mark.setBackgroundEnabled(False)
    width_mm = map_w_mm * 0.8
    height_mm = width_mm * 557.0 / 2635.0
    mark.attemptResize(QgsLayoutSize(width_mm, height_mm,
                                    QgsUnitTypes.LayoutMillimeters))
    # Rotation pivots on the item's top-left corner, so offset the origin by
    # the rotated half-size to keep the mark centered on the map.
    theta = math.radians(24.0)
    dx = width_mm / 2.0 * math.cos(theta) + height_mm / 2.0 * math.sin(theta)
    dy = -width_mm / 2.0 * math.sin(theta) + height_mm / 2.0 * math.cos(theta)
    mark.attemptMove(QgsLayoutPoint(map_x_mm + map_w_mm / 2.0 - dx,
                                   map_y_mm + map_h_mm / 2.0 - dy,
                                   QgsUnitTypes.LayoutMillimeters))
    mark.setRotation(-24.0)
    layout.addLayoutItem(mark)


def _export_print_layout(layout, theme_name, theme):
    """Export print layout to vector SVG (with native halos), 300 DPI PDF, and 96 DPI PNG."""
    exporter = QgsLayoutExporter(layout)

    svg_path = os.path.join(OUT, str(theme["svg_out"]))
    svg_settings = QgsLayoutExporter.SvgExportSettings()
    svg_settings.dpi = 300
    svg_settings.forceVectorOutput = True
    svg_settings.textRenderFormat = Qgis.TextRenderFormat.AlwaysText
    r_svg = exporter.exportToSvg(svg_path, svg_settings)
    if r_svg != QgsLayoutExporter.Success:
        raise RuntimeError(f"SVG export ({theme_name}) failed with code {r_svg}")
    fix_svg_text_halos(svg_path, str(theme["halo"]))

    pdf_path = os.path.join(OUT, str(theme["pdf_out"]))
    pdf_settings = QgsLayoutExporter.PdfExportSettings()
    pdf_settings.dpi = 300
    pdf_settings.rasterizeWholeImage = False
    pdf_settings.textRenderFormat = Qgis.TextRenderFormat.AlwaysText
    r_pdf = exporter.exportToPdf(pdf_path, pdf_settings)
    if r_pdf != QgsLayoutExporter.Success:
        raise RuntimeError(f"PDF export ({theme_name}) failed with code {r_pdf}")

    png_path = os.path.join(OUT, str(theme["png_out"]))
    png_settings = QgsLayoutExporter.ImageExportSettings()
    png_settings.dpi = 96
    r_png = exporter.exportToImage(png_path, png_settings)
    if r_png != QgsLayoutExporter.Success:
        raise RuntimeError(f"PNG export ({theme_name}) failed with code {r_png}")

    print(f"Exported [{theme_name}] SVG={svg_path}, PDF={pdf_path}, PNG={png_path}")


def _configure_project_layers(project, crs, theme):
    """Load and style all vector map and placed-label layers, returning (layer_stack, graticules)."""
    graticules = load_layer(project, "graticules", os.path.join(OUT, "graticules_gallpeters.geojson"), crs)
    countries = load_layer(project, "countries", os.path.join(OUT, "countries_gallpeters.geojson"), crs)
    disputed = load_layer(project, "disputed", os.path.join(OUT, "disputed_gallpeters.geojson"), crs)
    subdivisions_lines = load_layer(
        project, "subdivisions_lines", os.path.join(OUT, "subdivisions_lines_gallpeters.geojson"), crs
    )
    adm0_boundaries = load_layer(
        project, "adm0_boundaries", os.path.join(OUT, "adm0_boundaries_gallpeters.geojson"), crs
    )
    subdivisions = load_layer(
        project, "subdivisions", os.path.join(OUT, "subdivisions_gallpeters.geojson"), crs
    )
    places = load_layer(
        project, "places_markers_placed", os.path.join(OUT, "places_markers_placed.geojson"), crs
    )
    country_callouts = load_layer(
        project, "country_callouts", os.path.join(OUT, "country_callouts.geojson"), crs
    )
    country_callout_dots = load_layer(
        project, "country_callout_dots", os.path.join(OUT, "country_callout_dots.geojson"), crs
    )
    places_labels_placed = load_layer(
        project, "places_labels_placed", os.path.join(OUT, "places_labels_placed.geojson"), crs
    )
    subdivisions_labels_placed = load_layer(
        project, "subdivisions_labels_placed", os.path.join(OUT, "subdivisions_labels_placed.geojson"), crs
    )
    country_labels_placed = load_layer(
        project, "country_labels_placed", os.path.join(OUT, "country_labels_placed.geojson"), crs
    )

    if countries.fields().indexOf("MAP_COLOR_ID") < 0:
        raise RuntimeError(
            "countries_gallpeters.geojson is missing MAP_COLOR_ID; run scripts/color_countries.py first"
        )
    country_categories = [
        QgsRendererCategory(
            idx,
            QgsFillSymbol.createSimple({
                "color": hex_color,
                "outline_color": str(theme["coastline"]),
                "outline_width": "0.12",
                "outline_width_unit": "MM",
            }),
            f"Color {idx}",
        )
        for idx, hex_color in enumerate(theme["palette"])
    ]
    countries.setRenderer(QgsCategorizedSymbolRenderer("MAP_COLOR_ID", country_categories))
    disputed.setRenderer(build_disputed_renderer(theme))
    adm0_boundaries.setRenderer(build_adm0_boundaries_renderer(theme))
    subdivisions_lines.setRenderer(
        QgsSingleSymbolRenderer(
            QgsLineSymbol.createSimple({
                "color": str(theme["adm1_line"]),
                "width": "0.10",
                "width_unit": "MM",
                "line_style": "dash",
                "use_custom_dash": "1",
                "customdash": "1.1;0.65",
                "customdash_unit": "MM",
            })
        )
    )
    subdivisions.setRenderer(QgsNullSymbolRenderer())
    graticules.setRenderer(
        QgsSingleSymbolRenderer(
            QgsLineSymbol.createSimple({
                "color": str(theme["graticule"]),
                "width": "0.08",
                "width_unit": "MM",
                "line_style": "dot",
            })
        )
    )
    places.setRenderer(build_places_marker_renderer(theme))
    country_callouts.setRenderer(build_callout_renderer(theme))
    # Pure Wikipedia hairline style: omit bulky anchor dots visually (anchor geometry remains in GeoJSON).
    country_callout_dots.setRenderer(QgsNullSymbolRenderer())
    country_labels_placed.setRenderer(QgsNullSymbolRenderer())
    places_labels_placed.setRenderer(QgsNullSymbolRenderer())
    subdivisions_labels_placed.setRenderer(QgsNullSymbolRenderer())

    configure_placed_country_labels(country_labels_placed, theme)
    configure_placed_simple_labels(places_labels_placed, theme, 3.4, "city_text", 0.35, italic=False, priority=4)
    configure_placed_simple_labels(subdivisions_labels_placed, theme, 2.8, "subdivision_text", 0.35, italic=True, priority=2)

    layer_stack = [
        country_labels_placed,
        places_labels_placed,
        subdivisions_labels_placed,
        country_callout_dots,
        country_callouts,
        places,
        subdivisions,
        adm0_boundaries,
        subdivisions_lines,
        disputed,
        countries,
        graticules,
    ]
    project.layerTreeRoot().setHasCustomLayerOrder(True)
    project.layerTreeRoot().setCustomLayerOrder(layer_stack)
    return layer_stack, graticules


def render_theme(theme_name):
    theme = THEMES[theme_name]
    project = QgsProject.instance()
    project.clear()
    crs = QgsCoordinateReferenceSystem.fromProj(PROJ)
    if not crs.isValid():
        crs = QgsCoordinateReferenceSystem()
        if not crs.createFromString(PROJ):
            raise RuntimeError(f"QGIS rejected the Gall-Peters PROJ string: {PROJ}")
    project.setCrs(crs)

    layer_stack, graticules = _configure_project_layers(project, crs, theme)

    page_w_mm = PRINT_PAGE_W_MM
    page_h_mm = PRINT_PAGE_H_MM

    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(f"South-Up Gall-Peters ({theme_name})")
    page = layout.pageCollection().page(0)
    page.setPageSize(QgsLayoutSize(page_w_mm, page_h_mm, QgsUnitTypes.LayoutMillimeters))
    page.setPageStyleSymbol(
        QgsFillSymbol.createSimple({"color": str(theme["page_bg"]), "outline_style": "no"})
    )

    grat_ext = graticules.extent()
    gx_min, gx_max = grat_ext.xMinimum(), grat_ext.xMaximum()
    gy_min, gy_max = grat_ext.yMinimum(), grat_ext.yMaximum()
    rect = QgsRectangle(gx_min, gy_min, gx_max, gy_max)

    map_x_mm = PRINT_MAP_X_MM
    map_y_mm = PRINT_MAP_Y_MM
    map_w_mm = PRINT_MAP_W_MM
    map_h_mm = map_w_mm * (gy_max - gy_min) / (gx_max - gx_min)

    map_item = QgsLayoutItemMap(layout)
    map_item.attemptMove(QgsLayoutPoint(map_x_mm, map_y_mm, QgsUnitTypes.LayoutMillimeters))
    map_item.attemptResize(QgsLayoutSize(map_w_mm, map_h_mm, QgsUnitTypes.LayoutMillimeters))
    map_item.setBackgroundEnabled(True)
    map_item.setBackgroundColor(QColor(str(theme["ocean_bg"])))
    map_item.setFrameEnabled(True)
    map_item.setFrameStrokeColor(QColor(str(theme["border_frame"])))
    map_item.setFrameStrokeWidth(QgsLayoutMeasurement(0.35, QgsUnitTypes.LayoutMillimeters))
    map_item.setCrs(crs)
    map_item.setLayers(layer_stack)
    map_item.setExtent(rect)
    map_item.setMapRotation(180)
    layout.addLayoutItem(map_item)

    add_border_degree_annotations(
        layout,
        theme,
        os.path.join(OUT, "graticules_gallpeters.geojson"),
        map_x_mm,
        map_y_mm,
        map_w_mm,
        map_h_mm,
        gx_min,
        gx_max,
        gy_min,
        gy_max,
    )

    _add_print_title(layout, theme, map_x_mm, map_w_mm)
    add_compass_rose(layout, theme, cx_mm=PRINT_COMPASS_CX_MM, cy_mm=PRINT_COMPASS_CY_MM, size_mm=58.0)
    add_graphical_legend(layout, theme, x_mm=PRINT_LEGEND_X_MM, y_mm=PRINT_LEGEND_Y_MM)
    add_draft_watermark(layout, theme, map_x_mm, map_y_mm, map_w_mm, map_h_mm)
    _export_print_layout(layout, theme_name, theme)
    project.clear()


def main():
    import gc
    os.makedirs(OUT, exist_ok=True)
    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    app.initQgis()
    try:
        for theme_name in ("light", "dark"):
            render_theme(theme_name)
    finally:
        gc.collect()
        app.exitQgis()


if __name__ == "__main__":
    main()
