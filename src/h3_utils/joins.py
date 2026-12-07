"""H3 joins and plotting utilities."""

import logging
from pathlib import Path

import geopandas as gpd
import pandas as pd

from config.defaults import DEFAULT_H3_RESOLUTION_AREA
from config.regions import RegionConfig

from .relationship import crosswalk_path, read_blocks

logger = logging.getLogger(__name__)


def h3_join(
    data_path: str | Path,
    relationship_path: str | Path | None = None,
    resolution: int = DEFAULT_H3_RESOLUTION_AREA,
    region_config: RegionConfig | None = None,
) -> pd.DataFrame:
    """Join block data with the block-to-hex crosswalk.

    Args:
        data_path: Block data (GeoParquet, shapefile/zip, GeoJSON or CSV) with ``GEOID20``.
        relationship_path: Crosswalk parquet written by pipeline step 5.
        resolution: H3 resolution, used to build the default crosswalk path.
        region_config: Used to build the default crosswalk path.

    Returns:
        DataFrame indexed by (GEOID20, h3id) with ``area_fraction``,
        ``pop_fraction`` and the block columns.
    """
    logger.info(f"Loading data from {data_path}")
    if str(data_path).endswith(".csv"):
        df = pd.read_csv(str(data_path), converters={"GEOID20": str})
    else:
        df = read_blocks(data_path)

    if relationship_path is None:
        if region_config is None:
            raise ValueError("Either relationship_path or region_config must be provided")
        reln_file = crosswalk_path(
            region_config.data_root / "blocks", region_config.state_fips, resolution
        )
    else:
        reln_file = Path(relationship_path)

    logger.info(f"Loading crosswalk from {reln_file}")
    reln = pd.read_parquet(str(reln_file))
    reln["GEOID20"] = reln["GEOID20"].astype(str)
    df["GEOID20"] = df["GEOID20"].astype(str)
    return reln.merge(df, "left", "GEOID20").set_index(["GEOID20", "h3id"])


def plot_h3_data(
    hexes: gpd.GeoDataFrame,
    column: str,
    output_path: str | Path | None = None,
    lognorm: bool = True,
    **kwargs,
):
    """Plot one column of a hex table from ``h3_utils.rollup``.

    Args:
        hexes: GeoDataFrame of hexagons (output of ``rollup``).
        column: Column to plot.
        output_path: Optional path to save the figure.
        lognorm: Use log colour normalization (default: True).
        **kwargs: Passed to ``GeoDataFrame.plot``.

    Returns:
        Matplotlib axes.
    """
    import matplotlib

    logger.info(f"Plotting H3 data for column: {column}")
    norm = matplotlib.colors.LogNorm(vmin=1, vmax=hexes[column].max()) if lognorm else None
    ax = hexes.plot(column, norm=norm, **kwargs)

    if output_path:
        logger.info(f"Saving plot to {output_path}")
        import matplotlib.pyplot as plt

        plt.savefig(str(output_path))

    return ax
