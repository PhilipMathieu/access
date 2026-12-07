"""Tests for the S7e park-source comparison: coverage measure and access mapping."""

import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, box

from analysis import park_sources as ps

# ------------------------------------------------------------ coverage measure


def test_coverage_share_simple_overlap():
    targets = [box(0, 0, 10, 10), box(20, 0, 30, 10), box(40, 0, 50, 10)]
    layer = [box(0, 0, 6, 10), box(20, 0, 24, 10)]  # 60% and 40%; third untouched
    share = ps.coverage_share(targets, layer)
    np.testing.assert_allclose(share, [0.6, 0.4, 0.0])


def test_coverage_share_unions_overlapping_layer_polygons():
    # Two layer polygons cover the same half of the target: 50%, not 100%.
    share = ps.coverage_share([box(0, 0, 10, 10)], [box(0, 0, 5, 10), box(0, 0, 5, 10)])
    np.testing.assert_allclose(share, [0.5])
    # Two adjacent halves together cover all of it.
    share = ps.coverage_share([box(0, 0, 10, 10)], [box(0, 0, 5, 10), box(5, 0, 10, 10)])
    np.testing.assert_allclose(share, [1.0])


def test_coverage_share_empty_inputs():
    assert ps.coverage_share([], [box(0, 0, 1, 1)]).size == 0
    np.testing.assert_array_equal(ps.coverage_share([box(0, 0, 1, 1)], []), [0.0])


def test_coverage_summary_threshold_is_inclusive_and_weights_by_acres():
    acres = np.array([10.0, 30.0, 60.0])
    share = np.array([0.5, 0.49, 0.9])  # exactly 50% counts as covered
    s = ps.coverage_summary(acres, share)
    assert s["n"] == 3 and s["n_covered"] == 2
    assert s["pct_n"] == pytest.approx(66.7)
    assert s["acres_covered"] == 70.0 and s["pct_acres"] == 70.0


def test_coverage_summary_no_targets():
    s = ps.coverage_summary(np.array([]), np.array([]))
    assert s["n"] == 0 and np.isnan(s["pct_n"]) and np.isnan(s["pct_acres"])


def test_outside_parts_removes_base_and_keeps_untouched():
    out = ps.outside_parts([box(0, 0, 10, 10), box(20, 0, 30, 10)], [box(0, 0, 4, 10)])
    assert out[0].area == pytest.approx(60.0)
    assert out[1].area == pytest.approx(100.0)


def test_within_distance():
    pts = [Point(0, 0), Point(900, 0), Point(5000, 0)]
    hit = ps.within_distance(pts, [box(100, -10, 200, 10), box(1600, -10, 1700, 10)], 800)
    np.testing.assert_array_equal(hit, [True, True, False])


def test_polygonal_drops_non_polygon_parts_and_fixes_bowtie():
    from shapely.geometry import Polygon

    bowtie = Polygon([(0, 0), (10, 10), (10, 0), (0, 10)])
    out = ps.polygonal([bowtie, Point(0, 0)])
    assert out[0].is_valid and out[0].area == pytest.approx(50.0)
    assert out[1].is_empty


# --------------------------------------------------------------- access mapping


@pytest.mark.parametrize(
    "value, group",
    [
        ("OA", "allowed"),
        ("Open Access", "allowed"),
        ("RA", "unknown"),
        ("Restricted Access", "unknown"),
        ("XA", "none"),
        ("Closed", "none"),
        ("UK", "unknown"),
        ("Unknown", "unknown"),
        (None, None),
        (np.nan, None),
        ("NA", None),
        ("no such info in CBI", None),
    ],
)
def test_padus_access(value, group):
    assert ps.padus_access(value) == group


def test_padus_access_rejects_unmapped():
    with pytest.raises(ValueError):
        ps.padus_access("Sometimes")


@pytest.mark.parametrize(
    "value, group",
    [
        ("Contact landowner for additional information", "allowed"),
        ("Allowed for general uses, contact owner for details: Certain restrictions", "allowed"),
        ("Restricted to trail area only", "allowed"),
        ("Water access", "allowed"),
        ("No public access", "none"),
        ("Not allowed - by law, for safety reasons,", "none"),
        ("Private", "none"),
        ("Restricted - land owner permission required", "none"),
        ("Restricted- land owner permission required", "none"),
        ("Restricted: access restricted to certain geographic areas", "unknown"),
        ("Guaranteed Vehicle Access", "unknown"),
        ("Easement ROW", "unknown"),
        (" ", None),
    ],
)
def test_maine_text_access(value, group):
    assert ps.maine_text_access(value) == group


def test_maine_text_access_agrees_with_pipeline_mapping():
    """Every value in the committed conserved-lands mapping gets the same group."""
    from merging.pub_access import NULL_TOKEN, load_pub_access_mapping

    mapping = load_pub_access_mapping()
    for value, row in mapping.iterrows():
        expected = row["access_class"].replace("restricted", "unknown")
        got = ps.maine_text_access(None if value == NULL_TOKEN else value)
        assert (got or "unknown") == expected, value


def test_nepos_access_uses_first_informative_column():
    assert ps.nepos_access({"Access_StateGIS": "No public access", "Access_PADUS": "OA"}) == "none"
    assert ps.nepos_access({"Access_StateGIS": "NA", "Access_PADUS": "Open Access"}) == "allowed"
    row = {"Access_StateGIS": None, "Access_PADUS": "no such info in CBI", "Access_NCED": "Closed"}
    assert ps.nepos_access(row) == "none"
    assert ps.nepos_access({"Access_StateGIS": " ", "Access_PADUS": None}) == "unknown"


@pytest.mark.parametrize(
    "value, group",
    [
        (3, "allowed"),
        ("3", "allowed"),
        (3.0, "allowed"),
        ("3 - Open Access", "allowed"),
        (1, "none"),
        (4, "none"),
        ("4 - Restricted Access", "none"),
        (2, "unknown"),
        (None, "unknown"),
    ],
)
def test_parkserve_access(value, group):
    assert ps.parkserve_access(value) == group


def test_parkserve_access_rejects_unmapped():
    with pytest.raises(ValueError):
        ps.parkserve_access(7)


def test_layer_sets_builds_requested_unions():
    import geopandas as gpd

    def g(x):
        return gpd.GeoDataFrame({"access": ["allowed"]}, geometry=[box(x, 0, x + 1, 1)])

    sets = ps.layer_sets(g(0), {"nepos": g(2), "padus": g(4), "parkserve": g(6)})
    assert set(sets) == {
        "cl", "nepos", "padus", "parkserve", "cl+nepos", "cl+padus", "cl+parkserve",
        "cl+nepos+padus", "cl+padus+parkserve",
    }  # fmt: skip
    assert len(sets["cl+padus+parkserve"]) == 3
    # Unions needing a missing source are skipped.
    assert "cl+parkserve" not in ps.layer_sets(g(0), {"padus": g(4)})


@pytest.mark.parametrize(
    "tags, group",
    [
        (None, "allowed"),
        ('"access"=>"private"', "none"),
        ('"name:en"=>"X","access"=>"no"', "none"),
        ('"access"=>"yes","opening_hours"=>"24/7"', "allowed"),
        ('"leisure:access"=>"private"', "allowed"),
    ],
)
def test_osm_access(tags, group):
    assert ps.osm_access(tags) == group


def test_conserved_access_groups_restricted_as_unknown():
    s = pd.Series(
        [
            "Restricted: access restricted to certain geographic areas",
            "Restricted - land owner permission required ",
            "Allowed",
            None,
        ]
    )
    assert ps.conserved_access(s).tolist() == ["unknown", "none", "allowed", "unknown"]


def test_access_groups_are_the_three_reported():
    assert ps.ACCESS_GROUPS == ("allowed", "none", "unknown")
