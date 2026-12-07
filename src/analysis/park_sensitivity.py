#!/usr/bin/env python3
"""Park sensitivity runs (refresh S7f, decision 16).

Two comparison variants run next to the v2 headline, which stays conserved
lands (CL) only on the min100 network:

* ``v2-padus``: CL plus PAD-US 4.1 Fee polygons (pinned ``padus41_maine_fee``)
  with ``Pub_Access = OA``;
* ``v2-padus-osm``: the above plus OSM park polygons from the pinned Geofabrik
  extract (``leisure=park``, ``recreation_ground``, ``common``, ``dog_park``;
  ``access=private``/``no`` excluded), read with S7e's extraction code
  (:func:`analysis.park_sources.load_osm`).

The added polygons join the ``allowed`` access group, so they count in all
three public-access variants (``all_land``, ``excl_no_access``,
``allowed_only``). TPL ParkServe is not used anywhere (its licence forbids
redistribution).

**Overlaps.** Each source is deduplicated against what is already there, in
order CL -> PAD-US -> OSM (:func:`dedupe_additions`):

* a polygon is *added* when more than half of its area lies outside the union
  of the base layer (all CL polygons, of every access class; for OSM, CL plus
  every PAD-US OA polygon) and of the polygons of the same source already
  added (S7e's 50% rule, made sequential so duplicates within a source drop);
* its ``AC_*`` weight is only that outside area (acres), so no acre is counted
  twice; CL parcels keep their ``CALC_AC`` as in v2;
* it is snapped like a CL parcel: the centroid of the whole polygon to the
  nearest node of a component of at least 100 nodes.

**Walk times.** Same graph, block nodes, 4.5 km/h and 60-minute cutoff as v2.
One multi-source Dijkstra from the added destinations gives ``add`` minutes;
the ``allowed`` group becomes ``fmin(allowed_v2, add)`` and every variant is
re-derived as the ``fmin`` over its groups. Adding sources can only shorten a
walk, so every block's minutes must be ``<=`` its v2 minutes (asserted). The
merged ``allowed`` column is cross-checked against one Dijkstra from CL
``allowed`` parcels and the added destinations together. ``AC_t`` is v2's plus
the added acres reachable within ``t`` (asserted ``>=`` v2's, and ``AC_t > 0``
exactly when the nearest destination is within ``t``).

Run isolated, one stage at a time::

    uv run python -I src/analysis/park_sensitivity.py destinations
    uv run python -I src/analysis/park_sensitivity.py times
    uv run python -I src/analysis/park_sensitivity.py results
    uv run python -I src/analysis/park_sensitivity.py delta
    uv run python -I src/analysis/park_sensitivity.py figures
    uv run python -I src/analysis/park_sensitivity.py permanence   # S8

``permanence`` (S8, decision 17) splits residents at 10 and 60 minutes into
*permanent* access (conserved land within t, the v2 headline), *park only*
(within t only through a PAD-US OA or OSM park that is not conserved land, from
v2-padus-osm) and *none*, flagged vs other, per equity layer, statewide and
for :data:`TOWNS`. It writes ``results/v2/permanence.csv`` and checks the
statewide rows against the v2 and v2-padus-osm grids
(``results/S8/permanence_check.json``).

Outputs: ``data/park_sources/s7f/`` and ``data/walk_times/2026-12-06-padus{,-osm}/``
(gitignored); ``results/v2-padus/``, ``results/v2-padus-osm/`` and
``results/S7f/`` (committed).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from config.defaults import DEFAULT_TRAVEL_SPEED, DEFAULT_TRIP_TIMES  # noqa: E402

logger = logging.getLogger("park_sensitivity")

RUN_DATE = "2026-12-06"
CRS = "EPSG:26919"
M2_PER_ACRE = 4046.8564224
OUTSIDE_SHARE = 0.5  # added when more than half of the polygon is new (S7e's rule)
CUTOFF_MIN = 60.0
MIN_COMPONENT_NODES = 100
TOWNS = ("South Portland", "Portland", "Lewiston", "Auburn", "Bangor")
STATEWIDE = "Maine"
REPORT_MINUTES = (10, 60)
TOTAL_POPULATION = 1_362_359

PADUS_OPEN = "OA"
OSM_PARK_KINDS = ("park", "recreation_ground", "common", "dog_park")
ADD_GROUP = "allowed"  # the access group the added destinations join
ADD_COL = "add"  # their own minutes column in the walk-time parquet

DEST_DIR = REPO / "data" / "park_sources" / "s7f"
DESTINATIONS = DEST_DIR / "destinations.parquet"
V2_DIR = REPO / "data" / "walk_times" / f"{RUN_DATE}-min{MIN_COMPONENT_NODES}"
GRAPH_PATH = REPO / "data" / "graphs" / f"{RUN_DATE}-allcomponents" / "maine_walk.graphml"
RESULTS = REPO / "results" / "S7f"
FIG_DIR = RESULTS / "figures"

# Variant -> (sources added, output dir, results version, remerge_v2 graph key)
RUNS = {
    "padus": (
        ("padus",),
        REPO / "data" / "walk_times" / f"{RUN_DATE}-padus",
        "v2-padus",
        "min100_padus",
    ),
    "padus-osm": (
        ("padus", "osm"),
        REPO / "data" / "walk_times" / f"{RUN_DATE}-padus-osm",
        "v2-padus-osm",
        "min100_padus_osm",
    ),
}
VERSIONS = ("v2", "v2-padus", "v2-padus-osm")
VERSION_GRAPH = {"v2": "min100", "v2-padus": "min100_padus", "v2-padus-osm": "min100_padus_osm"}


# ------------------------------------------------------------------ helpers


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def rel(path: Path) -> str:
    return str(Path(path).resolve().relative_to(REPO))


def write_json(obj: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, default=_json_default) + "\n")
    logger.info("wrote %s", rel(path))
    return path


def _json_default(o):
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, Path):
        return str(o)
    raise TypeError(type(o))


def read_json(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def record_runtime(stage: str, seconds: float, **extra) -> None:
    path = RESULTS / "runtime.json"
    data = read_json(path)
    data.setdefault("stages", {})[stage] = {"wall_s": round(seconds, 1), **extra}
    data["total_wall_s"] = round(sum(s["wall_s"] for s in data["stages"].values()), 1)
    write_json(data, path)


# ------------------------------------------------------------ destinations


def padus_open(padus: gpd.GeoDataFrame, raw_col: str = "access_raw") -> gpd.GeoDataFrame:
    """PAD-US rows whose ``Pub_Access`` is exactly ``OA`` (open access)."""
    return padus[padus[raw_col].astype("string").str.strip().eq(PADUS_OPEN).fillna(False)]


def osm_parks(osm: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """OSM park polygons (:data:`OSM_PARK_KINDS`) not tagged ``access=private``/``no``.

    ``osm["access"]`` is :func:`analysis.park_sources.osm_access` output:
    ``none`` for private/no, ``allowed`` otherwise.
    """
    keep = osm["kind"].isin(OSM_PARK_KINDS) & osm["access"].eq("allowed")
    return osm[keep]


def dedupe_additions(
    geoms: Sequence, base: Sequence, share: float = OUTSIDE_SHARE
) -> tuple[np.ndarray, np.ndarray]:
    """Which candidate polygons add new land, and how much (in CRS units²).

    Candidates are taken in the given order. Candidate ``i`` is kept when the
    part of it outside the union of ``base`` and of the candidates kept before
    it is more than ``share`` of its area; its added area is that outside
    part. So two copies of the same polygon add it once, and no area is
    counted twice across the base and the kept candidates.

    Returns:
        ``(keep, added_area)``: a bool array and a float array (0 where dropped).
    """
    geoms = np.asarray(list(geoms), dtype=object)
    base = np.asarray(list(base), dtype=object)
    keep = np.zeros(len(geoms), dtype=bool)
    added = np.zeros(len(geoms))
    base_tree = shapely.STRtree(base) if len(base) else None
    kept: list = []
    for i, g in enumerate(geoms):
        if g is None or g.is_empty or g.area <= 0:
            continue
        cover = []
        if base_tree is not None:
            cover += list(base[base_tree.query(g, predicate="intersects")])
        if kept:
            kg = np.asarray(kept, dtype=object)
            cover += list(kg[shapely.intersects(kg, g)])
        outside = shapely.difference(g, shapely.union_all(cover)) if cover else g
        if outside.area > share * g.area:
            keep[i] = True
            added[i] = outside.area
            kept.append(g)
    return keep, added


def load_padus_fee() -> gpd.GeoDataFrame:
    """The pinned PAD-US 4.1 Fee rows (Maine), keyed by ``OBJECTID``, in :data:`CRS`."""
    from analysis import park_sources as ps

    d = gpd.read_parquet(ps.input_path(ps.PADUS_INPUT)).to_crs(CRS)
    out = gpd.GeoDataFrame(
        {
            "key": "padus:" + d["OBJECTID"].astype(str),
            "name": d["Unit_Nm"],
            "category": d["Category"],
            "designation": d["Des_Tp"],
            "access": [ps.padus_access(v) or "unknown" for v in d["Pub_Access"]],
            "access_raw": d["Pub_Access"],
        },
        geometry=ps.polygonal(d.geometry),
        crs=CRS,
    )
    return out[~out.geometry.is_empty].reset_index(drop=True)


def build_destinations(cl, padus_oa, parks, towns) -> gpd.GeoDataFrame:
    """Added destinations from PAD-US OA then OSM parks, deduplicated against CL.

    Candidates are ordered by area (largest first) then key, so the result
    does not depend on the input row order.
    """
    out = []
    base = list(cl.geometry.to_numpy())
    for source, cand, key_col in (("padus", padus_oa, "key"), ("osm", parks, "key")):
        cand = cand.assign(_area=cand.geometry.area).sort_values(
            ["_area", key_col], ascending=[False, True], kind="mergesort"
        )
        keep, added = dedupe_additions(cand.geometry.to_numpy(), base)
        c = cand.assign(
            source=source,
            added=keep,
            acres_polygon=cand["_area"] / M2_PER_ACRE,
            acres_added=added / M2_PER_ACRE,
        ).drop(columns="_area")
        out.append(c)
        # OSM is deduplicated against CL and every PAD-US OA polygon
        base += list(cand.geometry.to_numpy())
    d = gpd.GeoDataFrame(pd.concat(out, ignore_index=True), geometry="geometry", crs=CRS)
    from analysis.park_sources import assign_town

    d["town"] = assign_town(d, towns)
    cent = d.geometry.centroid
    d["x"], d["y"] = cent.x, cent.y
    return d


def summarize_destinations(d: pd.DataFrame, areas: Sequence[str]) -> pd.DataFrame:
    rows = []
    for area in areas:
        a = d if area == STATEWIDE else d[d["town"] == area]
        for source in ("padus", "osm"):
            s = a[a["source"] == source]
            k = s[s["added"]]
            rows.append(
                {
                    "area": area,
                    "source": source,
                    "candidates": len(s),
                    "candidate_acres": round(float(s["acres_polygon"].sum()), 1),
                    "added": len(k),
                    "dropped_mostly_covered": len(s) - len(k),
                    "acres_added": round(float(k["acres_added"].sum()), 1),
                    "acres_added_polygons_whole": round(float(k["acres_polygon"].sum()), 1),
                }
            )
    return pd.DataFrame(rows)


def stage_destinations(args: argparse.Namespace) -> None:
    from analysis import park_sources as ps

    t0 = time.perf_counter()
    towns = ps.load_towns()
    named = towns[towns["NAME"].isin(TOWNS)]
    if sorted(named["NAME"]) != sorted(TOWNS):
        raise SystemExit(f"town names must match one county subdivision each: {named['NAME']}")
    cl = ps.load_conserved()
    padus = load_padus_fee()
    oa = padus_open(padus)
    osm = ps.load_osm(refresh=args.refresh_osm)
    osm = osm[ps.assign_town(osm, towns).notna()].copy()  # inside Maine
    parks = osm_parks(osm).rename(columns={"osm_key": "key"})
    parks["key"] = "osm:" + parks["key"]
    logger.info("CL %d, PAD-US OA %d, OSM parks %d", len(cl), len(oa), len(parks))
    d = build_destinations(cl, oa, parks, named)
    cols = [
        "key",
        "source",
        "name",
        "kind",
        "category",
        "designation",
        "access",
        "access_raw",
        "added",
        "acres_polygon",
        "acres_added",
        "town",
        "x",
        "y",
        "geometry",
    ]
    d = d[[c for c in cols if c in d.columns]]
    DEST_DIR.mkdir(parents=True, exist_ok=True)
    d.to_parquet(DESTINATIONS, index=False)
    summary = summarize_destinations(d, [*TOWNS, STATEWIDE])
    RESULTS.mkdir(parents=True, exist_ok=True)
    summary.to_csv(RESULTS / "destinations.csv", index=False, lineterminator="\n")
    osm_pbf = ps.osm_extract()
    facts = {
        "rule": (
            "a polygon is added when more than half of its area lies outside the union of "
            "the base (CL of every access class; for OSM, CL plus every PAD-US OA polygon) and "
            "of the same source's polygons already added (largest first); AC weight = that "
            "outside area; snapped by the centroid of the whole polygon"
        ),
        "cl_polygons": len(cl),
        "padus_rows": len(padus),
        "padus_open_access": len(oa),
        "padus_open_access_category": oa["category"].value_counts().to_dict(),
        "osm_polygons_in_maine": len(osm),
        "osm_park_kinds": osm[osm["kind"].isin(OSM_PARK_KINDS)]["kind"].value_counts().to_dict(),
        "osm_parks_excluded_private_or_no": int(
            (osm["kind"].isin(OSM_PARK_KINDS) & osm["access"].eq("none")).sum()
        ),
        "osm_parks_used": len(parks),
        "added": d[d["added"]].groupby("source").size().to_dict(),
        "acres_added": d[d["added"]].groupby("source")["acres_added"].sum().round(1).to_dict(),
        "outputs": {
            rel(DESTINATIONS): sha256(DESTINATIONS),
            rel(osm_pbf): sha256(osm_pbf),
        },
    }
    write_json(facts, RESULTS / "destinations.json")
    record_runtime("destinations", time.perf_counter() - t0)
    print(summary.to_string(index=False))
    print(json.dumps({k: v for k, v in facts.items() if k != "rule"}, indent=2, default=str))


# ------------------------------------------------------------------ walk times


def merge_allowed(v2_times: pd.DataFrame, add_minutes, defs: pd.DataFrame) -> pd.DataFrame:
    """v2's walk-time table with the added destinations folded into ``allowed``.

    ``add_minutes`` are minutes to the nearest added destination (NaN beyond
    the cutoff). ``allowed`` becomes ``fmin(allowed, add)``; every variant and
    its ``_bin`` column are recomputed from the groups in ``defs``.
    """
    from merging.pub_access import VARIANTS
    from walk_times.access_groups import trip_time_bin, variant_groups, variant_min

    out = v2_times.copy()
    add = np.asarray(add_minutes, dtype=float)
    out[ADD_COL] = add
    out[ADD_GROUP] = np.fmin(out[ADD_GROUP].to_numpy(dtype=float), add)
    for v in VARIANTS:
        groups = variant_groups(defs, v)
        if ADD_GROUP not in groups:
            raise ValueError(f"variant {v} does not include the {ADD_GROUP!r} group")
        out[v] = variant_min(out, groups)
        out[f"{v}_bin"] = trip_time_bin(out[v], DEFAULT_TRIP_TIMES)
    return out


def not_slower(old, new) -> dict:
    """Check ``new <= old`` block by block (NaN = not reachable within the cutoff).

    Returns counts; ``ok`` is False if any block got slower or lost access.
    """
    o = np.asarray(old, dtype=float)
    n = np.asarray(new, dtype=float)
    lost = ~np.isnan(o) & np.isnan(n)
    slower = ~np.isnan(o) & ~np.isnan(n) & (n > o + 1e-9)
    faster = (~np.isnan(n) & np.isnan(o)) | (~np.isnan(o) & ~np.isnan(n) & (n < o - 1e-9))
    return {
        "blocks": int(len(o)),
        "slower": int(slower.sum()),
        "lost_access": int(lost.sum()),
        "faster_or_gained": int(faster.sum()),
        "ok": bool(not slower.any() and not lost.any()),
    }


def load_defs(path: Path) -> pd.DataFrame:
    from merging.pub_access import VARIANTS

    defs = pd.read_csv(path, keep_default_na=False, na_values=[])
    for v in VARIANTS:
        defs[v] = defs[v].astype(str).str.lower().eq("true")
    return defs


def stage_times(args: argparse.Namespace) -> None:
    import osmnx as ox

    from merging.pub_access import VARIANTS
    from walk_times.access_groups import assign_groups
    from walk_times.acres import reachable_acres
    from walk_times.multisource import ReverseTimeGraph
    from walk_times.rebuild import node_components
    from walk_times.snapping import SNAP_CRS, snap_targets, snap_to_nodes

    t0 = time.perf_counter()
    steps: dict[str, float] = {}

    def lap(name: str, t: float) -> None:
        steps[name] = round(time.perf_counter() - t, 1)
        logger.info("%s: %.1f s", name, steps[name])

    t = time.perf_counter()
    G = ox.load_graphml(GRAPH_PATH)
    nodes = ox.graph_to_gdfs(G, edges=False)[["geometry"]].to_crs(SNAP_CRS)
    comp = pd.Series(node_components(G))
    targets = snap_targets(nodes, comp, MIN_COMPONENT_NODES)
    rg = ReverseTimeGraph(G, DEFAULT_TRAVEL_SPEED)
    del G
    lap("load graph, components, reverse graph", t)

    dest = gpd.read_parquet(DESTINATIONS)
    dest = dest[dest["added"]].reset_index(drop=True)
    pts = gpd.GeoSeries(gpd.points_from_xy(dest["x"], dest["y"]), crs=CRS).to_crs(SNAP_CRS)
    snap = snap_to_nodes(pts, targets)
    dest["node"] = snap["node"].to_numpy()
    dest["snap_m"] = snap["snap_m"].to_numpy()
    dest["component"] = dest["node"].map(comp).astype("int64")

    v2_times = pd.read_parquet(V2_DIR / "block_walk_times.parquet")
    v2_acres = pd.read_parquet(V2_DIR / "block_acres.parquet")
    blocks = pd.read_parquet(V2_DIR / "block_nodes.parquet")
    parcels = pd.read_parquet(V2_DIR / "parcel_nodes.parquet")
    defs = load_defs(V2_DIR / "group_definitions.csv")
    parcels["group"] = assign_groups(parcels["PUB_ACCESS"], defs)
    if not (
        v2_times["GEOID20"].equals(blocks["GEOID20"])
        and v2_times["block_node"].equals(blocks["block_node"])
        and v2_acres["GEOID20"].equals(blocks["GEOID20"])
    ):
        raise SystemExit("v2 walk times, acres and block nodes are not aligned")
    block_pos = blocks["block_node"].map(rg.index).to_numpy()
    pop = blocks["POP20"].to_numpy(dtype=float)
    allowed_nodes = parcels.loc[
        (parcels["group"] == ADD_GROUP) & parcels["land_node"].notna(), "land_node"
    ].astype("int64")
    block_targets = np.unique(blocks["block_node"].to_numpy(dtype=np.int64))

    summary: dict = {
        "graph_path": rel(GRAPH_PATH),
        "graph_sha256": sha256(GRAPH_PATH),
        "nodes_from": rel(V2_DIR),
        "min_component_nodes": MIN_COMPONENT_NODES,
        "snap_target_nodes": int(len(targets)),
        "travel_speed_kmh": DEFAULT_TRAVEL_SPEED,
        "cutoff_min": CUTOFF_MIN,
        "trip_times": DEFAULT_TRIP_TIMES,
        "v2_inputs": {
            rel(V2_DIR / f): sha256(V2_DIR / f)
            for f in (
                "block_walk_times.parquet",
                "block_acres.parquet",
                "block_nodes.parquet",
                "parcel_nodes.parquet",
                "group_definitions.csv",
            )
        },
        "destinations": {rel(DESTINATIONS): sha256(DESTINATIONS)},
        "runs": {},
    }

    for run, (sources, out_dir, version, _graph) in RUNS.items():
        d = dest[dest["source"].isin(sources)]
        t = time.perf_counter()
        node_min = rg.nearest_source_minutes(d["node"].astype("int64"), CUTOFF_MIN)
        add_min = node_min[block_pos]
        out = merge_allowed(v2_times, add_min, defs)
        lap(f"{run}: dijkstra from added destinations", t)
        # cross-check: one Dijkstra from CL allowed parcels and the additions together
        t = time.perf_counter()
        both = rg.nearest_source_minutes(
            pd.concat([allowed_nodes, d["node"].astype("int64")]), CUTOFF_MIN
        )[block_pos]
        same = np.allclose(both, out[ADD_GROUP], equal_nan=True, rtol=0, atol=1e-9)
        lap(f"{run}: cross-check dijkstra", t)
        if not same:
            raise SystemExit(f"{run}: merged allowed minutes differ from a joint Dijkstra")
        checks = {v: not_slower(v2_times[v], out[v]) for v in (*VARIANTS, ADD_GROUP)}
        if not all(c["ok"] for c in checks.values()):
            raise SystemExit(f"GATE FAILED {run}: a block got slower than v2: {checks}")

        # acres: v2's plus the added acres reachable within t
        t = time.perf_counter()
        w = pd.DataFrame({ADD_COL: d["acres_added"].to_numpy()}, index=d.index)
        per_t = reachable_acres(
            rg, d["node"].astype("int64"), w, block_targets, DEFAULT_TRIP_TIMES, chunk=args.chunk
        )
        acres = pd.DataFrame({"GEOID20": blocks["GEOID20"], "block_node": blocks["block_node"]})
        agree = {}
        for v in VARIANTS:
            for tt in DEFAULT_TRIP_TIMES:
                c = f"AC_{tt}_{v}"
                add_ac = blocks["block_node"].map(per_t[tt][ADD_COL]).to_numpy()
                acres[c] = v2_acres[c].to_numpy() + add_ac
                if (acres[c].to_numpy() < v2_acres[c].to_numpy() - 1e-9).any():
                    raise SystemExit(f"GATE FAILED {run}: {c} below v2")
                a = acres[c].to_numpy() > 0
                b = out[v].to_numpy(dtype=float) <= tt
                agree[f"{v}_{tt}"] = int((a != b).sum())
        lap(f"{run}: reachable acres", t)
        if any(agree.values()):
            raise SystemExit(f"{run}: AC_t > 0 disagrees with minutes <= t: {agree}")

        out_dir.mkdir(parents=True, exist_ok=True)
        files = {
            "block_walk_times.parquet": out,
            "block_acres.parquet": acres,
            "destination_nodes.parquet": d.drop(columns="geometry"),
        }
        for name, df in files.items():
            pd.DataFrame(df).to_parquet(out_dir / name, index=False)
        (out_dir / "group_definitions.csv").write_bytes(
            (V2_DIR / "group_definitions.csv").read_bytes()
        )
        (out_dir / "README.txt").write_text(
            f"Refresh S7f {version}: v2 (min{MIN_COMPONENT_NODES}) walk times with the added "
            f"destinations of {'+'.join(sources)} (data/park_sources/s7f/destinations.parquet, "
            f"added == True) in the '{ADD_GROUP}' group. Column '{ADD_COL}' = minutes to the "
            "nearest added destination. group_definitions.csv is v2's (CL PUB_ACCESS groups).\n"
        )

        def shares(col: str, frame: pd.DataFrame = out) -> dict:
            tt = frame[col].to_numpy(dtype=float)
            return {
                f"pop_share_{m}min": round(float(pop[tt <= m].sum() / pop.sum()), 4)
                for m in (10, 60)
            }

        summary["runs"][run] = {
            "version": version,
            "sources": list(sources),
            "destinations": int(len(d)),
            "destination_source_nodes": int(d["node"].nunique()),
            "destination_acres_added": round(float(d["acres_added"].sum()), 1),
            "destinations_off_largest_component": int((d["component"] != 0).sum()),
            "destination_snap_m": {
                "median": float(d["snap_m"].median()),
                "p90": float(d["snap_m"].quantile(0.9)),
                "max": float(d["snap_m"].max()),
            },
            "joint_dijkstra_matches_fmin": bool(same),
            "not_slower_than_v2": checks,
            "acres_agree_with_minutes": True,
            "shares": {v: {"v2": shares(v, v2_times), version: shares(v)} for v in VARIANTS}
            | {"added_destinations_only": shares(ADD_COL)},
            "outputs": {
                rel(out_dir / n): sha256(out_dir / n)
                for n in [*files, "group_definitions.csv", "README.txt"]
            },
        }
    write_json(summary, RESULTS / "walk_times.json")
    record_runtime("times", time.perf_counter() - t0, steps_s=steps)
    print(json.dumps({k: v["shares"] for k, v in summary["runs"].items()}, indent=2))


# ------------------------------------------------------------------ results


def load_ej_all() -> pd.DataFrame:
    import remerge_v2 as rm

    ej = rm.load_ejblocks()
    for _run, (_s, _d, _v, graph) in RUNS.items():
        ej = rm.attach_walk(ej, graph)
    return ej


def check_v2(ej: pd.DataFrame) -> dict:
    """Rebuild v2's records through the (refactored) code; must equal the committed files.

    ``generated`` is a date stamp, so the committed value is carried over
    before comparing the serialized bytes.
    """
    import remerge_v2 as rm

    out = {}
    path = REPO / "results" / "v2" / "results.json"
    old = json.loads(path.read_text())
    rec = rm.headline_record(ej)
    rec["generated"] = old["generated"]
    out["results.json"] = json.dumps(rec, indent=2) + "\n" == path.read_text()
    gpath = REPO / "results" / "v2" / "grid.json"
    gold = json.loads(gpath.read_text())
    grid, rows = rm.grid_record(ej, "min100", "v2", rm.V2_GRID_DESCRIPTION)
    grid["generated"] = gold["generated"]
    out["grid.json"] = json.dumps(grid, indent=2) + "\n" == gpath.read_text()
    buf = io.StringIO()
    import csv

    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    out["grid.csv"] = buf.getvalue() == (REPO / "results" / "v2" / "grid.csv").read_text()
    out["sha256"] = {
        f"results/v2/{n}": sha256(REPO / "results" / "v2" / n)
        for n in ("results.json", "grid.json", "grid.csv")
    }
    return out


def stage_results(_args: argparse.Namespace) -> None:
    import remerge_v2 as rm

    t0 = time.perf_counter()
    ej = load_ej_all()
    v2_check = check_v2(ej)
    if not all(v for k, v in v2_check.items() if k != "sha256"):
        raise SystemExit(f"GATE FAILED: v2 not reproduced: {v2_check}")
    written = []
    for run, (sources, _d, version, graph) in RUNS.items():
        what = "PAD-US 4.1 Fee polygons with Pub_Access = OA" + (
            " and OSM parks (leisure=park/recreation_ground/common/dog_park, not access=private/no)"
            if "osm" in sources
            else ""
        )
        desc = (
            f"Park sensitivity run (S7f, decision 16), not the headline: v2 with {what} added "
            "to the destinations as access group 'allowed' (in every public-access variant). "
            "CEJST 2.0 SN_C = 1 with largest_overlap, all_land, same walk graph and snapping "
            f"as v2 (components of at least {MIN_COMPONENT_NODES} nodes), total population."
        )
        rec = rm.headline_record(ej, graph, version, desc)
        written.append(rm.write_record(rec))
        gdesc = (
            f"{version} result grid (S7f park sensitivity run; v2 + {what} as 'allowed'): "
            "{CEJST 2.0; EJI 2024 RPL_EJI > 0.6666; EJI 2024 RPL_SER > 0.6666; EJI 2024 "
            "RPL_EJI >= 0.75} x {all_land, excl_no_access, allowed_only} x {all residents, "
            "under 18}, 2x2 at 10 and 60 minutes, MANOVA for all residents (secondary)."
        )
        written += rm.write_grid(ej, graph, version, gdesc)
        logger.info("%s done", run)
    write_json({"v2_reproduced": v2_check}, RESULTS / "v2_check.json")
    record_runtime("results", time.perf_counter() - t0)
    for p in written:
        print(rel(p), sha256(p))
    print(json.dumps(v2_check, indent=2))


# ------------------------------------------------------------------ delta


LAYER_NAMES = {
    "cejst2": "CEJST 2.0",
    "eji2024": "EJI > 0.6666",
    "eji2024_ser": "EJI SER > 0.6666",
    "eji2024_q75": "EJI >= 0.75",
}


def delta_table(grids: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Statewide rows: RR (CI) and access shares per version, layer, variant, minutes."""
    rows = []
    base = grids["v2"].set_index(["layer", "variant", "population", "minutes"])
    for version in VERSIONS:
        g = grids[version]
        for r in g.itertuples(index=False):
            b = base.loc[(r.layer, r.variant, r.population, r.minutes)]
            rows.append(
                {
                    "scope": "statewide",
                    "area": STATEWIDE,
                    "version": version,
                    "layer": r.layer,
                    "variant": r.variant,
                    "population": r.population,
                    "minutes": r.minutes,
                    "residents": r.population_total,
                    "flagged_residents": r.disadv_total,
                    "share_all": (r.disadv_access + r.other_access) / r.population_total,
                    "share_flagged": r.share_disadv,
                    "share_other": r.share_other,
                    "rr": r.rr,
                    "rr_lo": r.rr_lo,
                    "rr_hi": r.rr_hi,
                    "rr_minus_v2": r.rr - b.rr,
                    "share_flagged_minus_v2": r.share_disadv - b.share_disadv,
                    "share_other_minus_v2": r.share_other - b.share_other,
                }
            )
    return pd.DataFrame(rows)


def block_towns() -> pd.Series:
    """Town (county subdivision NAME, for :data:`TOWNS`) of each ejblocks block."""
    import remerge_v2 as rm
    from analysis import park_sources as ps

    towns = ps.load_towns()
    named = towns[towns["NAME"].isin(TOWNS)]
    b = gpd.read_parquet(rm.EJBLOCKS, columns=["GEOID20", "geometry"]).to_crs(CRS)
    return pd.Series(ps.assign_town(b, named).to_numpy(), index=b["GEOID20"].to_numpy())


def town_table(ej: pd.DataFrame, town: pd.Series) -> pd.DataFrame:
    """Descriptive access shares by town, per version (all_land, all residents)."""
    import remerge_v2 as rm

    t = town.reindex(ej["GEOID20"]).to_numpy()
    pop = ej["P1_001N"].to_numpy(dtype=float)
    rows = []
    for area in TOWNS:
        m = t == area
        for version in VERSIONS:
            minutes = ej[rm.min_col("all_land", VERSION_GRAPH[version])].to_numpy(dtype=float)
            for mins in REPORT_MINUTES:
                acc = minutes <= mins
                row = {
                    "scope": "town",
                    "area": area,
                    "version": version,
                    "layer": "all residents",
                    "variant": "all_land",
                    "population": "all",
                    "minutes": mins,
                    "residents": int(pop[m].sum()),
                    "share_all": float(pop[m & acc].sum() / pop[m].sum()),
                }
                for layer in rm.GRID_LAYERS:
                    f = ej[rm.disadv_col(layer)].to_numpy(dtype=bool)
                    fl, ot = m & f, m & ~f
                    row[f"flagged_{layer}"] = int(pop[fl].sum())
                    row[f"share_flagged_{layer}"] = (
                        float(pop[fl & acc].sum() / pop[fl].sum()) if pop[fl].sum() else np.nan
                    )
                    row[f"share_other_{layer}"] = (
                        float(pop[ot & acc].sum() / pop[ot].sum()) if pop[ot].sum() else np.nan
                    )
                rows.append(row)
    return pd.DataFrame(rows)


def density_tables(ej: pd.DataFrame) -> pd.DataFrame:
    """S7d block-density (and S7b tract-band) standardization per version (all_land)."""
    import remerge_v2 as rm
    from analysis import equity_comparison as ec

    base = ec.load_blocks()
    order = pd.Index(ej["GEOID20"].astype(str)).get_indexer(base["GEOID20"])
    if (order < 0).any():
        raise SystemExit("ejblocks and equity_comparison blocks differ")
    out = []
    for version in VERSIONS:
        g = VERSION_GRAPH[version]
        b = base.copy()
        walk = ej[rm.min_col("all_land", g)].astype(float).to_numpy()[order]
        b["walk_min"] = walk
        acc = ec.access_flags(pd.Series(walk))
        for c in acc.columns:
            b[c] = acc[c].to_numpy()
        b["acres_10"] = ej[rm.ac_col(10, "all_land", g)].astype(float).fillna(0).to_numpy()[order]
        tract_band = ec.band_standardized(ec.place_table(b))
        s, _ = ec.block_density_tables(b, tract_band)
        s.insert(0, "version", version)
        out.append(s)
    return pd.concat(out, ignore_index=True)


def stage_delta(_args: argparse.Namespace) -> None:
    t0 = time.perf_counter()
    grids = {v: pd.read_csv(REPO / "results" / v / "grid.csv") for v in VERSIONS}
    for v, g in grids.items():
        totals = g.groupby("population")["population_total"].unique()
        if list(totals["all"]) != [TOTAL_POPULATION]:
            raise SystemExit(f"GATE FAILED {v}: population totals {totals.to_dict()}")
    state = delta_table(grids)
    ej = load_ej_all()
    towns = town_table(ej, block_towns())
    delta = pd.concat([state, towns], ignore_index=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    delta.to_csv(RESULTS / "delta.csv", index=False, float_format="%.6g", lineterminator="\n")
    dens = density_tables(ej)
    dens.to_csv(
        RESULTS / "density_standardized.csv", index=False, float_format="%.6g", lineterminator="\n"
    )
    md = delta_markdown(state, towns, dens)
    (RESULTS / "delta_tables.md").write_text(md)
    record_runtime("delta", time.perf_counter() - t0)
    print(md)


def _pct(x: float) -> str:
    return "—" if pd.isna(x) else f"{100 * x:.1f}%"


def delta_markdown(state: pd.DataFrame, towns: pd.DataFrame, dens: pd.DataFrame) -> str:
    lines = [
        "### RR (95% CI), all residents, all_land",
        "",
        "| Layer | Walk | v2 | v2-padus | v2-padus-osm |",
        "| --- | --- | --- | --- | --- |",
    ]
    s = state[(state.population == "all") & (state.variant == "all_land")]
    for layer, name in LAYER_NAMES.items():
        for m in REPORT_MINUTES:
            cells = []
            for v in VERSIONS:
                r = s[(s.layer == layer) & (s.minutes == m) & (s.version == v)].iloc[0]
                cells.append(f"{r.rr:.3f} ({r.rr_lo:.3f}–{r.rr_hi:.3f})")
            lines.append(f"| {name} | {m} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "### Access shares, flagged / other residents, all_land",
        "",
        "| Layer | Walk | v2 | v2-padus | v2-padus-osm |",
        "| --- | --- | --- | --- | --- |",
    ]
    for layer, name in LAYER_NAMES.items():
        for m in REPORT_MINUTES:
            cells = []
            for v in VERSIONS:
                r = s[(s.layer == layer) & (s.minutes == m) & (s.version == v)].iloc[0]
                cells.append(f"{_pct(r.share_flagged)} / {_pct(r.share_other)}")
            lines.append(f"| {name} | {m} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "### RR by public-access variant (10 / 60 min), all residents",
        "",
        "| Layer | Variant | v2 | v2-padus | v2-padus-osm |",
        "| --- | --- | --- | --- | --- |",
    ]
    a = state[state.population == "all"]
    for layer, name in LAYER_NAMES.items():
        for var in ("all_land", "excl_no_access", "allowed_only"):
            cells = []
            for v in VERSIONS:
                r = a[(a.layer == layer) & (a.variant == var) & (a.version == v)].set_index(
                    "minutes"
                )
                cells.append(f"{r.rr[10]:.3f} / {r.rr[60]:.3f}")
            lines.append(f"| {name} | {var} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "### Towns: share of residents with access (all_land), descriptive",
        "",
        "| Town | Residents | Walk | v2 | v2-padus | v2-padus-osm | CEJST 2.0 flagged: v2 → padus-osm |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for town in TOWNS:
        for m in REPORT_MINUTES:
            t = towns[(towns.area == town) & (towns.minutes == m)].set_index("version")
            fl = int(t.loc["v2", "flagged_cejst2"])
            flag_txt = (
                f"{_pct(t.loc['v2', 'share_flagged_cejst2'])} → "
                f"{_pct(t.loc['v2-padus-osm', 'share_flagged_cejst2'])} ({fl:,})"
                if fl
                else "none flagged"
            )
            lines.append(
                f"| {town} | {int(t.loc['v2', 'residents']):,} | {m} | "
                + " | ".join(_pct(t.loc[v, "share_all"]) for v in VERSIONS)
                + f" | {flag_txt} |"
            )
    lines += [
        "",
        "### Density-standardized RR (all_land): crude / tract bands / block quintiles / block deciles",
        "",
        "| Layer | Walk | v2 | v2-padus | v2-padus-osm |",
        "| --- | --- | --- | --- | --- |",
    ]
    short = {"CEJST2": "CEJST 2.0", "EJI": "EJI > 0.6666", "SER": "EJI SER", "Q75": "EJI >= 0.75"}
    for layer, name in short.items():
        for m in REPORT_MINUTES:
            cells = []
            for v in VERSIONS:
                d = dens[(dens.version == v) & (dens.layer == layer)].set_index("quantiles")
                cells.append(
                    f"{d.loc[5, f'rr_crude_{m}']:.3f} / {d.loc[5, f'rr_tract_band_{m}']:.3f} / "
                    f"{d.loc[5, f'rr_block_standardized_{m}']:.3f} / "
                    f"{d.loc[10, f'rr_block_standardized_{m}']:.3f}"
                )
            lines.append(f"| {name} | {m} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ permanence

PERMANENCE_CSV = REPO / "results" / "v2" / "permanence.csv"
PERMANENCE_CHECK = REPO / "results" / "S8" / "permanence_check.json"
PERMANENCE_CATEGORIES = ("permanent", "park_only", "none")
PERMANENCE_VARIANT = "all_land"
PERMANENCE_PARKS_VERSION = "v2-padus-osm"


def permanence_codes(conserved_min, parks_min, minutes: float) -> np.ndarray:
    """Per block: 0 = conserved land within ``minutes`` (permanent access),
    1 = within ``minutes`` only through a non-conserved park (park only), 2 = neither.

    ``conserved_min`` is the v2 minimum walk to conserved land and ``parks_min``
    the v2-padus-osm minimum to conserved land or a park. Missing minutes mean
    nothing within 60 and never count as access. Raises if a block reaches
    conserved land within ``minutes`` but not the larger destination set, which
    would break the ``<=`` property the parks run guarantees.
    """
    cl = np.nan_to_num(np.asarray(conserved_min, dtype=float), nan=np.inf) <= minutes
    pk = np.nan_to_num(np.asarray(parks_min, dtype=float), nan=np.inf) <= minutes
    if (cl & ~pk).any():
        raise ValueError(f"{int((cl & ~pk).sum())} blocks lose access when parks are added")
    return np.where(cl, 0, np.where(pk, 1, 2)).astype(np.int8)


def _category_rr(a: float, n_other: float, c: float, n_flag: float) -> tuple[float, float, float]:
    """RR = P(category | other) / P(category | flagged), with a 95% log (Katz) interval.

    Same convention as the headline 2x2 (:func:`analysis.statistical.summarize_2x2`):
    for ``permanent`` it is the headline RR; RR < 1 means flagged residents are
    *more* likely than others to be in the category. NaN when a group or a cell is empty.
    """
    if min(a, c) <= 0 or min(n_other, n_flag) <= 0:
        return (np.nan, np.nan, np.nan)
    rr = (a / n_other) / (c / n_flag)
    se = np.sqrt(1 / a - 1 / n_other + 1 / c - 1 / n_flag)
    return (rr, rr * np.exp(-1.959963984540054 * se), rr * np.exp(1.959963984540054 * se))


def permanence_table(
    pop: np.ndarray,
    codes: dict[int, np.ndarray],
    flags: dict[str, np.ndarray],
    areas: dict[tuple[str, str], np.ndarray],
    population: str = "all",
) -> pd.DataFrame:
    """Residents by permanence category, flagged vs other, per area, layer and minutes.

    Args:
        pop: Block residents.
        codes: minutes -> :func:`permanence_codes` output.
        flags: layer -> per-block bool flag.
        areas: (scope, area name) -> per-block bool mask.
        population: label for the ``population`` column.
    """
    pop = np.asarray(pop, dtype=float)
    rows = []
    for (scope, area), mask in areas.items():
        for layer, flag in flags.items():
            fl, ot = mask & flag, mask & ~flag
            n_f, n_o, n_all = pop[fl].sum(), pop[ot].sum(), pop[mask].sum()
            for mins, code in codes.items():
                for k, cat in enumerate(PERMANENCE_CATEGORIES):
                    in_cat = code == k
                    c, a = pop[fl & in_cat].sum(), pop[ot & in_cat].sum()
                    rr, lo, hi = _category_rr(a, n_o, c, n_f)
                    rows.append(
                        {
                            "scope": scope,
                            "area": area,
                            "layer": layer,
                            "population": population,
                            "minutes": mins,
                            "category": cat,
                            "residents": n_all,
                            "residents_in_category": pop[mask & in_cat].sum(),
                            "share_all": pop[mask & in_cat].sum() / n_all if n_all else np.nan,
                            "flagged_residents": n_f,
                            "flagged_in_category": c,
                            "share_flagged": c / n_f if n_f else np.nan,
                            "other_residents": n_o,
                            "other_in_category": a,
                            "share_other": a / n_o if n_o else np.nan,
                            "rr_other_over_flagged": rr,
                            "rr_lo": lo,
                            "rr_hi": hi,
                        }
                    )
    out = pd.DataFrame(rows)
    # Residents are whole people; store them as integers so the CSV keeps every digit.
    for c in PERMANENCE_COUNTS:
        out[c] = out[c].round().astype("int64")
    return out


PERMANENCE_COUNTS = (
    "residents",
    "residents_in_category",
    "flagged_residents",
    "flagged_in_category",
    "other_residents",
    "other_in_category",
)


def permanence_check(table: pd.DataFrame, grids: dict[str, pd.DataFrame]) -> dict:
    """Statewide rows must agree with the committed grids.

    * ``permanent`` shares and RR equal the v2 grid (conserved land within t);
    * ``permanent + park_only`` shares equal the v2-padus-osm grid;
    * the three categories sum to every group's residents.
    """
    out: dict = {"checks": [], "passed": True}
    s = table[table.scope == "statewide"]
    for (layer, popn, mins), g in s.groupby(["layer", "population", "minutes"]):
        g = g.set_index("category")
        for version, cats in (
            ("v2", ["permanent"]),
            (PERMANENCE_PARKS_VERSION, ["permanent", "park_only"]),
        ):
            ref = grids[version]
            r = ref[
                (ref.layer == layer)
                & (ref.variant == PERMANENCE_VARIANT)
                & (ref.population == popn)
                & (ref.minutes == mins)
            ].iloc[0]
            sf = g.loc[cats, "share_flagged"].sum()
            so = g.loc[cats, "share_other"].sum()
            d = max(abs(sf - r.share_disadv), abs(so - r.share_other))
            ok = d < 1e-5  # grid.csv stores 6 significant digits
            if version == "v2":
                d_rr = abs(g.loc["permanent", "rr_other_over_flagged"] - r.rr)
                ok = ok and d_rr < 1e-4 * r.rr
            out["checks"].append(
                {
                    "layer": layer,
                    "population": popn,
                    "minutes": int(mins),
                    "against": version,
                    "max_share_diff": float(d),
                    "pass": bool(ok),
                }
            )
            out["passed"] &= bool(ok)
        tot_ok = (
            abs(g["flagged_in_category"].sum() - g["flagged_residents"].iloc[0]) < 1e-6
            and abs(g["other_in_category"].sum() - g["other_residents"].iloc[0]) < 1e-6
        )
        out["passed"] &= bool(tot_ok)
    return out


def stage_permanence(_args: argparse.Namespace) -> None:
    """``results/v2/permanence.csv``: permanent, park-only and no access (S8, decision 17)."""
    import remerge_v2 as rm

    t0 = time.perf_counter()
    ej = load_ej_all()
    v2_min = ej[rm.min_col(PERMANENCE_VARIANT, VERSION_GRAPH["v2"])].to_numpy(dtype=float)
    pk_min = ej[rm.min_col(PERMANENCE_VARIANT, VERSION_GRAPH[PERMANENCE_PARKS_VERSION])].to_numpy(
        dtype=float
    )
    codes = {m: permanence_codes(v2_min, pk_min, m) for m in REPORT_MINUTES}
    flags = {
        layer: ej[rm.disadv_col(layer)].fillna(False).to_numpy(dtype=bool)
        for layer in rm.GRID_LAYERS
    }
    town = block_towns().reindex(ej["GEOID20"]).to_numpy()
    areas = {("statewide", STATEWIDE): np.ones(len(ej), dtype=bool)}
    areas |= {("town", t): town == t for t in TOWNS}
    parts = [
        permanence_table(ej[col].to_numpy(dtype=float), codes, flags, areas, population=name)
        for name, col in rm.POPULATIONS.items()
    ]
    table = pd.concat(parts, ignore_index=True)
    grids = {
        v: pd.read_csv(REPO / "results" / v / "grid.csv") for v in ("v2", PERMANENCE_PARKS_VERSION)
    }
    check = permanence_check(table, grids)
    check["inputs"] = {
        f"results/{v}/grid.csv": sha256(REPO / "results" / v / "grid.csv") for v in grids
    } | {
        rel(rm.EJBLOCKS): sha256(rm.EJBLOCKS),
        rel(RUNS["padus-osm"][1] / "block_walk_times.parquet"): sha256(
            RUNS["padus-osm"][1] / "block_walk_times.parquet"
        ),
    }
    write_json(check, PERMANENCE_CHECK)
    if not check["passed"]:
        raise SystemExit(f"GATE FAILED: permanence does not reconcile, see {rel(PERMANENCE_CHECK)}")
    PERMANENCE_CSV.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(PERMANENCE_CSV, index=False, float_format="%.6g", lineterminator="\n")
    logger.info("permanence: %.1f s", time.perf_counter() - t0)
    print(rel(PERMANENCE_CSV), sha256(PERMANENCE_CSV))


# ------------------------------------------------------------------ inputs


def stage_inputs(_args: argparse.Namespace) -> None:
    """``results/S7f/inputs.json``: every pinned input and derived file, with SHA-256."""
    import remerge_v2 as rm
    from analysis import park_sources as ps
    from config.inputs import (
        CENSUS_PL_INPUT,
        CONSERVED_LANDS_INPUT,
        COUSUB_INPUT,
        OSM_INPUT,
        PADUS_INPUT,
        RELATIONSHIP_INPUT,
        TIGER_BLOCKS_INPUT,
        equity_path,
        input_path,
        load_manifest,
    )

    man = load_manifest()
    pinned = {}
    for name in (
        PADUS_INPUT,
        OSM_INPUT,
        CONSERVED_LANDS_INPUT,
        TIGER_BLOCKS_INPUT,
        CENSUS_PL_INPUT,
        RELATIONSHIP_INPUT,
        COUSUB_INPUT,
    ):
        p = input_path(name)
        h = sha256(p)
        if h != man[name]["sha256"]:
            raise SystemExit(f"GATE FAILED: {name} does not match the manifest")
        pinned[name] = {"path": rel(p), "sha256": h, "manifest_match": True}
    for key in ("cejst2", "eji2024"):
        p = equity_path(key)
        pinned[key] = {"path": rel(p), "sha256": sha256(p)}
    derived = {
        "osm_parks_extract (osmium tags-filter of osm_geofabrik_maine)": ps.osm_extract(),
        "destinations": DESTINATIONS,
        "pub_access_mapping": REPO / "data" / "reference" / "pub_access_mapping.csv",
        "ejblocks": rm.EJBLOCKS,
        "graph": GRAPH_PATH,
    }
    for name in (
        "block_walk_times.parquet",
        "block_acres.parquet",
        "block_nodes.parquet",
        "parcel_nodes.parquet",
    ):
        derived[f"v2 min100 {name}"] = V2_DIR / name
    for run, (_s, d, _v, _g) in RUNS.items():
        for name in (
            "block_walk_times.parquet",
            "block_acres.parquet",
            "destination_nodes.parquet",
        ):
            derived[f"{run} {name}"] = d / name
    dest = gpd.read_parquet(DESTINATIONS)
    added = dest[dest["added"]]
    trace = {
        "padus": "key 'padus:<OBJECTID>' = OBJECTID in padus41_maine_fee, Pub_Access == 'OA'",
        "osm": "key 'osm:r<relation id>w<way id>' in the osmium extract of osm_geofabrik_maine",
        "added_by_source": added["source"].value_counts().to_dict(),
        "padus_objectids_in_input": bool(
            set(added.loc[added.source == "padus", "key"].str.removeprefix("padus:").astype(int))
            <= set(pd.read_parquet(input_path(PADUS_INPUT), columns=["OBJECTID"])["OBJECTID"])
        ),
        "padus_added_by_agg_src": (
            added[added.source == "padus"]
            .assign(OBJECTID=lambda x: x["key"].str.removeprefix("padus:").astype(int))
            .merge(
                pd.read_parquet(input_path(PADUS_INPUT), columns=["OBJECTID", "Agg_Src"]),
                on="OBJECTID",
            )
            .groupby("Agg_Src")["acres_added"]
            .agg(["size", "sum"])
            .round(1)
            .rename(columns={"size": "polygons", "sum": "acres_added"})
            .to_dict("index")
        ),
        "parkserve_used": False,
        "parkserve_note": (
            "the pinned ParkServe 2026-05 file (parkserve_2026_05) is not read. PAD-US 4.1 itself "
            "carries TPL's 2023 ParkServe data share as public-domain PAD-US rows "
            "(Agg_Src TPL_PADUS4_0Fee_ParkServe_DataShare_05152023); those rows are used as "
            "PAD-US"
        ),
    }
    write_json(
        {
            "pinned": pinned,
            "derived": {k: {"path": rel(p), "sha256": sha256(p)} for k, p in derived.items()},
            "trace": trace,
        },
        RESULTS / "inputs.json",
    )


# ------------------------------------------------------------------ figures


def rr_figure() -> list[Path]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from visualization import hex_figures as hf

    hf._style()
    grids = {v: pd.read_csv(REPO / "results" / v / "grid.csv") for v in VERSIONS}
    vlabel = {
        "v2": "v2 (conserved lands)",
        "v2-padus": "+ PAD-US OA",
        "v2-padus-osm": "+ PAD-US OA + OSM parks",
    }
    labels, rows = [], []
    for gkey, lyr in hf.GRID_LAYER_KEYS.items():
        for v in VERSIONS:
            g = grids[v]
            sub = g[(g.layer == gkey) & (g.variant == "all_land") & (g.population == "all")]
            sub = sub.set_index("minutes")
            rows.append({t: (sub.rr[t], sub.rr_lo[t], sub.rr_hi[t]) for t in REPORT_MINUTES})
            labels.append(f"{hf.LAYER_LABELS[lyr]} · {vlabel[v]}")
    fig, ax = plt.subplots(figsize=(7.6, 5.6))
    hf._rr_panel(
        ax, labels, rows, "Park sensitivity: 4 equity layers × 3 destination sets (all land)"
    )
    for k in range(1, 4):
        ax.axhline(len(rows) - 3 * k - 0.5, color="#d0d0d0", lw=0.6)
    for i in range(0, len(rows), 3):
        ax.get_yticklabels()[i].set_fontweight("bold")
    ax.set_xlabel(
        "Risk ratio: share of other residents with access ÷ share of disadvantaged residents "
        "(95% CI)\nRR > 1: disadvantaged residents are less likely to have access"
    )
    handles, names = ax.get_legend_handles_labels()
    first = {n: h for h, n in zip(handles, names, strict=True)}
    ax.legend(
        handles=list(first.values()),
        labels=list(first),
        loc="lower right",
        frameon=False,
        title="Walk time",
        fontsize=8,
        title_fontsize=8,
    )
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.text(
        0.01,
        0.005,
        "Sources: results/{v2,v2-padus,v2-padus-osm}/grid.csv (all residents, all_land). Added "
        "destinations: PAD-US 4.1 Fee, Pub_Access = OA (public domain, USGS);\nOSM parks "
        "© OpenStreetMap contributors (ODbL), Geofabrik extract 2026-12-05. Walk graph "
        "snapped to components ≥ 100 nodes, 4.5 km/h.",
        fontsize=6.5,
        color=hf.MUTED,
    )
    return _save(fig, "rr_park_variants")


def inset_figure(ej: pd.DataFrame) -> list[Path]:
    """10-minute access by block in South Portland and Lewiston: v2 vs v2-padus-osm."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    import remerge_v2 as rm
    from visualization import hex_figures as hf
    from visualization import reference_layers as ref

    hf._style()
    blocks = gpd.read_parquet(rm.EJBLOCKS, columns=["GEOID20", "P1_001N", "geometry"])
    blocks = blocks.to_crs(CRS).merge(
        ej[
            [
                "GEOID20",
                rm.min_col("all_land", "min100"),
                rm.min_col("all_land", "min100_padus_osm"),
            ]
        ],
        on="GEOID20",
    )
    v2 = blocks[rm.min_col("all_land", "min100")].astype(float) <= 10
    new = blocks[rm.min_col("all_land", "min100_padus_osm")].astype(float) <= 10
    blocks["cls"] = np.select([v2, new], ["v2", "added"], "none")
    blocks.loc[blocks["P1_001N"] <= 0, "cls"] = "empty"
    colours = {"v2": "#1f5fa8", "added": "#6baed6", "none": "#f2d0a9", "empty": "#f4f4f4"}
    dest = gpd.read_parquet(DESTINATIONS)
    dest = dest[dest["added"]]
    cl = gpd.read_parquet(
        REPO / "data" / "raw" / "conserved_lands" / RUN_DATE / "Maine_Conserved_Lands_All.parquet",
        columns=["geometry"],
    ).to_crs(CRS)
    towns = ("South Portland", "Lewiston")
    fig, axes = plt.subplots(2, 2, figsize=(8.4, 8.8))
    for i, town in enumerate(towns):
        bounds = ref.town_frame([town], buffer_m=500.0, aspect=1.0)
        xmin, ymin, xmax, ymax = bounds
        # Clip to the frame, simplify at 5 m and dissolve blocks by class, so the SVG stays
        # small (one shape per class and panel instead of thousands of block polygons).
        frame = shapely.box(*bounds)
        sub = gpd.clip(blocks.cx[xmin:xmax, ymin:ymax], frame)
        sub = sub.assign(geometry=sub.geometry.simplify(5.0))
        cl_lines = gpd.clip(cl.cx[xmin:xmax, ymin:ymax], frame).boundary.simplify(5.0)
        # the water layer is a few statewide multipolygons: clip it to the frame
        ref_clipped = {n: gpd.clip(ref.load_layer(n, "inset"), frame) for n in ("towns", "water")}
        for j, (title, show_add) in enumerate(
            (("v2: conserved lands", False), ("v2-padus-osm", True))
        ):
            ax = axes[i, j]
            s = sub if show_add else sub.assign(cls=sub["cls"].replace({"added": "none"}))
            s = s[["cls", "geometry"]].dissolve(by="cls")
            for c, col in colours.items():
                if c in s.index:
                    s.loc[[c]].plot(ax=ax, color=col, linewidth=0, zorder=1)
            cl_lines.plot(ax=ax, color="#2f7d4a", lw=0.5, zorder=3)
            if show_add:
                for src, col in (("padus", "#7b3294"), ("osm", "#d95f02")):
                    dd = dest[dest["source"] == src].cx[xmin:xmax, ymin:ymax]
                    if len(dd):
                        dd.boundary.plot(ax=ax, color=col, lw=0.8, zorder=4)
            ref.draw_reference_layers(
                ax, ["towns", "water"], scale="inset", bounds=bounds, loaded=ref_clipped
            )
            ax.set_xlim(xmin, xmax)
            ax.set_ylim(ymin, ymax)
            ax.set_aspect("equal")
            ax.set_xticks([])
            ax.set_yticks([])
            ax.set_xlabel("")
            ax.set_ylabel(town if j == 0 else "", fontsize=10)
            if i == 0:
                ax.set_title(title, loc="left")
    from matplotlib.lines import Line2D

    handles = [
        Patch(color=colours["v2"], label="Within 10 min in v2"),
        Patch(color=colours["added"], label="Within 10 min only with added parks"),
        Patch(color=colours["none"], label="Not within 10 min"),
        Line2D([], [], color="#2f7d4a", lw=1, label="Conserved lands"),
        Line2D([], [], color="#7b3294", lw=1, label="Added: PAD-US OA"),
        Line2D([], [], color="#d95f02", lw=1, label="Added: OSM park"),
    ]
    fig.legend(
        handles=handles,
        loc="lower center",
        bbox_to_anchor=(0.5, 0.03),
        ncol=3,
        fontsize=8,
        frameon=False,
    )
    fig.suptitle(
        "10-minute walk access by census block, v2 vs v2-padus-osm (all land)",
        x=0.01,
        ha="left",
        fontweight="bold",
    )
    fig.tight_layout(rect=(0, 0.1, 1, 0.97))
    fig.text(
        0.01,
        0.005,
        "Blocks: 2020 Census; walk graph OSM (Geofabrik) 2026-12-05, 4.5 km/h. Added destinations: "
        "PAD-US 4.1 Fee (Pub_Access = OA); OSM parks © OpenStreetMap contributors (ODbL).",
        fontsize=6.5,
        color=hf.MUTED,
    )
    return _save(fig, "access10_sp_lewiston_park_variants")


def _save(fig, name: str) -> list[Path]:
    import matplotlib.pyplot as plt

    FIG_DIR.mkdir(parents=True, exist_ok=True)
    paths = [FIG_DIR / f"{name}.png", FIG_DIR / f"{name}.svg"]
    fig.savefig(paths[0], dpi=200, bbox_inches="tight", metadata={"Software": None})
    fig.savefig(paths[1], dpi=200, bbox_inches="tight", metadata={"Date": None})
    plt.close(fig)
    for p in paths:
        logger.info("wrote %s", rel(p))
    return paths


def stage_figures(_args: argparse.Namespace) -> None:
    t0 = time.perf_counter()
    paths = rr_figure()
    paths += inset_figure(load_ej_all())
    record_runtime("figures", time.perf_counter() - t0)
    for p in paths:
        print(rel(p))


# ------------------------------------------------------------------ CLI


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="stage", required=True)
    d = sub.add_parser("destinations")
    d.add_argument("--refresh-osm", action="store_true", help="re-run the osmium filter")
    d.set_defaults(func=stage_destinations)
    t = sub.add_parser("times")
    t.add_argument("--chunk", type=int, default=64)
    t.set_defaults(func=stage_times)
    sub.add_parser("results").set_defaults(func=stage_results)
    sub.add_parser("delta").set_defaults(func=stage_delta)
    sub.add_parser("inputs").set_defaults(func=stage_inputs)
    sub.add_parser("permanence").set_defaults(func=stage_permanence)
    sub.add_parser("figures").set_defaults(func=stage_figures)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
