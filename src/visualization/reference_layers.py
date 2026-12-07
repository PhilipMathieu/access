"""Map reference layers: town boundaries and water (refresh S7c).

A small registry of backdrop layers for the static maps. Each layer names its
pinned manifest inputs, how to build a simplified copy in the map CRS (cached
as GeoParquet under ``data/reference_layers/``, which is gitignored) and how to
draw it. Figures ask for layers by name::

    from visualization import reference_layers as ref

    handles = ref.draw_reference_layers(ax, ["towns", "water"], scale="inset", bounds=frame)

Drawing order comes from each layer's ``zorder``, not from the list order, so
a figure can pass the names in any order. Data layers (hexes, tracts) draw at
the matplotlib default (zorder 1-2); town lines sit above them and water above
the town lines, so a town line that crosses a lake or runs out to the state's
sea boundary is hidden under the water fill.

Adding a layer is one :func:`register` call. Major roads are planned (TIGER
2020 ``PRISECROADS``) but not fetched or drawn yet; see the ``roads`` note at
the end of this module.

Colours. Water is a desaturated grey-blue (``WATER_FILL``) chosen against the
``Blues`` access ramp and the "No residents" grey ``#e4e4e4``: its CIE76
distance is about 10 from the nearest ramp colour and about 10 from the
no-residents grey, and its chroma (about 3) is far below the ramp's (8 or
more), so water reads as grey rather than as a low access share. Town lines
are thin and neutral.
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from config.inputs import AREAWATER_INPUTS, COUSUB_INPUT, input_path, load_manifest  # noqa: E402

MAP_CRS = "EPSG:26919"
CACHE_DIR = REPO / "data" / "reference_layers"

# Per scale: simplification tolerance (metres), smallest water body kept (km²), and
# whether the sea is left out of the ``water`` layer (refresh S7d, decision 14: on the
# statewide maps the coastline is the map edge; insets keep the sea).
SCALES = {
    "state": {"simplify": 60.0, "min_water_km2": 0.05, "drop_sea": True},
    "inset": {"simplify": 4.0, "min_water_km2": 0.0, "drop_sea": False},
}
# Bump when a build function changes, so cached layers are rebuilt (S7d: 2).
BUILD_VERSION = 3
# TIGER MTFCC codes for the sea: H2051 bay/estuary/gulf/sound, H2053 ocean/sea.
SEA_MTFCC = ("H2051", "H2053")
# TIGER 2020 codes five open-sea areas as H2030 (lake/pond). Without them the
# statewide maps showed grey-blue blobs offshore once the sea was dropped (S7d).
# Rule used to find them: MTFCC H2030, touches an H2051/H2053 polygon, at least
# 5 km², and more than half of it outside the blocks with land. Neighbouring
# towns in brackets. They are treated as sea for display only.
MISCODED_SEA_HYDROIDS = (
    "1101563613057",  # 130.7 km² (Cutler, Machiasport, Roque Bluffs, Jonesport)
    "1102279877022",  # 54.0 km², West Penobscot Bay (Islesboro, Lincolnville, Northport)
    "1104692393864",  # 28.9 km², "Higgins Crk" (Scarborough, Cape Elizabeth)
    "110469404578",  # 16.1 km² (Owls Head, South Thomaston, St. George)
    "110456032354",  # 5.6 km² (Harpswell)
)
SEA_FILL = "white"  # the figure background: the sea mask reads as "off the map"

WATER_FILL = "#c5cdd3"  # desaturated grey-blue; see the module docstring
WATER_EDGE = "#9aa6ae"
TOWN_LINE = "#6f6f6f"
TOWN_LABEL = "#333333"

# Map scale -> line widths (points).
TOWN_LW = {"state": 0.18, "inset": 0.55}
WATER_EDGE_LW = {"state": 0.0, "inset": 0.3}


@dataclass(frozen=True)
class ReferenceLayer:
    """One backdrop layer.

    Attributes:
        name: Registry key, used in ``draw_reference_layers(ax, [name, ...])``.
        inputs: Manifest entry names the layer is built from.
        build: ``build(paths, scale)`` returns a GeoDataFrame in ``MAP_CRS``,
            already simplified for ``scale``. ``paths`` maps input names to files.
        draw: ``draw(ax, gdf, scale)`` draws the (bounds-clipped) layer.
        legend: ``legend(scale)`` returns a legend handle, or None.
        zorder: Drawing order; data layers sit at 1-2.
    """

    name: str
    inputs: tuple[str, ...]
    build: Callable[[dict[str, Path], str], gpd.GeoDataFrame]
    draw: Callable[..., None]
    legend: Callable[[str], object] | None = None
    zorder: float = 3.0
    description: str = field(default="", compare=False)


REGISTRY: dict[str, ReferenceLayer] = {}


def register(layer: ReferenceLayer) -> ReferenceLayer:
    """Add (or replace) a layer in the registry."""
    REGISTRY[layer.name] = layer
    return layer


def get_layer(name: str) -> ReferenceLayer:
    if name not in REGISTRY:
        raise KeyError(f"unknown reference layer {name!r}; known: {sorted(REGISTRY)}")
    return REGISTRY[name]


# ------------------------------------------------------------------ cache


def _check_scale(scale: str) -> None:
    if scale not in SCALES:
        raise ValueError(f"scale must be one of {tuple(SCALES)}, got {scale!r}")


def cache_path(name: str, scale: str, manifest: Path | None = None) -> Path:
    """Cache file for one layer and scale, keyed on its inputs' pinned SHA-256s."""
    layer = get_layer(name)
    entries = load_manifest(manifest) if manifest else load_manifest()
    digest = hashlib.sha256()
    for n in layer.inputs:
        digest.update(f"{n}:{entries[n]['sha256']};".encode())
    digest.update(repr(SCALES[scale]).encode())
    digest.update(f"build:{BUILD_VERSION}".encode())
    return CACHE_DIR / f"{name}_{scale}_{digest.hexdigest()[:12]}.parquet"


def load_layer(name: str, scale: str = "state", refresh: bool = False) -> gpd.GeoDataFrame:
    """Simplified layer in ``MAP_CRS``, built from its pinned inputs on first use."""
    _check_scale(scale)
    layer = get_layer(name)
    path = cache_path(name, scale)
    if path.exists() and not refresh:
        return gpd.read_parquet(path)
    gdf = layer.build({n: input_path(n) for n in layer.inputs}, scale)
    path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(path, index=False)
    return gdf


# ------------------------------------------------------------------ drawing


def draw_reference_layers(
    ax,
    layers: Sequence[str] = ("towns", "water"),
    scale: str = "state",
    bounds: Sequence[float] | None = None,
    loaded: dict[str, gpd.GeoDataFrame] | None = None,
) -> list:
    """Draw the named layers on ``ax`` and return their legend handles.

    Args:
        ax: Matplotlib axes in ``MAP_CRS``.
        layers: Registry names, e.g. ``["towns", "water"]`` (later: ``"roads"``).
        scale: ``"state"`` or ``"inset"`` (simplification and line widths).
        bounds: Optional ``(xmin, ymin, xmax, ymax)`` in ``MAP_CRS``; features
            outside are skipped.
        loaded: Optional pre-loaded GeoDataFrames by name (used by tests and to
            avoid re-reading the cache).
    """
    _check_scale(scale)
    handles = []
    for name in sorted(dict.fromkeys(layers), key=lambda n: get_layer(n).zorder):
        layer = get_layer(name)
        gdf = (loaded or {}).get(name)
        if gdf is None:
            gdf = load_layer(name, scale)
        if bounds is not None:
            xmin, ymin, xmax, ymax = bounds
            gdf = gdf.cx[xmin:xmax, ymin:ymax]
        layer.draw(ax, gdf, scale, zorder=layer.zorder)
        if layer.legend is not None:
            h = layer.legend(scale)
            if h is not None:
                handles.append(h)
    return handles


# ------------------------------------------------------------------ towns


def _read_towns(path: Path) -> gpd.GeoDataFrame:
    towns = gpd.read_file(
        str(path), columns=["GEOID", "NAME", "NAMELSAD", "CLASSFP", "INTPTLAT", "INTPTLON"]
    )
    return towns.to_crs(MAP_CRS)


def build_towns(paths: dict[str, Path], scale: str) -> gpd.GeoDataFrame:
    """County subdivisions (towns, cities, plantations, unorganized territories).

    Polygons are coverage-simplified so neighbouring towns keep a shared edge.
    ``label_x``/``label_y`` is a point inside the town's largest piece of land
    (towns run out to the state's sea boundary, so TIGER's own internal point
    can fall in the water).
    """
    from h3_utils.land import clip_to_land, read_area_water_frame

    towns = _read_towns(paths[COUSUB_INPUT])
    geoms = shapely.make_valid(towns.geometry.to_numpy())
    tol = SCALES[scale]["simplify"]
    try:
        simple = shapely.coverage_simplify(geoms, tol, simplify_boundary=True)
    except Exception:  # not a valid coverage: fall back to per-polygon simplification
        simple = shapely.simplify(geoms, tol, preserve_topology=True)
    water_frame = read_area_water_frame([paths[n] for n in AREAWATER_INPUTS], crs=MAP_CRS)
    water = water_frame.geometry
    land = clip_to_land(towns, water, area_crs=MAP_CRS).geometry.to_numpy()
    if SCALES[scale]["drop_sea"]:
        # No sea on this scale's maps: cut the towns back to the coast, so their
        # lines do not run out to the state's sea boundary.
        sea = shapely.union_all(shapely.make_valid(select_sea(water_frame).geometry.to_numpy()))
        simple = shapely.make_valid(shapely.difference(simple, sea))
    pts = []
    for g in land:
        parts = list(shapely.get_parts(g))
        biggest = max(parts, key=lambda p: p.area) if parts else g
        pts.append(shapely.point_on_surface(biggest))
    out = gpd.GeoDataFrame(
        towns[["GEOID", "NAME", "NAMELSAD", "CLASSFP"]].reset_index(drop=True),
        geometry=gpd.GeoSeries(simple, crs=MAP_CRS),
    )
    out["label_x"] = shapely.get_x(np.array(pts, dtype=object))
    out["label_y"] = shapely.get_y(np.array(pts, dtype=object))
    return out


def draw_towns(ax, gdf: gpd.GeoDataFrame, scale: str, zorder: float = 3.0) -> None:
    if len(gdf):
        gdf.boundary.plot(ax=ax, color=TOWN_LINE, linewidth=TOWN_LW[scale], zorder=zorder)


def towns_legend(scale: str):
    from matplotlib.lines import Line2D

    return Line2D([], [], color=TOWN_LINE, lw=max(TOWN_LW[scale], 0.6), label="Town boundary")


# ------------------------------------------------------------------ water


def select_water(water: gpd.GeoDataFrame, scale: str) -> gpd.GeoDataFrame:
    """AREAWATER polygons drawn in the ``water`` layer at ``scale``.

    At a scale with ``drop_sea`` (``state``), the sea (MTFCC H2051 and H2053) is
    left out, so the coastline is the map edge; lakes, ponds and rivers stay.
    Display only: land clipping of blocks (``h3_utils.land``) still subtracts all
    water, sea included.
    """
    _check_scale(scale)
    if not SCALES[scale]["drop_sea"]:
        return water
    return water[~is_sea(water)]


def is_sea(water: gpd.GeoDataFrame) -> pd.Series:
    """Sea polygons: MTFCC H2051 or H2053, plus the H2030 polygons TIGER mis-codes."""
    hydro = water["HYDROID"].astype(str) if "HYDROID" in water else pd.Series("", index=water.index)
    return water["MTFCC"].isin(SEA_MTFCC) | hydro.isin(MISCODED_SEA_HYDROIDS)


def select_sea(water: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """The sea polygons (see :func:`is_sea`)."""
    return water[is_sea(water)]


def _dissolve_simplify(geoms: np.ndarray, scale: str, min_km2: float) -> gpd.GeoDataFrame:
    merged = shapely.union_all(shapely.make_valid(geoms)) if len(geoms) else shapely.Polygon()
    parts = [p for p in shapely.get_parts(merged) if isinstance(p, shapely.Polygon)]
    parts = [p for p in parts if p.area >= min_km2 * 1e6]
    simple = shapely.simplify(np.array(parts, dtype=object), SCALES[scale]["simplify"])
    simple = simple[~shapely.is_empty(simple)]
    return gpd.GeoDataFrame(
        {"area_km2": shapely.area(simple) / 1e6}, geometry=gpd.GeoSeries(simple, crs=MAP_CRS)
    )


def build_water(paths: dict[str, Path], scale: str) -> gpd.GeoDataFrame:
    """TIGER AREAWATER for all 16 counties, dissolved and simplified.

    At ``state`` scale, the sea is left out (:func:`select_water`) and water
    bodies under ``min_water_km2`` are dropped (they are below a pixel at 200 dpi).
    """
    from h3_utils.land import read_area_water_frame

    water = read_area_water_frame([paths[n] for n in AREAWATER_INPUTS], crs=MAP_CRS)
    water = select_water(water, scale)
    return _dissolve_simplify(water.geometry.to_numpy(), scale, SCALES[scale]["min_water_km2"])


def build_sea(paths: dict[str, Path], scale: str) -> gpd.GeoDataFrame:
    """The sea (MTFCC H2051 and H2053), dissolved and simplified: a mask for coastal maps."""
    from h3_utils.land import read_area_water_frame

    water = read_area_water_frame([paths[n] for n in AREAWATER_INPUTS], crs=MAP_CRS)
    return _dissolve_simplify(select_sea(water).geometry.to_numpy(), scale, 0.0)


def draw_sea_mask(ax, gdf: gpd.GeoDataFrame, scale: str, zorder: float = 4.5) -> None:  # noqa: ARG001
    """Paint the sea in the background colour, hiding the seaward edges of coastal hexes."""
    if len(gdf):
        gdf.plot(ax=ax, facecolor=SEA_FILL, edgecolor="none", linewidth=0, zorder=zorder)


def draw_water(ax, gdf: gpd.GeoDataFrame, scale: str, zorder: float = 4.0) -> None:
    if len(gdf):
        gdf.plot(
            ax=ax,
            facecolor=WATER_FILL,
            edgecolor=WATER_EDGE if WATER_EDGE_LW[scale] else "none",
            linewidth=WATER_EDGE_LW[scale],
            zorder=zorder,
        )


def water_legend(scale: str):  # noqa: ARG001 (same signature as other legends)
    from matplotlib.patches import Patch

    return Patch(facecolor=WATER_FILL, edgecolor=WATER_EDGE, lw=0.4, label="Water")


register(
    ReferenceLayer(
        name="towns",
        inputs=(COUSUB_INPUT, *AREAWATER_INPUTS),  # water: to place labels on land
        build=build_towns,
        draw=draw_towns,
        legend=towns_legend,
        zorder=3.0,
        description="TIGER 2020 county subdivisions: thin neutral lines",
    )
)
register(
    ReferenceLayer(
        name="sea_mask",
        inputs=AREAWATER_INPUTS,
        build=build_sea,
        draw=draw_sea_mask,
        legend=None,
        zorder=4.5,
        description=(
            "TIGER 2020 sea (MTFCC H2051/H2053) in the background colour: with the sea "
            "left out of `water` at state scale, it hides the seaward edges of coastal hexes"
        ),
    )
)
register(
    ReferenceLayer(
        name="water",
        inputs=AREAWATER_INPUTS,
        build=build_water,
        draw=draw_water,
        legend=water_legend,
        zorder=4.0,
        description="TIGER 2020 area water: pale grey-blue fill (no sea at state scale)",
    )
)

# Roads (planned, not implemented). To add major roads:
#   1. add a TigerSpec for TIGER2020/PRISECROADS/tl_2020_23_prisecroads.zip to
#      fetch_inputs.tiger_reference_specs and pin it (`fetch_inputs.py tiger-reference`);
#   2. add ROADS_INPUT = "tiger2020_prisecroads" to config/inputs.py;
#   3. register(ReferenceLayer(name="roads", inputs=(ROADS_INPUT,), build=build_roads,
#      draw=draw_roads, legend=roads_legend, zorder=3.5)), where build_roads reads the
#      lines, keeps MTFCC S1100/S1200, simplifies and returns them in MAP_CRS;
#   4. pass "roads" in a figure's layer list.


# ------------------------------------------------------------------ insets


def town_frame(
    names: Sequence[str],
    towns: gpd.GeoDataFrame | None = None,
    buffer_m: float = 1000.0,
    aspect: float | None = None,
    exclude_water: bool = True,
) -> tuple[float, float, float, float]:
    """Bounds (``MAP_CRS``) around the named towns' land, plus a buffer.

    Args:
        names: Town ``NAME`` values (each must match exactly one town).
        towns: Town layer (default: the ``inset`` towns layer).
        buffer_m: Margin added on every side.
        aspect: Optional width / height; the shorter side is widened to match.
        exclude_water: Frame the towns' land only (their polygons run out to
            the state's sea boundary), using the ``inset`` water layer.
    """
    towns = load_layer("towns", "inset") if towns is None else towns
    geoms = []
    for n in names:
        hit = towns[towns["NAME"] == n]
        if len(hit) != 1:
            raise ValueError(f"town {n!r} matches {len(hit)} county subdivisions")
        geoms.append(hit.geometry.iloc[0])
    geom = shapely.union_all(geoms)
    if exclude_water:
        water = load_layer("water", "inset")
        w = water[water.intersects(geom)]
        if len(w):
            geom = shapely.difference(geom, shapely.union_all(w.geometry.to_numpy()))
    xmin, ymin, xmax, ymax = geom.bounds
    xmin, ymin, xmax, ymax = xmin - buffer_m, ymin - buffer_m, xmax + buffer_m, ymax + buffer_m
    if aspect is not None:
        w, h = xmax - xmin, ymax - ymin
        if w / h < aspect:
            extra = (aspect * h - w) / 2
            xmin, xmax = xmin - extra, xmax + extra
        else:
            extra = (w / aspect - h) / 2
            ymin, ymax = ymin - extra, ymax + extra
    return (float(xmin), float(ymin), float(xmax), float(ymax))


def _visible_label_point(
    geom: shapely.Geometry,
    frame: shapely.Geometry,
    water: gpd.GeoDataFrame | None,
    min_area_m2: float,
) -> shapely.Point | None:
    """A central point in the largest visible land piece of ``geom`` inside ``frame``."""
    from shapely.ops import polylabel

    vis = shapely.intersection(shapely.make_valid(geom), frame)
    if water is not None and len(water) and not vis.is_empty:
        w = water.geometry.to_numpy()
        w = w[shapely.intersects(w, vis)]
        if len(w):
            vis = shapely.difference(vis, shapely.union_all(w))
    parts = [p for p in shapely.get_parts(vis) if isinstance(p, shapely.Polygon)]
    if not parts:
        return None
    biggest = max(parts, key=lambda p: p.area)
    if biggest.area < min_area_m2:
        return None
    pt = polylabel(biggest, tolerance=max(biggest.length / 500, 1.0))
    return pt if biggest.contains(pt) else shapely.point_on_surface(biggest)


def _overlaps(a, b) -> bool:
    return a.x0 < b.x1 and b.x0 < a.x1 and a.y0 < b.y1 and b.y0 < a.y1


def label_towns(
    ax,
    names: Sequence[str],
    towns: gpd.GeoDataFrame | None = None,
    fontsize: float = 8.0,
    bounds: Sequence[float] | None = None,
    margin: float = 0.06,
    taken: list | None = None,
    water: gpd.GeoDataFrame | None = None,
    min_visible_frac: float = 0.004,
    pad_px: float = 2.0,
    fontweight: str = "bold",
) -> list[str]:
    """Label towns in priority order, with a white halo, skipping collisions.

    Each town is labelled at a point inside its largest piece of land. With
    ``bounds``, a town whose label point lies outside the frame (shrunk by
    ``margin`` of its size on each side) is labelled instead inside its largest
    visible piece of land in that shrunk frame (``water`` is subtracted; default:
    the ``inset`` water layer), if that piece covers at least
    ``min_visible_frac`` of the frame; otherwise it is skipped.

    Collision check: a label's text box (in display coordinates, padded by
    ``pad_px`` for the halo) must lie inside the axes and must not overlap any
    earlier label's box; otherwise the label is removed and skipped. ``names``
    is the priority order. Pass the same ``taken`` list to several calls (e.g.
    a large-font call for the main towns, then a smaller one) to share boxes.
    Set the axes limits and aspect before calling.

    Returns:
        The labelled names, in order.
    """
    import matplotlib.patheffects as pe
    from matplotlib.transforms import Bbox

    towns = load_layer("towns", "inset") if towns is None else towns
    taken = [] if taken is None else taken
    fig = ax.figure
    renderer = fig.canvas.get_renderer()
    ax.apply_aspect()
    ax_box = ax.get_window_extent(renderer)
    frame = shrunk = None
    if bounds is not None:
        xmin, ymin, xmax, ymax = bounds
        dx, dy = margin * (xmax - xmin), margin * (ymax - ymin)
        frame = shapely.box(xmin, ymin, xmax, ymax)
        shrunk = shapely.box(xmin + dx, ymin + dy, xmax - dx, ymax - dy)
    done: list[str] = []
    for n in names:
        row = towns[towns["NAME"] == n]
        if len(row) != 1:
            raise ValueError(f"town {n!r} matches {len(row)} county subdivisions")
        r = row.iloc[0]
        x, y = float(r["label_x"]), float(r["label_y"])
        if shrunk is not None and not shrunk.contains(shapely.Point(x, y)):
            if water is None:
                water = load_layer("water", "inset")
            pt = _visible_label_point(r.geometry, shrunk, water, min_visible_frac * frame.area)
            if pt is None:
                continue
            x, y = pt.x, pt.y
        txt = ax.text(
            x,
            y,
            n,
            fontsize=fontsize,
            color=TOWN_LABEL,
            ha="center",
            va="center",
            fontweight=fontweight,
            zorder=6,
            path_effects=[pe.withStroke(linewidth=2.2, foreground="white")],
        )
        bb = txt.get_window_extent(renderer)
        bb = Bbox.from_extents(bb.x0 - pad_px, bb.y0 - pad_px, bb.x1 + pad_px, bb.y1 + pad_px)
        inside = (
            bb.x0 >= ax_box.x0 and bb.x1 <= ax_box.x1 and bb.y0 >= ax_box.y0 and bb.y1 <= ax_box.y1
        )
        if not inside or any(_overlaps(bb, t) for t in taken):
            txt.remove()
            continue
        taken.append(bb)
        done.append(n)
    return done


def layer_table() -> pd.DataFrame:
    """Registered layers (for READMEs and reports)."""
    return pd.DataFrame(
        [
            {
                "name": lyr.name,
                "inputs": len(lyr.inputs),
                "zorder": lyr.zorder,
                "description": lyr.description,
            }
            for lyr in REGISTRY.values()
        ]
    )
