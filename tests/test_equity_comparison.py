"""Tests for the S7b equity-layer comparison (``analysis.equity_comparison``)."""

import numpy as np
import pandas as pd
import pytest

from analysis.equity_comparison import (
    FLAGS,
    NONE_LABEL,
    access_flags,
    all_combinations,
    band_standardized,
    block_flags,
    combination_table,
    combo_label,
    density_band,
    drivers_table,
    layer_2x2,
    place_table,
    reconcile,
    rr_vs_reference,
    sum_thresholds,
    tract_density,
    weighted_median,
)
from analysis.statistical import summarize_2x2

# ---------------------------------------------------------------- fixtures

# (geoid, pop, u18, aland m², walk min, CEJST2, EJI, SER, Q75)
ROWS = [
    ("230010001001000", 100, 20, 1e6, 5.0, False, False, False, False),  # none, access
    ("230010001001001", 300, 60, 2e6, 30.0, False, False, False, False),  # none, 60 only
    ("230010001001002", 100, 10, 1e6, np.nan, False, False, False, False),  # none, no land
    ("230010002001000", 200, 50, 4e6, 45.0, True, False, False, False),  # CEJST2
    ("230010002001001", 50, 5, 1e6, 8.0, True, False, False, False),  # CEJST2, access
    ("230010003001000", 120, 30, 0.1e6, 4.0, False, True, True, False),  # EJI + SER
    ("230010003001001", 80, 10, 0.1e6, 55.0, True, True, False, True),  # CEJST2+EJI+Q75
    ("230010004001000", 50, 5, 0.05e6, 9.0, False, False, True, False),  # SER only
]


def _ej():
    cols = ["GEOID20", "P1_001N", "POP_U18", "ALAND20", "walk", *FLAGS.values()]
    return pd.DataFrame(ROWS, columns=cols)


def _blocks():
    ej = _ej()
    b = pd.concat(
        [
            ej[["GEOID20", "ALAND20", "P1_001N", "POP_U18"]],
            block_flags(ej),
            access_flags(ej["walk"]),
        ],
        axis=1,
    )
    b["walk_min"] = ej["walk"]
    b["acres_10"] = np.where(b["access_10"], 5.0, 0.0)
    b["_tr"] = b["GEOID20"].str.slice(0, 11)
    dens = tract_density(b, "_tr")
    b["band"] = b["_tr"].map(dens["band"])
    return b.drop(columns="_tr")


def _grid(blocks):
    rows = []
    keys = {"CEJST2": "cejst2", "EJI": "eji2024", "SER": "eji2024_ser", "Q75": "eji2024_q75"}
    for n, key in keys.items():
        for t in (10, 60):
            c = layer_2x2(blocks, n, t)
            rows.append(
                {
                    "layer": key,
                    "variant": "all_land",
                    "population": "all",
                    "graph": "min100",
                    "minutes": t,
                    **c,
                }
            )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- combinations


def test_combo_label_and_order():
    assert combo_label({"CEJST2": 0, "EJI": 0, "SER": 0, "Q75": 0}) == NONE_LABEL
    assert combo_label({"CEJST2": 1, "EJI": 1, "SER": 0, "Q75": 1}) == "CEJST2 + EJI + Q75"


def test_all_combinations_has_16_and_marks_q75_without_eji_infeasible():
    c = all_combinations()
    assert len(c) == 16
    assert c["combination"].is_unique
    bad = c[~c["feasible"]]
    assert len(bad) == 4
    assert (bad["Q75"] & ~bad["EJI"]).all()


def test_block_flags_labels_match_combo_label():
    ej = _ej()
    f = block_flags(ej)
    for i in range(len(ej)):
        assert f["combination"].iloc[i] == combo_label(f.iloc[i])
    # missing flags count as not flagged
    ej["DISADV_EJI"] = ej["DISADV_EJI"].astype(object)
    ej.loc[0, "DISADV_EJI"] = None
    assert block_flags(ej)["EJI"].iloc[0] is np.False_


def test_access_flags_missing_walk_is_no_access():
    a = access_flags(pd.Series([5.0, 10.0, 10.5, np.nan]))
    assert a["access_10"].tolist() == [True, True, False, False]
    assert a["access_60"].tolist() == [True, True, True, False]


# ---------------------------------------------------------------- table + reconciliation


def test_combination_table_partitions_population():
    b = _blocks()
    o = combination_table(b)
    assert len(o) == 16
    assert o["residents"].sum() == b["P1_001N"].sum() == 1000
    assert o["under18"].sum() == b["POP_U18"].sum()
    # every layer's flagged total is the sum over the combinations with that flag
    for n in FLAGS:
        assert o.loc[o[n] == 1, "residents"].sum() == b.loc[b[n], "P1_001N"].sum()
    none = o.set_index("combination").loc[NONE_LABEL]
    assert none["residents"] == 500
    assert none["access_10"] == 100 and none["access_60"] == 400
    assert none["density_per_km2"] == pytest.approx(500 / 4.0)
    assert np.isnan(none["rr_10"])


def test_combination_rr_matches_hand_2x2():
    b = _blocks()
    o = combination_table(b).set_index("combination")
    # CEJST2 alone: 250 residents, 50 within 10 min; reference none: 500, 100
    r = o.loc["CEJST2"]
    assert r["share_access_10"] == pytest.approx(0.2)
    assert r["rr_10"] == pytest.approx((100 / 500) / (50 / 250))
    s = summarize_2x2([[100, 400], [50, 200]])
    assert r["rr_10_lo"] == pytest.approx(s["risk_ratio"]["ci95"][0])
    # EJI + SER: 120 residents, all within 10 -> RR ~ 0.2 / 1.0. A zero cell makes
    # statsmodels add 0.5 to every cell, exactly as summarize_2x2 does for the grid.
    s0 = summarize_2x2([[100, 400], [120, 0]])
    assert o.loc["EJI + SER", "rr_10"] == pytest.approx(s0["risk_ratio"]["estimate"])
    assert o.loc["EJI + SER", "rr_10"] == pytest.approx(0.2, abs=0.005)
    # direction: RR > 1 means less access than the reference
    est, lo, hi = rr_vs_reference(100, 500, 10, 250)
    assert est == pytest.approx(5.0) and lo < est < hi


def test_reconcile_passes_on_consistent_grid_and_fails_on_mismatch():
    b = _blocks()
    o = combination_table(b)
    g = _grid(b)
    ok = reconcile(b, o, g, total=1000)
    assert ok["passed"]
    assert ok["layers"]["CEJST2"]["from_combinations"] == 330
    bad = g.copy()
    bad.loc[(bad.layer == "eji2024_ser") & (bad.minutes == 10), "disadv_total"] += 1
    assert not reconcile(b, o, bad, total=1000)["passed"]
    assert not reconcile(b, o, g, total=1001)["passed"]


def test_reconcile_flags_people_in_infeasible_combinations():
    b = _blocks()
    b.loc[0, ["Q75", "combination"]] = [True, "Q75"]
    o = combination_table(b)
    r = reconcile(b, o, _grid(b), total=1000)
    assert not r["infeasible_empty"]["pass"]
    assert not r["passed"]


# ---------------------------------------------------------------- helpers


def test_weighted_median():
    assert weighted_median([1, 2, 3], [1, 1, 1]) == 2
    assert weighted_median([1, 2, 3], [10, 1, 1]) == 1
    assert weighted_median([1, 2, 3], [1, 1, 10]) == 3
    # ties at exactly half go to the lower value
    assert weighted_median([1, 2], [1, 1]) == 1
    # NaN counts as larger than any value
    assert weighted_median([1, np.nan, np.nan], [1, 1, 1]) == np.inf
    assert weighted_median([1, 2, np.nan], [5, 1, 1]) == 1
    assert np.isnan(weighted_median([1, 2], [0, 0]))


def test_density_band_edges_inclusive():
    d = density_band([0, 49.99, 50, 499.9, 500, np.nan, np.inf])
    assert d.tolist() == ["rural", "rural", "town", "town", "urban", "rural", "urban"]


def test_tract_density_zero_land():
    b = pd.DataFrame(
        {"tr": ["a", "a", "b", "c"], "P1_001N": [10, 30, 5, 0], "ALAND20": [1e6, 1e6, 0, 0]}
    )
    d = tract_density(b, "tr")
    assert d.loc["a", "density"] == pytest.approx(20)
    assert d.loc["b", "band"] == "urban"  # populated, no land
    assert d.loc["c", "band"] == "rural"


def test_place_and_band_standardization():
    b = _blocks()
    p = place_table(b)
    s = band_standardized(p).set_index("layer")
    for n in FLAGS:
        sub = p[(p.layer == n) & (p.band == "all")]
        assert sub["residents"].sum() == 1000
    # with a single band mix shared by both groups, standardized == crude
    p2 = p.copy()
    for n in FLAGS:
        for flagged in (True, False):
            m = (p2.layer == n) & (p2.flagged == flagged) & (p2.band != "all")
            p2.loc[m, "residents"] = [100, 100, 100]
            p2.loc[m, "share_access_10"] = [0.1, 0.2, 0.3] if flagged else [0.2, 0.4, 0.6]
            p2.loc[
                (p2.layer == n) & (p2.flagged == flagged) & (p2.band == "all"), "share_access_10"
            ] = 0.2 if flagged else 0.4
    s2 = band_standardized(p2, minutes=(10,)).set_index("layer")
    assert s2.loc["CEJST2", "flagged_standardized_10"] == pytest.approx(0.2)
    assert s2.loc["CEJST2", "rr_standardized_10"] == pytest.approx(2.0)
    assert s2.loc["CEJST2", "rr_crude_10"] == pytest.approx(2.0)
    assert set(s.index) == set(FLAGS)


def test_sum_thresholds_brackets_and_identity():
    t = pd.DataFrame(
        {
            "RPL_SVM": [0.5, 0.6, 0.9, 0.2],
            "RPL_EBM": [0.1, 0.7, 0.5, 0.1],
            "RPL_HVM": [0.8, 0.0, 0.4, 0.2],
        }
    )
    t["SPL_EJI"] = t.RPL_SVM + t.RPL_EBM + t.RPL_HVM
    t["SPL_SER"] = t.RPL_SVM + t.RPL_EBM
    t["RPL_EJI"] = [0.70, 0.50, 0.80, 0.10]
    t["RPL_SER"] = [0.40, 0.70, 0.80, 0.05]
    thr = sum_thresholds(t)
    assert thr["EJI"]["max_sum_unflagged"] == pytest.approx(1.3)
    assert thr["EJI"]["min_sum_flagged"] == pytest.approx(1.4)
    assert thr["EJI"]["monotone"]
    assert thr["SER"]["max_sum_unflagged"] == pytest.approx(0.6)
    assert thr["SER"]["min_sum_flagged"] == pytest.approx(1.3)
    assert thr["sum_identity_max_abs_error"]["SPL_SER - (SVM+EBM)"] == pytest.approx(0)


def test_drivers_table_weighted_medians():
    t = pd.DataFrame(
        {
            "EJI": [True, True, False],
            "SER": [False, True, False],
            "Q75": [False, True, False],
            "residents": [100, 300, 50],
            "density": [10.0, 1000.0, 5.0],
        }
    )
    for c in (
        ["RPL_SVM", "RPL_EBM", "RPL_HVM"]
        + [f"RPL_SVM_DOM{i}" for i in range(1, 5)]
        + [f"RPL_EBM_DOM{i}" for i in range(1, 6)]
    ):
        t[c] = [0.2, 0.8, 0.1]
    for c in ["F_ASTHMA", "F_CANCER", "F_CHD", "F_MHLTH", "F_DIABETES"]:
        t[c] = [1, 0, 1]
    d = drivers_table(t).set_index(["group", "variable"])
    assert d.loc[("EJI flagged", "RPL_EBM"), "value"] == pytest.approx(0.8)
    assert d.loc[("EJI flagged", "RPL_EBM"), "n_tracts"] == 2
    assert d.loc[("EJI flagged", "F_CANCER"), "value"] == pytest.approx(0.25)
    assert d.loc[("EJI only (not SER)", "density"), "value"] == pytest.approx(10.0)
    assert d.loc[("no EJI rule", "RPL_SVM"), "residents"] == 50
