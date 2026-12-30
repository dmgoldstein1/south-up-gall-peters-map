#!/usr/bin/env python3
"""Deploy out/cloudflare/ to Cloudflare through the ESXi credential broker.

No raw Cloudflare API token reaches this script, the repo or CI: every
mutation goes to the broker agent listener
(``https://esxi-credential-broker.tail8658d.ts.net:8444``) which holds
the scoped token in its vault. The operator console on ``:443`` is
refused.

Idempotent steps:
  1. upload assets (session -> bucket uploads -> assets-only deploy)
  2. point apex + www at the Worker (proxied AAAA 100::, stale
     A/AAAA/CNAME removed; MX/TXT/CAA/NS records are never touched)
  3. bind Worker routes for apex + www
  4. apex -> www 301 and www catch-all -> / redirect rules
     (phase http_request_dynamic_redirect, query preserved)
  5. TLS/HTTPS/Brotli/HTTP3 zone settings
  6. purge the entry HTML from cache

The assets 404-page handler forwards unknown paths to ``/`` as a
fallback, so any URL on the domain shows only the map even if a
redirect rule is unavailable.

``--dry-run`` still performs read-only GETs so the printed plan reflects
the live zone, but sends no mutation.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import pathlib
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
ZONE_ID = "89062783c12b70a20adc46a24e7935e9"
ZONE_NAME = "cartographersforsocialequality.org"
WWW = f"www.{ZONE_NAME}"
SCRIPT_NAME = "south-up-gall-peters-map"
COMPATIBILITY_DATE = "2026-12-21"
ORIGINLESS = "100::"
APEX_RULE_REF = "sue-apex-to-www"
CATCHALL_RULE_REF = "sue-www-catchall"
REDIRECT_PHASE = "http_request_dynamic_redirect"
SETTINGS = {
    "ssl": "strict",
    "always_use_https": "on",
    "min_tls_version": "1.2",
    "tls_1_3": "on",
    "automatic_https_rewrites": "on",
    "brotli": "on",
    "http3": "on",
}
HTTP_TIMEOUT_SECONDS = 300
MIME_BY_SUFFIX = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
}


def _content_type(name: str) -> str:
    if name in ("_headers", "_redirects"):
        return "text/plain; charset=utf-8"
    return MIME_BY_SUFFIX.get(pathlib.PurePosixPath(name).suffix,
                              "application/octet-stream")


class BrokerError(RuntimeError):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"broker HTTP {status}: {detail[:500]}")
        self.status = status
        self.detail = detail


class Broker:
    """Minimal stdlib client for the broker agent REST API."""

    def __init__(self, url: str, token: str, dry_run: bool) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.dry_run = dry_run

    def _send(self, method: str, path: str, body: dict | None) -> dict:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.url + path, data=data,
                                     method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(  # nosec B310
                    req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
                raw = resp.read() or b"{}"
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise BrokerError(exc.code, detail) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise BrokerError(0, f"connection failed: {exc}") from exc

    def get(self, path: str) -> dict:
        return self._send("GET", path, None)

    def mutate(self, method: str, path: str, body: dict | None = None,
               label: str = "") -> dict:
        if self.dry_run:
            print(f"[dry-run] {method} {path} {label}".rstrip())
            return {}
        print(f"{method} {path} {label}".rstrip())
        return self._send(method, path, body)


def load_agent(path: pathlib.Path) -> tuple[str, str]:
    """Read url+token from the broker agent file (JSON, or flat YAML)."""
    if not path.is_file():
        raise SystemExit(f"broker agent file not found: {path} "
                         "(pass --token-file or ESXI_BROKER_TOKEN_FILE)")
    text = path.read_text(encoding="utf-8")
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        doc = {}
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            key, value = line.split(":", 1)
            doc[key.strip()] = value.strip().strip('"').strip("'")
    url = str(doc.get("url") or "").strip().rstrip("/")
    token = str(doc.get("token") or "").strip()
    if not url or not token:
        raise SystemExit(f"{path} needs 'url' and 'token'")
    if url.endswith(":443"):
        raise SystemExit("refusing the operator console on :443; "
                         "use the agent listener on :8444")
    if not url.endswith(":8444"):
        raise SystemExit(f"broker url must be the agent listener on "
                         f":8444, got {url}")
    return url, token


def preflight(broker: Broker, zone_id: str) -> None:
    who = broker.get("/v1/whoami")
    print(f"agent {who.get('agent_id')} project={who.get('project')} "
          f"status={who.get('status')}")
    caps = broker.get("/v1/capabilities?live=true")
    cloudflare = caps.get("cloudflare") or {}
    if not cloudflare.get("enabled"):
        raise SystemExit("cloudflare is not enabled in the broker")
    if zone_id not in (cloudflare.get("usable_zones") or []):
        raise SystemExit(
            f"zone {zone_id} is not usable yet. File the grant and have "
            "the operator approve it:\n"
            "  python3 helper_scripts/broker_cli.py request file "
            f"--type cloudflare_zone --target {zone_id} "
            '--reason "Deploy the South-Up map"')


def load_stage(stage_dir: pathlib.Path) -> dict[str, dict]:
    if not (stage_dir / "index.html").is_file():
        raise SystemExit(f"{stage_dir} is not staged; "
                         "run `make cloudflare-stage`")
    files: dict[str, dict] = {}
    for path in sorted(stage_dir.rglob("*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        data = path.read_bytes()
        files["/" + path.relative_to(stage_dir).as_posix()] = {
            "data": data,
            "hash": hashlib.sha256(data).hexdigest()[:32],
            "size": len(data),
            "content_type": _content_type(path.name),
        }
    return files


def deploy_assets(broker: Broker, script: str,
                  files: dict[str, dict]) -> None:
    base = f"/v1/cloudflare/workers/scripts/{script}"
    # `_headers` is not a servable asset: Cloudflare ignores it when uploaded
    # as one (and would serve it publicly). Send it as assets config instead.
    headers_meta = files.get("/_headers")
    asset_files = {path: meta for path, meta in files.items()
                   if path != "/_headers"}
    manifest = {path: {"hash": meta["hash"], "size": meta["size"]}
                for path, meta in asset_files.items()}
    session = broker.mutate(
        "POST", base + "/assets-upload-session", {"manifest": manifest},
        f"({len(asset_files)} files)").get("session") or {}
    if not session:
        return
    jwt = str(session.get("jwt") or "")
    completion = jwt
    by_hash = {meta["hash"]: meta for meta in asset_files.values()}
    for index, bucket in enumerate(session.get("buckets") or []):
        payload = {
            digest: {
                "content": base64.b64encode(
                    by_hash[digest]["data"]).decode("ascii"),
                "content_type": by_hash[digest]["content_type"],
            }
            for digest in bucket
        }
        out = broker.mutate("POST", base + "/assets-upload",
                            {"jwt": jwt, "files": payload},
                            f"(bucket {index + 1}/{len(session['buckets'])})")
        completion = str((out.get("upload") or {}).get("jwt")
                         or completion)
    config = {"html_handling": "auto-trailing-slash",
              "not_found_handling": "404-page"}
    if headers_meta is not None:
        config["_headers"] = bytes(headers_meta["data"]).decode("utf-8")
    metadata = {
        "compatibility_date": COMPATIBILITY_DATE,
        "assets": {"jwt": completion, "config": config},
    }
    broker.mutate("PUT", base + "?confirm_deploy=true",
                  {"metadata": metadata}, "(assets-only deploy)")


def ensure_dns(broker: Broker, zone_id: str) -> None:
    zone = f"/v1/cloudflare/zones/{zone_id}"
    records = broker.get(zone + "/dns?per_page=5000").get("records") or []
    for name in (ZONE_NAME, WWW):
        current = [r for r in records
                   if str(r.get("name", "")).lower() == name]
        good = [r for r in current
                if str(r.get("type", "")).upper() == "AAAA"
                and str(r.get("content", "")) == ORIGINLESS]
        if good:
            print(f"DNS {name}: already points at the Worker "
                  f"(AAAA {ORIGINLESS})")
            continue
        stale = [r for r in current
                 if str(r.get("type", "")).upper() in ("A", "AAAA", "CNAME")]
        for record in stale:
            broker.mutate(
                "DELETE", f"{zone}/dns/{record['id']}?confirm_destroy=true",
                label=f"({record.get('type')} {record.get('name')})")
        broker.mutate(
            "POST", zone + "/dns",
            {"type": "AAAA", "name": name, "content": ORIGINLESS,
             "ttl": 1, "proxied": True},
            f"({name} proxied originless)")


def ensure_routes(broker: Broker, zone_id: str, script: str) -> None:
    zone = f"/v1/cloudflare/zones/{zone_id}"
    routes = broker.get(zone + "/routes").get("routes") or []
    for pattern in (f"{WWW}/*", f"{ZONE_NAME}/*"):
        match = next((r for r in routes
                      if r.get("pattern") == pattern), None)
        if match is None:
            broker.mutate("POST", zone + "/routes",
                          {"pattern": pattern, "script": script},
                          f"({pattern})")
        elif match.get("script") != script:
            broker.mutate("PUT", f"{zone}/routes/{match['id']}",
                          {"script": script}, f"({pattern})")
        else:
            print(f"route {pattern}: already bound")


def _redirect_rule(ref: str, description: str, expression: str,
                   status: int, target: str) -> dict:
    return {
        "ref": ref,
        "description": description,
        "expression": expression,
        "action": "redirect",
        "enabled": True,
        "action_parameters": {"from_value": {
            "status_code": status,
            "target_url": {"value": target},
            "preserve_query_string": True,
        }},
    }


def _map_only_expression() -> str:
    # Include "/map-frame" so Cloudflare's auto-trailing-slash redirect from
    # /map-frame.html -> /map-frame serves 200 directly instead of bouncing
    # again through the catch-all redirect. /404.html is served internally via
    # not_found_handling="404-page" and redirects cleanly to / if visited.
    exempt = ('"/" "/index.html" "/map-frame" "/map-frame.html" '
              '"/favicon.svg" "/robots.txt"')
    return (f'http.host eq "{WWW}" and not '
            f'(http.request.uri.path in {{{exempt}}} or '
            'starts_with(http.request.uri.path, "/data/") or '
            'starts_with(http.request.uri.path, "/vendor/"))')


_RULE_FIELDS = ("ref", "description", "expression", "action", "enabled",
                "action_parameters")


def _rule_view(rule: dict) -> dict:
    return {key: rule.get(key) for key in _RULE_FIELDS
            if rule.get(key) is not None}


def ensure_redirects(broker: Broker, zone_id: str) -> None:
    path = (f"/v1/cloudflare/zones/{zone_id}/rulesets/phases/"
            f"{REDIRECT_PHASE}/entrypoint")
    try:
        current = broker.get(path).get("entrypoint") or {}
    except BrokerError as exc:
        if exc.status != 404:
            raise
        current = {}
    existing = current.get("rules") or []
    kept = [r for r in existing
            if r.get("ref") not in (APEX_RULE_REF, CATCHALL_RULE_REF)]
    wanted = [
        _redirect_rule(APEX_RULE_REF, "South-Up map: apex -> www",
                       f'http.host eq "{ZONE_NAME}"', 301,
                       f"https://{WWW}/"),
        _redirect_rule(CATCHALL_RULE_REF,
                       "South-Up map: every other www path shows the map",
                       _map_only_expression(), 302, f"https://{WWW}/"),
    ]
    if [_rule_view(r) for r in existing] == [_rule_view(r) for r in
                                             kept + wanted]:
        print("redirect rules: already configured")
        return
    broker.mutate(
        "PUT", path,
        {"description": "South-Up Gall-Peters map: canonical www and "
                        "map-only catch-all",
         "rules": kept + wanted},
        f"({len(kept) + len(wanted)} rules)")


def ensure_settings(broker: Broker, zone_id: str) -> None:
    current = broker.get(
        f"/v1/cloudflare/zones/{zone_id}/settings").get("settings") or []
    have = {str(row.get("id")): row.get("value") for row in current}
    items = {key: {"value": value} for key, value in SETTINGS.items()
             if have.get(key) != value}
    if not items:
        print("zone settings: already hardened")
        return
    broker.mutate("PATCH", f"/v1/cloudflare/zones/{zone_id}/settings",
                  {"items": items}, f"({', '.join(sorted(items))})")


def purge_entry(broker: Broker, zone_id: str) -> None:
    files = [f"https://{WWW}/", f"https://{WWW}/index.html",
             f"https://{WWW}/map-frame", f"https://{WWW}/map-frame.html"]
    broker.mutate("POST", f"/v1/cloudflare/zones/{zone_id}/purge",
                  {"files": files}, "(entry HTML)")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--token-file",
        default=os.environ.get("ESXI_BROKER_TOKEN_FILE",
                               str(ROOT / "esxi-broker-agent.yaml")),
        help="broker agent credential file (JSON or flat YAML)")
    parser.add_argument("--stage-dir", default=str(ROOT / "out" / "cloudflare"))
    parser.add_argument("--script-name", default=SCRIPT_NAME)
    parser.add_argument("--zone-id", default=ZONE_ID)
    parser.add_argument("--dry-run", action="store_true",
                        help="print planned mutations after the read-only "
                             "preflight; send none")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    url, token = load_agent(pathlib.Path(args.token_file))
    broker = Broker(url, token, args.dry_run)
    preflight(broker, args.zone_id)
    files = load_stage(pathlib.Path(args.stage_dir))
    deploy_assets(broker, args.script_name, files)
    ensure_dns(broker, args.zone_id)
    ensure_routes(broker, args.zone_id, args.script_name)
    ensure_redirects(broker, args.zone_id)
    try:
        ensure_settings(broker, args.zone_id)
    except BrokerError as exc:
        print(f"warning: zone settings not applied ({exc}); Worker "
              "serving does not depend on them")
    try:
        purge_entry(broker, args.zone_id)
    except BrokerError as exc:
        print(f"warning: cache purge skipped ({exc})")
    suffix = " (dry run: no mutations sent)" if args.dry_run else ""
    print(f"done{suffix}")


if __name__ == "__main__":
    main()
