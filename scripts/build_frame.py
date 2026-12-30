#!/usr/bin/env python3
"""Render templates/map-frame.html with CRS config and publish vendored OpenLayers 10.6.1 into out/web/."""
from __future__ import annotations

import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from themes import MAP_LON_0_DEG

LON0_PLACEHOLDER = "__MAP_LON_0_DEG__"

VENDOR_FILES = (
    ("data/vendor/ol.css", "out/web/vendor/ol.css"),
    ("data/vendor/ol.js", "out/web/vendor/ol.js"),
)


def main() -> None:
    src = ROOT / "templates" / "map-frame.html"
    dst = ROOT / "out" / "web" / "map-frame.html"
    if not src.exists():
        raise FileNotFoundError(f"Missing template: {src}")
    html = src.read_text(encoding="utf-8")
    if LON0_PLACEHOLDER not in html:
        raise RuntimeError(f"Missing {LON0_PLACEHOLDER} placeholder in {src}")
    rendered = html.replace(LON0_PLACEHOLDER, f"{MAP_LON_0_DEG:g}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(rendered, encoding="utf-8")
    print("wrote", dst)

    for rel_src, rel_dst in VENDOR_FILES:
        vsrc = ROOT / rel_src
        vdst = ROOT / rel_dst
        if not vsrc.is_file() or vsrc.stat().st_size == 0:
            raise FileNotFoundError(f"Missing vendored OpenLayers asset (run make data): {vsrc}")
        vdst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(vsrc, vdst)
        print("wrote", vdst)


if __name__ == "__main__":
    main()
