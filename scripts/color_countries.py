#!/usr/bin/env python3
"""Assign deterministic, neighbor-distinct cartographic colors to countries.

Reads out/countries_gallpeters.geojson, computes topological polygon adjacency
(hard borders <= 1 km, distance-weighted maritime/regional proximity <= 1600 km,
plus at least K=6 nearest neighbors for remote islands), solves a deterministic
DSATUR graph coloring with greedy local-search polish over a 7-color political
map palette, verifies zero hard-neighbor color collisions, and writes
MAP_COLOR_ID, MAP_COLOR_HEX, and MAP_COLOR_HEX_DARK back to
out/countries_gallpeters.geojson.
"""
from __future__ import annotations

import json
import math
import pathlib
import sys
from collections import Counter
from typing import Any

from osgeo import ogr

ogr.DontUseExceptions()

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from themes import DARK_PALETTE, LIGHT_PALETTE

COUNTRIES_PATH = ROOT / "out" / "countries_gallpeters.geojson"
PALETTE: tuple[str, ...] = LIGHT_PALETTE

HARD_TOL_M = 1000.0            # 1 km: land borders, river borders, enclaves, slivers
CLOSE_MARITIME_TOL_M = 250_000.0  # 250 km: close maritime/strait neighbors (reported)
SOFT_TOL_M = 1_600_000.0       # 1600 km: regional sea/maritime proximity repulsion
SOFT_SIMPLIFY_TOL_M = 5000.0   # 5 km topology-preserving proxy for fast soft distances
K_NEAREST_NEIGHBORS = 6        # Ensure isolated islands repel their K closest neighbors
LOCAL_SEARCH_PASSES = 10


def bbox_within(env_a: tuple[float, float, float, float],
                env_b: tuple[float, float, float, float],
                tol: float) -> bool:
    return not (
        env_a[1] + tol < env_b[0]
        or env_b[1] + tol < env_a[0]
        or env_a[3] + tol < env_b[2]
        or env_b[3] + tol < env_a[2]
    )


def _soft_weight(dist_m: float) -> float:
    return 1000.0 / (max(0.0, dist_m) / 1000.0 + 50.0)


def _bbox_lower_bound(
    env_a: tuple[float, float, float, float],
    env_b: tuple[float, float, float, float],
) -> float:
    dx = max(0.0, env_a[0] - env_b[1], env_b[0] - env_a[1])
    dy = max(0.0, env_a[2] - env_b[3], env_b[2] - env_a[3])
    return math.hypot(dx, dy)


def _ensure_k_nearest(
    soft_geoms: list[ogr.Geometry | None],
    hard_adj: dict[int, set[int]],
    soft_weights: dict[int, dict[int, float]],
    nearest_lists: dict[int, list[tuple[float, int]]],
) -> None:
    for i, sgi in enumerate(soft_geoms):
        if sgi is None:
            continue
        have = len(hard_adj[i]) + len(soft_weights[i])
        if have >= K_NEAREST_NEIGHBORS:
            continue
        exact: list[tuple[float, int]] = []
        for _, j in sorted(nearest_lists[i])[: K_NEAREST_NEIGHBORS * 3]:
            if j in hard_adj[i] or j in soft_weights[i] or soft_geoms[j] is None:
                continue
            exact.append((float(sgi.Distance(soft_geoms[j])), j))
        exact.sort()
        for dist, j in exact[: K_NEAREST_NEIGHBORS - have]:
            w = _soft_weight(dist)
            soft_weights[i][j] = max(soft_weights[i].get(j, 0.0), w)
            soft_weights[j][i] = max(soft_weights[j].get(i, 0.0), w)


def compute_adjacency(
    geoms: list[ogr.Geometry | None],
    envelopes: list[tuple[float, float, float, float] | None],
) -> tuple[dict[int, set[int]], dict[int, dict[int, float]], dict[int, set[int]]]:
    n = len(geoms)
    hard_adj: dict[int, set[int]] = {i: set() for i in range(n)}
    soft_weights: dict[int, dict[int, float]] = {i: {} for i in range(n)}
    close_adj: dict[int, set[int]] = {i: set() for i in range(n)}
    nearest_lists: dict[int, list[tuple[float, int]]] = {i: [] for i in range(n)}

    soft_geoms: list[ogr.Geometry | None] = []
    for g in geoms:
        if g is None:
            soft_geoms.append(None)
        else:
            sg = g.SimplifyPreserveTopology(SOFT_SIMPLIFY_TOL_M)
            soft_geoms.append(sg if (sg is not None and not sg.IsEmpty()) else g)

    for i in range(n):
        gi, sgi, env_i = geoms[i], soft_geoms[i], envelopes[i]
        if gi is None or sgi is None or env_i is None:
            continue
        for j in range(i + 1, n):
            gj, sgj, env_j = geoms[j], soft_geoms[j], envelopes[j]
            if gj is None or sgj is None or env_j is None:
                continue
            if bbox_within(env_i, env_j, HARD_TOL_M) and (
                gi.Intersects(gj) or gi.Distance(gj) <= HARD_TOL_M
            ):
                hard_adj[i].add(j)
                hard_adj[j].add(i)
                continue
            if bbox_within(env_i, env_j, SOFT_TOL_M):
                dist = float(sgi.Distance(sgj))
                nearest_lists[i].append((dist, j))
                nearest_lists[j].append((dist, i))
                if dist <= SOFT_TOL_M:
                    w = _soft_weight(dist)
                    soft_weights[i][j] = w
                    soft_weights[j][i] = w
                    if dist <= CLOSE_MARITIME_TOL_M:
                        close_adj[i].add(j)
                        close_adj[j].add(i)
            else:
                lb = _bbox_lower_bound(env_i, env_j)
                nearest_lists[i].append((lb, j))
                nearest_lists[j].append((lb, i))

    _ensure_k_nearest(soft_geoms, hard_adj, soft_weights, nearest_lists)
    return hard_adj, soft_weights, close_adj


def _polish_coloring(
    colors: list[int],
    hard_adj: dict[int, set[int]],
    soft_weights: dict[int, dict[int, float]],
    areas: list[float],
    names: list[str],
    num_colors: int,
) -> None:
    """Deterministic greedy coordinate descent to minimize weighted maritime collisions."""
    order = sorted(range(len(colors)), key=lambda idx: (-areas[idx], names[idx], idx))
    for _ in range(LOCAL_SEARCH_PASSES):
        improved = False
        for u in order:
            forbidden_hard = {colors[v] for v in hard_adj[u]}
            cur_c = colors[u]
            cur_pen = round(sum(w for v, w in soft_weights[u].items() if colors[v] == cur_c), 6)
            best_c = cur_c
            best_pen = cur_pen
            for c in range(num_colors):
                if c in forbidden_hard or c == cur_c:
                    continue
                pen = round(sum(w for v, w in soft_weights[u].items() if colors[v] == c), 6)
                if pen + 1e-6 < best_pen:
                    best_pen = pen
                    best_c = c
            if best_c != cur_c:
                colors[u] = best_c
                improved = True
        if not improved:
            break


def dsatur_color(
    n: int,
    hard_adj: dict[int, set[int]],
    soft_weights: dict[int, dict[int, float]],
    areas: list[float],
    names: list[str],
    num_colors: int,
) -> list[int]:
    """Deterministic DSATUR coloring with distance-weighted maritime repulsion."""
    colors: list[int] = [-1] * n
    color_counts: list[int] = [0] * num_colors
    color_areas: list[float] = [0.0] * num_colors
    uncolored: set[int] = set(range(n))

    while uncolored:
        # Pick uncolored vertex with highest hard saturation, breaking ties by
        # hard degree, distinct soft-neighbor colors, largest area, name, then index.
        best_u = max(
            uncolored,
            key=lambda u: (
                len({colors[v] for v in hard_adj[u] if colors[v] != -1}),
                len(hard_adj[u]),
                len({colors[v] for v in soft_weights[u] if colors[v] != -1}),
                round(areas[u], 1),
                names[u],
                -u,
            ),
        )

        forbidden_hard = {colors[v] for v in hard_adj[best_u] if colors[v] != -1}
        candidates = [c for c in range(num_colors) if c not in forbidden_hard]
        if not candidates:
            raise RuntimeError(
                f"Cannot color vertex {best_u} ({names[best_u]}) with {num_colors} colors; "
                f"hard neighbors already use {sorted(forbidden_hard)}"
            )

        # Prefer lowest weighted proximity conflict, then least used by count & area.
        chosen = min(
            candidates,
            key=lambda c: (
                round(sum(w for v, w in soft_weights[best_u].items() if colors[v] == c), 6),
                color_counts[c],
                round(color_areas[c] / 1e12, 3),
                c,
            ),
        )
        colors[best_u] = chosen
        color_counts[chosen] += 1
        color_areas[chosen] += areas[best_u]
        uncolored.remove(best_u)

    _polish_coloring(colors, hard_adj, soft_weights, areas, names, num_colors)
    return colors


def verify_coloring(
    colors: list[int],
    hard_adj: dict[int, set[int]],
    close_adj: dict[int, set[int]],
    names: list[str],
) -> tuple[list[tuple[str, str, int]], list[tuple[str, str, int]]]:
    hard_conflicts: list[tuple[str, str, int]] = []
    close_conflicts: list[tuple[str, str, int]] = []
    for u, nbrs in hard_adj.items():
        for v in nbrs:
            if v > u and colors[u] == colors[v]:
                hard_conflicts.append((names[u], names[v], colors[u]))
    for u, nbrs in close_adj.items():
        for v in nbrs:
            if v > u and colors[u] == colors[v]:
                close_conflicts.append((names[u], names[v], colors[u]))
    return hard_conflicts, close_conflicts


def main() -> None:
    if not COUNTRIES_PATH.is_file():
        sys.stderr.write(f"ERROR: missing {COUNTRIES_PATH}\n")
        sys.exit(1)

    fc: dict[str, Any] = json.loads(COUNTRIES_PATH.read_text(encoding="utf-8"))
    features: list[dict[str, Any]] = fc.get("features") or []
    if not features:
        sys.stderr.write(f"ERROR: {COUNTRIES_PATH} contains no features\n")
        sys.exit(1)

    geoms: list[ogr.Geometry | None] = []
    envelopes: list[tuple[float, float, float, float] | None] = []
    areas: list[float] = []
    names: list[str] = []

    for idx, feat in enumerate(features):
        props = feat.get("properties") or {}
        name = str(props.get("NAME") or props.get("ADMIN") or f"feature_{idx}")
        names.append(name)
        geom_dict = feat.get("geometry")
        if geom_dict is None:
            geoms.append(None)
            envelopes.append(None)
            areas.append(0.0)
            continue
        geom = ogr.CreateGeometryFromJson(json.dumps(geom_dict))
        if geom is None:
            geoms.append(None)
            envelopes.append(None)
            areas.append(0.0)
            continue
        geoms.append(geom)
        envelopes.append(geom.GetEnvelope())
        areas.append(float(geom.GetArea()))

    hard_adj, soft_weights, close_adj = compute_adjacency(geoms, envelopes)
    colors = dsatur_color(
        n=len(features),
        hard_adj=hard_adj,
        soft_weights=soft_weights,
        areas=areas,
        names=names,
        num_colors=len(PALETTE),
    )

    hard_conflicts, close_conflicts = verify_coloring(colors, hard_adj, close_adj, names)
    if hard_conflicts:
        sys.stderr.write(f"ERROR: {len(hard_conflicts)} hard neighbor color conflicts: {hard_conflicts[:10]}\n")
        sys.exit(1)

    for feat, cid in zip(features, colors):
        props = feat.setdefault("properties", {})
        props["MAP_COLOR_ID"] = int(cid)
        props["MAP_COLOR_HEX"] = PALETTE[cid]
        props["MAP_COLOR_HEX_DARK"] = DARK_PALETTE[cid]

    tmp_path = COUNTRIES_PATH.with_suffix(".geojson.tmp")
    tmp_path.write_text(
        json.dumps(fc, separators=(",", ":"), sort_keys=True),
        encoding="utf-8",
    )
    tmp_path.replace(COUNTRIES_PATH)

    counts = Counter(colors)
    hard_edges = sum(len(v) for v in hard_adj.values()) // 2
    soft_edges = sum(len(v) for v in soft_weights.values()) // 2
    print(
        f"COLOR countries: features={len(features)} hard_edges={hard_edges} "
        f"soft_edges={soft_edges} hard_conflicts=0 close_maritime_conflicts={len(close_conflicts)} "
        f"palette_counts={dict(sorted(counts.items()))}"
    )


if __name__ == "__main__":
    main()
