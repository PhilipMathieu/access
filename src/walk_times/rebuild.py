"""Rebuild the walk network and block walk times from pinned inputs (refresh S4).

Run isolated, one stage at a time (each stage reads the previous one's files)::

    uv run python -I -m walk_times.rebuild polygon   # Maine polygon from TIGER blocks
    uv run python -I -m walk_times.rebuild graph     # Geofabrik PBF -> walk graph
    uv run python -I -m walk_times.rebuild gate --town Brunswick
    uv run python -I -m walk_times.rebuild snap      # blocks and parcels -> nodes
    uv run python -I -m walk_times.rebuild times     # per-group walk times
    uv run python -I -m walk_times.rebuild sanity    # compare with v1-tiles
    uv run python -I -m walk_times.rebuild acres     # acres reachable per trip time (S5)

Refresh S5 options (before the stage name):

* ``--retain-all``: keep every connected component of the walk network
  (islands included) instead of the largest one. Writes to
  ``data/graphs/<date>-allcomponents/``, ``data/walk_times/<date>-allcomponents/``
  and ``results/S5/allcomponents/``; the Maine polygon is S4's.
* ``--graph-dir``/``--nodes-dir``/``--out-dir``/``--results-dir`` override
  where the graph and the snapped nodes are read and where outputs go.
* ``--min-component-nodes N`` (refresh S5b, the v2 headline with ``N = 100``):
  route on the all-components graph, but snap blocks and parcels only to
  nodes in weakly connected components of at least ``N`` nodes, so real
  islands keep their own network and small fragments are ignored. Applies to
  ``snap``, ``times`` and ``acres``; reads ``data/graphs/<date>-allcomponents/``
  and writes ``data/walk_times/<date>-min<N>/`` and ``results/S5b/min<N>/``.
* ``times --reuse DIR``: copy a group's walk-time column from ``DIR``'s
  ``block_walk_times.parquet`` when ``DIR``'s ``group_definitions.csv`` gives
  that group exactly the same PUB_ACCESS values (same graph and snapped nodes
  required); route only the other groups.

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
ALL_COMPONENTS_TAG = "allcomponents"
GRAPH_DIR = REPO / "data" / "graphs" / RUN_DATE
OUT_DIR = REPO / "data" / "walk_times" / RUN_DATE
WORK_DIR = REPO / "data" / "work" / "s4"
RESULTS = REPO / "results" / "S4"
CUTOFF_MIN = 60.0
WGS84 = "EPSG:4326"
RETAIN_ALL = False
MIN_COMPONENT_NODES: int | None = None

GRAPH_PATH = GRAPH_DIR / "maine_walk.graphml"
POLYGON_PATH = GRAPH_DIR / "maine_polygon.parquet"  # always S4's
BLOCK_NODES = OUT_DIR / "block_nodes.parquet"
PARCEL_NODES = OUT_DIR / "parcel_nodes.parquet"
WALK_TIMES = OUT_DIR / "block_walk_times.parquet"
GROUP_DEFS = OUT_DIR / "group_definitions.csv"
BLOCK_ACRES = OUT_DIR / "block_acres.parquet"


def configure(
    retain_all: bool = False,
    graph_dir: Path | None = None,
    nodes_dir: Path | None = None,
    out_dir: Path | None = None,
    results_dir: Path | None = None,
    min_component_nodes: int | None = None,
) -> None:
    """Point the stages at another graph / node / output / summary directory.

    ``retain_all`` switches the defaults to the all-components run
    (``<date>-allcomponents`` directories, ``results/S5/allcomponents``).
    ``min_component_nodes`` reads the all-components graph and switches the
    outputs to ``<date>-min<N>`` and ``results/S5b/min<N>``; ``snap`` then
    snaps only to components of at least that many nodes.
    Snapped nodes are read from ``nodes_dir`` (default: the output directory).
    """
    global RETAIN_ALL, MIN_COMPONENT_NODES, GRAPH_DIR, OUT_DIR, RESULTS, WORK_DIR
    global GRAPH_PATH, BLOCK_NODES, PARCEL_NODES, WALK_TIMES, GROUP_DEFS, BLOCK_ACRES
    if min_component_nodes is not None and min_component_nodes < 1:
        raise ValueError(f"min_component_nodes must be >= 1, got {min_component_nodes}")
    RETAIN_ALL = retain_all
    MIN_COMPONENT_NODES = min_component_nodes
    all_tag = f"{RUN_DATE}-{ALL_COMPONENTS_TAG}"
    graph_tag = all_tag if retain_all or min_component_nodes else RUN_DATE
    out_tag = f"{RUN_DATE}-min{min_component_nodes}" if min_component_nodes else graph_tag
    GRAPH_DIR = Path(graph_dir).resolve() if graph_dir else REPO / "data" / "graphs" / graph_tag
    OUT_DIR = Path(out_dir).resolve() if out_dir else REPO / "data" / "walk_times" / out_tag
    nodes = Path(nodes_dir).resolve() if nodes_dir else OUT_DIR
    if results_dir:
        RESULTS = Path(results_dir).resolve()
    elif min_component_nodes:
        RESULTS = REPO / "results" / "S5b" / f"min{min_component_nodes}"
    elif retain_all:
        RESULTS = REPO / "results" / "S5" / ALL_COMPONENTS_TAG
    if min_component_nodes:
        WORK_DIR = REPO / "data" / "work" / "s5b"
    elif retain_all:
        WORK_DIR = REPO / "data" / "work" / "s5"
    GRAPH_PATH = GRAPH_DIR / "maine_walk.graphml"
    BLOCK_NODES = nodes / "block_nodes.parquet"
    PARCEL_NODES = nodes / "parcel_nodes.parquet"
    WALK_TIMES = OUT_DIR / "block_walk_times.parquet"
    GROUP_DEFS = OUT_DIR / "group_definitions.csv"
    BLOCK_ACRES = OUT_DIR / "block_acres.parquet"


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
        G = build_walk_graph(
            walk_xml, polygon=poly, polygon_buffered=poly_buff, retain_all=RETAIN_ALL
        )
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
        "retain_all": RETAIN_ALL,
        "components": component_summary(G),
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


def component_summary(G: Any) -> dict[str, Any]:
    """Weakly connected components: count, largest share, size distribution."""
    import networkx as nx

    sizes = sorted((len(c) for c in nx.weakly_connected_components(G)), reverse=True)
    arr = np.asarray(sizes)
    return {
        "count": len(sizes),
        "largest_nodes": int(arr[0]),
        "largest_share": round(float(arr[0] / arr.sum()), 4),
        "top10_nodes": [int(x) for x in arr[:10]],
        "components_with_2_nodes": int((arr == 2).sum()),
        "components_le_10_nodes": int((arr <= 10).sum()),
        "components_ge_100_nodes": int((arr >= 100).sum()),
        "components_ge_1000_nodes": int((arr >= 1000).sum()),
    }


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

    from walk_times.snapping import (
        SNAP_CRS,
        block_points,
        component_sizes,
        snap_distance_summary,
        snap_targets,
        snap_to_nodes,
    )

    rt = Runtime("snap")
    with rt.step("load graph nodes"):
        G = ox.load_graphml(GRAPH_PATH)
        all_nodes = ox.graph_to_gdfs(G, edges=False)[["geometry"]].to_crs(SNAP_CRS)
        comp = node_components(G)
        del G
        comp_s = pd.Series(comp)
        csize = component_sizes(comp_s)
        nodes = snap_targets(all_nodes, comp_s, MIN_COMPONENT_NODES)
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
        bdf["component"] = bdf["block_node"].map(comp).astype("int64")
        bdf["component_nodes"] = bdf["block_node"].map(csize).astype("int64")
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
        pdf["component"] = pdf["land_node"].map(comp).astype("Int64")
        pdf["component_nodes"] = pdf["land_node"].map(csize).astype("Int64")
        pdf = pdf.reset_index(drop=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    bdf.to_parquet(BLOCK_NODES, index=False)
    pdf.to_parquet(PARCEL_NODES, index=False)
    p_ok = pdf[pdf.has_geometry]
    result = {
        "snap_crs": SNAP_CRS,
        "graph_path": str(GRAPH_PATH.relative_to(REPO)),
        "graph_nodes": len(all_nodes),
        "graph_components": int(comp_s.nunique()),
        "min_component_nodes": MIN_COMPONENT_NODES,
        "snap_target_nodes": len(nodes),
        "snap_target_components": int(comp_s.loc[nodes.index].nunique()),
        "blocks": {
            "total": len(bdf),
            "snapped": int(bdf.block_node.notna().sum()),
            "point_method": bdf.point_method.value_counts().to_dict(),
            "distinct_nodes": int(bdf.block_node.nunique()),
            "snap_m": snap_distance_summary(bdf.snap_m),
            "population_snapped_over_500m": int(bdf.loc[bdf.snap_m > 500, "POP20"].sum()),
            "population_snapped_over_1000m": int(bdf.loc[bdf.snap_m > 1000, "POP20"].sum()),
            "components_with_blocks": int(bdf.component.nunique()),
            "blocks_off_largest_component": int((bdf.component != 0).sum()),
            "population_off_largest_component": int(bdf.loc[bdf.component != 0, "POP20"].sum()),
            "min_component_nodes_snapped_to": int(bdf.component_nodes.min()),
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
            "components_with_parcels": int(p_ok.component.nunique()),
            "parcels_off_largest_component": int((p_ok.component != 0).sum()),
        },
        "outputs": {
            str(BLOCK_NODES.relative_to(REPO)): sha256(BLOCK_NODES),
            str(PARCEL_NODES.relative_to(REPO)): sha256(PARCEL_NODES),
        },
    }
    write_json(RESULTS / "snap.json", result)
    rt.save()
    print(json.dumps(result, indent=2))


def node_components(G: Any) -> dict[int, int]:
    """Node id -> weakly connected component number (0 = largest)."""
    import networkx as nx

    comps = sorted(nx.weakly_connected_components(G), key=len, reverse=True)
    return {int(n): i for i, c in enumerate(comps) for n in c}


def stage_times(args: argparse.Namespace) -> None:
    import osmnx as ox

    from merging.pub_access import VARIANTS, load_pub_access_mapping
    from walk_times.access_groups import (
        assign_groups,
        build_group_definitions,
        group_order,
        reusable_groups,
        split_groups,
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
    reuse: dict[str, pd.Series] = {}
    reuse_info: dict[str, Any] | None = None
    if args.reuse:
        rdir = Path(args.reuse).resolve()
        old_defs = pd.read_csv(rdir / "group_definitions.csv", keep_default_na=False, na_values=[])
        old_times = pd.read_parquet(rdir / "block_walk_times.parquet")
        reusable = reusable_groups(old_defs, defs)
        reuse_info = {
            "from": str(rdir.relative_to(REPO)),
            "walk_times_sha256": sha256(rdir / "block_walk_times.parquet"),
            "reused_groups": reusable,
            "rerouted_groups": [g for g in groups if g not in reusable],
            "split_groups": split_groups(old_defs, defs),
        }
        logger.info("reuse: %s", reuse_info)
    with rt.step("load graph + reverse time graph"):
        G = ox.load_graphml(GRAPH_PATH)
        rg = ReverseTimeGraph(G, DEFAULT_TRAVEL_SPEED)
        n_nodes, n_edges = G.number_of_nodes(), G.number_of_edges()
        del G
    blocks = pd.read_parquet(BLOCK_NODES)
    if args.reuse:
        if not old_times["GEOID20"].equals(blocks["GEOID20"]) or not old_times["block_node"].equals(
            blocks["block_node"]
        ):
            raise SystemExit("--reuse: blocks or block nodes differ from the reused run")
        reuse = {g: old_times[g] for g in reuse_info["reused_groups"]}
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
        if g in reuse:
            out[g] = reuse[g].to_numpy()
        else:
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
    RESULTS.mkdir(parents=True, exist_ok=True)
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
        "graph_path": str(GRAPH_PATH.relative_to(REPO)),
        "nodes_from": str(BLOCK_NODES.parent.relative_to(REPO)),
        "reuse": reuse_info,
        "outputs": {
            str(WALK_TIMES.relative_to(REPO)): sha256(WALK_TIMES),
            str(GROUP_DEFS.relative_to(REPO)): sha256(GROUP_DEFS),
        },
    }
    write_json(RESULTS / "walk_times.json", result)
    rt.save()
    print(json.dumps(result, indent=2))


def stage_acres(args: argparse.Namespace) -> None:
    """Acres reachable within each trip time (v1's ``AC_t``), per variant.

    Reads the graph, the snapped nodes and this run's ``group_definitions.csv``
    and ``block_walk_times.parquet``; writes ``block_acres.parquet`` with
    ``AC_<t>_<variant>`` per block. Checks that ``AC_t > 0`` agrees with the
    nearest-parcel time ``<= t`` for every block, variant and trip time.
    """
    import osmnx as ox

    from merging.pub_access import VARIANTS
    from walk_times.access_groups import assign_groups, variant_groups
    from walk_times.acres import reachable_acres
    from walk_times.multisource import ReverseTimeGraph

    rt = Runtime("acres")
    defs = pd.read_csv(GROUP_DEFS, keep_default_na=False, na_values=[])
    for v in VARIANTS:
        defs[v] = defs[v].astype(str).str.lower().eq("true")
    parcels = pd.read_parquet(PARCEL_NODES)
    parcels["group"] = assign_groups(parcels["PUB_ACCESS"], defs)
    groups = sorted(set(defs["group"]))
    weights = pd.DataFrame(
        {g: parcels["CALC_AC"].where(parcels["group"] == g, 0.0) for g in groups}
    ).fillna(0.0)
    with rt.step("load graph + reverse time graph"):
        G = ox.load_graphml(GRAPH_PATH)
        rg = ReverseTimeGraph(G, DEFAULT_TRAVEL_SPEED)
        del G
    blocks = pd.read_parquet(BLOCK_NODES)
    targets = np.unique(blocks["block_node"].to_numpy(dtype=np.int64))
    with rt.step("bounded dijkstra from parcel nodes"):
        per_t = reachable_acres(
            rg, parcels["land_node"], weights, targets, DEFAULT_TRIP_TIMES, chunk=args.chunk
        )
    out = pd.DataFrame({"GEOID20": blocks["GEOID20"], "block_node": blocks["block_node"]})
    for v in VARIANTS:
        members = variant_groups(defs, v)
        for t in DEFAULT_TRIP_TIMES:
            node_ac = per_t[t][members].sum(axis=1)
            out[f"AC_{t}_{v}"] = blocks["block_node"].map(node_ac).to_numpy()
    times = pd.read_parquet(WALK_TIMES)
    if not times["GEOID20"].equals(out["GEOID20"]):
        raise SystemExit("walk times and blocks are not aligned")
    pop = blocks["POP20"].to_numpy(dtype=float)
    agree: dict[str, Any] = {}
    for v in VARIANTS:
        for t in DEFAULT_TRIP_TIMES:
            a = out[f"AC_{t}_{v}"].to_numpy() > 0
            b = times[v].to_numpy(dtype=float) <= t
            # a parcel of 0 acres (or no CALC_AC) reaches a block with no acres
            agree[f"{v}_{t}"] = {
                "blocks_disagree": int((a != b).sum()),
                "pop_disagree": int(pop[a != b].sum()),
            }
    out.to_parquet(BLOCK_ACRES, index=False)
    result = {
        "graph_path": str(GRAPH_PATH.relative_to(REPO)),
        "nodes_from": str(BLOCK_NODES.parent.relative_to(REPO)),
        "method": "sum of CALC_AC over parcels whose node is within t minutes (v1 AC_t); "
        "scipy.sparse.csgraph.dijkstra with limit=60 from each distinct parcel node "
        "on the reversed graph",
        "parcel_source_nodes": int(parcels["land_node"].dropna().nunique()),
        "target_block_nodes": int(len(targets)),
        "agreement_with_nearest_times": agree,
        "all_agree": all(x["blocks_disagree"] == 0 for x in agree.values()),
        "outputs": {str(BLOCK_ACRES.relative_to(REPO)): sha256(BLOCK_ACRES)},
    }
    write_json(RESULTS / "acres.json", result)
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
    parser.add_argument(
        "--retain-all",
        action="store_true",
        help="keep every connected component (S5 v2); defaults to the -allcomponents dirs",
    )
    parser.add_argument("--graph-dir", type=Path)
    parser.add_argument("--nodes-dir", type=Path)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--results-dir", type=Path)
    parser.add_argument(
        "--min-component-nodes",
        type=int,
        help="snap only to components with at least this many nodes (S5b v2: 100); "
        "reads the all-components graph, writes the -min<N> dirs",
    )
    sub = parser.add_subparsers(dest="stage", required=True)
    sub.add_parser("polygon").set_defaults(func=stage_polygon)
    sub.add_parser("graph").set_defaults(func=stage_graph)
    g = sub.add_parser("gate")
    g.add_argument("--town", default="Brunswick")
    g.add_argument("--skip-statewide", action="store_true")
    g.set_defaults(func=stage_gate)
    sub.add_parser("snap").set_defaults(func=stage_snap)
    tm = sub.add_parser("times")
    tm.add_argument("--reuse", type=Path, help="reuse unchanged group columns from this run dir")
    tm.set_defaults(func=stage_times)
    ac = sub.add_parser("acres")
    ac.add_argument("--chunk", type=int, default=64)
    ac.set_defaults(func=stage_acres)
    s = sub.add_parser("sanity")
    s.add_argument("--zoom", type=int, default=11)  # as baseline_from_tiles
    s.set_defaults(func=stage_sanity)
    args = parser.parse_args(argv)
    if args.min_component_nodes is not None and args.stage in ("polygon", "graph", "gate"):
        parser.error("--min-component-nodes applies to snap, times, acres and sanity only")
    configure(
        args.retain_all,
        args.graph_dir,
        args.nodes_dir,
        args.out_dir,
        args.results_dir,
        args.min_component_nodes,
    )
    args.func(args)


if __name__ == "__main__":
    main()
