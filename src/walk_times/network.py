"""Build the OSMnx walk network from a dated Geofabrik extract (refresh S4).

Decision 5 of the refresh: the walk graph comes from a dated Geofabrik PBF,
converted with osmium and loaded with ``osmnx.graph_from_xml``. The steps
mirror what ``ox.graph_from_place(place, network_type="walk")`` does after it
has fetched data from Overpass:

1. ``osmium tags-filter w/highway`` keeps highway ways and the nodes they use.
2. ``osmium extract -s complete_ways -p <polygon buffered 500 m>`` clips to the
   study area (``graph_from_polygon`` queries Overpass with the same 500 m
   buffer, and Overpass also returns complete ways).
3. ``osmium cat`` writes OSM XML.
4. :func:`filter_walk_ways` applies OSMnx's own walk preset to every way with
   ``osmnx._overpass._network_filter_matches("walk", tags)``. That is the
   predicate OSMnx 2.2 uses for ``graph_from_pbf(network_type="walk")``: the
   Overpass filter ``["highway"]["area"!~"yes"]["access"!~"private"]
   ["highway"!~"abandoned|...|services"]["foot"!~"no"]["service"!~"private"]
   ["sidewalk*"!~"separate"]`` evaluated as unanchored regex searches. Ways with
   fewer than two nodes are dropped, as in OSMnx's PBF reader. ``osmium getid
   -r`` then writes the kept ways plus the nodes they reference.
5. :func:`build_walk_graph` loads the XML with ``ox.graph_from_xml(...,
   bidirectional=True, simplify=False, retain_all=True)`` (walk is OSMnx's only
   bidirectional network type) and then repeats ``graph_from_polygon``'s steps:
   truncate to the buffered polygon, keep the largest weakly connected
   component, simplify, truncate to the polygon, keep the largest component
   again, and set ``street_count`` from the buffered graph.

Everything here reads downloaded data; run it with ``python -I``. Nothing from
a download is executed: osmium only reads and writes OSM files.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import networkx as nx
import osmnx as ox
from osmnx import _overpass
from shapely.geometry import MultiPolygon, Polygon, mapping

logger = logging.getLogger(__name__)

NETWORK_TYPE = "walk"
BUFFER_M = 500  # graph_from_polygon's buffer


class OsmiumError(RuntimeError):
    """osmium is missing or a call failed."""


def osmium_bin() -> str:
    path = shutil.which("osmium")
    if path is None:
        raise OsmiumError("osmium (osmium-tool) not found on PATH")
    return path


def run_osmium(args: list[str]) -> str:
    """Run ``osmium <args>``; return stdout, raise :class:`OsmiumError` on failure."""
    cmd = [osmium_bin(), *args]
    logger.info("running %s", " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
    if proc.returncode != 0:
        raise OsmiumError(f"osmium {args[0]} failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout


def fileinfo(path: str | Path) -> dict[str, Any]:
    """``osmium fileinfo -e -j`` as a dict (header, timestamps, counts)."""
    info: dict[str, Any] = json.loads(run_osmium(["fileinfo", "-e", "-j", str(path)]))
    return info


def header_timestamp(info: dict[str, Any]) -> str | None:
    """Replication timestamp from a ``fileinfo`` header (Geofabrik sets it)."""
    opts = info.get("header", {}).get("option", {})
    ts = opts.get("osmosis_replication_timestamp") or opts.get("timestamp")
    return str(ts) if ts else None


def write_poly_geojson(polygon: Polygon | MultiPolygon, path: str | Path) -> Path:
    """Write a WGS84 (Multi)Polygon as a GeoJSON Feature for ``osmium extract -p``."""
    path = Path(path)
    feature = {"type": "Feature", "properties": {}, "geometry": mapping(polygon)}
    path.write_text(json.dumps(feature))
    return path


def highways_to_xml(
    pbf: str | Path,
    out_xml: str | Path,
    workdir: str | Path,
    clip_polygon: str | Path | None = None,
) -> tuple[Path, Path]:
    """Highway ways (+ their nodes) from ``pbf`` as OSM XML, optionally clipped.

    Returns ``(xml, pbf)``: the XML and the PBF it was written from (the PBF is
    the faster source for :func:`filter_walk_ways`' ``osmium getid`` step).

    ``clip_polygon`` is a GeoJSON polygon file for ``osmium extract`` (complete
    ways strategy, so a way crossing the edge is kept whole).
    """
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    out_xml = Path(out_xml)
    highways = workdir / (out_xml.stem + ".highways.osm.pbf")
    run_osmium(["tags-filter", "--overwrite", "-o", str(highways), str(pbf), "w/highway"])
    src = highways
    if clip_polygon is not None:
        clipped = workdir / (out_xml.stem + ".clipped.osm.pbf")
        run_osmium(
            [
                "extract",
                "--overwrite",
                "-s",
                "complete_ways",
                "-p",
                str(clip_polygon),
                "-o",
                str(clipped),
                str(highways),
            ]
        )
        src = clipped
    run_osmium(["cat", "--overwrite", "-o", str(out_xml), str(src)])
    return out_xml, src


def iter_ways(xml_path: str | Path) -> Iterable[tuple[int, list[int], dict[str, str]]]:
    """Stream ``(way id, node refs, tags)`` from an OSM XML file."""
    for _event, elem in ET.iterparse(str(xml_path), events=("end",)):  # noqa: S314
        if elem.tag == "way":
            refs = [int(nd.get("ref")) for nd in elem.iter("nd")]
            tags = {t.get("k"): t.get("v") for t in elem.iter("tag")}
            yield int(elem.get("id")), refs, tags
            elem.clear()
        elif elem.tag in ("node", "relation"):
            elem.clear()


def keep_way(tags: dict[str, str], n_nodes: int, network_type: str = NETWORK_TYPE) -> bool:
    """OSMnx's preset predicate, plus OSMnx's PBF rule that a way needs 2+ nodes."""
    return n_nodes >= 2 and _overpass._network_filter_matches(network_type, tags)


def filter_walk_ways(
    in_xml: str | Path,
    out_xml: str | Path,
    workdir: str | Path,
    network_type: str = NETWORK_TYPE,
    source: str | Path | None = None,
) -> dict[str, Any]:
    """Keep ways matching the OSMnx ``network_type`` preset; write OSM XML.

    Tags are read from ``in_xml``; ``osmium getid -r`` extracts the kept ways
    and their nodes from ``source`` (default ``in_xml``; the same data as PBF
    is faster).

    Returns counts of ways read and kept, and the excluded-way count per
    highway value (for the report).
    """
    workdir = Path(workdir)
    keep: list[int] = []
    n_ways = 0
    dropped: dict[str, int] = {}
    for way_id, refs, tags in iter_ways(in_xml):
        n_ways += 1
        if keep_way(tags, len(refs), network_type):
            keep.append(way_id)
        else:
            key = tags.get("highway", "<none>")
            dropped[key] = dropped.get(key, 0) + 1
    ids = workdir / (Path(out_xml).stem + ".way_ids.txt")
    ids.write_text("".join(f"w{i}\n" for i in keep))
    run_osmium(
        [
            "getid",
            "--overwrite",
            "-r",
            "-i",
            str(ids),
            "-f",
            "osm",
            "-o",
            str(out_xml),
            str(source or in_xml),
        ]
    )
    return {
        "ways_read": n_ways,
        "ways_kept": len(keep),
        "ways_dropped": n_ways - len(keep),
        "dropped_by_highway": dict(sorted(dropped.items(), key=lambda kv: -kv[1])),
    }


def buffer_polygon(polygon: Polygon | MultiPolygon, meters: float = BUFFER_M):
    """Buffer a WGS84 polygon by ``meters`` in its UTM zone (as graph_from_polygon)."""
    poly_proj, crs_utm = ox.projection.project_geometry(polygon)
    buff, _ = ox.projection.project_geometry(poly_proj.buffer(meters), crs=crs_utm, to_latlong=True)
    return buff


def build_walk_graph(
    xml_path: str | Path,
    polygon: Polygon | MultiPolygon | None = None,
    polygon_buffered: Polygon | MultiPolygon | None = None,
    retain_all: bool = False,
) -> nx.MultiDiGraph:
    """Load walk-filtered OSM XML the way ``graph_from_polygon`` builds its graph.

    With no polygon this is ``graph_from_xml(bidirectional=True)``: largest
    weakly connected component, simplified. With a polygon (WGS84) the
    buffered/truncate/simplify/truncate sequence of ``graph_from_polygon`` is
    applied; ``polygon_buffered`` defaults to the polygon buffered by 500 m.

    ``retain_all=True`` keeps every weakly connected component (islands and
    other disconnected pieces), as OSMnx's own ``retain_all`` does: the
    largest-component steps are skipped and nothing else changes.
    """
    G = ox.graph_from_xml(xml_path, bidirectional=True, simplify=False, retain_all=True)
    logger.info("raw graph: %s nodes, %s edges", len(G), G.number_of_edges())
    if polygon is None:
        if not retain_all:
            G = ox.truncate.largest_component(G, strongly=False)
        G = ox.simplify_graph(G)
        spn = ox.stats.count_streets_per_node(G)
        nx.set_node_attributes(G, values=spn, name="street_count")
        return G
    if polygon_buffered is None:
        polygon_buffered = buffer_polygon(polygon)
    G_buff = ox.truncate.truncate_graph_polygon(G, polygon_buffered)
    del G
    if not retain_all:
        G_buff = ox.truncate.largest_component(G_buff, strongly=False)
    G_buff = ox.simplify_graph(G_buff)
    G_out = ox.truncate.truncate_graph_polygon(G_buff, polygon)
    if not retain_all:
        G_out = ox.truncate.largest_component(G_out, strongly=False)
    spn = ox.stats.count_streets_per_node(G_buff, nodes=G_out.nodes)
    nx.set_node_attributes(G_out, values=spn, name="street_count")
    return G_out


def graph_summary(G: nx.MultiDiGraph) -> dict[str, int]:
    """Node and edge counts, directed and as an undirected street network."""
    return {
        "nodes": G.number_of_nodes(),
        "edges": G.number_of_edges(),
        "edges_undirected": ox.convert.to_undirected(G).number_of_edges(),
    }
