"""Roll block-level results up to H3 hexagons.

Rules (scope of work, "What the hex layer shows"):

- Counts (residents, under-18 residents, residents with access per trip time,
  residents in disadvantaged tracts) are split by ``pop_fraction`` and summed.
- Shares and walk times are population-weighted means.

Every resident keeps their own block's access and equity flags, and each
block's fractions sum to 1, so hex totals reproduce the block 2x2 exactly.
"""

from collections.abc import Sequence

import geopandas as gpd
import numpy as np
import pandas as pd

from .relationship import hex_polygons


def rollup(
    blocks_df: pd.DataFrame,
    crosswalk: pd.DataFrame,
    res: int,
    pop_col: str = "P1_001N",
    adult_col: str | None = "P3_001N",
    count_cols: Sequence[str] = (),
    flag_cols: Sequence[str] = (),
    mean_cols: Sequence[str] = (),
    disadvantaged_col: str | None = None,
    geoid_col: str = "GEOID20",
) -> gpd.GeoDataFrame:
    """Aggregate block attributes onto the H3 cells of one resolution.

    Args:
        blocks_df: Block table (e.g. ``ejblocks``) keyed by ``geoid_col``.
        crosswalk: Output of ``build_crosswalk`` (one or more resolutions).
        res: Resolution to roll up to; ``crosswalk`` is filtered to it.
        pop_col: Block population column. Always output, as a count.
        adult_col: 18+ population column. When present in ``blocks_df``,
            ``POP_U18 = pop_col - adult_col`` is added as a count.
        count_cols: Further block counts to split by fraction and sum.
        flag_cols: Per-block 0/1 (or bool) indicators, such as access within
            *t* minutes. Each becomes ``{flag}_pop`` (residents with the flag,
            a count) and ``{flag}_share`` (``{flag}_pop / pop``). When
            ``disadvantaged_col`` is given, ``{flag}_pop_disadv`` (residents
            with the flag in disadvantaged tracts) is added too, so a hex 2x2
            can be rebuilt.
        mean_cols: Columns averaged with population weights (shares, walk times).
            Blocks with a missing value are left out of that column's mean.
        disadvantaged_col: Per-block 0/1 equity flag. Adds
            ``disadvantaged_pop`` and ``disadvantaged_share``.
        geoid_col: Block identifier column.

    Returns:
        GeoDataFrame indexed by ``h3id``, with hexagon polygons in EPSG:4326, a
        ``res`` column, the counts, shares and weighted means. Hexes with no
        residents have NaN shares and means.
    """
    xw = crosswalk.loc[crosswalk["res"] == res, ["GEOID20", "h3id", "pop_fraction"]]
    if xw.empty:
        raise ValueError(f"crosswalk has no rows at res {res}")

    flag_cols = list(flag_cols)
    mean_cols = list(mean_cols)
    needed = [pop_col, *count_cols, *flag_cols, *mean_cols]
    if disadvantaged_col:
        needed.append(disadvantaged_col)
    adult = adult_col if adult_col is not None and adult_col in blocks_df.columns else None
    if adult is not None:
        needed.append(adult)
    missing = [c for c in needed if c not in blocks_df.columns]
    if missing:
        raise KeyError(f"blocks_df lacks columns: {missing}")

    blk = blocks_df[[geoid_col, *dict.fromkeys(needed)]].copy()
    blk[geoid_col] = blk[geoid_col].astype(str)
    pop = blk[pop_col].astype(float)

    # Block-level counts, before splitting.
    counts = pd.DataFrame({geoid_col: blk[geoid_col], pop_col: pop})
    if adult is not None:
        counts["POP_U18"] = pop - blk[adult].astype(float)
    for c in count_cols:
        counts[c] = blk[c].astype(float)
    disadv = None
    if disadvantaged_col:
        disadv = blk[disadvantaged_col].fillna(0).astype(float)
        counts["disadvantaged_pop"] = pop * disadv
    for f in flag_cols:
        flag = blk[f].fillna(0).astype(float)
        counts[f"{f}_pop"] = pop * flag
        if disadv is not None:
            counts[f"{f}_pop_disadv"] = pop * flag * disadv
    # Weighted-mean numerators and their own denominators (missing values excluded).
    for m in mean_cols:
        val = blk[m].astype(float)
        has = val.notna()
        counts[f"__num_{m}"] = (pop * val).where(has, 0.0)
        counts[f"__den_{m}"] = pop.where(has, 0.0)

    merged = xw.merge(counts, left_on="GEOID20", right_on=geoid_col, how="left")
    unmatched = merged[pop_col].isna()
    if unmatched.any():
        raise ValueError(f"{int(unmatched.sum())} crosswalk rows have no matching block")
    value_cols = [c for c in counts.columns if c != geoid_col]
    merged[value_cols] = merged[value_cols].mul(merged["pop_fraction"], axis=0)
    hexes = merged.groupby("h3id")[value_cols].sum()

    hex_pop = hexes[pop_col]
    with np.errstate(divide="ignore", invalid="ignore"):
        for f in flag_cols:
            hexes[f"{f}_share"] = (hexes[f"{f}_pop"] / hex_pop).where(hex_pop > 0)
        if disadvantaged_col:
            hexes["disadvantaged_share"] = (hexes["disadvantaged_pop"] / hex_pop).where(hex_pop > 0)
        for m in mean_cols:
            den = hexes.pop(f"__den_{m}")
            hexes[m] = (hexes.pop(f"__num_{m}") / den).where(den > 0)

    hexes.insert(0, "res", np.int8(res))
    return gpd.GeoDataFrame(hexes, geometry=hex_polygons(hexes.index), crs="EPSG:4326")
