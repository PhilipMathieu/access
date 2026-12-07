"""Tests for the S7 hex-table builder and the hex 2x2 (``visualization.hex_figures``)."""

from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import pytest

from h3_utils import build_crosswalk
from visualization.hex_figures import (
    LAYERS,
    block_2x2,
    build_hex_table,
    hex_2x2,
    hex_classified_2x2,
    prepare_blocks,
)

FIXTURE = Path(__file__).parent / "fixtures" / "h3_blocks.geojson"
WALK = "MIN_all_land_min100"

# Three cells near Portland, ME.
CELLS = [h3.latlng_to_cell(43.66, -70.26 + 0.02 * i, 8) for i in range(3)]


def _ej(rows):
    """ejblocks-like frame: (geoid, pop, adults, walk, cejst2, eji, eji_ser, eji_q75)."""
    df = pd.DataFrame(
        rows,
        columns=["GEOID20", "P1_001N", "P3_001N", WALK, *LAYERS.values()],
    )
    return df


@pytest.fixture
def toy():
    ej = _ej(
        [
            ("b1", 100, 80, 5.0, True, False, False, False),
            ("b2", 100, 70, np.nan, False, True, False, False),
            ("b3", 50, 40, 30.0, True, True, True, False),
            ("b4", 0, 0, 2.0, True, True, True, True),
            ("b5", 10, 10, np.nan, True, False, False, False),
        ]
    )
    # Cell 0: b1 (all) + half of b2  -> disadvantaged 100 of 150 (67%)
    # Cell 1: other half of b2 + b3   -> disadvantaged 50 of 100 (exactly 50%)
    # Cell 2: b4 (no residents) + b5  -> only b5: no walk time
    xw = pd.DataFrame(
        {
            "GEOID20": ["b1", "b2", "b2", "b3", "b4", "b5"],
            "h3id": [CELLS[0], CELLS[0], CELLS[1], CELLS[1], CELLS[2], CELLS[2]],
            "res": 8,
            "area_fraction": [1, 0.5, 0.5, 1, 1, 1],
        }
    )
    xw["pop_fraction"] = xw["area_fraction"]
    blocks = prepare_blocks(ej)
    hexes = build_hex_table(blocks, xw, 8).set_index("h3id")
    return blocks, hexes


class TestPrepareBlocks:
    def test_missing_walk_time_is_no_access(self, toy):
        blocks, _ = toy
        b2 = blocks.set_index("GEOID20").loc["b2"]
        for t in (5, 10, 15, 20, 30, 45, 60):
            assert b2[f"access_{t}"] == 0

    def test_access_is_cumulative(self, toy):
        blocks, _ = toy
        b3 = blocks.set_index("GEOID20").loc["b3"]
        assert [b3[f"access_{t}"] for t in (5, 10, 15, 20, 30, 45, 60)] == [0, 0, 0, 0, 1, 1, 1]

    def test_rejects_minutes_above_60(self):
        ej = _ej([("b1", 1, 1, 61.0, False, False, False, False)])
        with pytest.raises(ValueError):
            prepare_blocks(ej)


class TestHexTable:
    def test_counts(self, toy):
        _, hx = toy
        assert hx.loc[CELLS[0], "P1_001N"] == pytest.approx(150)
        assert hx.loc[CELLS[0], "POP_U18"] == pytest.approx(20 + 15)
        assert hx.loc[CELLS[1], "access_30_pop"] == pytest.approx(50)
        assert hx.loc[CELLS[1], "access_10_pop_disadv"] == pytest.approx(0)

    def test_walk_mean_skips_missing_and_reports_no_access(self, toy):
        _, hx = toy
        # Cell 0: only b1's 100 residents have a walk time (5 min); b2's 50 have none.
        assert hx.loc[CELLS[0], "walk_min_mean"] == pytest.approx(5.0)
        assert hx.loc[CELLS[0], "no_access_60_share"] == pytest.approx(50 / 150)
        # Cell 1: b3 (30 min, 50 people) only.
        assert hx.loc[CELLS[1], "walk_min_mean"] == pytest.approx(30.0)
        assert hx.loc[CELLS[1], "no_access_60_share"] == pytest.approx(50 / 100)
        # Cell 2: b4 has a walk time but no residents; b5 has residents but none.
        assert np.isnan(hx.loc[CELLS[2], "walk_min_mean"])
        assert hx.loc[CELLS[2], "no_access_60_share"] == pytest.approx(1.0)

    def test_more_than_half_rule(self, toy):
        _, hx = toy
        assert hx.loc[CELLS[0], "disadvantaged_share"] == pytest.approx(100 / 150)
        assert bool(hx.loc[CELLS[0], "disadvantaged_hex"])
        # Exactly 50% is not "more than half".
        assert hx.loc[CELLS[1], "disadvantaged_share"] == pytest.approx(0.5)
        assert not bool(hx.loc[CELLS[1], "disadvantaged_hex"])
        # EJI: cell 1 has b2-half (50) + b3 (50) flagged -> 100%.
        assert bool(hx.loc[CELLS[1], "disadvantaged_hex_eji"])
        assert hx.loc[CELLS[0], "disadvantaged_share_eji"] == pytest.approx(50 / 150)
        assert not bool(hx.loc[CELLS[0], "disadvantaged_hex_eji"])

    def test_empty_hex_never_flagged(self, toy):
        blocks, _ = toy
        xw = pd.DataFrame({"GEOID20": ["b4"], "h3id": [CELLS[2]], "res": 8, "area_fraction": [1.0]})
        xw["pop_fraction"] = 1.0
        hx = build_hex_table(blocks[blocks.GEOID20 == "b4"], xw, 8)
        assert hx["P1_001N"].iloc[0] == 0
        assert not hx["disadvantaged_hex"].iloc[0]
        assert np.isnan(hx["disadvantaged_share"].iloc[0])
        assert np.isnan(hx["no_access_60_share"].iloc[0])

    def test_hex_classified_2x2(self, toy):
        _, hx = toy
        hc = hex_classified_2x2(hx.reset_index(), 10)
        # Flagged: cell 0 (150 residents, 100 within 10 min) and cell 2 (b5: 10, none).
        # Not flagged: cell 1 (exactly 50%; 100 residents, none within 10 min).
        np.testing.assert_allclose(hc, [[0, 100], [100, 60]])
        assert hc.sum() == pytest.approx(260)


@pytest.fixture(scope="module")
def fixture_blocks():
    gdf = gpd.read_file(FIXTURE)
    rng = np.random.default_rng(7)
    n = len(gdf)
    pop = gdf["P1_001N"].astype(int)
    walk = rng.uniform(0, 60, n)
    walk[rng.random(n) < 0.3] = np.nan
    ej = pd.DataFrame(
        {
            "GEOID20": gdf["GEOID20"],
            "P1_001N": pop,
            "P3_001N": (pop * 0.8).round().astype(int),
            WALK: walk,
        }
    )
    for i, col in enumerate(LAYERS.values()):
        ej[col] = (np.arange(n) + i) % 2 == 0
    return gdf, prepare_blocks(ej)


class TestReconstruction:
    @pytest.mark.parametrize("res", [8, 9])
    @pytest.mark.parametrize("t", [10, 60])
    @pytest.mark.parametrize("layer", list(LAYERS))
    def test_hex_counts_rebuild_block_2x2(self, fixture_blocks, res, t, layer):
        gdf, blocks = fixture_blocks
        xw = build_crosswalk(gdf, res)
        hexes = build_hex_table(blocks, xw, res)
        np.testing.assert_allclose(hex_2x2(hexes, t, layer), block_2x2(blocks, t, layer), atol=1e-6)

    @pytest.mark.parametrize("res", [8, 9])
    def test_hex_classified_keeps_totals(self, fixture_blocks, res):
        gdf, blocks = fixture_blocks
        hexes = build_hex_table(blocks, build_crosswalk(gdf, res), res)
        hc = hex_classified_2x2(hexes, 10)
        bk = block_2x2(blocks, 10)
        assert hc.sum() == pytest.approx(bk.sum())
        # Column totals (access / no access) do not depend on the equity flag.
        np.testing.assert_allclose(hc.sum(axis=0), bk.sum(axis=0), atol=1e-6)
