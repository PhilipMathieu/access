"""Block-to-H3 crosswalk on the h3 v4 API.

For each census block, the candidate cells are every cell the block overlaps
(``h3.h3shape_to_cells_experimental(..., contain="overlap")``). Each candidate
hexagon is intersected with the block in an equal-area CRS (EPSG:26919 by
default) and the intersection area, divided by the block's area, is that
cell's share of the block. Zero-area slivers are dropped and each block's
fractions are renormalized to sum to 1.

There is no sub-block population, so ``pop_fraction`` equals
``area_fraction``: a block's residents are spread over its cells by area.
"""

import logging
from collections.abc import Iterable
from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import shapely

from config.defaults import DEFAULT_EQUAL_AREA_CRS, DEFAULT_H3_RESOLUTIONS_MAP

logger = logging.getLogger(__name__)

GEOGRAPHIC_CRS = "EPSG:4326"
CROSSWALK_COLUMNS = ["GEOID20", "h3id", "res", "area_fraction", "pop_fraction"]
DEFAULT_SLIVER_TOLERANCE = 1e-9
DEFAULT_REPAIR_TOLERANCE = 1e-6


def cells_for_geometry(geom: shapely.Geometry, res: int) -> list[str]:
    """Return every H3 cell at ``res`` that overlaps ``geom`` (lng/lat, EPSG:4326).

    Polygons, MultiPolygons and holes are handled by ``h3.geo_to_h3shape``,
    which reads the shapely ``__geo_interface__``.
    """
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, shapely.GeometryCollection) and not isinstance(geom, shapely.MultiPolygon):
        # make_valid can return polygons mixed with lines (e.g. land-clipped blocks
        # after reprojection); only the polygonal parts have area.
        cells: set[str] = set()
        for part in shapely.get_parts(geom):
            if isinstance(
                part, (shapely.Polygon, shapely.MultiPolygon, shapely.GeometryCollection)
            ):
                cells.update(cells_for_geometry(part, res))
        return sorted(cells)
    if not isinstance(geom, (shapely.Polygon, shapely.MultiPolygon)):
        return []
    shape = h3.geo_to_h3shape(geom)
    return list(h3.h3shape_to_cells_experimental(shape, res, contain="overlap"))


def hex_polygons(h3ids: Iterable[str], crs: str = GEOGRAPHIC_CRS) -> gpd.GeoSeries:
    """Build hexagon polygons for ``h3ids`` from ``h3.cell_to_boundary``.

    Returns a GeoSeries indexed by h3id, in ``crs`` (EPSG:4326 by default).
    """
    ids = list(h3ids)
    # cell_to_boundary returns (lat, lng) pairs; shapely wants (x=lng, y=lat).
    polys = [shapely.Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(c)]) for c in ids]
    series = gpd.GeoSeries(polys, index=pd.Index(ids, name="h3id"), crs=GEOGRAPHIC_CRS)
    return series if crs == GEOGRAPHIC_CRS else series.to_crs(crs)


def build_crosswalk(
    blocks: gpd.GeoDataFrame,
    res: int,
    geoid_col: str = "GEOID20",
    area_crs: str = DEFAULT_EQUAL_AREA_CRS,
    sliver_tolerance: float = DEFAULT_SLIVER_TOLERANCE,
    repair_tolerance: float = DEFAULT_REPAIR_TOLERANCE,
    max_repair_rounds: int = 3,
) -> pd.DataFrame:
    """Build the block-to-hex crosswalk at one resolution.

    Args:
        blocks: Block polygons with a ``geoid_col`` column and a CRS.
        res: H3 resolution.
        geoid_col: Block identifier column (default ``GEOID20``).
        area_crs: Equal-area CRS for intersections (default EPSG:26919).
        sliver_tolerance: Pieces whose share of the block is at or below this
            are dropped before renormalizing.
        repair_tolerance: Blocks whose raw fractions miss 1 by more than this
            get the neighbours of their cells added as candidates (up to
            ``max_repair_rounds`` times), since h3's overlap mode can miss an
            edge cell.
        max_repair_rounds: Rounds of neighbour repair.

    Returns:
        DataFrame with ``GEOID20``, ``h3id``, ``res``, ``area_fraction`` and
        ``pop_fraction``; each block's fractions sum to 1. ``attrs`` holds
        diagnostics: ``max_raw_deviation`` (largest ``|sum - 1|`` of the
        unnormalized fractions over blocks, after neighbour repair),
        ``max_raw_deviation_overlap`` (the same before repair),
        ``n_blocks_repaired``, ``n_slivers_dropped`` and ``n_blocks``.
    """
    if blocks.crs is None:
        raise ValueError("blocks must have a CRS")
    if blocks[geoid_col].duplicated().any():
        raise ValueError(f"{geoid_col} must be unique")

    geoids = blocks[geoid_col].astype(str).to_numpy()
    geoms_ll = blocks.geometry.to_crs(GEOGRAPHIC_CRS)
    geoms_ll = shapely.make_valid(geoms_ll.to_numpy())
    geoms_eq = shapely.make_valid(blocks.geometry.to_crs(area_crs).to_numpy())

    # Candidate (block, cell) pairs. One h3 call per block; everything after is vectorized.
    cell_lists = [cells_for_geometry(g, res) for g in geoms_ll]
    counts = np.fromiter((len(c) for c in cell_lists), dtype=np.int64, count=len(cell_lists))
    block_idx = np.repeat(np.arange(len(cell_lists)), counts)
    pair_cells = np.array([c for cells in cell_lists for c in cells], dtype=object)

    block_area = shapely.area(geoms_eq)

    def pair_fractions(b_idx: np.ndarray, cells: np.ndarray) -> pd.DataFrame:
        unique_cells, cell_idx = np.unique(cells, return_inverse=True)
        hexes_eq = hex_polygons(unique_cells, crs=area_crs).to_numpy()
        inter_area = shapely.area(shapely.intersection(geoms_eq[b_idx], hexes_eq[cell_idx]))
        return pd.DataFrame(
            {"block": b_idx, "h3id": cells.astype(str), "raw": inter_area / block_area[b_idx]}
        )

    def raw_sums(p: pd.DataFrame) -> pd.Series:
        return p.groupby("block")["raw"].sum().reindex(range(len(geoids)), fill_value=0.0)

    pairs = pair_fractions(block_idx, pair_cells)
    raw_sum = raw_sums(pairs)
    max_dev_overlap = float(np.abs(raw_sum.to_numpy() - 1.0).max()) if len(raw_sum) else 0.0

    # h3's experimental "overlap" mode can miss a cell along a block's edge (seen on
    # 4 of Maine's 47,138 TIGER blocks with h3 4.5.1). For any block whose fractions
    # fall short, add the neighbours of its cells and intersect again.
    repaired: set[int] = set()
    for _ in range(max_repair_rounds):
        bad = np.flatnonzero(np.abs(raw_sum.to_numpy() - 1.0) > repair_tolerance)
        if not len(bad):
            break
        have = pairs.groupby("block")["h3id"].agg(set)
        new_b, new_c = [], []
        for b in bad:
            cells = have.get(b, set())
            ring = set().union(*(h3.grid_disk(c, 1) for c in cells)) - cells if cells else set()
            new_b += [b] * len(ring)
            new_c += sorted(ring)
        if not new_b:
            break
        extra = pair_fractions(np.array(new_b, dtype=np.int64), np.array(new_c, dtype=object))
        extra = extra[extra["raw"] > 0]
        pairs = pd.concat([pairs, extra], ignore_index=True)
        repaired.update(int(b) for b in bad)
        raw_sum = raw_sums(pairs)
    max_dev = float(np.abs(raw_sum.to_numpy() - 1.0).max()) if len(raw_sum) else 0.0

    keep = pairs["raw"] > sliver_tolerance
    n_dropped = int((~keep).sum())
    pairs = pairs[keep].copy()

    missing = sorted(set(range(len(geoids))) - set(pairs["block"]))
    if missing:
        raise ValueError(
            f"{len(missing)} block(s) got no H3 cell with positive area, e.g. {geoids[missing[0]]}"
        )

    pairs["area_fraction"] = pairs["raw"] / pairs.groupby("block")["raw"].transform("sum")
    out = pd.DataFrame(
        {
            "GEOID20": geoids[pairs["block"].to_numpy()],
            "h3id": pairs["h3id"].to_numpy(),
            "res": np.int8(res),
            "area_fraction": pairs["area_fraction"].to_numpy(),
        }
    )
    out["pop_fraction"] = out["area_fraction"]
    out = out.sort_values(["GEOID20", "h3id"], ignore_index=True)
    out.attrs.update(
        {
            "max_raw_deviation": max_dev,
            "max_raw_deviation_overlap": max_dev_overlap,
            "n_blocks_repaired": len(repaired),
            "n_slivers_dropped": n_dropped,
            "n_blocks": len(geoids),
        }
    )
    logger.info(
        f"H3 res {res}: {len(geoids):,} blocks -> {len(out):,} block-cell pairs, "
        f"{out['h3id'].nunique():,} cells; max pre-normalization deviation {max_dev:.3g} "
        f"({max_dev_overlap:.3g} before repairing {len(repaired)} block(s)), "
        f"{n_dropped} sliver(s) dropped"
    )
    return out


def crosswalk_path(output_dir: str | Path, state_fips: str, res: int) -> Path:
    """Path of the crosswalk parquet for one state and resolution."""
    return Path(output_dir) / f"tl_2020_{state_fips}_tabblock20_h3_{res}.parquet"


def read_blocks(blocks_path: str | Path) -> gpd.GeoDataFrame:
    """Read block polygons from GeoParquet or any file GDAL reads (shapefile zip, GeoJSON)."""
    if str(blocks_path).endswith(".parquet"):
        return gpd.read_parquet(str(blocks_path))
    return gpd.read_file(str(blocks_path))


def generate_h3_crosswalks(
    blocks_path: str | Path,
    output_dir: str | Path,
    state_fips: str,
    resolutions: Iterable[int] = DEFAULT_H3_RESOLUTIONS_MAP,
    area_crs: str = DEFAULT_EQUAL_AREA_CRS,
    diagnostics: dict | None = None,
    water: gpd.GeoSeries | None = None,
) -> dict[int, Path]:
    """Build and write the block-to-hex crosswalk at each resolution (pipeline step 5).

    Writes ``{output_dir}/tl_2020_{state_fips}_tabblock20_h3_{res}.parquet``.
    When ``diagnostics`` is a dict, it is filled with ``{res: stats}``, where
    ``stats`` holds each crosswalk's ``attrs`` plus ``n_pairs`` and ``n_cells``,
    and, when ``water`` is given, ``{"land_clip": stats}`` from
    :func:`h3_utils.land.clip_to_land`.

    Args:
        water: Water polygons (TIGER AREAWATER). When given, blocks are clipped
            to land first, so residents are spread over land only.

    Returns:
        Mapping of resolution to the parquet path written.
    """
    raw = read_blocks(blocks_path)
    keep = ["GEOID20", "geometry"] + (["POP20"] if "POP20" in raw.columns else [])
    blocks = raw[keep]
    if water is not None:
        from .land import clip_to_land

        blocks = clip_to_land(
            blocks, water, area_crs=area_crs, pop_col="POP20" if "POP20" in keep else None
        )
        if diagnostics is not None:
            diagnostics["land_clip"] = dict(blocks.attrs)
    blocks = blocks[["GEOID20", "geometry"]]
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    written = {}
    for res in resolutions:
        xwalk = build_crosswalk(blocks, res, area_crs=area_crs)
        if diagnostics is not None:
            diagnostics[res] = {
                **xwalk.attrs,
                "n_pairs": len(xwalk),
                "n_cells": int(xwalk["h3id"].nunique()),
            }
        path = crosswalk_path(output_dir, state_fips, res)
        xwalk.to_parquet(path, index=False)
        logger.info(f"Wrote H3 res {res} crosswalk: {path}")
        written[res] = path
    return written
