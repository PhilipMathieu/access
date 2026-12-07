"""Tests for the S8 web tile layers (src/visualization/web_tiles.py) on small fixtures."""

import re

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import box

from visualization import web_tiles as wt


def _hex_table(pops):
    n = len(pops)
    df = pd.DataFrame(
        {
            "h3id": [f"88{i:013x}" for i in range(n)],
            "P1_001N": pops,
            "POP_U18": [p / 4 for p in pops],
            "access_10_share": [0.25] * n,
            "access_60_share": [0.5] * n,
            "walk_min_mean": [12.34] * n,
            "disadvantaged_share": [1.0] * n,
            "disadvantaged_share_eji": [0.0] * n,
            "disadvantaged_share_eji_ser": [0.0] * n,
            "disadvantaged_share_eji_q75": [0.0] * n,
        }
    )
    geom = [box(-70 + i * 0.01, 44, -69.99 + i * 0.01, 44.01) for i in range(n)]
    return gpd.GeoDataFrame(df, geometry=geom, crs="EPSG:4326")


def _patch(monkeypatch, tmp_path, pops, parks10, parks60):
    hexes = _hex_table(pops)
    hexes.to_parquet(tmp_path / "hexes_res8.parquet")
    parks = pd.DataFrame(
        {
            "h3id": hexes["h3id"],
            "access_10_share_parks": parks10,
            "access_60_share_parks": parks60,
            "_pop_check": pops,
        }
    )
    monkeypatch.setattr(wt, "HEX_DIR", tmp_path)
    monkeypatch.setattr(wt, "REPO", tmp_path)
    monkeypatch.setattr(wt, "parks_access", lambda ej, res: parks)
    monkeypatch.setattr(wt, "EXPECTED_RESIDENTS", int(sum(pops)))


def test_hex_layer_drops_empty_and_renames(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, [10.0, 0.0, 5.0], [0.5, 0.25, 0.25], [0.5, 0.5, 1.0])
    out, stats = wt.hex_layer(8, pd.DataFrame())
    assert len(out) == 2 and stats["cells_dropped_empty"] == 1 and stats["cells"] == 3
    assert list(out.columns) == [v[0] for v in wt.HEX_COLUMNS.values()] + ["geometry"]
    assert out["walk_min_mean"].tolist() == [12.3, 12.3]
    assert out["acc10_parks"].tolist() == [0.5, 0.25]


def test_hex_layer_rejects_parks_below_headline(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, [10.0, 5.0], [0.1, 0.25], [0.5, 0.5])
    with pytest.raises(SystemExit, match="lose access"):
        wt.hex_layer(8, pd.DataFrame())


def test_hex_layer_checks_resident_total(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, [10.0, 5.0], [0.25, 0.25], [0.5, 0.5])
    monkeypatch.setattr(wt, "EXPECTED_RESIDENTS", 99)
    with pytest.raises(SystemExit, match="residents"):
        wt.hex_layer(8, pd.DataFrame())


def test_write_layer_is_reproducible(monkeypatch, tmp_path):
    monkeypatch.setattr(wt, "LAYER_DIR", tmp_path / "layers")
    monkeypatch.setattr(wt, "REPO", tmp_path)
    gdf = _hex_table([1.0, 2.0]).to_crs("EPSG:26919")
    first = wt.write_layer(gdf, "hex8").read_bytes()
    second = wt.write_layer(gdf, "hex8").read_bytes()
    assert first == second
    back = gpd.read_file(tmp_path / "layers" / "hex8.geojsonl")
    assert back.crs.to_epsg() == 4326 and len(back) == 2


def test_hex_zoom_switch_matches_map():
    """hex8 ends at zoom 10 and hex9 starts at 11, the map's HEX_SWITCH_ZOOM."""
    js = (wt.REPO / "docs" / "js" / "access-layers.js").read_text()
    switch = int(re.search(r"HEX_SWITCH_ZOOM = (\d+)", js).group(1))
    assert wt.HEX_ZOOMS[8][1] + 1 == switch == wt.HEX_ZOOMS[9][0]
    assert f"-z{wt.HEX_ZOOMS[8][1]}" in wt.LAYER_OPTIONS["hex8"]
    assert f"-Z{wt.HEX_ZOOMS[9][0]}" in wt.LAYER_OPTIONS["hex9"]


def test_attribution_and_tileset_layers():
    for needle in ("OpenStreetMap", "ODbL", "PAD-US", "public domain", "TIGER"):
        assert needle in wt.ATTRIBUTION
    layers = [layer for group in wt.TILESETS.values() for layer in group]
    assert sorted(layers) == sorted(wt.LAYER_OPTIONS)
    assert "cejst" not in wt.TILESETS  # the v1 CEJST tileset was retired in S8
