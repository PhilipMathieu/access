"""Rebuild the walk network and block walk times from pinned inputs (refresh S4).

Run isolated, one stage at a time (each stage reads the previous one's files)::

    uv run python -I -m walk_times.rebuild polygon   # Maine polygon from TIGER blocks
    uv run python -I -m walk_times.rebuild graph     # Geofabrik PBF -> walk graph
    uv run python -I -m walk_times.rebuild gate --town Brunswick
    uv run python -I -m walk_times.rebuild snap      # blocks and parcels -> nodes
    uv run python -I -m walk_times.rebuild times     # per-group walk times
    uv run python -I -m walk_times.rebuild sanity    # compare with v1-tiles

Inputs come from ``data/manifest.toml``. Outputs (gitignored, under ``data/``):

* ``data/graphs/<date>/maine_walk.graphml``: simplified walk graph (EPSG:4326)
* ``data/walk_times/<date>/block_nodes.parquet``, ``parcel_nodes.parquet``
* ``data/walk_times/<date>/block_walk_times.parquet`` and
  ``group_definitions.csv``

Small summaries (committed) go to ``results/S4/``: ``runtime.json``,
``graph.json``, ``town_gate.json``, ``snap.json``, ``walk_times.json``,
``sanity.json`` and a copy of ``group_definitions.csv``.

Only the ``gate`` stage uses the network (Overpass, for the comparison graph).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import resource
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd

from config.defaults import DEFAULT_TRAVEL_SPEED, DEFAULT_TRIP_TIMES
from config.inputs import (
    CONSERVED_LANDS_INPUT,
    OSM_INPUT,
    REPO,
    TIGER_BLOCKS_INPUT,
    input_path,
    load_manifest,
)

logger = logging.getLogger("walk_times.rebuild")

RUN_DATE = "2026-12-06"
GRAPH_DIR = REPO / "data" / "graphs" / RUN_DATE
OUT_DIR = REPO / "data" / "walk_times" / RUN_DATE
WORK_DIR = REPO / "data" / "work" / "s4"
RESULTS = REPO / "results" / "S4"
CUTOFF_MIN = 60.0
WGS84 = "EPSG:4326"

GRAPH_PATH = GRAPH_DIR / "maine_walk.graphml"
POLYGON_PATH = GRAPH_DIR / "maine_polygon.parquet"
BLOCK_NODES = OUT_DIR / "block_nodes.parquet"
PARCEL_NODES = OUT_DIR / "parcel_nodes.parquet"
WALK_TIMES = OUT_DIR / "block_walk_times.parquet"
GROUP_DEFS = OUT_DIR / "group_definitions.csv"


# ------------------------------------------------------------------ helpers


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def peak_rss_gb() -> float:
    # ru_maxrss is bytes on macOS, kilobytes on Linux
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / (1 << 30) if sys.platform == "darwin" else rss / (1 << 20)


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str) + "\n")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


class Runtime:
    """Per-stage wall times and peak memory, merged into results/S4/runtime.json."""

    def __init__(self, stage: str):
        self.stage = stage
        self.steps: dict[str, float] = {}
        self.extra: dict[str, Any] = {}
        self.t0 = time.perf_counter()

    @contextmanager
    def step(self, name: str):
        t = time.perf_counter()
        logger.info("[%s] %s ...", self.stage, name)
        yield
        self.steps[name] = round(time.perf_counter() - t, 1)
        logger.info("[%s] %s done in %.1f s", self.stage, name, self.steps[name])

    def save(self) -> None:
        path = RESULTS / "runtime.json"
        data = read_json(path)
        data.setdefault("stages", {})[self.stage] = {
            "wall_s": round(time.perf_counter() - self.t0, 1),
            "steps_s": self.steps,
            "peak_rss_gb": round(peak_rss_gb(), 2),
            "finished": datetime.now(UTC).isoformat(timespec="seconds"),
            **self.extra,
        }
        data["total_wall_s"] = round(sum(s["wall_s"] for s in data["stages"].values()), 1)
        data["versions"] = {
            p: version(p) for p in ("osmnx", "networkx", "rustworkx", "geopandas", "shapely")
        }
        write_json(path, data)


def read_blocks() -> gpd.GeoDataFrame:
    tiger = input_path(TIGER_BLOCKS_INPUT)
    return gpd.read_file(f"zip://{tiger}", columns=["GEOID20", "POP20", "ALAND20", "AWATER20"])


def read_parcels() -> gpd.GeoDataFrame:
    return gpd.read_parquet(input_path(CONSERVED_LANDS_INPUT))


def maine_polygon() -> Any:
    return gpd.read_parquet(POLYGON_PATH).geometry.iloc[0]


# ------------------------------------------------------------------ stages


def stage_polygon(_args: argparse.Namespace) -> None:
    """Maine as the union of TIGER 2020 blocks (land and water), in WGS84."""
    rt = Runtime("polygon")
    with rt.step("dissolve TIGER blocks"):
        blocks = read_blocks()
        geom = blocks.to_crs("EPSG:26919").union_all(method="coverage")
        # close slivers between block edges; 1 m is far below network scale
        geom = geom.buffer(1).buffer(-1)
        poly = gpd.GeoSeries([geom], crs="EPSG:26919").to_crs(WGS84)
    GRAPH_DIR.mkdir(parents=True, exist_ok=True)
    gpd.GeoDataFrame({"name": ["Maine (TIGER 2020 blocks)"]}, geometry=poly).to_parquet(
        POLYGON_PATH
    )
    rt.extra["blocks"] = len(blocks)
    rt.save()


def stage_graph(_args: argparse.Namespace) -> None:
    import osmnx as ox

    from walk_times.network import (
        buffer_polygon,
        build_walk_graph,
        filter_walk_ways,
        graph_summary,
        highways_to_xml,
        write_poly_geojson,
    )

    rt = Runtime("graph")
    pbf = input_path(OSM_INPUT)
    entry = load_manifest()[OSM_INPUT]
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    poly = maine_polygon()
    with rt.step("buffer polygon"):
        poly_buff = buffer_polygon(poly)
        clip = write_poly_geojson(poly_buff.simplify(0.0005), WORK_DIR / "maine_buff500.geojson")
    with rt.step("osmium: highways, clip, xml"):
        hw_xml, hw_pbf = highways_to_xml(pbf, WORK_DIR / "maine_highways.osm", WORK_DIR, clip)
    with rt.step("walk filter (osmnx preset) + osmium getid"):
        walk_xml = WORK_DIR / "maine_walk.osm"
        filt = filter_walk_ways(hw_xml, walk_xml, WORK_DIR, source=hw_pbf)
    with rt.step("graph_from_xml + graph_from_polygon steps"):
        G = build_walk_graph(walk_xml, polygon=poly, polygon_buffered=poly_buff)
    with rt.step("summary"):
        summary = graph_summary(G)
    with rt.step("save graphml"):
        GRAPH_DIR.mkdir(parents=True, exist_ok=True)
        ox.save_graphml(G, GRAPH_PATH)
    info = {
        "osm_input": entry["name"],
        "osm_sha256": entry["sha256"],
        "osm_timestamp": entry.get("osm_timestamp"),
        "osmnx": ox.__version__,
        "network_type": "walk (osmnx._overpass._network_filter_matches, bidirectional)",
        "retain_all": False,
        "simplify": True,
        "xml_bytes": {
            "highways": hw_xml.stat().st_size,
            "walk": walk_xml.stat().st_size,
        },
        "filter": filt,
        "graph": summary,
        "graphml": str(GRAPH_PATH.relative_to(REPO)),
        "graphml_sha256": sha256(GRAPH_PATH),
    }
    write_json(RESULTS / "graph.json", info)
    rt.extra["graph"] = summary
    rt.save()
    logger.info("graph: %s", summary)


def town_polygon(pbf: Path, town: str, admin_level: str = "8") -> Any:
    """Town boundary (WGS84) from the extract's administrative boundary relations."""
    from shapely.geometry import shape

    from walk_times.network import run_osmium

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    bnd = WORK_DIR / "admin_boundaries.osm.pbf"
    seq = WORK_DIR / "admin_boundaries.geojsonseq"
    run_osmium(
        ["tags-filter", "--overwrite", "-o", str(bnd), str(pbf), "r/boundary=administrative"]
    )
    run_osmium(
        ["export", "--overwrite", "-f", "geojsonseq", "--geometry-types=polygon", "-o", str(seq)]
        + [str(bnd)]
    )
    hits = []
    # RFC 8142 sequence: records start with RS (0x1e), which splitlines() splits on
    for line in seq.read_text().split("\n"):
        line = line.strip("\x1e \r")
        if not line:
            continue
        feat = json.loads(line)
        props = feat.get("properties", {})
        if props.get("name") == town and props.get("admin_level") == admin_level:
            hits.append(shape(feat["geometry"]))
    if len(hits) != 1:
        raise SystemExit(
            f"expected one admin_level={admin_level} boundary named {town}, got {len(hits)}"
        )
    return hits[0]


def stage_gate(args: argparse.Namespace) -> None:
    """Town graph from the extract vs graph_from_polygon on fresh Overpass data."""
    import osmnx as ox

    from walk_times.network import (
        buffer_polygon,
        build_walk_graph,
        filter_walk_ways,
        graph_summary,
        highways_to_xml,
        write_poly_geojson,
    )

    rt = Runtime("gate")
    pbf = input_path(OSM_INPUT)
    town = args.town
    with rt.step("town polygon from extract"):
        poly = town_polygon(pbf, town)
        poly_buff = buffer_polygon(poly)
        # extract a bit more than the buffer so osmium's clip is not the binding edge
        clip = write_poly_geojson(buffer_polygon(poly, 1500), WORK_DIR / f"{town}_clip.geojson")
    with rt.step("extract graph (same pipeline as statewide)"):
        hw_xml, hw_pbf = highways_to_xml(pbf, WORK_DIR / f"{town}_highways.osm", WORK_DIR, clip)
        walk_xml = WORK_DIR / f"{town}_walk.osm"
        filt = filter_walk_ways(hw_xml, walk_xml, WORK_DIR, source=hw_pbf)
        G_ext = build_walk_graph(walk_xml, polygon=poly, polygon_buffered=poly_buff)
    with rt.step("overpass graph_from_polygon"):
        ox.settings.use_cache = False
        ox.settings.log_console = False
        G_ovp = ox.graph_from_polygon(poly, network_type="walk")
    statewide = None
    if GRAPH_PATH.exists() and not args.skip_statewide:
        with rt.step("statewide graph clipped to town"):
            G_state = ox.load_graphml(GRAPH_PATH)
            G_clip = ox.truncate.truncate_graph_polygon(G_state, poly)
            G_clip = ox.truncate.largest_component(G_clip, strongly=False)
            statewide = graph_summary(G_clip)
            del G_state
    ext, ovp = graph_summary(G_ext), graph_summary(G_ovp)

    def diff(a: dict, b: dict) -> dict:
        return {k: round((a[k] - b[k]) / b[k] * 100, 2) for k in ("nodes", "edges")}

    result = {
        "town": town,
        "polygon_source": "OSM boundary relation (admin_level 8) in the Geofabrik extract; "
        "graph_from_polygon is graph_from_place without the Nominatim geocode",
        "town_area_km2": round(
            gpd.GeoSeries([poly], crs=WGS84).to_crs("EPSG:26919").area.iloc[0] / 1e6, 2
        ),
        "overpass_queried": datetime.now(UTC).isoformat(timespec="seconds"),
        "osm_extract_timestamp": load_manifest()[OSM_INPUT].get("osm_timestamp"),
        "osmnx": ox.__version__,
        "overpass": ovp,
        "extract_pipeline": ext,
        "extract_pipeline_filter": filt,
        "extract_vs_overpass_pct": diff(ext, ovp),
        "statewide_clipped": statewide,
        "statewide_vs_overpass_pct": diff(statewide, ovp) if statewide else None,
        "tolerance_pct": 15,
    }
    checks = [result["extract_vs_overpass_pct"]]
    if statewide:
        checks.append(result["statewide_vs_overpass_pct"])
    result["pass"] = all(abs(v) <= 15 for c in checks for v in c.values())
    write_json(RESULTS / "town_gate.json", result)
    rt.extra["town_gate_pass"] = result["pass"]
    rt.save()
    print(json.dumps(result, indent=2))


def stage_snap(_args: argparse.Namespace) -> None:
    import osmnx as ox

    from walk_times.snapping import SNAP_CRS, block_points, snap_distance_summary, snap_to_nodes

    rt = Runtime("snap")
    with rt.step("load graph nodes"):
        G = ox.load_graphml(GRAPH_PATH)
        nodes = ox.graph_to_gdfs(G, edges=False)[["geometry"]].to_crs(SNAP_CRS)
        del G
    with rt.step("blocks"):
        blocks = read_blocks().to_crs(SNAP_CRS)
        pts, method = block_points(blocks.geometry)
        snap_b = snap_to_nodes(pts, nodes)
        bdf = pd.DataFrame(
            {
                "GEOID20": blocks["GEOID20"].to_numpy(),
                "POP20": blocks["POP20"].to_numpy(),
                "block_node": snap_b["node"].to_numpy(),
                "snap_m": snap_b["snap_m"].to_numpy(),
                "point_method": method.to_numpy(),
                "x": pts.x.to_numpy(),
                "y": pts.y.to_numpy(),
            }
        )
    with rt.step("parcels"):
        parcels = read_parcels().to_crs(SNAP_CRS)
        has_geom = parcels.geometry.notna() & ~parcels.geometry.is_empty
        pg = parcels[has_geom]
        cent = pg.geometry.centroid
        snap_p = snap_to_nodes(cent, nodes)
        pdf = pd.DataFrame(
            {
                "OBJECTID": parcels["OBJECTID"].to_numpy(),
                "CL_UNIQUEID": parcels["CL_UNIQUEID"].to_numpy(),
                "PUB_ACCESS": parcels["PUB_ACCESS"].to_numpy(),
                "CALC_AC": parcels["CALC_AC"].to_numpy(),
                "has_geometry": has_geom.to_numpy(),
            },
            index=parcels.index,
        )
        pdf["land_node"] = pd.Series(snap_p["node"], index=pg.index).astype("Int64")
        pdf["snap_m"] = pd.Series(snap_p["snap_m"], index=pg.index)
        pdf["centroid_inside"] = pd.Series(cent.within(pg.geometry), index=pg.index)
        pdf = pdf.reset_index(drop=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    bdf.to_parquet(BLOCK_NODES, index=False)
    pdf.to_parquet(PARCEL_NODES, index=False)
    p_ok = pdf[pdf.has_geometry]
    result = {
        "snap_crs": SNAP_CRS,
        "graph_nodes": len(nodes),
        "blocks": {
            "total": len(bdf),
            "snapped": int(bdf.block_node.notna().sum()),
            "point_method": bdf.point_method.value_counts().to_dict(),
            "distinct_nodes": int(bdf.block_node.nunique()),
            "snap_m": snap_distance_summary(bdf.snap_m),
            "population_snapped_over_500m": int(bdf.loc[bdf.snap_m > 500, "POP20"].sum()),
            "population_snapped_over_1000m": int(bdf.loc[bdf.snap_m > 1000, "POP20"].sum()),
        },
        "parcels": {
            "total": len(pdf),
            "with_geometry": int(pdf.has_geometry.sum()),
            "without_geometry": pdf.loc[~pdf.has_geometry, ["OBJECTID", "CL_UNIQUEID"]]
            .astype(str)
            .to_dict("records"),
            "snapped": int(pdf.land_node.notna().sum()),
            "point": "centroid (find_centroids.py method)",
            "centroid_outside_parcel": int((~p_ok.centroid_inside.astype(bool)).sum()),
            "distinct_nodes": int(p_ok.land_node.nunique()),
            "snap_m": snap_distance_summary(p_ok.snap_m),
        },
        "outputs": {
            str(BLOCK_NODES.relative_to(REPO)): sha256(BLOCK_NODES),
            str(PARCEL_NODES.relative_to(REPO)): sha256(PARCEL_NODES),
        },
    }
    write_json(RESULTS / "snap.json", result)
    rt.save()
    print(json.dumps(result, indent=2))


def stage_times(_args: argparse.Namespace) -> None:
    import osmnx as ox

    from merging.pub_access import VARIANTS, load_pub_access_mapping
    from walk_times.access_groups import (
        assign_groups,
        build_group_definitions,
        group_order,
        trip_time_bin,
        variant_groups,
        variant_min,
    )
    from walk_times.multisource import ReverseTimeGraph

    rt = Runtime("times")
    with rt.step("groups"):
        defs = build_group_definitions(load_pub_access_mapping())
        parcels = pd.read_parquet(PARCEL_NODES)
        parcels["group"] = assign_groups(parcels["PUB_ACCESS"], defs)
        groups = group_order(defs)
    with rt.step("load graph + reverse time graph"):
        G = ox.load_graphml(GRAPH_PATH)
        rg = ReverseTimeGraph(G, DEFAULT_TRAVEL_SPEED)
        n_nodes, n_edges = G.number_of_nodes(), G.number_of_edges()
        del G
    blocks = pd.read_parquet(BLOCK_NODES)
    block_pos = blocks["block_node"].map(rg.index).to_numpy()
    if np.isnan(block_pos.astype(float)).any():
        raise SystemExit("some block nodes are not in the graph")
    out = pd.DataFrame(
        {
            "GEOID20": blocks["GEOID20"],
            "block_node": blocks["block_node"],
            "snap_m": blocks["snap_m"],
        }
    )
    group_stats = {}
    for g in groups:
        src = parcels.loc[(parcels.group == g) & parcels.land_node.notna(), "land_node"]
        with rt.step(f"dijkstra {g}"):
            node_min = rg.nearest_source_minutes(src.astype("int64"), CUTOFF_MIN)
        out[g] = node_min[block_pos]
        group_stats[g] = {"parcels": int(len(src)), "source_nodes": int(src.nunique())}
    for v in VARIANTS:
        out[v] = variant_min(out, variant_groups(defs, v))
        out[f"{v}_bin"] = trip_time_bin(out[v], DEFAULT_TRIP_TIMES)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out.to_parquet(WALK_TIMES, index=False)
    defs.to_csv(GROUP_DEFS, index=False)
    defs.to_csv(RESULTS / "group_definitions.csv", index=False)

    pop = blocks["POP20"].to_numpy(dtype=float)
    total = pop.sum()

    def shares(col: str) -> dict:
        t = out[col].to_numpy(dtype=float)
        return {
            f"pop_share_{m}min": round(float(pop[t <= m].sum() / total), 4) for m in (10, 60)
        } | {f"blocks_{m}min": int((t <= m).sum()) for m in (10, 60)}

    gtab = (
        parcels.groupby("group")
        .agg(records=("OBJECTID", "size"), acres=("CALC_AC", "sum"), snapped=("land_node", "count"))
        .reindex(groups)
    )
    result = {
        "travel_speed_kmh": DEFAULT_TRAVEL_SPEED,
        "cutoff_min": CUTOFF_MIN,
        "trip_times": DEFAULT_TRIP_TIMES,
        "graph": {"nodes": n_nodes, "edges": n_edges, "reverse_time_edges": rg.n_edges},
        "groups": {
            g: {
                **group_stats[g],
                "records": int(gtab.loc[g, "records"]),
                "acres": round(float(gtab.loc[g, "acres"]), 1),
                "snapped": int(gtab.loc[g, "snapped"]),
                **shares(g),
            }
            for g in groups
        },
        "variants": {v: {"groups": variant_groups(defs, v), **shares(v)} for v in VARIANTS},
        "outputs": {
            str(WALK_TIMES.relative_to(REPO)): sha256(WALK_TIMES),
            str(GROUP_DEFS.relative_to(REPO)): sha256(GROUP_DEFS),
        },
    }
    write_json(RESULTS / "walk_times.json", result)
    rt.save()
    print(json.dumps(result, indent=2))


def stage_sanity(args: argparse.Namespace) -> None:
    sys.path.insert(0, str(REPO / "src"))  # baseline_from_tiles is a script, not a package
    from baseline_from_tiles import decode_blocks_pmtiles

    rt = Runtime("sanity")
    pmtiles = REPO / "docs" / "data" / "blocks.pmtiles"
    with rt.step("decode tiles"):
        tiles = decode_blocks_pmtiles(pmtiles, args.zoom)
    ac = [f"AC_{t}" for t in DEFAULT_TRIP_TIMES]
    for c in ac:
        tiles[c] = pd.to_numeric(tiles[c]).fillna(0)
    new = pd.read_parquet(WALK_TIMES)
    pop = pd.read_parquet(BLOCK_NODES)[["GEOID20", "POP20"]]
    df = new.merge(pop, on="GEOID20").merge(tiles[["GEOID20", *ac]], on="GEOID20", how="left")
    result: dict[str, Any] = {
        "tiles": str(pmtiles.relative_to(REPO)),
        "tiles_sha256": sha256(pmtiles),
        "zoom": args.zoom,
        "blocks_new": len(new),
        "blocks_matched_in_tiles": int(df["AC_10"].notna().sum()),
    }
    total = df.POP20.sum()
    for m in (10, 60):
        old = (df[[f"AC_{t}" for t in DEFAULT_TRIP_TIMES if t <= m]] > 0).any(axis=1)
        nw = df["all_land"] <= m
        both = old & nw
        result[f"{m}min"] = {
            "block_agreement": round(float((old == nw).mean()), 4),
            "blocks_old_only": int((old & ~nw).sum()),
            "blocks_new_only": int((~old & nw).sum()),
            "blocks_both": int(both.sum()),
            "pop_share_old": round(float(df.loc[old, "POP20"].sum() / total), 4),
            "pop_share_new": round(float(df.loc[nw, "POP20"].sum() / total), 4),
            "pop_agreement": round(float(df.loc[old == nw, "POP20"].sum() / total), 4),
            "pop_old_only": int(df.loc[old & ~nw, "POP20"].sum()),
            "pop_new_only": int(df.loc[~old & nw, "POP20"].sum()),
        }
    write_json(RESULTS / "sanity.json", result)
    rt.save()
    print(json.dumps(result, indent=2))


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="stage", required=True)
    sub.add_parser("polygon").set_defaults(func=stage_polygon)
    sub.add_parser("graph").set_defaults(func=stage_graph)
    g = sub.add_parser("gate")
    g.add_argument("--town", default="Brunswick")
    g.add_argument("--skip-statewide", action="store_true")
    g.set_defaults(func=stage_gate)
    sub.add_parser("snap").set_defaults(func=stage_snap)
    sub.add_parser("times").set_defaults(func=stage_times)
    s = sub.add_parser("sanity")
    s.add_argument("--zoom", type=int, default=11)  # as baseline_from_tiles
    s.set_defaults(func=stage_sanity)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
