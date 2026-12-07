"""Clip census blocks to land before the block-to-hex crosswalk (refresh S7c).

TIGER 2020 blocks include water: lakes, rivers, bays and the sea out to the
state line. Spreading a block's residents over its whole area therefore draws
people over water. Subtracting the TIGER AREAWATER polygons (same vintage, same
topology as the blocks) leaves each block's land part, and the crosswalk then
spreads residents over land only.

Rules:

* Differences are computed in an equal-area CRS (EPSG:26919 by default).
* Coincident TIGER edges leave sub-square-metre slivers after the difference;
  polygon parts smaller than ``min_part_area`` (1 m²) are dropped.
* If nothing is left (the block is all water, or its land is below
  ``min_part_area``), the block keeps its original geometry so its residents
  are still placed somewhere. These "fallback" blocks are counted.

Population is never changed: only the geometry the crosswalk spreads it over.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from config.defaults import DEFAULT_EQUAL_AREA_CRS

DEFAULT_MIN_PART_AREA = 1.0  # m²: smaller land parts are slivers from coincident edges

STATUS_UNCHANGED = "unchanged"  # touches no water polygon
STATUS_CLIPPED = "clipped"  # water removed, land part kept
STATUS_FALLBACK = "fallback"  # no land part at or above the tolerance: original geometry kept


def read_area_water_frame(
    paths: Iterable[str | Path], crs: str = DEFAULT_EQUAL_AREA_CRS
) -> gpd.GeoDataFrame:
    """Read TIGER AREAWATER shapefiles (zips) into one GeoDataFrame (``HYDROID``, ``MTFCC``)."""
    frames = [gpd.read_file(str(p), columns=["HYDROID", "MTFCC"]) for p in paths]
    if not frames:
        raise ValueError("no AREAWATER files given")
    water = pd.concat(frames, ignore_index=True)
    return gpd.GeoDataFrame(water, geometry="geometry", crs=frames[0].crs).to_crs(crs)


def read_area_water(
    paths: Iterable[str | Path], crs: str = DEFAULT_EQUAL_AREA_CRS
) -> gpd.GeoSeries:
    """Read TIGER AREAWATER shapefiles (zips) into one GeoSeries in ``crs``.

    All water, sea included: land clipping always subtracts every AREAWATER polygon.
    """
    return read_area_water_frame(paths, crs).geometry


def _polygon_parts(geom: shapely.Geometry) -> list[shapely.Polygon]:
    out: list[shapely.Polygon] = []
    for part in shapely.get_parts(geom):
        if isinstance(part, shapely.Polygon):
            out.append(part)
        elif isinstance(part, (shapely.MultiPolygon, shapely.GeometryCollection)):
            out.extend(_polygon_parts(part))
    return out


def land_part(
    block: shapely.Geometry, water: shapely.Geometry, min_part_area: float = DEFAULT_MIN_PART_AREA
) -> shapely.Geometry | None:
    """``block`` minus ``water``, without parts below ``min_part_area``; None if nothing is left."""
    diff = shapely.make_valid(shapely.difference(block, water))
    parts = [p for p in _polygon_parts(diff) if p.area >= min_part_area]
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else shapely.MultiPolygon(parts)


def clip_to_land(
    blocks: gpd.GeoDataFrame,
    water: gpd.GeoSeries | gpd.GeoDataFrame,
    area_crs: str = DEFAULT_EQUAL_AREA_CRS,
    min_part_area: float = DEFAULT_MIN_PART_AREA,
    pop_col: str | None = None,
) -> gpd.GeoDataFrame:
    """Replace each block's geometry by its land part.

    Args:
        blocks: Block polygons with a CRS.
        water: Water polygons with a CRS.
        area_crs: Equal-area CRS for the difference; the result is in it.
        min_part_area: Land parts smaller than this (m² in ``area_crs``) are
            dropped; a block with none left keeps its original geometry.
        pop_col: Optional population column, used only for the diagnostics.

    Returns:
        A copy of ``blocks`` in ``area_crs`` with land-only geometry and a
        ``land_status`` column (``unchanged``, ``clipped`` or ``fallback``).
        ``attrs`` holds counts: ``n_blocks``, ``n_unchanged``, ``n_clipped``,
        ``n_fallback``, ``water_area_removed_km2`` and, with ``pop_col``,
        ``n_fallback_populated`` and ``pop_fallback``.
    """
    if blocks.crs is None or water.crs is None:
        raise ValueError("blocks and water must have a CRS")
    out = blocks.to_crs(area_crs).copy()
    geoms = shapely.make_valid(out.geometry.to_numpy())
    wser = water.geometry if isinstance(water, gpd.GeoDataFrame) else water
    wgeoms = shapely.make_valid(wser.to_crs(area_crs).to_numpy())
    wgeoms = wgeoms[~shapely.is_empty(wgeoms)]

    status = np.full(len(out), STATUS_UNCHANGED, dtype=object)
    new = geoms.copy()
    if len(wgeoms):
        b_idx, w_idx = shapely.STRtree(wgeoms).query(geoms, predicate="intersects")
        pairs = pd.DataFrame({"b": b_idx, "w": w_idx})
        for b, grp in pairs.groupby("b", sort=True):
            land = land_part(
                geoms[b], shapely.union_all(wgeoms[grp["w"].to_numpy()]), min_part_area
            )
            if land is None:
                status[b] = STATUS_FALLBACK
            else:
                new[b] = land
                status[b] = STATUS_CLIPPED
    removed = float((shapely.area(geoms) - shapely.area(new)).sum()) / 1e6
    out = out.set_geometry(gpd.GeoSeries(new, index=out.index, crs=area_crs))
    out["land_status"] = status
    fb = status == STATUS_FALLBACK
    out.attrs = {
        "n_blocks": len(out),
        "n_unchanged": int((status == STATUS_UNCHANGED).sum()),
        "n_clipped": int((status == STATUS_CLIPPED).sum()),
        "n_fallback": int(fb.sum()),
        "min_part_area_m2": min_part_area,
        "water_area_removed_km2": round(removed, 3),
    }
    if pop_col is not None and pop_col in out.columns:
        pop = out[pop_col].astype(float).to_numpy()
        out.attrs["n_fallback_populated"] = int((fb & (pop > 0)).sum())
        out.attrs["pop_fallback"] = float(pop[fb].sum())
        if "GEOID20" in out.columns:
            out.attrs["fallback_populated_geoids"] = sorted(
                out.loc[fb & (pop > 0), "GEOID20"].astype(str)
            )
    return out
