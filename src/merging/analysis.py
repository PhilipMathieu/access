"""Block analysis with census and CEJST data."""

import hashlib
import logging
import operator
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from census import Census

from config.defaults import DEFAULT_CENSUS_FIELDS, DEFAULT_CENSUS_YEAR
from config.inputs import EJI_HIGH_THRESHOLD, equity_source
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
        fields: List of census field names (default: P1_001N, P1_003N, P2_001N, P2_002N, P3_001N)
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


UNDER18_COL = "POP_U18"


def load_pl_blocks(path: str | Path) -> pd.DataFrame:
    """Read a pinned 2020 PL block pull (Census API JSON) into a DataFrame.

    The file is the API response as saved by ``fetch_inputs.py census``: a JSON
    array whose first row is the header. Count columns (``P*_*N``) become
    int64, and ``GEOID20`` is taken from ``GEO_ID`` (``1000000US`` + 15 digits).
    """
    import json

    rows = json.loads(Path(path).read_bytes())
    df = pd.DataFrame(rows[1:], columns=rows[0])
    for col in df.columns:
        if col.startswith("P") and col.endswith("N"):
            df[col] = df[col].astype("int64")
    df["GEOID20"] = df["GEO_ID"].str.slice(9)
    if not (df["GEOID20"].str.len() == 15).all():
        raise ValueError("GEO_ID values are not 2020 block GEOIDs")
    if df["GEOID20"].duplicated().any():
        raise ValueError("duplicate blocks in PL pull")
    return df


def add_under18(df: pd.DataFrame) -> pd.DataFrame:
    """Add ``POP_U18 = P1_001N - P3_001N`` (P3 is the 18-and-over population).

    In the 2020 P.L. 94-171 tables, P1_001N is the total population and
    P3_001N the total population 18 years and over, so under-18 is their
    difference. Raises if any block has more adults than people.
    """
    df = df.copy()
    total = pd.to_numeric(df["P1_001N"])
    adults = pd.to_numeric(df["P3_001N"])
    under18 = total - adults
    if (under18 < 0).any():
        raise ValueError(f"{int((under18 < 0).sum())} rows have P3_001N > P1_001N")
    df[UNDER18_COL] = under18
    return df


EQUITY_FLAGS = ("TC", "SN_C")
# EJI 2024 percentile ranks usable as flags, and how they may be compared
EJI_FLAGS = ("RPL_EJI", "RPL_SER")
COMPARISONS = {">": operator.gt, ">=": operator.ge}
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


def tract_disadvantaged(
    tracts: pd.DataFrame,
    flag: str = "TC",
    threshold: float = EJI_HIGH_THRESHOLD,
    comparison: str = ">",
) -> pd.Series:
    """Return the tract-level disadvantaged flag as booleans.

    ``flag="TC"``: ``TC > 0`` (the v1 method, count of thresholds exceeded).
    ``flag="SN_C"``: ``SN_C == 1`` (CEJST's own "identified as disadvantaged").
    ``flag="RPL_EJI"`` / ``"RPL_SER"``: the EJI 2024 percentile rank (overall,
    or the social-environmental ranking) compared with ``threshold`` by
    ``comparison`` (``">"`` or ``">="``); the default is ``> 0.6666``, the
    top tertile. EJI's ``-999`` ("no data") is not disadvantaged.
    ``threshold`` and ``comparison`` apply only to the EJI flags.
    Missing values are not disadvantaged.
    """
    if flag == "TC":
        return (tracts["TC"] > 0).fillna(False).astype(bool)
    if flag == "SN_C":
        return (tracts["SN_C"] == 1).fillna(False).astype(bool)
    if flag in EJI_FLAGS:
        if comparison not in COMPARISONS:
            raise ValueError(f"comparison must be one of {tuple(COMPARISONS)}, got {comparison!r}")
        rank = tracts[flag].where(tracts[flag] != -999)
        return COMPARISONS[comparison](rank, threshold).fillna(False).astype(bool)
    raise ValueError(f"flag must be one of {EQUITY_FLAGS + EJI_FLAGS}, got {flag!r}")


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
        # pyogrio ignores read_file(converters=...); GEOID10 is already text in
        # the shapefile, and the cast below makes sure of it.
        cejst = gpd.read_file(str(cejst_path))
        cejst["GEOID10"] = cejst["GEOID10"].astype(str)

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


def tracts2020_to_blocks(
    tracts: pd.DataFrame,
    block_geoids,
    flag: str,
    tract_col: str = "GEOID",
    columns: tuple[str, ...] = (),
    threshold: float = EJI_HIGH_THRESHOLD,
    comparison: str = ">",
) -> pd.DataFrame:
    """Assign 2020-tract values to 2020 blocks by ``GEOID20[:11]``.

    Every 2020 block nests in exactly one 2020 tract, so no crosswalk or
    assignment rule is needed. Blocks whose tract is absent from ``tracts`` get
    NaN source columns and ``DISADV = False``.

    Args:
        tracts: Tract table with ``tract_col`` (11-character GEOID) and the
            columns the flag needs.
        block_geoids: 15-character 2020 block GEOIDs.
        flag: Flag passed to :func:`tract_disadvantaged`.
        tract_col: Tract GEOID column.
        columns: Source-specific columns to carry to blocks.
        threshold: Threshold for the EJI flags (``RPL_EJI``, ``RPL_SER``).
        comparison: ``">"`` or ``">="``, for the EJI flags.

    Returns:
        DataFrame indexed by ``GEOID20`` with ``columns`` and boolean ``DISADV``.
    """
    tracts = tracts.copy()
    tracts[tract_col] = tracts[tract_col].astype(str)
    if (tracts[tract_col].str.len() != 11).any():
        raise ValueError(f"{tract_col} must be 11-character tract GEOIDs")
    if tracts[tract_col].duplicated().any():
        raise ValueError(f"duplicate tracts in {tract_col}")
    tracts["_FLAG"] = tract_disadvantaged(tracts, flag, threshold, comparison)
    keep = [tract_col, *columns, "_FLAG"]

    blocks = pd.DataFrame({"GEOID20": pd.Index(block_geoids).astype(str)})
    if (blocks["GEOID20"].str.len() != 15).any():
        raise ValueError("block GEOIDs must have 15 characters")
    blocks["_TRACT"] = blocks["GEOID20"].str.slice(0, 11)
    out = blocks.merge(
        tracts[keep], how="left", left_on="_TRACT", right_on=tract_col, validate="many_to_one"
    )
    out[DISADVANTAGED_COL] = out["_FLAG"].fillna(False).astype(bool)
    return out.set_index("GEOID20")[[*columns, DISADVANTAGED_COL]]


def read_equity_tracts(source: str, path: str | Path, state_fips: str | int = "23") -> pd.DataFrame:
    """Read one state's tracts from an equity source (attributes only).

    ``cejst1``: the Maine shapefile zip. ``cejst2``: the national shapefile
    inside the nested Zenodo zip, filtered to the state by ``GEOID10``.
    ``eji2024``: the state CSV inside the CDC zip.
    """
    import pyogrio

    src = equity_source(source)
    state_fips = str(state_fips).zfill(2)
    path = Path(path)
    if source == "eji2024":
        with zipfile.ZipFile(path) as zf, zf.open(src.member) as fh:
            tracts = pd.read_csv(fh, dtype={src.tract_col: str, "GEOID_2020": str})
        tracts = tracts[tracts[src.tract_col].str.startswith(state_fips)]
    else:
        vsi = f"/vsizip/{path}"
        if src.member:
            outer, _, inner = src.member.partition("/")
            vsi = f"/vsizip//vsizip/{path}/{outer}/{inner}"
        tracts = pyogrio.read_dataframe(
            vsi, where=f"{src.tract_col} LIKE '{state_fips}%'", read_geometry=False
        )
    tracts[src.tract_col] = tracts[src.tract_col].astype(str)
    return tracts.reset_index(drop=True)


def equity_to_blocks(
    source: str,
    path: str | Path,
    block_geoids=None,
    relationship_file_path: str | Path | None = None,
    flag: str | None = None,
    assignment: str = "ceil_weighted",
    state_fips: str | int = "23",
    threshold: float = EJI_HIGH_THRESHOLD,
    comparison: str = ">",
) -> pd.DataFrame:
    """Map any configured equity source to 2020 blocks.

    2010-tract sources (CEJST 1.0 and 2.0) go through the 2010->2020 block
    relationship file with :func:`cejst_to_blocks` (``flag`` and
    ``assignment`` as there); ``cejst1`` uses :func:`process_cejst_data`
    unchanged. 2020-tract sources (EJI 2024) join on ``GEOID20[:11]`` with
    :func:`tracts2020_to_blocks` (``threshold`` and ``comparison`` as in
    :func:`tract_disadvantaged`).

    Returns:
        DataFrame indexed by ``GEOID20`` with boolean ``DISADV`` plus the
        source's own columns (``TC``/``CC`` for CEJST, ``RPL_EJI`` for EJI,
        plus the flag column when it is another rank such as ``RPL_SER``).
    """
    src = equity_source(source)
    flag = flag or src.default_flag
    if flag not in src.flags:
        raise ValueError(f"flag for {source} must be one of {src.flags}, got {flag!r}")
    if src.tract_vintage == 2010:
        if relationship_file_path is None:
            raise ConfigurationError(f"{source} needs the 2010->2020 relationship file")
        if source == "cejst1":
            return process_cejst_data(
                path, relationship_file_path, flag=flag, assignment=assignment
            )
        tracts = read_equity_tracts(source, path, state_fips)
        relationships = pd.read_csv(
            str(relationship_file_path), delimiter="|", converters=RELATIONSHIP_CONVERTERS
        )
        return cejst_to_blocks(tracts, relationships, flag=flag, assignment=assignment)
    if block_geoids is None:
        raise ConfigurationError(f"{source} (2020 tracts) needs the block GEOIDs")
    tracts = read_equity_tracts(source, path, state_fips)
    return tracts2020_to_blocks(
        tracts,
        block_geoids,
        flag,
        tract_col=src.tract_col,
        columns=src.columns + ((flag,) if flag not in src.columns else ()),
        threshold=threshold,
        comparison=comparison,
    )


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
    flag: str | None = None,
    assignment: str = "ceil_weighted",
    equity_source: str = "cejst1",
    census_path: str | Path | None = None,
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
        flag: Tract disadvantaged flag (default: the source's default, ``"TC"``
            for ``cejst1``); ``"TC"``/``"SN_C"`` for CEJST, ``"RPL_EJI"`` for EJI
        assignment: 2010-tract to 2020-block rule, ``"ceil_weighted"`` (v1) or
            ``"largest_overlap"`` (2010-tract sources only)
        equity_source: ``"cejst1"`` (default), ``"cejst2"`` or ``"eji2024"``;
            ``cejst_path`` is that source's file
        census_path: Pinned PL block pull (``fetch_inputs.py census``); when
            given, it is used instead of the Census API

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

    # Census data: the pinned PL pull if given, else the API (cached)
    if census_path is not None:
        logger.info(f"Loading pinned census data: {census_path}")
        census_data = load_pl_blocks(census_path)
    else:
        logger.info("Fetching census data")
        census_data = fetch_census_data(
            api_key=census_api_key,
            state_fips=state_fips,
            region_config=region_config,
            refresh_cache=refresh_cache,
        )
    if "P3_001N" in census_data.columns:
        census_data = add_under18(census_data)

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

    # Process equity data
    logger.info(f"Processing equity data ({equity_source})")
    if cejst_path is None:
        raise ConfigurationError("cejst_path (the equity source file) must be provided")
    if equity_source == "cejst1":
        if relationship_file_path is None:
            raise ConfigurationError("cejst_path and relationship_file_path must be provided")
        cejst_block = process_cejst_data(
            cejst_path, relationship_file_path, flag=flag or "TC", assignment=assignment
        )
    else:
        cejst_block = equity_to_blocks(
            equity_source,
            cejst_path,
            block_geoids=dissolve.index,
            relationship_file_path=relationship_file_path,
            flag=flag,
            assignment=assignment,
            state_fips=state_fips,
        )

    # Merge CEJST data
    logger.info("Merging CEJST data")
    ejblocks = dissolve.merge(cejst_block, on="GEOID20", how="left")

    # Calculate demographics
    logger.info("Calculating demographics")
    ejblocks = calculate_demographics(ejblocks)

    # Save results (output_path=None returns without writing; before S5 it
    # wrote a shapefile literally named "None")
    if output_path is None:
        return ejblocks
    logger.info(f"Saving ejblocks to {output_path}")
    if str(output_path).endswith(".parquet"):
        ejblocks.to_parquet(str(output_path))
    else:
        ejblocks.to_file(str(output_path))  # Fallback for shapefile output

    return ejblocks
