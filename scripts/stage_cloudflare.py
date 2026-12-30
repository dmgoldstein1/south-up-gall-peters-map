#!/usr/bin/env python3
"""Stage the progressive-LOD web map for Cloudflare Workers Static Assets.

Reads the verified ``out/web/`` tree (never modifies it) and writes a
gitignored ``out/cloudflare/`` deploy bundle:

* content-hashed asset names (``data/overview.<sha8>.json``,
  ``data/full/countries.<sha8>.json``, ...) so the edge and browsers
  can cache them immutably,
* progressive loading: initial paint fetches only the compact simplified
  ``overview`` JSON bundle instead of blocking on 17+ MB of classic JS
  wrappers; full-resolution geometry layers stream on zoom-in,
* root-relative references and preload hints in the staged HTML,
* a strict CSP whose inline-script hash is computed from the real
  staged HTML,
* a deterministic ``.stage-manifest.json`` used by the broker deploy.

The classic ``.js`` wrappers remain in ``out/web/`` for offline ``file://`` use.
"""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import re
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "out" / "web"
DST = ROOT / "out" / "cloudflare"
CFG = ROOT / "cloudflare"
FAVICON = ROOT / "assets" / "compass-rose-south-up.svg"

DATA_LAYERS = (
    "extent",
    "graticules",
    "countries",
    "disputed",
    "subdivisions_lines",
    "adm0_boundaries",
    "subdivision_labels",
    "places",
)
FULL_DETAIL_LAYERS = (
    "countries",
    "disputed",
    "subdivisions_lines",
    "adm0_boundaries",
)
VENDOR_FILES = ("vendor/ol.css", "vendor/ol.js")
MAX_ASSET_BYTES = 25 * 1024 * 1024
INLINE_SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)
MANIFEST_PLACEHOLDER = "const CLOUDFLARE_DATA_MANIFEST = null;"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_web(rel: str) -> bytes:
    path = SRC / rel
    if not path.is_file() or path.stat().st_size == 0:
        raise SystemExit(
            f"missing or empty web deliverable: {path} (run `make web`)")
    return path.read_bytes()


def _fingerprint(rel: str, data: bytes) -> str:
    p = pathlib.PurePosixPath(rel)
    return str(p.with_name(f"{p.stem}.{_sha256(data)[:8]}{p.suffix}"))


def _collect_assets() -> tuple[dict[str, bytes], dict[str, str]]:
    """Return staged files and logical asset key -> staged path mapping."""
    files: dict[str, bytes] = {}
    renames: dict[str, str] = {}
    for rel in VENDOR_FILES:
        data = _read_web(rel)
        staged = _fingerprint(rel, data)
        files[staged] = data
        renames[rel] = staged

    overview_data = _read_web("data/overview.json")
    overview_staged = _fingerprint("data/overview.json", overview_data)
    files[overview_staged] = overview_data
    renames["overview"] = overview_staged

    for key in FULL_DETAIL_LAYERS:
        data = _read_web(f"data/{key}.geojson")
        staged = _fingerprint(f"data/full/{key}.json", data)
        files[staged] = data
        renames[f"full:{key}"] = staged
    return files, renames


def _rewrite_html(html: str, renames: dict[str, str]) -> str:
    css_old = 'href="vendor/ol.css"'
    css_new = f'href="/{renames["vendor/ol.css"]}"'
    if html.count(css_old) != 1:
        raise SystemExit("expected exactly one reference to vendor/ol.css in map-frame.html")
    html = html.replace(css_old, css_new)

    ol_old = '<script src="vendor/ol.js"></script>'
    ol_new = f'<script src="/{renames["vendor/ol.js"]}"></script>'
    if html.count(ol_old) != 1:
        raise SystemExit("expected exactly one reference to vendor/ol.js in map-frame.html")
    html = html.replace(ol_old, ol_new)

    for key in DATA_LAYERS:
        tag = f'  <script src="data/{key}.js"></script>\n'
        if html.count(tag) != 1:
            raise SystemExit(f"expected exactly one <script src='data/{key}.js'> in map-frame.html")
        html = html.replace(tag, "")

    if html.count(MANIFEST_PLACEHOLDER) != 1:
        raise SystemExit("expected exactly one CLOUDFLARE_DATA_MANIFEST placeholder in map-frame.html")
    manifest_obj = {
        "overview": f"/{renames['overview']}",
        "full": {key: f"/{renames[f'full:{key}']}" for key in FULL_DETAIL_LAYERS},
    }
    manifest_js = "const CLOUDFLARE_DATA_MANIFEST = " + json.dumps(
        manifest_obj, separators=(",", ":"), sort_keys=True
    ) + ";"
    html = html.replace(MANIFEST_PLACEHOLDER, manifest_js)

    if html.count("</head>") != 1:
        raise SystemExit("map-frame.html must contain exactly one </head>")
    preload_tags = "\n".join((
        f'  <link rel="preload" href="/{renames["vendor/ol.css"]}" as="style">',
        f'  <link rel="preload" href="/{renames["vendor/ol.js"]}" as="script">',
        f'  <link rel="preload" href="/{renames["overview"]}" as="fetch" crossorigin="anonymous">',
    ))
    head_inject = (
        f'{preload_tags}\n'
        '  <link rel="icon" href="/favicon.svg" type="image/svg+xml">\n</head>'
    )
    return html.replace("</head>", head_inject)


def _preload_headers(renames: dict[str, str]) -> str:
    return "\n".join((
        f"  Link: </{renames['vendor/ol.css']}>; rel=preload; as=style",
        f"  Link: </{renames['vendor/ol.js']}>; rel=preload; as=script",
        f"  Link: </{renames['overview']}>; rel=preload; as=fetch; crossorigin=anonymous",
    ))


def _inline_script_csp(html: str) -> list[str]:
    blocks = INLINE_SCRIPT_RE.findall(html)
    if not blocks:
        raise SystemExit("expected at least one inline <script> block, found 0")
    return [
        "sha256-" + base64.b64encode(
            hashlib.sha256(block.encode("utf-8")).digest()).decode("ascii")
        for block in blocks
    ]


def _configured(name: str) -> bytes:
    path = CFG / name
    if not path.is_file():
        raise SystemExit(f"missing Cloudflare template: {path}")
    return path.read_bytes()


def _bundle() -> tuple[dict[str, bytes], list[str]]:
    assets, renames = _collect_assets()
    html = _rewrite_html(
        (SRC / "map-frame.html").read_text(encoding="utf-8"), renames)
    csp_hashes = _inline_script_csp(html)
    csp_list = " ".join(f"'{digest}'" for digest in csp_hashes)
    preload_hdrs = _preload_headers(renames)
    headers = (
        _configured("_headers")
        .decode("utf-8")
        .replace("__INLINE_SCRIPT_SHA256_LIST__", csp_list)
        .replace("__PRELOAD_LINKS__", preload_hdrs)
    )
    files = dict(assets)
    files["index.html"] = html.encode("utf-8")
    files["map-frame.html"] = html.encode("utf-8")
    files["favicon.svg"] = FAVICON.read_bytes()
    files["robots.txt"] = _configured("robots.txt")
    files["404.html"] = _configured("404.html")
    files["_headers"] = headers.encode("utf-8")
    return files, csp_hashes


def _write(files: dict[str, bytes]) -> None:
    if DST.exists():
        shutil.rmtree(DST)
    for rel, data in sorted(files.items()):
        path = DST / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def _check(files: dict[str, bytes]) -> None:
    js_twins = [rel for rel in files
                if rel.startswith("data/") and rel.endswith(".js")]
    if js_twins:
        raise SystemExit(f"classic JS data wrappers must not be staged: {js_twins}")
    geojson_twins = [rel for rel in files if rel.endswith(".geojson")]
    if geojson_twins:
        raise SystemExit(f"raw .geojson files must not be staged: {geojson_twins}")
    oversized = [f"{rel} ({len(data)} bytes)" for rel, data in files.items()
                 if len(data) > MAX_ASSET_BYTES]
    if oversized:
        raise SystemExit(f"assets exceed Cloudflare's 25 MiB cap: {oversized}")
    if not any(rel.startswith("data/overview.") and rel.endswith(".json")
               for rel in files):
        raise SystemExit("overview JSON bundle not staged")
    for key in FULL_DETAIL_LAYERS:
        if not any(rel.startswith(f"data/full/{key}.") and rel.endswith(".json")
                   for rel in files):
            raise SystemExit(f"full-resolution layer missing from stage: {key}")


def _manifest(files: dict[str, bytes], csp_hashes: list[str]) -> dict:
    return {
        "generator": "scripts/stage_cloudflare.py",
        "inline_script_sha256": csp_hashes,
        "total_bytes": sum(len(data) for data in files.values()),
        "files": {
            rel: {
                "sha256": _sha256(data),
                "cloudflare_hash": _sha256(data)[:32],
                "bytes": len(data),
            }
            for rel, data in sorted(files.items())
        },
    }


def main() -> None:
    files, csp_hashes = _bundle()
    _write(files)
    _check(files)
    manifest = _manifest(files, csp_hashes)
    (DST / ".stage-manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    print(f"staged {len(files)} files, "
          f"{manifest['total_bytes']} bytes -> {DST}")
    print("inline script CSP hashes: " + " ".join(csp_hashes))


if __name__ == "__main__":
    main()
