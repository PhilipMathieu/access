"""Tests for the h3 v4 block-to-hex crosswalk and rollup (session S6).

Fixture: ``tests/fixtures/h3_blocks.geojson`` (see ``make_h3_fixtures.py``).
"""

import zipfile
from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import pytest
import shapely

from config.defaults import DEFAULT_EQUAL_AREA_CRS, DEFAULT_H3_RESOLUTIONS_MAP
from h3_utils import build_crosswalk, generate_h3_crosswalks, hex_polygons, rollup
from h3_utils.relationship import CROSSWALK_COLUMNS

FIXTURE = Path(__file__).parent / "fixtures" / "h3_blocks.geojson"
RESOLUTIONS = [8, 9]
THIN = "230050001001002"
MULTI = "230050001001003"
DONUT = "230050001001004"
HOLE = "230050001001005"
WATER = "230050001001006"
FLAGS = ["AC_10_bool", "AC_30_bool"]


@pytest.fixture(scope="module")
def blocks() -> gpd.GeoDataFrame:
    return gpd.read_file(FIXTURE)


@pytest.fixture(scope="module")
def crosswalks(blocks) -> dict[int, pd.DataFrame]:
    return {res: build_crosswalk(blocks, res) for res in RESOLUTIONS}


def _rollup(blocks, xwalk, res):
    return rollup(
        blocks,
        xwalk,
        res,
        flag_cols=FLAGS,
        mean_cols=["walk_time_min"],
        disadvantaged_col="TC_bool",
    )


class TestCrosswalk:
    def test_fixture_shapes(self, blocks):
        kinds = dict(zip(blocks.GEOID20, blocks.geom_type, strict=True))
        assert kinds[MULTI] == "MultiPolygon"
        donut = blocks.set_index("GEOID20").geometry[DONUT]
        assert len(donut.interiors) == 1
        assert blocks.set_index("GEOID20").P1_001N[WATER] == 0

    @pytest.mark.parametrize("res", RESOLUTIONS)
    def test_schema(self, crosswalks, res):
        xw = crosswalks[res]
        assert list(xw.columns) == CROSSWALK_COLUMNS
        assert (xw["res"] == res).all()
        assert (xw["pop_fraction"] == xw["area_fraction"]).all()
        assert (xw["area_fraction"] > 0).all()
        assert all(h3.get_resolution(c) == res for c in xw["h3id"])
        assert not xw.duplicated(["GEOID20", "h3id"]).any()

    @pytest.mark.parametrize("res", RESOLUTIONS)
    def test_fractions_sum_to_one(self, blocks, crosswalks, res):
        sums = crosswalks[res].groupby("GEOID20")["area_fraction"].sum()
        assert set(sums.index) == set(blocks.GEOID20)
        np.testing.assert_allclose(sums.to_numpy(), 1.0, rtol=0, atol=1e-9)

    @pytest.mark.parametrize("res", RESOLUTIONS)
    def test_raw_fractions_nearly_sum_to_one(self, crosswalks, res):
        # Before renormalizing, overlap containment already covers each block.
        assert crosswalks[res].attrs["max_raw_deviation"] < 1e-6

    def test_thin_block_gets_cell_vertex_sampling_misses(self, blocks, crosswalks):
        thin = blocks.set_index("GEOID20").geometry[THIN]
        target = h3.latlng_to_cell(43.68, -70.30, 9)
        # The old method: cells whose centre is in the block, plus cells under its vertices.
        old = set(h3.h3shape_to_cells(h3.geo_to_h3shape(thin), 9))
        old |= {h3.latlng_to_cell(lat, lng, 9) for lng, lat in thin.exterior.coords}
        assert target not in old
        xw = crosswalks[9]
        row = xw[(xw.GEOID20 == THIN) & (xw.h3id == target)]
        assert len(row) == 1
        assert row["area_fraction"].iloc[0] > 0.01

    @pytest.mark.parametrize("res", RESOLUTIONS)
    def test_multipolygon_parts_both_covered(self, blocks, crosswalks, res):
        multi = blocks.set_index("GEOID20").geometry[MULTI]
        cells = set(crosswalks[res].query("GEOID20 == @MULTI")["h3id"])
        for part in multi.geoms:
            pt = part.representative_point()
            assert h3.latlng_to_cell(pt.y, pt.x, res) in cells

    @pytest.mark.parametrize("res", RESOLUTIONS)
    def test_hole_excluded(self, blocks, crosswalks, res):
        """Donut + hole block partition the outer square, cell by cell."""
        g = blocks.set_index("GEOID20").geometry.to_crs(DEFAULT_EQUAL_AREA_CRS)
        outer = shapely.Polygon(g[DONUT].exterior)
        xw = crosswalks[res]
        assigned = (
            xw[xw.GEOID20.isin([DONUT, HOLE])]
            .assign(area=lambda d: d.area_fraction * d.GEOID20.map(g.area))
            .groupby("h3id")["area"]
            .sum()
        )
        hexes = hex_polygons(assigned.index, crs=DEFAULT_EQUAL_AREA_CRS)
        expected = hexes.intersection(outer).area
        np.testing.assert_allclose(assigned.to_numpy(), expected.to_numpy(), rtol=1e-6)
        # The hole's area is not attributed to the donut block.
        donut_area = (
            xw[xw.GEOID20 == DONUT].set_index("h3id")["area_fraction"].mul(g[DONUT].area).sum()
        )
        assert donut_area == pytest.approx(outer.area - g[HOLE].area, rel=1e-9)

    def test_rejects_missing_crs(self, blocks):
        with pytest.raises(ValueError, match="CRS"):
            build_crosswalk(blocks.set_crs(None, allow_override=True), 8)


class TestRollup:
    @pytest.mark.parametrize("res", RESOLUTIONS)
    @pytest.mark.parametrize("flag", FLAGS)
    def test_reproduces_block_2x2(self, blocks, crosswalks, res, flag):
        block_tab = pd.crosstab(blocks["TC_bool"], blocks[flag], blocks["P1_001N"], aggfunc="sum")
        block_tab = block_tab.reindex(index=[0, 1], columns=[0, 1], fill_value=0).fillna(0)

        hx = _rollup(blocks, crosswalks[res], res)
        total = hx["P1_001N"].sum()
        disadv = hx["disadvantaged_pop"].sum()
        access = hx[f"{flag}_pop"].sum()
        both = hx[f"{flag}_pop_disadv"].sum()
        hex_tab = np.array([[total - disadv - access + both, access - both], [disadv - both, both]])
        assert np.abs(hex_tab - block_tab.to_numpy()).max() <= 1  # gate: +-1 person
        np.testing.assert_allclose(hex_tab, block_tab.to_numpy(), atol=1e-6)

    @pytest.mark.parametrize("res", RESOLUTIONS)
    def test_counts_preserved(self, blocks, crosswalks, res):
        hx = _rollup(blocks, crosswalks[res], res)
        assert hx["P1_001N"].sum() == pytest.approx(blocks["P1_001N"].sum())
        u18 = (blocks["P1_001N"] - blocks["P3_001N"]).sum()
        assert hx["POP_U18"].sum() == pytest.approx(u18)

    def test_weighted_means(self, blocks, crosswalks):
        res = 8
        xw = crosswalks[res]
        hx = _rollup(blocks, xw, res)
        b = blocks.set_index("GEOID20")
        for h3id, rows in xw.groupby("h3id"):
            w = rows["pop_fraction"].to_numpy() * b.loc[rows.GEOID20, "P1_001N"].to_numpy()
            t = b.loc[rows.GEOID20, "walk_time_min"].to_numpy()
            d = b.loc[rows.GEOID20, "TC_bool"].to_numpy()
            ok = ~np.isnan(t)
            if w[ok].sum() > 0:
                assert hx.loc[h3id, "walk_time_min"] == pytest.approx(
                    (w[ok] * t[ok]).sum() / w[ok].sum()
                )
            if w.sum() > 0:
                assert hx.loc[h3id, "disadvantaged_share"] == pytest.approx((w * d).sum() / w.sum())
                assert 0 <= hx.loc[h3id, "AC_10_bool_share"] <= 1

    def test_empty_hexes_have_no_shares(self, blocks, crosswalks):
        res = 9
        xw = crosswalks[res]
        hx = _rollup(blocks, xw, res)
        water_only = set(xw.loc[xw.GEOID20 == WATER, "h3id"]) - set(
            xw.loc[xw.GEOID20 != WATER, "h3id"]
        )
        assert water_only
        sub = hx.loc[sorted(water_only)]
        assert (sub["P1_001N"] == 0).all()
        assert sub["disadvantaged_share"].isna().all()
        assert sub["walk_time_min"].isna().all()

    def test_geometry(self, blocks, crosswalks):
        hx = _rollup(blocks, crosswalks[9], 9)
        assert hx.crs.to_epsg() == 4326
        assert hx.index.name == "h3id"
        assert (hx["res"] == 9).all()
        assert hx.geometry.is_valid.all()
        assert (hx.geometry.apply(lambda p: len(p.exterior.coords)) == 7).all()
        lat, lng = h3.cell_to_latlng(hx.index[0])
        assert hx.geometry.iloc[0].contains(shapely.Point(lng, lat))

    def test_wrong_res_raises(self, blocks, crosswalks):
        with pytest.raises(ValueError, match="res 7"):
            rollup(blocks, crosswalks[8], 7)


def _write_blocks_zip(blocks: gpd.GeoDataFrame, path: Path) -> None:
    shp_dir = path.parent / "shp"
    shp_dir.mkdir()
    blocks[["GEOID20", "geometry"]].to_file(shp_dir / "blocks.shp")
    with zipfile.ZipFile(path, "w") as zf:
        for f in shp_dir.iterdir():
            zf.write(f, f.name)


def test_generate_h3_crosswalks(blocks, tmp_path):
    src = tmp_path / "in" / "blocks.zip"
    src.parent.mkdir()
    _write_blocks_zip(blocks, src)
    written = generate_h3_crosswalks(src, tmp_path / "out", "23", resolutions=[8, 9])
    assert sorted(written) == [8, 9]
    for res, path in written.items():
        assert path.name == f"tl_2020_23_tabblock20_h3_{res}.parquet"
        xw = pd.read_parquet(path)
        assert list(xw.columns) == CROSSWALK_COLUMNS
        assert xw["GEOID20"].dtype.kind in "OSU" or str(xw["GEOID20"].dtype).startswith("str")
        sums = xw.groupby("GEOID20")["area_fraction"].sum()
        np.testing.assert_allclose(sums.to_numpy(), 1.0, atol=1e-9)


@pytest.mark.integration
def test_pipeline_step5_end_to_end(blocks, tmp_path, monkeypatch):
    """Run ``run_pipeline`` with steps 1-4 skipped, on the fixture blocks."""
    import dotenv

    from config.regions import get_region_config

    # Never read a .env (run_pipeline calls load_dotenv() at import).
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    data = tmp_path / "data"
    (data / "blocks").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)

    cfg = get_region_config("Maine")
    monkeypatch.setattr(cfg, "data_root", cfg.data_root)  # restored after the test
    _write_blocks_zip(blocks, data / "blocks" / cfg.get_blocks_path().name)

    import run_pipeline

    monkeypatch.setattr(run_pipeline, "__file__", str(tmp_path / "src" / "run_pipeline.py"))
    monkeypatch.setattr(run_pipeline, "check_required_files", lambda _cfg, *_args, **_kw: True)

    ok = run_pipeline.run_pipeline(
        state="Maine",
        skip_walk_times=True,
        skip_merging=True,
        skip_analysis=True,
        skip_visualization=True,
    )
    assert ok
    for res in DEFAULT_H3_RESOLUTIONS_MAP:
        path = data / "blocks" / f"tl_2020_23_tabblock20_h3_{res}.parquet"
        assert path.exists()
        xw = pd.read_parquet(path)
        assert set(xw["GEOID20"]) == set(blocks["GEOID20"])
        assert (xw["res"] == res).all()
        sums = xw.groupby("GEOID20")["area_fraction"].sum()
        np.testing.assert_allclose(sums.to_numpy(), 1.0, atol=1e-9)


@pytest.mark.parametrize("res", RESOLUTIONS)
def test_missed_overlap_cell_is_repaired(blocks, res, monkeypatch):
    """If h3's overlap mode misses an edge cell, neighbour repair restores it (S7)."""
    import h3_utils.relationship as rel

    full = build_crosswalk(blocks, res)
    original = rel.cells_for_geometry
    calls = {"n": 0}

    def drop_one(geom, r):
        cells = sorted(original(geom, r))
        calls["n"] += 1
        # Drop the first cell of the first block with more than one cell.
        return cells[1:] if calls["n"] == 1 and len(cells) > 1 else cells

    monkeypatch.setattr(rel, "cells_for_geometry", drop_one)
    repaired = build_crosswalk(blocks, res)
    assert repaired.attrs["max_raw_deviation_overlap"] > 1e-3
    assert repaired.attrs["n_blocks_repaired"] == 1
    assert repaired.attrs["max_raw_deviation"] < 1e-6
    pd.testing.assert_frame_equal(
        repaired.reset_index(drop=True), full.reset_index(drop=True), check_exact=False, atol=1e-12
    )
