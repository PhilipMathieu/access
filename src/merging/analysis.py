"""Block analysis with census and CEJST data."""

import hashlib
import logging
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from census import Census

from config.defaults import DEFAULT_CENSUS_FIELDS, DEFAULT_CENSUS_YEAR
from config.regions import RegionConfig
from exceptions import CensusAPIError, ConfigurationError
from utils.retry import retry_on_rate_limit

logger = logging.getLogger(__name__)


def _get_cache_path(
    state_fips: str,
    fields: list[str],
    year: int,
    cache_dir: str | Path | None = None,
) -> Path:
    """Get cache file path for census data.

    Args:
        state_fips: State FIPS code
        fields: List of census field names
        year: Census year
        cache_dir: Optional cache directory (default: data/cache/census)

    Returns:
        Path to cache file
    """
    if cache_dir is None:
        # Default to data/cache/census relative to project root
        project_root = Path(__file__).parent.parent.parent
        cache_dir = project_root / "data" / "cache" / "census"
    else:
        cache_dir = Path(cache_dir)

    cache_dir.mkdir(parents=True, exist_ok=True)

    # Create cache key from parameters
    fields_str = "_".join(sorted(fields))
    cache_key = f"{state_fips}_{year}_{fields_str}"
    # Use hash to avoid filesystem issues with long filenames
    cache_hash = hashlib.md5(cache_key.encode(), usedforsecurity=False).hexdigest()  # noqa: S324

    return cache_dir / f"census_{cache_hash}.parquet"


def fetch_census_data(
    api_key: str | None = None,
    state_fips: str | int | None = None,
    fields: list[str] | None = None,
    year: int = DEFAULT_CENSUS_YEAR,
    region_config: RegionConfig | None = None,
    cache_dir: str | Path | None = None,
    refresh_cache: bool = False,
) -> pd.DataFrame:
    """Retrieve census data for blocks.

    This function uses caching to reduce API key dependency. On first run with
    an API key, data is fetched and cached. Subsequent runs can use cached data
    without an API key.

    Args:
        api_key: Census API key (optional if cached data exists)
        state_fips: State FIPS code (e.g., "23" for Maine)
        fields: List of census field names (default: P1_001N, P1_003N, P2_001N, P2_002N)
        year: Census year (default: 2020)
        region_config: Optional region configuration (used to get state_fips if provided)
        cache_dir: Optional cache directory (default: data/cache/census)
        refresh_cache: If True, force refresh from API even if cache exists

    Returns:
        DataFrame with census data and GEOID20 column

    Raises:
        ValueError: If neither api_key nor cached data is available
    """
    if fields is None:
        fields = DEFAULT_CENSUS_FIELDS

    # Get state_fips from region_config if provided
    if region_config:
        state_fips = region_config.state_fips
    elif state_fips is None:
        raise ConfigurationError("Either state_fips or region_config must be provided")

    # Ensure state_fips is string with leading zero
    state_fips = str(state_fips).zfill(2)

    # Get cache path
    cache_path = _get_cache_path(state_fips, fields, year, cache_dir)

    # Try to load from cache if not refreshing
    if not refresh_cache and cache_path.exists():
        logger.info(f"Loading census data from cache: {cache_path}")
        try:
            cached_data = pd.read_parquet(cache_path)
            logger.info(f"Loaded {len(cached_data)} census records from cache")
            return cached_data
        except Exception as e:
            logger.warning(f"Failed to load cache: {e}. Fetching from API...")

    # Need to fetch from API
    if not api_key:
        raise ConfigurationError(
            "No API key provided and no cached data found. "
            "Either provide an API key or ensure cached data exists. "
            f"Cache location: {cache_path}"
        )

    logger.info(f"Fetching census data for state FIPS: {state_fips}")
    logger.info(f"Fields: {fields}")

    c = Census(api_key)

    # Build field list with GEO_ID
    census_fields = ["GEO_ID"] + fields

    # Use get method for block-level data (state_county_block method doesn't exist)
    # The get method automatically calls _switch_endpoints to set the correct URL
    # Query format: for=block:*&in=state:XX county:*
    # Wrap API call with retry logic for rate limiting and transient failures
    @retry_on_rate_limit
    def _fetch_census_api():
        """Fetch census data from API with retry logic."""
        try:
            return c.pl.get(
                fields=census_fields,
                geo={"for": "block:*", "in": f"state:{state_fips} county:*"},
                year=year,
            )
        except Exception as e:
            error_msg = str(e).lower()
            if "rate limit" in error_msg or "429" in error_msg:
                raise CensusAPIError(f"Census API rate limit exceeded: {e}") from e
            elif "timeout" in error_msg or "connection" in error_msg:
                raise CensusAPIError(f"Census API connection error: {e}") from e
            elif "invalid" in error_msg or "400" in error_msg or "401" in error_msg:
                raise CensusAPIError(f"Census API request error: {e}") from e
            else:
                raise CensusAPIError(f"Unexpected Census API error: {e}") from e

    try:
        api_data = _fetch_census_api()
        me_census = pd.DataFrame.from_records(api_data)
    except CensusAPIError:
        # Re-raise our custom exceptions
        raise
    except Exception as e:
        # Catch any other unexpected errors
        raise CensusAPIError(f"Failed to fetch census data: {e}") from e

    # Extract GEOID20 from GEO_ID (format: 1000000US230110205001020)
    me_census["GEOID20"] = me_census["GEO_ID"].apply(lambda s: s[9:])

    logger.info(f"Retrieved {len(me_census)} census records")

    # Save to cache
    logger.info(f"Caching census data to: {cache_path}")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    me_census.to_parquet(cache_path)
    logger.info("Census data cached successfully")

    return me_census


EQUITY_FLAGS = ("TC", "SN_C")
ASSIGNMENTS = ("ceil_weighted", "largest_overlap")
DISADVANTAGED_COL = "DISADV"

RELATIONSHIP_CONVERTERS = {
    "STATE_2010": str,
    "COUNTY_2010": str,
    "TRACT_2010": str,
    "BLK_2010": str,
    "BLKSF_2010": str,
    "AREALAND_2010": float,
    "AREAWATER_2010": float,
    "BLOCK_PART_FLAG_O": str,
    "STATE_2020": str,
    "COUNTY_2020": str,
    "TRACT_2020": str,
    "BLK_2020": str,
    "BLKSF_2020": str,
    "AREALAND_2020": float,
    "AREAWATER_2020": float,
    "BLOCK_PART_FLAG_R": str,
    "AREALAND_INT": float,
    "AREAWATER_INT": float,
}


def tract_disadvantaged(tracts: pd.DataFrame, flag: str = "TC") -> pd.Series:
    """Return the tract-level disadvantaged flag as booleans.

    ``flag="TC"``: ``TC > 0`` (the v1 method, count of thresholds exceeded).
    ``flag="SN_C"``: ``SN_C == 1`` (CEJST's own "identified as disadvantaged").
    Missing values are not disadvantaged.
    """
    if flag == "TC":
        return (tracts["TC"] > 0).fillna(False).astype(bool)
    if flag == "SN_C":
        return (tracts["SN_C"] == 1).fillna(False).astype(bool)
    raise ValueError(f"flag must be one of {EQUITY_FLAGS}, got {flag!r}")


def cejst_to_blocks(
    cejst: pd.DataFrame,
    relationships: pd.DataFrame,
    flag: str = "TC",
    assignment: str = "ceil_weighted",
) -> pd.DataFrame:
    """Assign 2010-tract CEJST values to 2020 blocks.

    Args:
        cejst: Tract table with ``GEOID10``, ``TC``, ``CC`` (and ``SN_C`` when
            ``flag="SN_C"``).
        relationships: 2010->2020 block relationship rows with the string
            geography columns and ``AREALAND_*``/``AREAWATER_*`` as floats.
        flag: ``"TC"`` (``TC > 0``, default) or ``"SN_C"`` (``SN_C == 1``).
        assignment: ``"ceil_weighted"`` (default, v1): each value is the
            ``ceil`` of the area-weighted mean over the block's relationship
            rows, so any overlap with a flagged tract flags the block.
            ``"largest_overlap"``: the block takes every value from the single
            2010 tract with the largest summed ``AREALAND_INT``; ties go to the
            largest ``AREALAND_INT + AREAWATER_INT``, then to the flagged tract,
            then to the lowest ``GEOID10`` (for determinism).

    Returns:
        DataFrame indexed by ``GEOID20`` with ``TC``, ``CC`` and the boolean
        ``DISADV`` (disadvantaged under ``flag``/``assignment``).
    """
    if flag not in EQUITY_FLAGS:
        raise ValueError(f"flag must be one of {EQUITY_FLAGS}, got {flag!r}")
    if assignment not in ASSIGNMENTS:
        raise ValueError(f"assignment must be one of {ASSIGNMENTS}, got {assignment!r}")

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

    logger.info("Merging CEJST with relationship file")
    cejst20 = relationships.merge(cejst, how="left", on="GEOID10")
    cejst20["_FLAG"] = tract_disadvantaged(cejst20, flag).astype(int)

    if assignment == "ceil_weighted":
        # Weight based on area intersection
        cejst20["WEIGHT"] = (cejst20["AREALAND_INT"] + cejst20["AREAWATER_INT"]) / (
            cejst20["AREALAND_2020"] + cejst20["AREAWATER_2020"]
        )

        logger.info("Aggregating to block level using weighted average (ceil)")

        def w_avg(x):
            """Weighted average, rounded up."""
            return int(np.ceil(np.average(x, weights=cejst20.loc[x.index, "WEIGHT"])))

        cejst_block = cejst20.groupby("GEOID20").agg({"TC": w_avg, "CC": w_avg, "_FLAG": w_avg})
        cejst_block[DISADVANTAGED_COL] = cejst_block["_FLAG"] > 0
        return cejst_block.drop(columns="_FLAG")

    logger.info("Assigning each block the 2010 tract with the largest land overlap")
    pairs = cejst20.groupby(["GEOID20", "GEOID10"], as_index=False, dropna=False).agg(
        AREALAND_INT=("AREALAND_INT", "sum"),
        AREAWATER_INT=("AREAWATER_INT", "sum"),
        TC=("TC", "first"),
        CC=("CC", "first"),
        _FLAG=("_FLAG", "first"),
    )
    pairs["_TOTAL"] = pairs["AREALAND_INT"] + pairs["AREAWATER_INT"]
    best = (
        pairs.sort_values(
            ["GEOID20", "AREALAND_INT", "_TOTAL", "_FLAG", "GEOID10"],
            ascending=[True, False, False, False, True],
            kind="mergesort",
        )
        .drop_duplicates("GEOID20", keep="first")
        .set_index("GEOID20")
    )
    cejst_block = best[["TC", "CC"]].copy()
    cejst_block[DISADVANTAGED_COL] = best["_FLAG"] > 0
    return cejst_block


def process_cejst_data(
    cejst_path: str | Path,
    relationship_file_path: str | Path,
    output_path: str | Path | None = None,
    region_config: RegionConfig | None = None,  # noqa: ARG001
    flag: str = "TC",
    assignment: str = "ceil_weighted",
) -> pd.DataFrame:
    """Process CEJST data by mapping from 2010 tracts to 2020 blocks.

    Uses the Census 2010->2020 block relationship file to map CEJST tract-level
    data (2010 geography) to 2020 blocks. The defaults (``flag="TC"``,
    ``assignment="ceil_weighted"``) reproduce the v1 method exactly; see
    :func:`cejst_to_blocks` for the options.

    Args:
        cejst_path: Path to CEJST shapefile (2010 geography)
        relationship_file_path: Path to Census relationship file (tab2010_tab2020_st*_*.txt)
        output_path: Optional path to save processed CEJST data
        region_config: Optional region configuration (currently unused but reserved for future)
        flag: ``"TC"`` (``TC > 0``) or ``"SN_C"`` (``SN_C == 1``)
        assignment: ``"ceil_weighted"`` or ``"largest_overlap"``

    Returns:
        DataFrame indexed by ``GEOID20`` with ``TC``, ``CC`` and boolean ``DISADV``
    """
    logger.info("Loading CEJST data")
    if str(cejst_path).endswith(".parquet"):
        cejst = gpd.read_parquet(str(cejst_path))
        # Ensure GEOID10 is string type
        if "GEOID10" in cejst.columns:
            cejst["GEOID10"] = cejst["GEOID10"].astype(str)
    else:
        cejst = gpd.read_file(
            str(cejst_path), converters={"GEOID10": str}
        )  # Fallback for existing shapefiles

    logger.info("Loading relationship file")
    relationships = pd.read_csv(
        str(relationship_file_path), delimiter="|", converters=RELATIONSHIP_CONVERTERS
    )

    cejst_block = cejst_to_blocks(cejst, relationships, flag=flag, assignment=assignment)

    logger.info(
        f"Processed {len(cejst_block)} blocks ({flag}, {assignment}): "
        f"{int(cejst_block[DISADVANTAGED_COL].sum())} disadvantaged"
    )

    if output_path:
        logger.info(f"Saving processed CEJST data to {output_path}")
        if str(output_path).endswith(".parquet"):
            cejst_block.to_parquet(output_path)
        else:
            cejst_block.to_csv(output_path)  # Fallback for CSV output

    return cejst_block


def calculate_demographics(blocks_df: pd.DataFrame) -> pd.DataFrame:
    """Calculate demographic percentages and percentiles.

    Adds columns for:
    - white_per: Percentage white
    - hisp_per: Percentage Hispanic/Latino
    - white_50: Boolean for >50th percentile white
    - hisp_75: Boolean for >75th percentile Hispanic/Latino

    Args:
        blocks_df: DataFrame with P1_001N, P1_003N, P2_001N, P2_002N columns

    Returns:
        DataFrame with demographic columns added
    """
    blocks_df = blocks_df.copy()

    logger.info("Calculating demographic percentages")
    blocks_df["white_per"] = blocks_df["P1_003N"] / blocks_df["P1_001N"]
    blocks_df["hisp_per"] = blocks_df["P2_002N"] / blocks_df["P2_001N"]

    logger.info("Calculating demographic percentiles")
    blocks_df["white_50"] = blocks_df["white_per"] > blocks_df["white_per"].describe()["50%"]
    blocks_df["hisp_75"] = blocks_df["hisp_per"] > blocks_df["hisp_per"].describe()["75%"]

    return blocks_df


def create_ejblocks(
    blocks_path: str | Path,
    census_api_key: str | None = None,
    cejst_path: str | Path | None = None,
    relationship_file_path: str | Path | None = None,
    output_path: str | Path | None = None,
    state_fips: str | int | None = None,
    region_config: RegionConfig | None = None,
    refresh_cache: bool = False,
    flag: str = "TC",
    assignment: str = "ceil_weighted",
) -> gpd.GeoDataFrame:
    """Create ejblocks dataset with all merged data.

    Full workflow: merges blocks with census data, CEJST data, and calculates
    demographics to create the final ejblocks dataset.

    Args:
        blocks_path: Path to blocks shapefile (with walk times merged)
        census_api_key: Census API key (optional if cached data exists)
        cejst_path: Path to CEJST shapefile (2010 geography)
        relationship_file_path: Path to Census relationship file
        output_path: Path to save final ejblocks shapefile
        state_fips: State FIPS code (required if region_config not provided)
        region_config: Optional region configuration (used to get state_fips if provided)
        refresh_cache: If True, force refresh census data from API even if cache exists
        flag: Tract disadvantaged flag, ``"TC"`` (v1) or ``"SN_C"``
        assignment: 2010-tract to 2020-block rule, ``"ceil_weighted"`` (v1) or
            ``"largest_overlap"``

    Returns:
        GeoDataFrame with all merged data, including the boolean ``DISADV``
    """
    # Get state FIPS from region_config if provided
    if region_config:
        state_fips = region_config.state_fips
    elif state_fips is None:
        raise ValueError("Either state_fips or region_config must be provided")

    state_fips = str(state_fips).zfill(2)

    logger.info("Loading blocks data")
    if str(blocks_path).endswith(".parquet"):
        blocks = gpd.read_parquet(str(blocks_path))
    else:
        blocks = gpd.read_file(str(blocks_path))  # Fallback for existing shapefiles

    # Add GEOID grouping columns
    blocks["GEOID_grp"] = blocks["GEOID20"].apply(lambda s: s[:-3])
    blocks["GEOID_tract"] = blocks["GEOID20"].apply(lambda s: s[:-4])

    # Fetch census data (will use cache if available)
    logger.info("Fetching census data")
    census_data = fetch_census_data(
        api_key=census_api_key,
        state_fips=state_fips,
        region_config=region_config,
        refresh_cache=refresh_cache,
    )

    # Merge census data
    logger.info("Merging census data")
    merge = blocks.merge(census_data, how="left", on="GEOID20")

    # Calculate population density
    logger.info("Calculating population density")
    merge["POPDENSE"] = merge["P1_001N"].astype(np.float64) / merge["ALAND20"].astype(np.float64)
    merge["POPDENSE"] = merge["POPDENSE"].replace(np.inf, np.nan)

    # Dissolve blocks (aggregate by GEOID20)
    logger.info("Dissolving blocks")
    dissolve = merge.dissolve(by="GEOID20", aggfunc="sum")

    # Process CEJST data
    logger.info("Processing CEJST data")
    if cejst_path is None or relationship_file_path is None:
        raise ConfigurationError("cejst_path and relationship_file_path must be provided")
    cejst_block = process_cejst_data(
        cejst_path, relationship_file_path, flag=flag, assignment=assignment
    )

    # Merge CEJST data
    logger.info("Merging CEJST data")
    ejblocks = dissolve.merge(cejst_block, on="GEOID20", how="left")

    # Calculate demographics
    logger.info("Calculating demographics")
    ejblocks = calculate_demographics(ejblocks)

    # Save results
    logger.info(f"Saving ejblocks to {output_path}")
    if str(output_path).endswith(".parquet"):
        ejblocks.to_parquet(str(output_path))
    else:
        ejblocks.to_file(str(output_path))  # Fallback for shapefile output

    return ejblocks
