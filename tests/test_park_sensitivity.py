"""Tests for the S7f park sensitivity runs: destination merging and the <= property."""

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from analysis import park_sensitivity as pk
from analysis.park_sources import osm_access
from walk_times.acres import reachable_acres
from walk_times.multisource import ReverseTimeGraph

CRS = pk.CRS

# ------------------------------------------------------------ dedupe


def test_dedupe_duplicates_count_once():
    keep, added = pk.dedupe_additions([box(0, 0, 10, 10), box(0, 0, 10, 10)], [])
    assert keep.tolist() == [True, False]
    np.testing.assert_allclose(added, [100.0, 0.0])


def test_dedupe_drops_polygons_mostly_inside_base():
    base = [box(0, 0, 10, 10)]
    cands = [box(0, 0, 10, 6), box(0, 0, 10, 14), box(20, 0, 30, 10)]  # 0%, 28.6%, 100% outside
    keep, added = pk.dedupe_additions(cands, base)
    assert keep.tolist() == [False, False, True]
    np.testing.assert_allclose(added, [0.0, 0.0, 100.0])


def test_dedupe_weights_only_the_outside_part():
    # 70% outside the base: kept, weighted by the 70 outside units only
    keep, added = pk.dedupe_additions([box(7, 0, 17, 10)], [box(0, 0, 10, 10)])
    assert keep.tolist() == [True]
    np.testing.assert_allclose(added, [70.0])


def test_dedupe_against_earlier_kept_candidates():
    # second overlaps the first by 30%: kept with 70; third is 60% inside the first two
    cands = [box(0, 0, 10, 10), box(7, 0, 17, 10), box(10, 0, 20, 10)]
    keep, added = pk.dedupe_additions(cands, [])
    assert keep.tolist() == [True, True, False]
    np.testing.assert_allclose(added, [100.0, 70.0, 0.0])


def test_dedupe_ignores_empty_geometries():
    from shapely.geometry import Polygon

    keep, added = pk.dedupe_additions([Polygon(), box(0, 0, 1, 1)], [])
    assert keep.tolist() == [False, True]


def _gdf(geoms, **cols):
    return gpd.GeoDataFrame(cols, geometry=list(geoms), crs=CRS)


def test_build_destinations_no_acre_counted_twice():
    m2 = pk.M2_PER_ACRE
    s = np.sqrt(m2)  # one acre squares
    cl = _gdf([box(0, 0, 10 * s, 10 * s)], name=["cl"])
    padus = _gdf(
        [box(10 * s, 0, 20 * s, 10 * s), box(0, 0, 10 * s, 10 * s)],  # new; same as CL
        key=["padus:1", "padus:2"],
        name=["a", "b"],
    )
    osm = _gdf(
        [box(10 * s, 0, 20 * s, 10 * s), box(15 * s, 0, 30 * s, 10 * s)],  # = PAD-US; 2/3 new
        key=["osm:w1", "osm:w2"],
        name=["c", "d"],
        kind=["park", "park"],
        access=["allowed", "allowed"],
    )
    towns = _gdf([box(-1e3, -1e3, 1e5, 1e5)], NAME=["Town"])
    d = pk.build_destinations(cl, padus, osm, towns).set_index("key")
    assert d["added"].to_dict() == {
        "padus:1": True,
        "padus:2": False,
        "osm:w1": False,
        "osm:w2": True,
    }
    np.testing.assert_allclose(d.loc["padus:1", "acres_added"], 100.0)
    np.testing.assert_allclose(d.loc["osm:w2", "acres_added"], 100.0)  # 150 ac minus 50 in PAD-US
    union = cl.geometry.iloc[0].union(padus.geometry.iloc[0]).union(osm.geometry.iloc[1])
    total = 100.0 + d.loc[d["added"], "acres_added"].sum()
    np.testing.assert_allclose(total, union.area / m2)
    assert (d["town"] == "Town").all()


def test_build_destinations_order_independent():
    s = np.sqrt(pk.M2_PER_ACRE)
    cl = _gdf([box(0, 0, s, s)])
    padus = _gdf(
        [box(10 * s, 0, 20 * s, 10 * s), box(10 * s, 0, 20 * s, 10 * s)],
        key=["padus:2", "padus:1"],
    )
    osm = _gdf([], key=[], kind=[], access=[])
    towns = _gdf([box(-1e3, -1e3, 1e5, 1e5)], NAME=["Town"])
    a = pk.build_destinations(cl, padus, osm, towns)
    b = pk.build_destinations(cl, padus.iloc[::-1], osm, towns)
    assert a.loc[a.added, "key"].tolist() == b.loc[b.added, "key"].tolist() == ["padus:1"]


# ------------------------------------------------------------ access mapping


def test_padus_open_access_only():
    d = _gdf(
        [box(0, 0, 1, 1)] * 6,
        access_raw=["OA", "RA", "XA", "UK", None, " OA "],
    )
    assert pk.padus_open(d)["access_raw"].tolist() == ["OA", " OA "]


def test_osm_parks_kinds_and_private_exclusion():
    tags = [
        None,
        '"access"=>"private"',
        '"access"=>"no"',
        '"access"=>"yes","name"=>"x"',
        '"access"=>"permissive"',
        None,
        None,
    ]
    kinds = ["park", "park", "dog_park", "common", "recreation_ground", "playground", "garden"]
    osm = _gdf([box(0, 0, 1, 1)] * 7, kind=kinds, access=[osm_access(t) for t in tags])
    out = pk.osm_parks(osm)
    assert out.index.tolist() == [0, 3, 4]


# ------------------------------------------------------------ merging walk times


@pytest.fixture
def defs():
    # allowed is in every variant; 'none' only in all_land
    return pd.DataFrame(
        {
            "group": ["allowed", "none", "unknown"],
            "all_land": [True, True, True],
            "excl_no_access": [True, False, True],
            "allowed_only": [True, False, False],
        }
    )


def test_merge_allowed_takes_minimum_and_rederives_variants(defs):
    v2 = pd.DataFrame(
        {
            "GEOID20": ["a", "b", "c", "d"],
            "allowed": [5.0, np.nan, 30.0, np.nan],
            "none": [1.0, 2.0, np.nan, np.nan],
            "unknown": [np.nan, 50.0, np.nan, np.nan],
        }
    )
    add = [8.0, 20.0, 12.0, np.nan]
    out = pk.merge_allowed(v2, add, defs)
    np.testing.assert_allclose(out["allowed"], [5.0, 20.0, 12.0, np.nan])
    np.testing.assert_allclose(out["all_land"], [1.0, 2.0, 12.0, np.nan])
    np.testing.assert_allclose(out["excl_no_access"], [5.0, 20.0, 12.0, np.nan])
    np.testing.assert_allclose(out["allowed_only"], [5.0, 20.0, 12.0, np.nan])
    np.testing.assert_allclose(out["allowed_only_bin"], [5.0, 20.0, 15.0, np.nan])
    np.testing.assert_allclose(out[pk.ADD_COL], add)
    # the v2 frame is not modified
    assert np.isnan(v2.loc[1, "allowed"])


def test_merge_allowed_requires_allowed_in_every_variant(defs):
    bad = defs.copy()
    bad.loc[bad.group == "allowed", "allowed_only"] = False
    v2 = pd.DataFrame({"allowed": [1.0], "none": [1.0], "unknown": [1.0]})
    with pytest.raises(ValueError, match="allowed_only"):
        pk.merge_allowed(v2, [1.0], bad)


def test_not_slower_flags_slower_and_lost_blocks():
    ok = pk.not_slower([5.0, np.nan, 10.0], [5.0, 3.0, 9.0])
    assert ok["ok"] and ok["faster_or_gained"] == 2
    assert not pk.not_slower([5.0], [6.0])["ok"]
    assert pk.not_slower([5.0], [np.nan])["lost_access"] == 1


def _line_graph(n=12, length=150.0):
    """Bidirectional path 0-1-...-(n-1); 150 m = 2 minutes at 4.5 km/h."""
    G = nx.MultiDiGraph()
    G.add_nodes_from(range(n))
    for i in range(n - 1):
        G.add_edge(i, i + 1, length=length)
        G.add_edge(i + 1, i, length=length)
    return G


def test_adding_sources_never_slows_any_block(defs):
    """The <= property on a fixture: v2 sources vs v2 plus added destinations."""
    rg = ReverseTimeGraph(_line_graph(), travel_speed=4.5)
    cutoff = 10.0
    blocks = np.arange(12)
    v2_allowed = rg.nearest_source_minutes([0], cutoff)[blocks]
    v2_none = rg.nearest_source_minutes([11], cutoff)[blocks]
    v2 = pd.DataFrame({"allowed": v2_allowed, "none": v2_none, "unknown": np.full(12, np.nan)})
    from walk_times.access_groups import variant_groups, variant_min

    for v in ("all_land", "excl_no_access", "allowed_only"):
        v2[v] = variant_min(v2, variant_groups(defs, v))
    add = rg.nearest_source_minutes([6], cutoff)[blocks]
    out = pk.merge_allowed(v2, add, defs)
    for v in ("allowed", "all_land", "excl_no_access", "allowed_only"):
        res = pk.not_slower(v2[v], out[v])
        assert res["ok"], (v, res)
        o, n = v2[v].to_numpy(), out[v].to_numpy()
        both = ~np.isnan(o)
        assert (n[both] <= o[both]).all()
    # the merge equals one Dijkstra from the old and new sources together
    joint = rg.nearest_source_minutes([0, 6], cutoff)[blocks]
    np.testing.assert_allclose(out["allowed"], joint)
    # block 9 had no allowed land within 10 minutes; now 6 minutes from node 6
    assert np.isnan(v2.loc[9, "allowed_only"]) and out.loc[9, "allowed_only"] == pytest.approx(6.0)


def test_added_acres_only_add(defs):
    rg = ReverseTimeGraph(_line_graph(), travel_speed=4.5)
    targets = np.arange(12)
    w_old = pd.DataFrame({"g": [10.0]})
    w_add = pd.DataFrame({"g": [3.0, 4.0]})
    old = reachable_acres(rg, pd.Series([0]), w_old, targets, [5, 10])
    add = reachable_acres(rg, pd.Series([6, 0]), w_add, targets, [5, 10])
    for t in (5, 10):
        new = old[t]["g"] + add[t]["g"]
        assert (new >= old[t]["g"]).all()
        # node 0 within 5 minutes reaches the old parcel and the added one on node 0
        assert new.loc[0] == pytest.approx(14.0)
