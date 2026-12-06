"""Tests for the S4 walk-network rebuild: osmium wrapper, groups, variants, snapping."""

import shutil
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, Polygon, box

from merging.pub_access import MAPPING_PATH, NULL_TOKEN, load_pub_access_mapping
from walk_times.access_groups import (
    assign_groups,
    build_group_definitions,
    group_for,
    group_order,
    trip_time_bin,
    variant_groups,
    variant_min,
)
from walk_times.multisource import ReverseTimeGraph
from walk_times.network import (
    build_walk_graph,
    filter_walk_ways,
    header_timestamp,
    highways_to_xml,
    iter_ways,
    keep_way,
)
from walk_times.snapping import block_points, snap_distance_summary, snap_to_nodes

FIXTURE = Path(__file__).parent / "fixtures" / "tiny_walk.osm"
needs_osmium = pytest.mark.skipif(shutil.which("osmium") is None, reason="osmium not installed")


# ------------------------------------------------------------------ network


class TestWalkFilter:
    def test_keep_way_matches_osmnx_walk_preset(self):
        assert keep_way({"highway": "residential"}, 2)
        assert keep_way({"highway": "footway"}, 2)
        assert keep_way({"highway": "track", "access": "yes"}, 3)
        assert not keep_way({"highway": "residential"}, 1)  # one-node way
        assert not keep_way({"building": "yes"}, 4)
        assert not keep_way({"highway": "motorway_link"}, 2)
        assert not keep_way({"highway": "cycleway"}, 2)
        assert not keep_way({"highway": "path", "access": "private"}, 2)
        assert not keep_way({"highway": "service", "service": "private"}, 2)
        assert not keep_way({"highway": "primary", "foot": "no"}, 2)
        assert not keep_way({"highway": "residential", "sidewalk:left": "separate"}, 2)
        assert not keep_way({"highway": "footway", "area": "yes"}, 2)

    def test_iter_ways(self):
        ways = {w: (refs, tags) for w, refs, tags in iter_ways(FIXTURE)}
        assert set(ways) == {100, 101, 102, 103, 104, 105, 106, 107}
        assert ways[100][0] == [1, 2, 3]
        assert ways[100][1]["name"] == "Kept Street"

    def test_header_timestamp(self):
        info = {"header": {"option": {"osmosis_replication_timestamp": "2026-12-05T21:22:02Z"}}}
        assert header_timestamp(info) == "2026-12-05T21:22:02Z"
        assert header_timestamp({"header": {"option": {"timestamp": "t"}}}) == "t"
        assert header_timestamp({}) is None


@needs_osmium
class TestOsmiumPipeline:
    def test_highways_to_xml_drops_non_highway_ways(self, tmp_path):
        xml, src = highways_to_xml(FIXTURE, tmp_path / "hw.osm", tmp_path)
        assert xml.exists() and src.exists()
        ids = {w for w, _, _ in iter_ways(xml)}
        assert 104 not in ids  # building
        assert {100, 101, 102, 103, 105, 106, 107} <= ids

    def test_filter_and_graph(self, tmp_path):
        xml, src = highways_to_xml(FIXTURE, tmp_path / "hw.osm", tmp_path)
        walk = tmp_path / "walk.osm"
        stats = filter_walk_ways(xml, walk, tmp_path, source=src)
        assert stats["ways_read"] == 7
        assert stats["ways_kept"] == 2
        assert {w for w, _, _ in iter_ways(walk)} == {100, 101}
        G = build_walk_graph(walk)
        # 1-2-3 (residential) + 3-4 (footway); simplified to the two dead ends
        assert set(G.nodes) == {1, 4}
        assert G.number_of_edges() == 2  # bidirectional
        assert G.has_edge(1, 4) and G.has_edge(4, 1)

    def test_graph_with_polygon_truncates(self, tmp_path):
        xml, src = highways_to_xml(FIXTURE, tmp_path / "hw.osm", tmp_path)
        walk = tmp_path / "walk.osm"
        filter_walk_ways(xml, walk, tmp_path, source=src)
        # polygon that excludes node 1 (lat 43.9000)
        poly = box(-69.975, 43.9005, -69.965, 43.905)
        G = build_walk_graph(walk, polygon=poly)
        assert 1 not in G.nodes
        assert 4 in G.nodes


# ------------------------------------------------------------------ groups


def _mapping(rows):
    df = pd.DataFrame(
        rows,
        columns=["pub_access", "access_class", "ambiguous", "records", "calc_acres"],
    )
    df["all_land"] = True
    df["excl_no_access"] = df.access_class != "none"
    df["allowed_only"] = df.access_class == "allowed"
    return df.set_index("pub_access")


class TestGroups:
    def test_group_for(self):
        assert group_for("Allowed", "allowed", False) == "allowed"
        assert group_for(NULL_TOKEN, "unknown", False) == "unknown"
        for v in (
            "Restricted - land owner permission required",
            "Restricted - land owner permission required ",
            "Restricted - landowner permission required",
            "Restricted- land owner permission required",
        ):
            assert group_for(v, "restricted", True) == "amb_landowner_permission"
        for v in (
            "Restricted: access restricted to certain geographic areas",
            "Restricted: access restricted to certain geographic areas. Contact landowner "
            "for additional information.",
        ):
            assert group_for(v, "restricted", True) == "amb_geographic_areas"
        assert group_for("Restricted to trail area only", "allowed", True) == (
            "amb_restricted_to_trail_area_only"
        )
        assert group_for("Easement ROW", "unknown", True) == "amb_easement_row"
        assert group_for("Private", "none", True) == "amb_private"

    def test_build_and_assign(self):
        defs = build_group_definitions(
            _mapping(
                [
                    ("Allowed", "allowed", 0, 5, 10.0),
                    ("No public access", "none", 0, 2, 3.0),
                    ("Restricted - land owner permission required", "restricted", 1, 1, 1.0),
                    ("Restricted - landowner permission required", "restricted", 1, 1, 1.0),
                    ("Water access", "allowed", 1, 1, 1.0),
                    (NULL_TOKEN, "unknown", 0, 1, 1.0),
                ]
            )
        )
        assert group_order(defs) == [
            "allowed",
            "none",
            "unknown",
            "amb_landowner_permission",
            "amb_water_access",
        ]
        assert variant_groups(defs, "all_land") == sorted(set(defs.group))
        assert variant_groups(defs, "excl_no_access") == [
            "allowed",
            "amb_landowner_permission",
            "amb_water_access",
            "unknown",
        ]
        assert variant_groups(defs, "allowed_only") == ["allowed", "amb_water_access"]
        g = assign_groups(pd.Series(["Allowed", None, "Water access"], index=[7, 8, 9]), defs)
        assert g.to_dict() == {7: "allowed", 8: "unknown", 9: "amb_water_access"}
        with pytest.raises(ValueError, match="not in mapping"):
            assign_groups(pd.Series(["Something new"]), defs)
        with pytest.raises(ValueError, match="variant must be"):
            variant_groups(defs, "strict")

    def test_mixed_group_raises(self):
        m = _mapping(
            [
                ("Restricted - land owner permission required", "restricted", 1, 1, 1.0),
                ("Restricted - landowner permission required", "none", 1, 1, 1.0),
            ]
        )
        with pytest.raises(ValueError, match="mix excl_no_access"):
            build_group_definitions(m)

    def test_committed_mapping(self):
        defs = build_group_definitions(load_pub_access_mapping(MAPPING_PATH))
        amb = defs[defs.ambiguous.astype(bool)]
        assert len(amb) == 11
        assert amb.group.nunique() == 7
        assert (defs.loc[defs.group == "amb_landowner_permission", "pub_access"].size) == 4
        assert (defs.loc[defs.group == "amb_geographic_areas", "pub_access"].size) == 2
        assert set(defs.loc[~defs.ambiguous.astype(bool), "group"]) <= {
            "allowed",
            "restricted",
            "none",
            "unknown",
        }
        # every variant is a union of whole groups and the union reproduces the mapping
        for v in ("all_land", "excl_no_access", "allowed_only"):
            members = set(variant_groups(defs, v))
            assert (defs.group.isin(members) == defs[v].astype(bool)).all()


class TestVariantMin:
    def test_min_over_groups_nan_aware(self):
        t = pd.DataFrame(
            {"a": [5.0, np.nan, np.nan, 30.0], "b": [7.0, 12.0, np.nan, 3.0], "c": [1.0] * 4}
        )
        assert variant_min(t, ["a", "b"]).tolist()[:2] == [5.0, 12.0]
        assert np.isnan(variant_min(t, ["a", "b"]).iloc[2])
        assert variant_min(t, ["a", "b"]).iloc[3] == 3.0
        assert variant_min(t, ["a", "b", "c"]).tolist() == [1.0] * 4
        # a group with no parcels (no column) contributes nothing
        assert variant_min(t, ["a", "missing"]).iloc[0] == 5.0
        assert variant_min(t, ["missing"]).isna().all()

    def test_trip_time_bin(self):
        m = pd.Series([0.0, 5.0, 5.01, 44.9, 60.0, np.nan])
        out = trip_time_bin(m, [5, 10, 15, 20, 30, 45, 60])
        assert out.iloc[:5].tolist() == [5.0, 5.0, 10.0, 45.0, 60.0]
        assert np.isnan(out.iloc[5])
        assert np.isnan(trip_time_bin(pd.Series([61.0]), [5, 60]).iloc[0])


# ------------------------------------------------------------------ routing


class TestMultiSource:
    def _graph(self):
        # path 1-2-3-4, 300 m per hop, both directions; 5 isolated-ish far node
        G = nx.MultiDiGraph()
        for u, v, length in [(1, 2, 300.0), (2, 3, 300.0), (3, 4, 300.0), (4, 5, 6000.0)]:
            G.add_edge(u, v, length=length)
            G.add_edge(v, u, length=length)
        G.add_edge(1, 2, length=600.0)  # slower parallel edge is ignored
        return G

    def test_nearest_source_minutes(self):
        rg = ReverseTimeGraph(self._graph(), travel_speed=4.5)  # 75 m/min
        t = dict(zip(rg.node_ids.tolist(), rg.nearest_source_minutes([1], 60.0), strict=True))
        assert t[1] == 0.0
        assert t[2] == pytest.approx(4.0)
        assert t[4] == pytest.approx(12.0)
        assert np.isnan(t[5])  # 92 min > 60 cutoff
        t2 = dict(zip(rg.node_ids.tolist(), rg.nearest_source_minutes([1, 4], 60.0), strict=True))
        assert t2[3] == pytest.approx(4.0)
        assert np.isnan(rg.nearest_source_minutes([], 60.0)).all()
        # the virtual source is removed again
        assert rg.graph.num_nodes() == 5

    def test_direction_is_block_to_parcel(self):
        G = nx.MultiDiGraph()
        G.add_edge(1, 2, length=75.0)  # one-way 1 -> 2 only
        rg = ReverseTimeGraph(G, travel_speed=4.5)
        t = dict(zip(rg.node_ids.tolist(), rg.nearest_source_minutes([2], 60.0), strict=True))
        assert t[1] == pytest.approx(1.0)  # block at 1 can walk to parcel at 2
        t = dict(zip(rg.node_ids.tolist(), rg.nearest_source_minutes([1], 60.0), strict=True))
        assert np.isnan(t[2])


# ------------------------------------------------------------------ snapping


class TestSnapping:
    def test_representative_point_fallback(self):
        # U shape: centroid falls in the notch, outside the polygon
        u = Polygon([(0, 0), (30, 0), (30, 30), (20, 30), (20, 10), (10, 10), (10, 30), (0, 30)])
        sq = box(100, 100, 110, 110)
        polys = gpd.GeoSeries([u, sq], crs="EPSG:26919")
        assert not polys.centroid.iloc[0].within(u)
        pts, method = block_points(polys)
        assert method.tolist() == ["representative_point", "centroid"]
        assert pts.iloc[0].within(u)
        assert pts.iloc[1].equals(Point(105, 105))

    def test_snap_to_nodes(self):
        nodes = gpd.GeoDataFrame(
            geometry=[Point(0, 0), Point(100, 0), Point(0, 1000)],
            index=pd.Index([11, 22, 33], name="osmid"),
            crs="EPSG:26919",
        )
        pts = gpd.GeoSeries([Point(90, 0), Point(1, 1), Point(0, 700)], index=[5, 3, 9])
        pts = pts.set_crs("EPSG:26919")
        out = snap_to_nodes(pts, nodes)
        assert out.index.tolist() == [5, 3, 9]
        assert out.node.tolist() == [22, 11, 33]
        assert out.snap_m.tolist() == pytest.approx([10.0, 2**0.5, 300.0])
        with pytest.raises(ValueError, match="CRS mismatch"):
            snap_to_nodes(pts.to_crs("EPSG:4326"), nodes)
        s = snap_distance_summary(out.snap_m)
        assert s["n"] == 3 and s["n_over_500m"] == 0 and s["max_m"] == pytest.approx(300.0)
