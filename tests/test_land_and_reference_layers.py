"""Tests for land clipping before the hex crosswalk and the map reference layers (S7c)."""

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402
from shapely.geometry import box  # noqa: E402

import fetch_inputs as fi  # noqa: E402
from h3_utils import build_crosswalk, hex_polygons, rollup  # noqa: E402
from h3_utils.land import (  # noqa: E402
    STATUS_CLIPPED,
    STATUS_FALLBACK,
    STATUS_UNCHANGED,
    clip_to_land,
    land_part,
)
from visualization import reference_layers as ref  # noqa: E402

CRS = "EPSG:26919"
# Near Portland, Maine, in UTM 19N metres.
X0, Y0 = 398_000.0, 4_833_000.0


def _blocks():
    """Block A: 2 km x 1 km, east half water. B: all water. C: no water. D: land sliver."""
    geoms = [
        box(X0, Y0, X0 + 2000, Y0 + 1000),
        box(X0 + 3000, Y0, X0 + 3500, Y0 + 500),
        box(X0, Y0 - 2000, X0 + 500, Y0 - 1500),
        box(X0 + 5000, Y0, X0 + 5500, Y0 + 500),
    ]
    return gpd.GeoDataFrame(
        {"GEOID20": ["A", "B", "C", "D"], "POP20": [100, 7, 50, 3]}, geometry=geoms, crs=CRS
    )


def _water():
    return gpd.GeoSeries(
        [
            box(X0 + 1000, Y0 - 100, X0 + 2100, Y0 + 1100),  # east half of A
            box(X0 + 2900, Y0 - 100, X0 + 3600, Y0 + 600),  # all of B
            box(X0 + 5000.5, Y0, X0 + 5600, Y0 + 500),  # D keeps a 0.5 m strip (250 m²)
        ],
        crs=CRS,
    )


class TestClipToLand:
    def test_statuses_and_counts(self):
        water = _water()
        # Make D's leftover land a 0.001 m wide strip (0.5 m²), below the 1 m² tolerance.
        water.iloc[2] = box(X0 + 5000.001, Y0 - 1, X0 + 5600, Y0 + 501)
        land = clip_to_land(_blocks(), water, pop_col="POP20")
        status = dict(zip(land["GEOID20"], land["land_status"], strict=True))
        assert status == {
            "A": STATUS_CLIPPED,
            "B": STATUS_FALLBACK,
            "C": STATUS_UNCHANGED,
            "D": STATUS_FALLBACK,
        }
        assert land.attrs["n_fallback"] == 2
        assert land.attrs["n_fallback_populated"] == 2
        assert land.attrs["pop_fallback"] == 10
        assert land.attrs["fallback_populated_geoids"] == ["B", "D"]
        # A keeps its west half; B and D keep their original geometry.
        a = land.set_index("GEOID20").geometry
        assert a["A"].area == pytest.approx(1000 * 1000)
        west = box(X0, Y0, X0 + 1000, Y0 + 1000)
        assert a["A"].symmetric_difference(west).area == pytest.approx(0, abs=1e-6)
        assert a["B"].equals(_blocks().geometry.iloc[1])
        assert a["D"].equals(_blocks().geometry.iloc[3])
        # Population is never touched.
        assert land["POP20"].tolist() == [100, 7, 50, 3]

    def test_land_part_drops_slivers(self):
        blk = box(0, 0, 10, 10)
        assert land_part(blk, box(-1, -1, 11, 11)) is None
        assert land_part(blk, box(0.05, -1, 11, 11)) is None  # 0.5 m² left
        assert land_part(blk, box(5, -1, 11, 11)).area == pytest.approx(50)

    def test_needs_crs(self):
        with pytest.raises(ValueError, match="CRS"):
            clip_to_land(_blocks().set_crs(None, allow_override=True), _water())


class TestLandClippedCrosswalk:
    @pytest.fixture(scope="class")
    def result(self):
        blocks = _blocks()
        land = clip_to_land(blocks, _water(), pop_col="POP20")
        res = 9
        xw = build_crosswalk(land[["GEOID20", "geometry"]], res)
        hexes = rollup(blocks.drop(columns="geometry"), xw, res, pop_col="POP20", adult_col=None)
        return blocks, xw, hexes, res

    def test_half_water_block_population_kept_on_land_hexes(self, result):
        blocks, xw, hexes, _ = result
        a_cells = xw[xw["GEOID20"] == "A"]
        assert a_cells["pop_fraction"].sum() == pytest.approx(1.0)
        land_half = box(X0, Y0, X0 + 1000, Y0 + 1000)
        water_half = box(X0 + 1000, Y0, X0 + 2000, Y0 + 1000)
        polys = hex_polygons(a_cells["h3id"], crs=CRS)
        for h3id, poly in polys.items():
            # Every hex that gets A's residents touches A's land half.
            assert poly.intersection(land_half).area > 0, h3id
        # Hexes lying wholly in A's water half get none of A's residents.
        unclipped = build_crosswalk(blocks.loc[blocks.GEOID20 == "A", ["GEOID20", "geometry"]], 9)
        all_polys = hex_polygons(unclipped["h3id"], crs=CRS)
        water_only = [
            h
            for h, p in all_polys.items()
            if p.intersection(water_half).area > 0 and p.intersection(land_half).area == 0
        ]
        assert water_only, "fixture should have hexes over the water half"
        assert not set(water_only) & set(a_cells["h3id"])
        # The share of A's residents in each hex equals its share of A's land.
        for h3id, frac in a_cells.set_index("h3id")["pop_fraction"].items():
            assert frac == pytest.approx(polys[h3id].intersection(land_half).area / 1e6, rel=1e-6)

    def test_totals_preserved_including_fallback(self, result):
        blocks, xw, hexes, _ = result
        assert hexes["POP20"].sum() == pytest.approx(blocks["POP20"].sum())
        # The all-water block B still places its 7 residents (original geometry).
        b = xw[xw["GEOID20"] == "B"]
        assert len(b) > 0 and b["pop_fraction"].sum() == pytest.approx(1.0)

    def test_generate_with_water(self, tmp_path):
        from h3_utils import generate_h3_crosswalks

        path = tmp_path / "blocks.parquet"
        _blocks().to_parquet(path)
        diag: dict = {}
        written = generate_h3_crosswalks(
            path, tmp_path, "23", [9], diagnostics=diag, water=_water()
        )
        xw = pd.read_parquet(written[9])
        assert diag["land_clip"]["n_clipped"] >= 1
        assert set(xw["GEOID20"]) == {"A", "B", "C", "D"}
        assert np.allclose(xw.groupby("GEOID20")["pop_fraction"].sum(), 1.0)


def _towns():
    return gpd.GeoDataFrame(
        {
            "GEOID": ["1", "2"],
            "NAME": ["Alpha", "Beta"],
            "NAMELSAD": ["Alpha town", "Beta city"],
            "CLASSFP": ["T1", "C5"],
            "label_x": [X0 + 500, X0 + 1500],
            "label_y": [Y0 + 500, Y0 + 500],
        },
        geometry=[box(X0, Y0, X0 + 1000, Y0 + 1000), box(X0 + 1000, Y0, X0 + 2000, Y0 + 1000)],
        crs=CRS,
    )


class TestRegistry:
    def test_builtin_layers(self):
        assert {"towns", "water"} <= set(ref.REGISTRY)
        assert "roads" not in ref.REGISTRY  # planned, not implemented
        assert ref.get_layer("water").zorder > ref.get_layer("towns").zorder

    def test_unknown_layer(self):
        with pytest.raises(KeyError, match="unknown reference layer"):
            ref.get_layer("roads")

    def test_bad_scale(self):
        fig, ax = plt.subplots()
        with pytest.raises(ValueError, match="scale"):
            ref.draw_reference_layers(ax, ["towns"], scale="city", loaded={"towns": _towns()})
        plt.close(fig)

    def test_new_layer_is_one_register_call(self, monkeypatch):
        monkeypatch.setattr(ref, "REGISTRY", dict(ref.REGISTRY))
        drawn = []

        def draw(ax, gdf, scale, zorder):
            drawn.append(("roads", len(gdf), scale, zorder))

        ref.register(
            ref.ReferenceLayer(
                name="roads",
                inputs=(),
                build=lambda paths, scale: _towns(),
                draw=draw,
                legend=lambda scale: "roads-handle",
                zorder=3.5,
            )
        )
        fig, ax = plt.subplots()
        water = gpd.GeoDataFrame(geometry=[box(X0 + 1500, Y0, X0 + 3000, Y0 + 900)], crs=CRS)
        handles = ref.draw_reference_layers(
            ax,
            ["water", "roads", "towns"],
            scale="inset",
            loaded={"towns": _towns(), "water": water, "roads": _towns()},
        )
        plt.close(fig)
        assert drawn == [("roads", 2, "inset", 3.5)]
        labels = [getattr(h, "get_label", lambda h=h: h)() for h in handles]
        # Legend order follows zorder: towns (3), roads (3.5), water (4).
        assert labels == ["Town boundary", "roads-handle", "Water"]

    def test_bounds_filter(self):
        fig, ax = plt.subplots()
        n_before = len(ax.collections)
        ref.draw_reference_layers(
            ax, ["towns"], scale="state", bounds=(0, 0, 10, 10), loaded={"towns": _towns()}
        )
        assert len(ax.collections) == n_before  # nothing inside the bounds
        plt.close(fig)

    def test_cache_path_keyed_on_inputs(self):
        p_state = ref.cache_path("water", "state")
        p_inset = ref.cache_path("water", "inset")
        assert p_state != p_inset
        assert p_state.parent == ref.CACHE_DIR
        assert str(p_state).startswith(str(ref.REPO / "data"))


class TestInsetHelpers:
    def test_town_frame_buffer_and_aspect(self):
        b = ref.town_frame(["Alpha"], towns=_towns(), buffer_m=100, exclude_water=False)
        assert b == pytest.approx((X0 - 100, Y0 - 100, X0 + 1100, Y0 + 1100))
        b = ref.town_frame(
            ["Alpha", "Beta"], towns=_towns(), buffer_m=0, aspect=1.0, exclude_water=False
        )
        assert (b[2] - b[0]) == pytest.approx(b[3] - b[1])
        assert b[0] == pytest.approx(X0) and b[2] == pytest.approx(X0 + 2000)

    def test_town_frame_unknown(self):
        with pytest.raises(ValueError, match="matches 0"):
            ref.town_frame(["Gamma"], towns=_towns(), exclude_water=False)

    def test_label_towns_skips_outside_frame(self):
        fig, ax = plt.subplots()
        bounds = (X0, Y0, X0 + 1000, Y0 + 1000)
        ax.set_xlim(bounds[0], bounds[2])
        ax.set_ylim(bounds[1], bounds[3])
        empty = gpd.GeoDataFrame(geometry=[], crs=CRS)
        done = ref.label_towns(
            ax, ["Alpha", "Beta"], towns=_towns(), bounds=bounds, water=empty, fontsize=6
        )
        plt.close(fig)
        assert done == ["Alpha"]

    def test_label_towns_uses_visible_part_of_town_partly_in_frame(self):
        fig, ax = plt.subplots(figsize=(6, 3))
        # Frame covers Alpha and the west 40% of Beta; Beta's own label point is outside.
        bounds = (X0, Y0, X0 + 1400, Y0 + 1000)
        ax.set_xlim(bounds[0], bounds[2])
        ax.set_ylim(bounds[1], bounds[3])
        empty = gpd.GeoDataFrame(geometry=[], crs=CRS)
        done = ref.label_towns(
            ax, ["Beta"], towns=_towns(), bounds=bounds, water=empty, fontsize=6, margin=0.0
        )
        x = ax.texts[0].get_position()[0]
        plt.close(fig)
        assert done == ["Beta"]
        assert X0 + 1000 < x < X0 + 1400

    def test_label_towns_skips_collisions_in_priority_order(self):
        towns = _towns()
        far = towns.iloc[[0]].assign(NAME="Gamma", GEOID="3", label_y=Y0 + 100)
        near = towns.iloc[[0]].assign(NAME="Delta", GEOID="4", label_x=X0 + 520)
        towns = pd.concat([towns, far, near], ignore_index=True)
        fig, ax = plt.subplots(figsize=(6, 6))
        ax.set_xlim(X0, X0 + 2000)
        ax.set_ylim(Y0, Y0 + 1000)
        taken: list = []
        first = ref.label_towns(ax, ["Alpha"], towns=towns, fontsize=8, taken=taken)
        rest = ref.label_towns(ax, ["Delta", "Gamma", "Beta"], towns=towns, fontsize=8, taken=taken)
        n_texts = len(ax.texts)
        plt.close(fig)
        assert first == ["Alpha"]
        # Delta's label sits 20 m from Alpha's: it collides and is skipped (and removed).
        assert rest == ["Gamma", "Beta"]
        assert n_texts == 3 and len(taken) == 3

    def test_label_towns_skips_label_running_off_the_axes(self):
        fig, ax = plt.subplots(figsize=(2, 2))
        ax.set_xlim(X0 + 400, X0 + 600)  # Alpha's point is inside, its text is wider
        ax.set_ylim(Y0 + 400, Y0 + 600)
        done = ref.label_towns(ax, ["Alpha"], towns=_towns(), fontsize=60)
        plt.close(fig)
        assert done == []


def _water_frame():
    return gpd.GeoDataFrame(
        {
            "HYDROID": ["1", "2", "3", "4", ref.MISCODED_SEA_HYDROIDS[0]],
            "MTFCC": ["H2030", "H3010", "H2051", "H2053", "H2030"],
        },
        geometry=[box(X0 + 10 * i, Y0, X0 + 10 * i + 5, Y0 + 5) for i in range(5)],
        crs=CRS,
    )


class TestSeaFilter:
    def test_state_drops_sea_inset_keeps_it(self):
        w = _water_frame()
        state = ref.select_water(w, "state")
        inset = ref.select_water(w, "inset")
        assert state["HYDROID"].tolist() == ["1", "2"]  # lake and river stay
        assert inset["HYDROID"].tolist() == w["HYDROID"].tolist()
        assert ref.SCALES["state"]["drop_sea"] and not ref.SCALES["inset"]["drop_sea"]

    def test_sea_selection(self):
        sea = ref.select_sea(_water_frame())
        assert sea["MTFCC"].tolist() == ["H2051", "H2053", "H2030"]
        assert set(ref.SEA_MTFCC) == {"H2051", "H2053"}

    def test_land_clipping_still_subtracts_the_sea(self, tmp_path):
        # read_area_water (used by land clipping) keeps every polygon, sea included.
        from h3_utils.land import read_area_water

        w = _water_frame()
        path = tmp_path / "water.gpkg"
        w.to_file(path)
        assert len(read_area_water([path], crs=CRS)) == len(w)

    def test_sea_mask_layer_registered_without_legend(self):
        layer = ref.get_layer("sea_mask")
        assert layer.legend is None
        assert layer.zorder > ref.get_layer("water").zorder

    def test_cache_key_changes_with_build_version(self, monkeypatch):
        a = ref.cache_path("water", "state")
        monkeypatch.setattr(ref, "BUILD_VERSION", ref.BUILD_VERSION + 1)
        assert ref.cache_path("water", "state") != a


class TestTigerSpecs:
    def test_specs(self):
        specs = fi.tiger_reference_specs()
        assert len(specs) == 17
        assert specs[0].url.endswith("/TIGER2020/COUSUB/tl_2020_23_cousub.zip")
        water = [s for s in specs if s.name.startswith("tiger2020_areawater_")]
        assert [s.name[-5:] for s in water] == [f"23{c:03d}" for c in range(1, 32, 2)]
        assert all("/AREAWATER/tl_2020_23" in s.url for s in water)
        assert len({s.subdir for s in specs}) == len(specs)  # each file its own folder
        assert fi.tiger_reference_specs(coastline=True)[-1].name == "tiger2020_coastline"

    def test_manifest_names_match_config(self):
        from config.inputs import AREAWATER_INPUTS, COUSUB_INPUT

        names = {s.name for s in fi.tiger_reference_specs()}
        assert names == {COUSUB_INPUT, *AREAWATER_INPUTS}

    def test_snapshot_pins_each_file(self, tmp_path):
        class Resp:
            def __init__(self, body):
                self.body = body
                self.status_code = 200

            def raise_for_status(self):
                pass

            def iter_content(self, n):
                yield self.body

        class Session:
            def get(self, url, params=None, timeout=None, stream=False):
                return Resp(url.encode())

        entries = fi.snapshot_tiger_reference(root=tmp_path, day="2026-12-06", session=Session())
        assert len(entries) == 17
        manifest = fi.load_manifest(tmp_path / "data" / "manifest.toml")
        assert len(manifest) == 17
        assert all(fi.verify_entry(e, tmp_path)[0] for e in manifest)
        # Second run: already pinned and verified, so nothing is downloaded again.
        again = fi.snapshot_tiger_reference(root=tmp_path, day="2026-12-06", session=None)
        assert [e["sha256"] for e in again] == [e["sha256"] for e in entries]
