#!/usr/bin/env python3
"""Verify or write the SHA-256 stamp for cached reprojected + colored GeoJSON layers."""
from __future__ import annotations

import hashlib
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
STAMP_PATH = ROOT / "out" / ".color.sha256"

INPUT_FILES: tuple[str, ...] = (
    "data/checksums.sha256",
    "scripts/crs.env",
    "scripts/reproject.sh",
    "scripts/reproject.py",
    "scripts/color_countries.py",
    "scripts/themes.py",
    "scripts/reproject_cache.py",
)

OUTPUT_FILES: tuple[str, ...] = (
    "out/countries_gallpeters.geojson",
    "out/disputed_gallpeters.geojson",
    "out/adm0_boundaries_gallpeters.geojson",
    "out/subdivisions_gallpeters.geojson",
    "out/subdivisions_lines_gallpeters.geojson",
    "out/places_gallpeters.geojson",
    "out/graticules_gallpeters.geojson",
)

TRACKED_FILES: tuple[str, ...] = tuple(sorted(INPUT_FILES + OUTPUT_FILES))


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify() -> int:
    if os.environ.get("FORCE_REPROJECT", "0") == "1" or os.environ.get("FORCE_COLOR", "0") == "1":
        return 1
    if os.environ.get("CI_USE_REPROJECT_CACHE", "1") == "0":
        return 1
    if not STAMP_PATH.is_file():
        return 1

    recorded: dict[str, str] = {}
    for raw_line in STAMP_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("  ", 1)
        if len(parts) != 2:
            return 1
        digest, rel_path = parts
        recorded[rel_path] = digest

    if tuple(sorted(recorded.keys())) != TRACKED_FILES:
        return 1

    for rel_path in TRACKED_FILES:
        full_path = ROOT / rel_path
        if not full_path.is_file() or full_path.stat().st_size == 0:
            return 1
        if sha256_file(full_path) != recorded[rel_path]:
            return 1

    return 0


def write() -> int:
    lines: list[str] = []
    for rel_path in TRACKED_FILES:
        full_path = ROOT / rel_path
        if not full_path.is_file() or full_path.stat().st_size == 0:
            sys.stderr.write(f"ERROR: cannot write cache stamp; missing or empty {rel_path}\n")
            return 1
        lines.append(f"{sha256_file(full_path)}  {rel_path}\n")

    STAMP_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = STAMP_PATH.with_suffix(".sha256.tmp")
    tmp_path.write_text("".join(lines), encoding="utf-8")
    tmp_path.replace(STAMP_PATH)
    print(f"Wrote {STAMP_PATH.relative_to(ROOT)} ({len(lines)} entries)")
    return 0


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in ("verify", "write"):
        sys.stderr.write("Usage: reproject_cache.py [verify|write]\n")
        sys.exit(2)
    sys.exit(verify() if sys.argv[1] == "verify" else write())


if __name__ == "__main__":
    main()
