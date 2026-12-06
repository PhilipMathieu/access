"""Tests for the S2 method options in merging.analysis.cejst_to_blocks.

Synthetic 2010 tracts mapped to 2020 blocks through hand-built relationship
rows. Tract GEOIDs: A (TC>0, SN_C=1), B (unflagged), C (SN_C=1 but TC=0),
D (unflagged).
"""

import numpy as np
import pandas as pd
import pytest

from merging.analysis import DISADVANTAGED_COL, cejst_to_blocks, tract_disadvantaged

A, B, C, D = "23001000100", "23001000200", "23001000300", "23001000400"


@pytest.fixture
def tracts():
    return pd.DataFrame(
        {
            "GEOID10": [A, B, C, D],
            "TC": [2, 0, 0, 0],
            "CC": [1.0, 0.0, 0.0, 0.0],
            "SN_C": [1, 0, 1, 0],
        }
    )


# block -> list of (tract, 2010 block, land, water)
BLOCKS = {
    "b1": [(A, "1001", 100.0, 0.0)],  # wholly in A
    "b2": [(C, "3001", 100.0, 0.0)],  # wholly in the SN_C-only tract
    "b3": [(B, "2001", 90.0, 0.0), (A, "1002", 10.0, 0.0)],  # sliver of A
    "b4": [(A, "1003", 100.0, 0.0), (B, "2002", 100.0, 50.0)],  # land tie -> water decides (B)
    "b5": [(A, "1004", 0.0, 30.0), (B, "2003", 0.0, 70.0)],  # all water -> B
    "b6": [(B, "2004", 50.0, 5.0), (A, "1005", 50.0, 5.0)],  # full tie -> flagged A
    "b7": [(B, "2005", 40.0, 0.0), (B, "2006", 40.0, 0.0), (A, "1006", 60.0, 0.0)],  # B sums 80
    "b8": [(D, "4001", 50.0, 0.0), (C, "3002", 50.0, 0.0)],  # full tie between C and D
}
BLOCK_IDS = {name: f"2300100010{i:04d}" for i, name in enumerate(BLOCKS, start=1)}


@pytest.fixture
def relationships():
    rows = []
    for name, parts in BLOCKS.items():
        geoid20 = BLOCK_IDS[name]
        land20 = sum(p[2] for p in parts)
        water20 = sum(p[3] for p in parts)
        for tract, blk10, land, water in parts:
            rows.append(
                {
                    "STATE_2010": tract[:2],
                    "COUNTY_2010": tract[2:5],
                    "TRACT_2010": tract[5:],
                    "BLK_2010": blk10,
                    "AREALAND_2010": land,
                    "AREAWATER_2010": water,
                    "STATE_2020": geoid20[:2],
                    "COUNTY_2020": geoid20[2:5],
                    "TRACT_2020": geoid20[5:11],
                    "BLK_2020": geoid20[11:],
                    "AREALAND_2020": land20,
                    "AREAWATER_2020": water20,
                    "AREALAND_INT": land,
                    "AREAWATER_INT": water,
                }
            )
    return pd.DataFrame(rows)


def flags(result: pd.DataFrame) -> dict[str, bool]:
    by_id = {v: k for k, v in BLOCK_IDS.items()}
    return {by_id[g]: bool(v) for g, v in result[DISADVANTAGED_COL].items()}


def old_ceil_method(cejst, relationships):
    """The pre-S2 process_cejst_data aggregation, copied verbatim."""
    relationships = relationships.copy()
    relationships["GEOID10"] = (
        relationships["STATE_2010"] + relationships["COUNTY_2010"] + relationships["TRACT_2010"]
    )
    relationships["GEOID20"] = (
        relationships["STATE_2020"]
        + relationships["COUNTY_2020"]
        + relationships["TRACT_2020"]
        + relationships["BLK_2020"]
    )
    cejst20 = relationships.merge(cejst, how="left", on="GEOID10")
    cejst20["WEIGHT"] = (cejst20["AREALAND_INT"] + cejst20["AREAWATER_INT"]) / (
        cejst20["AREALAND_2020"] + cejst20["AREAWATER_2020"]
    )

    def w_avg(x):
        return int(np.ceil(np.average(x, weights=cejst20.loc[x.index, "WEIGHT"])))

    return cejst20.groupby("GEOID20").agg({"TC": w_avg, "CC": w_avg})


class TestTractFlag:
    def test_tc_vs_sn_c(self, tracts):
        assert tract_disadvantaged(tracts, "TC").tolist() == [True, False, False, False]
        assert tract_disadvantaged(tracts, "SN_C").tolist() == [True, False, True, False]

    def test_missing_values_are_not_disadvantaged(self):
        t = pd.DataFrame({"TC": [np.nan, 1.0], "SN_C": [np.nan, 1.0]})
        assert tract_disadvantaged(t, "TC").tolist() == [False, True]
        assert tract_disadvantaged(t, "SN_C").tolist() == [False, True]

    def test_unknown_flag(self, tracts):
        with pytest.raises(ValueError):
            tract_disadvantaged(tracts, "CC")


class TestCeilWeighted:
    def test_default_reproduces_old_ceil(self, tracts, relationships):
        new = cejst_to_blocks(tracts, relationships)
        old = old_ceil_method(tracts, relationships)
        pd.testing.assert_frame_equal(new[["TC", "CC"]], old)
        assert (new[DISADVANTAGED_COL] == (old["TC"] > 0)).all()
        assert new[DISADVANTAGED_COL].dtype == bool
        assert list(new.columns) == ["TC", "CC", DISADVANTAGED_COL]
        assert new.index.name == "GEOID20"

    def test_any_sliver_flags_the_block(self, tracts, relationships):
        f = flags(cejst_to_blocks(tracts, relationships, flag="TC"))
        assert f == {
            "b1": True,
            "b2": False,  # SN_C-only tract is missed by TC > 0
            "b3": True,
            "b4": True,
            "b5": True,
            "b6": True,
            "b7": True,
            "b8": False,
        }

    def test_sn_c_flag(self, tracts, relationships):
        f = flags(cejst_to_blocks(tracts, relationships, flag="SN_C"))
        assert f["b2"] is True  # SN_C = 1, TC = 0
        assert f["b8"] is True  # sliver of C
        assert all(f.values())


class TestLargestOverlap:
    def test_tc_flag(self, tracts, relationships):
        res = cejst_to_blocks(tracts, relationships, flag="TC", assignment="largest_overlap")
        assert flags(res) == {
            "b1": True,
            "b2": False,
            "b3": False,  # 90% land in B
            "b4": False,  # land tie, B has more water
            "b5": False,  # all water: land tie at 0, B has more water
            "b6": True,  # land and total tie: flagged tract wins
            "b7": False,  # B's two 2010 blocks sum to 80 > 60
            "b8": False,  # neither C nor D is flagged under TC
        }
        # TC/CC are taken from the chosen tract
        assert res.loc[BLOCK_IDS["b6"], "TC"] == 2
        assert res.loc[BLOCK_IDS["b3"], "TC"] == 0

    def test_sn_c_flag(self, tracts, relationships):
        f = flags(cejst_to_blocks(tracts, relationships, flag="SN_C", assignment="largest_overlap"))
        assert f["b2"] is True  # SN_C = 1, TC = 0
        assert f["b8"] is True  # full tie between C (SN_C) and D: flagged wins
        assert f["b3"] is False
        assert f["b6"] is True

    def test_flagged_wins_regardless_of_row_order(self, tracts, relationships):
        shuffled = relationships.sample(frac=1, random_state=0).iloc[::-1]
        a = cejst_to_blocks(tracts, relationships, flag="SN_C", assignment="largest_overlap")
        b = cejst_to_blocks(tracts, shuffled, flag="SN_C", assignment="largest_overlap")
        pd.testing.assert_series_equal(
            a[DISADVANTAGED_COL].sort_index(), b[DISADVANTAGED_COL].sort_index()
        )

    def test_one_row_per_block(self, tracts, relationships):
        res = cejst_to_blocks(tracts, relationships, assignment="largest_overlap")
        assert len(res) == len(BLOCKS)
        assert res.index.is_unique

    def test_unknown_assignment(self, tracts, relationships):
        with pytest.raises(ValueError):
            cejst_to_blocks(tracts, relationships, assignment="majority")
