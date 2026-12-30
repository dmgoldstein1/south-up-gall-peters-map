#!/usr/bin/env python3
"""Generate light/dark DRAFT watermark SVG assets as pure vector paths.

The text is converted to glyph outlines with QPainterPath, so the print
pipeline embeds graphics - never auditable text - in every SVG/PDF/PNG
export. That keeps the map's text-on-text legibility checks meaningful
while the watermark stays prominent.
"""
from __future__ import annotations

import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from themes import THEMES

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.PyQt.QtCore import QRect, QSize
from qgis.PyQt.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QPainter,
    QPainterPath,
)
from qgis.PyQt.QtSvg import QSvgGenerator

TEXT = "DRAFT"
PIXEL_SIZE = 600
LETTER_SPACING_PCT = 118
ALPHA = 55


def _watermark_path() -> QPainterPath:
    font = QFont("DejaVu Sans")
    font.setBold(True)
    font.setPixelSize(PIXEL_SIZE)
    font.setLetterSpacing(QFont.PercentageSpacing, LETTER_SPACING_PCT)
    path = QPainterPath()
    path.addText(0, 0, font, TEXT)
    return path


def _write_svg(path: pathlib.Path, color: str, glyphs: QPainterPath) -> None:
    bounds = glyphs.boundingRect()
    margin = PIXEL_SIZE * 0.1
    width = int(bounds.width() + 2 * margin)
    height = int(bounds.height() + 2 * margin)
    gen = QSvgGenerator()
    gen.setFileName(str(path))
    gen.setSize(QSize(width, height))
    gen.setViewBox(QRect(0, 0, width, height))
    gen.setTitle("DRAFT watermark")
    gen.setDescription("Vector DRAFT watermark (glyph outlines, no text)")
    painter = QPainter(gen)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.translate(margin - bounds.left(), margin - bounds.top())
    fill = QColor(color)
    fill.setAlpha(ALPHA)
    painter.fillPath(glyphs, fill)
    painter.end()
    # QSvgGenerator writes physical mm dimensions derived from its DPI,
    # which QtSvg/QGIS then mis-scale inside layout items. Emit unitless
    # dimensions equal to the viewBox so every renderer maps 1 unit = 1 px
    # and the picture item's own resize mode controls the final size.
    text = path.read_text(encoding="utf-8")
    text = re.sub(r'(<svg\b[^>]*?)\swidth="[^"]*"\s+height="[^"]*"',
                  rf'\1 width="{width}" height="{height}"', text, count=1)
    path.write_text(text, encoding="utf-8")


def main() -> None:
    app = QGuiApplication([])
    try:
        glyphs = _watermark_path()
        for theme in THEMES.values():
            out = ROOT / "assets" / str(theme["watermark_svg"])
            _write_svg(out, str(theme["watermark_text"]), glyphs)
            print("wrote", out)
    finally:
        app.quit()


if __name__ == "__main__":
    main()
