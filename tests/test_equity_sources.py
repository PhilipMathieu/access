"""Tests for the 2020-tract equity join, the source dispatcher and under-18."""

import json
import zipfile

import pandas as pd
import pytest

from config.inputs import EJI_HIGH_THRESHOLD, EQUITY_SOURCES
from merging.analysis import (
    DISADVANTAGED_COL,
    UNDER18_COL,
    add_under18,
    equity_to_blocks,
    load_pl_blocks,
    tract_disadvantaged,
    tracts2020_to_blocks,
)

T1, T2, T3 = "23001000100", "23001000200", "23005000300"


@pytest.fixture
def eji_tracts():
    return pd.DataFrame(
        {
            "GEOID": [T1, T2, T3],
            "RPL_EJI": [0.9, 0.6666, -999.0],
            "E_TOTPOP": [100, 200, 0],
        }
    )


@pytest.fixture
def block_ids():
    return [T1 + "1000", T1 + "1001", T2 + "2000", T3 + "3000", "23009999999" + "4000"]


class TestTract2020Join:
    def test_blocks_take_their_own_tract(self, eji_tracts, block_ids):
        out = tracts2020_to_blocks(eji_tracts, block_ids, "RPL_EJI", columns=("RPL_EJI",))
        assert list(out.index) == block_ids
        assert out.index.name == "GEOID20"
        assert list(out.columns) == ["RPL_EJI", DISADVANTAGED_COL]
        assert out.loc[T1 + "1000", "RPL_EJI"] == 0.9
        assert out.loc[T2 + "2000", "RPL_EJI"] == 0.6666

    def test_flag_threshold_and_no_data(self, eji_tracts, block_ids):
        out = tracts2020_to_blocks(eji_tracts, block_ids, "RPL_EJI", columns=("RPL_EJI",))
        assert out[DISADVANTAGED_COL].tolist() == [True, True, False, False, False]
        # 0.6666 is not > 0.6666; -999 (no data) and a missing tract are not flagged
        assert pd.isna(out.loc["23009999999" + "4000", "RPL_EJI"])

    def test_threshold_is_a_parameter(self, eji_tracts, block_ids):
        out = tracts2020_to_blocks(eji_tracts, block_ids, "RPL_EJI", threshold=0.5)
        assert out[DISADVANTAGED_COL].tolist() == [True, True, True, False, False]

    def test_output_is_tc_cc_free(self, eji_tracts, block_ids):
        out = tracts2020_to_blocks(eji_tracts, block_ids, "RPL_EJI")
        assert list(out.columns) == [DISADVANTAGED_COL]
        assert out[DISADVANTAGED_COL].dtype == bool

    def test_sn_c_on_2020_tracts(self, block_ids):
        tracts = pd.DataFrame({"GEOID": [T1, T2], "SN_C": [0, 1]})
        out = tracts2020_to_blocks(tracts, block_ids, "SN_C", columns=("SN_C",))
        assert out[DISADVANTAGED_COL].tolist() == [False, False, True, False, False]

    def test_rejects_duplicate_or_bad_tracts(self, block_ids):
        dup = pd.DataFrame({"GEOID": [T1, T1], "RPL_EJI": [0.1, 0.9]})
        with pytest.raises(ValueError, match="duplicate"):
            tracts2020_to_blocks(dup, block_ids, "RPL_EJI")
        bad = pd.DataFrame({"GEOID": ["2300100010"], "RPL_EJI": [0.1]})
        with pytest.raises(ValueError, match="11-character"):
            tracts2020_to_blocks(bad, block_ids, "RPL_EJI")
        with pytest.raises(ValueError, match="15 characters"):
            tracts2020_to_blocks(pd.DataFrame({"GEOID": [T1], "RPL_EJI": [0.1]}), [T1], "RPL_EJI")

    def test_population_split_is_exact(self, eji_tracts, block_ids):
        out = tracts2020_to_blocks(eji_tracts, block_ids, "RPL_EJI")
        pop = pd.Series([10, 20, 30, 40, 50], index=block_ids)
        assert pop[out[DISADVANTAGED_COL]].sum() == 30
        assert pop[~out[DISADVANTAGED_COL]].sum() == 120

    def test_default_threshold_is_top_tertile(self):
        assert EJI_HIGH_THRESHOLD == 0.6666
        tracts = pd.DataFrame({"RPL_EJI": [0.6667, 0.6666, None, -999]})
        assert tract_disadvantaged(tracts, "RPL_EJI").tolist() == [True, False, False, False]


class TestDispatcher:
    def test_eji_zip_through_equity_to_blocks(self, tmp_path, eji_tracts, block_ids):
        path = tmp_path / "EJI_2024_Maine_CSV.zip"
        csv = eji_tracts.assign(GEOID_2020=eji_tracts["GEOID"]).to_csv(index=False)
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr(EQUITY_SOURCES["eji2024"].member, csv)
            zf.writestr("EJI_DATADICTIONARY_2024.csv", "x\n")
        out = equity_to_blocks("eji2024", path, block_geoids=block_ids)
        assert out[DISADVANTAGED_COL].tolist() == [True, True, False, False, False]
        assert "TC" not in out.columns and "CC" not in out.columns

    def test_geoid_read_as_text(self, tmp_path, block_ids):
        # A leading-zero state code must survive the CSV read.
        path = tmp_path / "eji.zip"
        df = pd.DataFrame({"GEOID": ["01001000100"], "GEOID_2020": ["01001000100"]})
        df["RPL_EJI"] = 0.9
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr(EQUITY_SOURCES["eji2024"].member, df.to_csv(index=False))
        out = equity_to_blocks("eji2024", path, ["010010001001000"], state_fips="01")
        assert out[DISADVANTAGED_COL].tolist() == [True]

    def test_flag_must_match_source(self, tmp_path):
        with pytest.raises(ValueError, match="flag for eji2024"):
            equity_to_blocks("eji2024", tmp_path / "x.zip", ["x" * 15], flag="SN_C")
        with pytest.raises(ValueError, match="flag for cejst2"):
            equity_to_blocks("cejst2", tmp_path / "x.zip", flag="RPL_EJI")
        with pytest.raises(ValueError, match="equity source"):
            equity_to_blocks("svi2022", tmp_path / "x.zip")

    def test_sources_declare_vintage(self):
        assert EQUITY_SOURCES["cejst1"].tract_vintage == 2010
        assert EQUITY_SOURCES["cejst2"].tract_vintage == 2010
        assert EQUITY_SOURCES["eji2024"].tract_vintage == 2020


class TestUnder18:
    def test_derivation(self):
        df = pd.DataFrame({"P1_001N": [10, 0, 5], "P3_001N": [7, 0, 5]})
        out = add_under18(df)
        assert out[UNDER18_COL].tolist() == [3, 0, 0]
        assert UNDER18_COL not in df.columns

    def test_rejects_more_adults_than_people(self):
        with pytest.raises(ValueError, match="P3_001N > P1_001N"):
            add_under18(pd.DataFrame({"P1_001N": [1], "P3_001N": [2]}))

    def test_load_pl_blocks(self, tmp_path):
        rows = [
            ["GEO_ID", "P1_001N", "P3_001N", "state", "county", "tract", "block"],
            ["1000000US230010101001003", "42", "30", "23", "001", "010100", "1003"],
            ["1000000US230010101001006", "0", "0", "23", "001", "010100", "1006"],
        ]
        path = tmp_path / "pl.json"
        path.write_text(json.dumps(rows))
        df = add_under18(load_pl_blocks(path))
        assert df["GEOID20"].tolist() == ["230010101001003", "230010101001006"]
        assert df["P1_001N"].dtype == "int64"
        assert df[UNDER18_COL].tolist() == [12, 0]
        assert df["state"].tolist() == ["23", "23"]

    def test_load_pl_blocks_rejects_duplicates(self, tmp_path):
        row = ["1000000US230010101001003", "1", "1"]
        path = tmp_path / "pl.json"
        path.write_text(json.dumps([["GEO_ID", "P1_001N", "P3_001N"], row, row]))
        with pytest.raises(ValueError, match="duplicate"):
            load_pl_blocks(path)


class TestEjiSensitivityFlags:
    """S5b: RPL_SER and a configurable comparison for the EJI flags."""

    def test_rpl_ser_flag(self):
        tracts = pd.DataFrame({"RPL_SER": [0.9, 0.6666, -999.0, None]})
        assert tract_disadvantaged(tracts, "RPL_SER").tolist() == [True, False, False, False]

    def test_comparison_and_threshold(self):
        tracts = pd.DataFrame({"RPL_EJI": [0.75, 0.7499, 0.9, -999.0]})
        assert tract_disadvantaged(tracts, "RPL_EJI", 0.75, ">=").tolist() == [
            True,
            False,
            True,
            False,
        ]
        assert tract_disadvantaged(tracts, "RPL_EJI", 0.75, ">").tolist() == [
            False,
            False,
            True,
            False,
        ]
        with pytest.raises(ValueError, match="comparison"):
            tract_disadvantaged(tracts, "RPL_EJI", 0.75, "<")

    def test_rpl_ser_through_dispatcher(self, tmp_path, block_ids):
        path = tmp_path / "eji.zip"
        df = pd.DataFrame(
            {
                "GEOID": [T1, T2, T3],
                "GEOID_2020": [T1, T2, T3],
                "RPL_EJI": [0.1, 0.9, 0.5],
                "RPL_SER": [0.8, 0.2, -999.0],
            }
        )
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr(EQUITY_SOURCES["eji2024"].member, df.to_csv(index=False))
        out = equity_to_blocks("eji2024", path, block_geoids=block_ids, flag="RPL_SER")
        assert list(out.columns) == ["RPL_EJI", "RPL_SER", DISADVANTAGED_COL]
        flags = dict(zip(out.index.str.slice(0, 11), out[DISADVANTAGED_COL], strict=True))
        assert flags[T1] and not flags[T2] and not flags[T3]
        ge = equity_to_blocks(
            "eji2024", path, block_geoids=block_ids, threshold=0.9, comparison=">="
        )
        assert list(ge.columns) == ["RPL_EJI", DISADVANTAGED_COL]
        flags = dict(zip(ge.index.str.slice(0, 11), ge[DISADVANTAGED_COL], strict=True))
        assert flags[T2] and not flags[T1] and not flags[T3]
