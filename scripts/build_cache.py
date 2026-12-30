#!/usr/bin/env python3
"""Verify or write SHA-256 stamps for cached label-placement, print-render and web-bundle outputs."""
from __future__ import annotations

import hashlib
import os
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
RENDER_CACHE_DIR = ROOT / ".cache" / "render"

LABELS_STAMP = ROOT / "out" / ".labels.sha256"
LABELS_INPUTS: tuple[str, ...] = (
    "out/.color.sha256",
    "scripts/place_labels.py",
    "scripts/label_geom.py",
    "scripts/label_io.py",
    "scripts/label_rules.py",
    "scripts/country_names.py",
    "scripts/generate_legend_graphic.py",
    "scripts/themes.py",
    "scripts/build_cache.py",
)
LABELS_OUTPUTS: tuple[str, ...] = (
    "out/country_labels_placed.geojson",
    "out/country_callouts.geojson",
    "out/country_callout_dots.geojson",
    "out/places_labels_placed.geojson",
    "out/places_markers_placed.geojson",
    "out/subdivisions_labels_placed.geojson",
    "out/label_placement_report.json",
)

RENDER_STAMP = RENDER_CACHE_DIR / ".render.sha256"
RENDER_INPUTS: tuple[str, ...] = (
    "out/.color.sha256",
    "out/.labels.sha256",
    "scripts/crs.env",
    "scripts/render_map.py",
    "scripts/themes.py",
    "scripts/generate_compass_rose.py",
    "scripts/generate_draft_watermark.py",
    "scripts/generate_legend_graphic.py",
    "assets/compass-rose-south-up.svg",
    "assets/compass-rose-south-up-dark.svg",
    "assets/legend-swatches.svg",
    "assets/legend-swatches-dark.svg",
    "assets/draft-watermark.svg",
    "assets/draft-watermark-dark.svg",
    "scripts/build_cache.py",
)
RENDER_OUTPUTS: tuple[str, ...] = (
    "out/south-up-gall-peters.svg",
    "out/south-up-gall-peters.pdf",
    "out/preview.png",
    "out/south-up-gall-peters-dark.svg",
    "out/south-up-gall-peters-dark.pdf",
    "out/preview-dark.png",
)

WEB_STAMP = ROOT / "out" / ".web.sha256"
WEB_OUTPUT_DIR = ROOT / "out" / "web"
WEB_INPUTS: tuple[str, ...] = (
    "out/.color.sha256",
    # No out/manifest.deterministic.sha256: verify_web hashes every out/web/
    # file individually, so a committed web change invalidates the stamp
    # anyway. Depending on the manifest would also make the stamp stale as
    # soon as it is written, because `make all` regenerates the manifest after
    # the web stage.
    "scripts/crs.env",
    "scripts/themes.py",
    "scripts/prepare_web_data.py",
    "scripts/build_frame.py",
    "scripts/country_names.py",
    "scripts/build_cache.py",
    "templates/map-frame.html",
    "data/vendor/ol.css",
    "data/vendor/ol.js",
)


def _web_output_files() -> tuple[str, ...]:
    if not WEB_OUTPUT_DIR.is_dir():
        return ()
    return tuple(
        sorted(
            str(path.relative_to(ROOT))
            for path in WEB_OUTPUT_DIR.rglob("*")
            if path.is_file()
        )
    )


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_stamp(stamp_path: pathlib.Path) -> dict[str, str] | None:
    if not stamp_path.is_file():
        return None
    recorded: dict[str, str] = {}
    for raw_line in stamp_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("  ", 1)
        if len(parts) != 2:
            return None
        recorded[parts[1]] = parts[0]
    return recorded


def _write_stamp(stamp_path: pathlib.Path, entries: list[tuple[str, pathlib.Path]]) -> int:
    lines: list[str] = []
    for key, path in sorted(entries, key=lambda item: item[0]):
        if not path.is_file() or path.stat().st_size == 0:
            sys.stderr.write(f"ERROR: cannot write cache stamp; missing or empty {path}\n")
            return 1
        lines.append(f"{sha256_file(path)}  {key}\n")
    stamp_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = stamp_path.with_suffix(".sha256.tmp")
    tmp_path.write_text("".join(lines), encoding="utf-8")
    tmp_path.replace(stamp_path)
    print(f"Wrote {stamp_path.relative_to(ROOT)} ({len(lines)} entries)")
    return 0


def verify_labels() -> int:
    if os.environ.get("FORCE_LABELS", "0") == "1" or os.environ.get("CI_USE_BUILD_CACHE", "1") == "0":
        return 1
    recorded = _read_stamp(LABELS_STAMP)
    tracked = tuple(sorted(LABELS_INPUTS + LABELS_OUTPUTS))
    if recorded is None or tuple(sorted(recorded.keys())) != tracked:
        return 1
    for rel in tracked:
        full = ROOT / rel
        if not full.is_file() or full.stat().st_size == 0 or sha256_file(full) != recorded[rel]:
            return 1
    return 0


def write_labels() -> int:
    entries = [(rel, ROOT / rel) for rel in LABELS_INPUTS + LABELS_OUTPUTS]
    return _write_stamp(LABELS_STAMP, entries)


def verify_render() -> int:
    if os.environ.get("FORCE_RENDER", "0") == "1" or os.environ.get("CI_USE_BUILD_CACHE", "1") == "0":
        return 1
    recorded = _read_stamp(RENDER_STAMP)
    expected_keys = tuple(sorted(RENDER_INPUTS + RENDER_OUTPUTS))
    if recorded is None or tuple(sorted(recorded.keys())) != expected_keys:
        return 1
    for rel in RENDER_INPUTS:
        full = ROOT / rel
        if not full.is_file() or full.stat().st_size == 0 or sha256_file(full) != recorded[rel]:
            return 1
    for rel in RENDER_OUTPUTS:
        cached = RENDER_CACHE_DIR / pathlib.Path(rel).name
        if not cached.is_file() or cached.stat().st_size == 0 or sha256_file(cached) != recorded[rel]:
            return 1
    for rel in RENDER_OUTPUTS:
        cached = RENDER_CACHE_DIR / pathlib.Path(rel).name
        dst = ROOT / rel
        if dst.is_file() and dst.stat().st_size > 0 and sha256_file(dst) == recorded[rel]:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(dst.suffix + ".tmp")
        shutil.copyfile(cached, tmp)
        tmp.replace(dst)
    return 0


def write_render() -> int:
    RENDER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    entries: list[tuple[str, pathlib.Path]] = [(rel, ROOT / rel) for rel in RENDER_INPUTS]
    for rel in RENDER_OUTPUTS:
        src = ROOT / rel
        if not src.is_file() or src.stat().st_size == 0:
            sys.stderr.write(f"ERROR: cannot cache render output; missing or empty {rel}\n")
            return 1
        cached = RENDER_CACHE_DIR / pathlib.Path(rel).name
        shutil.copyfile(src, cached)
        entries.append((rel, cached))
    return _write_stamp(RENDER_STAMP, entries)


def verify_web() -> int:
    if os.environ.get("FORCE_WEB", "0") == "1" or os.environ.get("CI_USE_BUILD_CACHE", "1") == "0":
        return 1
    recorded = _read_stamp(WEB_STAMP)
    if recorded is None:
        return 1
    expected_keys = tuple(sorted(WEB_INPUTS + _web_output_files()))
    if tuple(sorted(recorded.keys())) != expected_keys:
        return 1
    for rel in expected_keys:
        full = ROOT / rel
        if not full.is_file() or full.stat().st_size == 0 or sha256_file(full) != recorded[rel]:
            return 1
    return 0


def write_web() -> int:
    outputs = _web_output_files()
    if not outputs:
        sys.stderr.write("ERROR: cannot cache web bundle; out/web has no files\n")
        return 1
    entries = [(rel, ROOT / rel) for rel in WEB_INPUTS + outputs]
    return _write_stamp(WEB_STAMP, entries)


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in ("labels", "render", "web") or sys.argv[2] not in ("verify", "write"):
        sys.stderr.write("Usage: build_cache.py [labels|render|web] [verify|write]\n")
        sys.exit(2)
    stage, action = sys.argv[1], sys.argv[2]
    dispatch = {
        ("labels", "verify"): verify_labels,
        ("labels", "write"): write_labels,
        ("render", "verify"): verify_render,
        ("render", "write"): write_render,
        ("web", "verify"): verify_web,
        ("web", "write"): write_web,
    }
    sys.exit(dispatch[(stage, action)]())


if __name__ == "__main__":
    main()
