#!/usr/bin/env python3
"""Verify that all rendered map & web deliverables are tracked in Git and up to date.

Subcommands:
  prebuild   Verify all 27 rendered deliverables, 2 manifests, and 6 generated
             vector SVG assets are tracked in Git, non-empty, match committed
             SHA-256 manifests, and optionally write a snapshot JSON for
             postbuild freshness comparison.
  postbuild  Compare freshly built deterministic web deliverables and generated
             vector SVG assets (byte-for-byte) plus print/verification structural
             fingerprints against the prebuild snapshot so stale committed maps,
             assets, or web pages fail CI.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess  # nosec B404
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent

DETERMINISTIC_DELIVERABLES: tuple[str, ...] = (
    "out/web/data/adm0_boundaries.geojson",
    "out/web/data/adm0_boundaries.js",
    "out/web/data/countries.geojson",
    "out/web/data/countries.js",
    "out/web/data/disputed.geojson",
    "out/web/data/disputed.js",
    "out/web/data/extent.js",
    "out/web/data/extent.json",
    "out/web/data/graticules.geojson",
    "out/web/data/graticules.js",
    "out/web/data/overview.json",
    "out/web/data/places.geojson",
    "out/web/data/places.js",
    "out/web/data/subdivision_labels.geojson",
    "out/web/data/subdivision_labels.js",
    "out/web/data/subdivisions_lines.geojson",
    "out/web/data/subdivisions_lines.js",
    "out/web/map-frame.html",
    "out/web/vendor/ol.css",
    "out/web/vendor/ol.js",
)

PRINT_DELIVERABLES: tuple[str, ...] = (
    "out/preview-dark.png",
    "out/preview.png",
    "out/south-up-gall-peters-dark.pdf",
    "out/south-up-gall-peters-dark.svg",
    "out/south-up-gall-peters.pdf",
    "out/south-up-gall-peters.svg",
    "out/verification.json",
)

ALL_DELIVERABLES: tuple[str, ...] = tuple(sorted(PRINT_DELIVERABLES + DETERMINISTIC_DELIVERABLES))
GENERATED_ASSETS: tuple[str, ...] = (
    "assets/compass-rose-south-up-dark.svg",
    "assets/compass-rose-south-up.svg",
    "assets/draft-watermark-dark.svg",
    "assets/draft-watermark.svg",
    "assets/legend-swatches-dark.svg",
    "assets/legend-swatches.svg",
)
MANIFEST_FILES: tuple[str, ...] = (
    "out/manifest.all.sha256",
    "out/manifest.deterministic.sha256",
)


def _sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_manifest(path: pathlib.Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            raise ValueError(f"Malformed manifest line {path}:{lineno}: {raw!r}")
        entries[parts[1].strip()] = parts[0].lower()
    return entries


def _git_tracked_files(*prefixes: str) -> set[str]:
    git_bin = shutil.which("git")
    if not git_bin:
        raise RuntimeError("git executable not found on PATH")
    proc = subprocess.run(  # nosec B603
        [git_bin, "-c", f"safe.directory={ROOT}", "ls-files", "-z", "--", *prefixes],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    raw = proc.stdout.decode("utf-8")
    return {item for item in raw.split("\0") if item}


def _strip_volatile_bytes(obj: Any) -> Any:
    """Remove raw file-size byte counts that vary slightly across Qt/QGIS versions."""
    if isinstance(obj, dict):
        return {k: _strip_volatile_bytes(v) for k, v in obj.items() if k != "bytes"}
    if isinstance(obj, list):
        return [_strip_volatile_bytes(item) for item in obj]
    return obj


def _diff_json(expected: Any, actual: Any, prefix: str = "") -> list[str]:
    if type(expected) is not type(actual):
        return [f"{prefix or '<root>'}: type {type(expected).__name__} != {type(actual).__name__}"]
    if isinstance(expected, dict):
        diffs: list[str] = []
        for key in sorted(set(expected) | set(actual)):
            path = f"{prefix}.{key}" if prefix else str(key)
            if key not in expected:
                diffs.append(f"{path}: unexpected key in rebuilt verification.json")
            elif key not in actual:
                diffs.append(f"{path}: missing key in rebuilt verification.json")
            else:
                diffs.extend(_diff_json(expected[key], actual[key], path))
        return diffs
    if isinstance(expected, list):
        if len(expected) != len(actual):
            return [f"{prefix}: len {len(expected)} != {len(actual)}"]
        diffs = []
        for idx, (exp_item, act_item) in enumerate(zip(expected, actual)):
            diffs.extend(_diff_json(exp_item, act_item, f"{prefix}[{idx}]"))
        return diffs
    if expected != actual:
        return [f"{prefix}: committed={expected!r} != rebuilt={actual!r}"]
    return []


def _verify_manifest_integrity(
    manifest_rel: str,
    expected_files: tuple[str, ...],
) -> tuple[dict[str, str], list[str]]:
    errors: list[str] = []
    manifest_path = ROOT / manifest_rel
    if not manifest_path.is_file():
        return {}, [f"Missing manifest: {manifest_rel}"]

    entries = _parse_manifest(manifest_path)
    expected_set = set(expected_files)
    actual_set = set(entries)
    if actual_set != expected_set:
        missing = sorted(expected_set - actual_set)
        extra = sorted(actual_set - expected_set)
        if missing:
            errors.append(f"{manifest_rel} missing entries: {missing}")
        if extra:
            errors.append(f"{manifest_rel} unexpected entries: {extra}")

    for rel, expected_hash in sorted(entries.items()):
        target = ROOT / rel
        if not target.is_file() or target.stat().st_size == 0:
            errors.append(f"Missing or empty deliverable listed in {manifest_rel}: {rel}")
            continue
        actual_hash = _sha256_file(target)
        if actual_hash != expected_hash:
            errors.append(
                f"SHA-256 mismatch for committed deliverable {rel}: "
                f"manifest={expected_hash[:12]}.. disk={actual_hash[:12]}.."
            )
    return entries, errors


def run_prebuild(snapshot_path: pathlib.Path | None) -> int:
    errors: list[str] = []
    tracked = _git_tracked_files("out", "assets")
    required_tracked = ALL_DELIVERABLES + MANIFEST_FILES + GENERATED_ASSETS
    untracked = [rel for rel in required_tracked if rel not in tracked]
    if untracked:
        errors.append(
            "Rendered deliverables or generated assets not tracked in Git "
            "(run 'make all' and git add): " + ", ".join(untracked)
        )

    asset_hashes: dict[str, str] = {}
    for rel in GENERATED_ASSETS:
        target = ROOT / rel
        if not target.is_file() or target.stat().st_size == 0:
            errors.append(f"Missing or empty generated asset: {rel}")
        else:
            asset_hashes[rel] = _sha256_file(target)

    _, all_errs = _verify_manifest_integrity("out/manifest.all.sha256", ALL_DELIVERABLES)
    det_entries, det_errs = _verify_manifest_integrity(
        "out/manifest.deterministic.sha256",
        DETERMINISTIC_DELIVERABLES,
    )
    errors.extend(all_errs)
    errors.extend(det_errs)

    ver_path = ROOT / "out/verification.json"
    ver_data: dict[str, Any] = {}
    if not ver_path.is_file():
        errors.append("Missing committed out/verification.json")
    else:
        ver_data = json.loads(ver_path.read_text(encoding="utf-8"))
        if not ver_data.get("ok") or ver_data.get("errors"):
            errors.append(f"Committed out/verification.json is not passing: {ver_data.get('errors')}")

    if errors:
        for err in errors:
            sys.stderr.write(f"DELIVERABLES PREBUILD FAILURE: {err}\n")
        return 1

    if snapshot_path is not None:
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        snapshot = {
            "deterministic_manifest": det_entries,
            "generated_assets": asset_hashes,
            "verification_fingerprint": _strip_volatile_bytes(ver_data),
        }
        snapshot_path.write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(
        f"Committed deliverables prebuild check passed "
        f"({len(ALL_DELIVERABLES)} deliverables + {len(MANIFEST_FILES)} manifests "
        f"+ {len(GENERATED_ASSETS)} generated assets tracked & verified)"
    )
    return 0


def run_postbuild(snapshot_path: pathlib.Path) -> int:
    if not snapshot_path.is_file():
        sys.stderr.write(f"DELIVERABLES POSTBUILD FAILURE: missing snapshot {snapshot_path}\n")
        return 1

    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    committed_det: dict[str, str] = snapshot["deterministic_manifest"]
    rebuilt_det = _parse_manifest(ROOT / "out/manifest.deterministic.sha256")

    errors: list[str] = []
    for rel in sorted(set(committed_det) | set(rebuilt_det)):
        old_hash = committed_det.get(rel)
        new_hash = rebuilt_det.get(rel)
        if old_hash != new_hash:
            errors.append(
                f"Stale committed web deliverable {rel}: "
                f"committed={str(old_hash)[:12]}.. != rebuilt={str(new_hash)[:12]}.."
            )

    committed_assets: dict[str, str] = snapshot.get("generated_assets") or {}
    for rel in GENERATED_ASSETS:
        target = ROOT / rel
        old_hash = committed_assets.get(rel)
        new_hash = _sha256_file(target) if target.is_file() else None
        if old_hash != new_hash:
            errors.append(
                f"Stale committed vector asset {rel}: "
                f"committed={str(old_hash)[:12]}.. != rebuilt={str(new_hash)[:12]}.."
            )

    rebuilt_ver = json.loads((ROOT / "out/verification.json").read_text(encoding="utf-8"))
    rebuilt_fp = _strip_volatile_bytes(rebuilt_ver)
    fp_diffs = _diff_json(snapshot["verification_fingerprint"], rebuilt_fp)
    for diff in fp_diffs[:20]:
        errors.append(f"Stale committed verification metric ({diff})")
    if len(fp_diffs) > 20:
        errors.append(f"... and {len(fp_diffs) - 20} more verification metric differences")

    if errors:
        for err in errors:
            sys.stderr.write(f"DELIVERABLES POSTBUILD FAILURE: {err}\n")
        sys.stderr.write(
            "Run 'make all' locally and commit the updated out/ and assets/ deliverables before merging.\n"
        )
        return 1

    print(
        f"Committed deliverables postbuild freshness check passed "
        f"({len(rebuilt_det)} deterministic web files + {len(GENERATED_ASSETS)} vector assets "
        f"byte-for-byte identical; verification fingerprint matched)"
    )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_pre = sub.add_parser("prebuild", help="Verify committed deliverables before build")
    p_pre.add_argument("--snapshot", type=pathlib.Path, default=None)

    p_post = sub.add_parser("postbuild", help="Verify rebuilt deliverables match committed snapshot")
    p_post.add_argument("--snapshot", type=pathlib.Path, required=True)

    args = parser.parse_args()
    if args.command == "prebuild":
        sys.exit(run_prebuild(args.snapshot))
    sys.exit(run_postbuild(args.snapshot))


if __name__ == "__main__":
    main()
