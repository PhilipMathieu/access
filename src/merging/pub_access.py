"""Public-access variants for conserved lands, from the reviewed PUB_ACCESS mapping.

``PUB_ACCESS`` in the Maine conserved-lands layer is free text. The committed
CSV ``data/reference/pub_access_mapping.csv`` maps every distinct value in the
pinned snapshot to an access class and to membership in the three access
variants (pre-approved decision 3):

* ``all_land``: every conserved parcel;
* ``excl_no_access``: all except explicit "no public access" / "not allowed";
* ``allowed_only``: only parcels whose public access is explicitly allowed.

Values are matched exactly (case, punctuation and trailing spaces included), so
a new snapshot with a new spelling fails loudly instead of being guessed at.
A null ``PUB_ACCESS`` is written as ``<NULL>`` in the CSV.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent.parent
MAPPING_PATH = REPO / "data" / "reference" / "pub_access_mapping.csv"

NULL_TOKEN = "<NULL>"
VARIANTS = ("all_land", "excl_no_access", "allowed_only")
ACCESS_CLASSES = ("allowed", "restricted", "none", "unknown")
MAPPING_COLUMNS = (
    "pub_access",
    "records",
    "calc_acres",
    "access_class",
    *VARIANTS,
    "ambiguous",
    "notes",
)


class UnmappedValueError(ValueError):
    """A PUB_ACCESS value is not in the mapping."""


def load_pub_access_mapping(path: str | Path = MAPPING_PATH) -> pd.DataFrame:
    """Load and validate the mapping; return it indexed by ``pub_access``.

    Checks: required columns; unique values; 0/1 membership columns;
    ``all_land`` is 1 everywhere; ``allowed_only`` implies ``excl_no_access``;
    the membership columns agree with ``access_class`` (``none`` is the only
    class outside ``excl_no_access``, ``allowed`` the only class in
    ``allowed_only``).
    """
    df = pd.read_csv(
        path,
        dtype={"pub_access": str, "access_class": str, "notes": str},
        keep_default_na=False,
        na_values=[],
    )
    missing = [c for c in MAPPING_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"mapping lacks columns {missing}")
    if df["pub_access"].duplicated().any():
        dupes = df.loc[df["pub_access"].duplicated(), "pub_access"].tolist()
        raise ValueError(f"duplicate PUB_ACCESS values in mapping: {dupes}")
    bad_class = set(df["access_class"]) - set(ACCESS_CLASSES)
    if bad_class:
        raise ValueError(f"unknown access_class {sorted(bad_class)}")
    for col in (*VARIANTS, "ambiguous"):
        if not df[col].isin([0, 1]).all():
            raise ValueError(f"{col} must be 0 or 1")
        df[col] = df[col].astype(bool)
    if not df["all_land"].all():
        raise ValueError("all_land must be 1 for every value")
    if (df["allowed_only"] & ~df["excl_no_access"]).any():
        raise ValueError("allowed_only rows must also be in excl_no_access")
    if not (df["excl_no_access"] == (df["access_class"] != "none")).all():
        raise ValueError("excl_no_access must be 0 exactly for access_class 'none'")
    if not (df["allowed_only"] == (df["access_class"] == "allowed")).all():
        raise ValueError("allowed_only must be 1 exactly for access_class 'allowed'")
    return df.set_index("pub_access")


def _keys(values: pd.Series) -> pd.Series:
    return values.astype(object).where(values.notna(), NULL_TOKEN).astype(str)


def access_class(values: pd.Series, mapping: pd.DataFrame) -> pd.Series:
    """Map PUB_ACCESS values to their access class; raise on unmapped values."""
    keys = _keys(values)
    unmapped = sorted(set(keys) - set(mapping.index))
    if unmapped:
        raise UnmappedValueError(f"PUB_ACCESS values not in mapping: {unmapped}")
    return keys.map(mapping["access_class"])


def variant_mask(values: pd.Series, mapping: pd.DataFrame, variant: str) -> pd.Series:
    """Boolean mask of parcels in ``variant``; raise on unmapped values."""
    if variant not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}, got {variant!r}")
    keys = _keys(values)
    unmapped = sorted(set(keys) - set(mapping.index))
    if unmapped:
        raise UnmappedValueError(f"PUB_ACCESS values not in mapping: {unmapped}")
    return keys.map(mapping[variant]).astype(bool).set_axis(values.index)


def tabulate(values: pd.Series, acres: pd.Series) -> pd.DataFrame:
    """Distinct PUB_ACCESS values with record counts and summed acres."""
    df = pd.DataFrame({"pub_access": _keys(values), "acres": acres})
    out = (
        df.groupby("pub_access", sort=False)
        .agg(records=("pub_access", "size"), calc_acres=("acres", "sum"))
        .reset_index()
    )
    return out.sort_values(["records", "pub_access"], ascending=[False, True], kind="mergesort")
