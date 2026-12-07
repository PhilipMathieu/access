"""Access groups: walk times that keep the PUB_ACCESS review open (refresh S4).

The ``PUB_ACCESS`` mapping (``data/reference/pub_access_mapping.csv``) has 11
values flagged ``ambiguous`` that the user has not reviewed yet, and the
strictness of the three variants is not decided. So S4 does not route to the
variants directly. It routes to *groups*:

* a non-ambiguous mapping row belongs to the group named by its
  ``access_class`` (``allowed``, ``restricted``, ``none``, ``unknown``);
* each ambiguous value gets a group of its own, prefixed ``amb_``, except that
  spellings of the same text share one: the four "Restricted - land owner
  permission required" spellings form ``amb_landowner_permission``, and the two
  "Restricted: access restricted to certain geographic areas" values form
  ``amb_geographic_areas``.

After the user's 2026-12-06 review, "Contact landowner for additional
information" (all spellings, including the "Do not promote/publish" variant)
counts as allowed. Those values sat in S4's ``unknown`` group next to null,
blank and "Unknown", so they get a group of their own, ``contact_landowner``
(:data:`SPLIT_GROUPS`); the rest of ``unknown`` keeps its name.

Per block, the walk time to the nearest parcel of each group is computed once.
Any variant, under any review outcome, is then the elementwise minimum over
its member groups (:func:`variant_min`), with no rerouting.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

from merging.pub_access import NULL_TOKEN, VARIANTS, _keys

AMBIGUOUS_PREFIX = "amb_"

# Ambiguous values whose spellings share a group: (pattern on the normalized
# value, group). Other ambiguous values get "amb_" + a slug of their text.
AMBIGUOUS_MERGES: tuple[tuple[str, str], ...] = (
    (r"\bland ?owner permission required\b", "amb_landowner_permission"),
    (r"\brestricted to certain geographic areas\b", "amb_geographic_areas"),
)

# Non-ambiguous values that get their own group whatever their access class:
# (pattern on the normalized value, group). Checked before the class rule.
SPLIT_GROUPS: tuple[tuple[str, str], ...] = (
    (r"^contact landowner for additional information\b", "contact_landowner"),
)


def normalize(value: str) -> str:
    """Lowercase, collapse whitespace and punctuation runs to single spaces."""
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def slug(value: str) -> str:
    return normalize(value).replace(" ", "_") or "blank"


def group_for(pub_access: str, access_class: str, ambiguous: bool) -> str:
    """Group name for one mapping row."""
    norm = normalize(pub_access)
    if not ambiguous:
        for pattern, group in SPLIT_GROUPS:
            if re.search(pattern, norm):
                return group
        return access_class
    for pattern, group in AMBIGUOUS_MERGES:
        if re.search(pattern, norm):
            return group
    return AMBIGUOUS_PREFIX + slug(pub_access)


def build_group_definitions(mapping: pd.DataFrame) -> pd.DataFrame:
    """One row per exact PUB_ACCESS value: its group plus the mapping columns.

    ``mapping`` is :func:`merging.pub_access.load_pub_access_mapping` output
    (indexed by ``pub_access``). Raises if a group mixes variant memberships
    under the current mapping, since a variant must then be a union of groups.
    """
    df = mapping.reset_index()
    df["group"] = [
        group_for(v, c, bool(a))
        for v, c, a in zip(df["pub_access"], df["access_class"], df["ambiguous"], strict=True)
    ]
    for variant in VARIANTS:
        mixed = df.groupby("group")[variant].nunique()
        if (mixed > 1).any():
            raise ValueError(f"groups {list(mixed[mixed > 1].index)} mix {variant} membership")
    cols = [
        "pub_access",
        "group",
        "access_class",
        "ambiguous",
        "records",
        "calc_acres",
        *VARIANTS,
    ]
    return df[cols]


def assign_groups(values: pd.Series, definitions: pd.DataFrame) -> pd.Series:
    """Group of each parcel from its PUB_ACCESS value; raises on unmapped values."""
    keys = _keys(values)
    lookup = definitions.set_index("pub_access")["group"]
    unmapped = sorted(set(keys) - set(lookup.index))
    if unmapped:
        raise ValueError(f"PUB_ACCESS values not in mapping: {unmapped}")
    return keys.map(lookup).set_axis(values.index)


def variant_groups(definitions: pd.DataFrame, variant: str) -> list[str]:
    """Groups that make up ``variant`` under the current mapping."""
    if variant not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}, got {variant!r}")
    sel = definitions.loc[definitions[variant].astype(bool), "group"]
    return sorted(set(sel))


def group_order(definitions: pd.DataFrame) -> list[str]:
    """Groups in a stable order: the four classes, split groups, then ambiguous groups."""
    first = ["allowed", "restricted", "none", "unknown", *(g for _, g in SPLIT_GROUPS)]
    groups = set(definitions["group"])
    return [c for c in first if c in groups] + sorted(groups - set(first))


def group_values(definitions: pd.DataFrame) -> dict[str, frozenset[str]]:
    """The exact PUB_ACCESS values in each group."""
    return {
        g: frozenset(v) for g, v in definitions.groupby("group")["pub_access"].agg(list).items()
    }


def reusable_groups(old: pd.DataFrame, new: pd.DataFrame) -> list[str]:
    """Groups of ``new`` holding exactly the same values as the same-named group of ``old``.

    Their walk times (same graph, same snapped parcels) can be reused; every
    other group of ``new`` must be routed again.
    """
    old_v, new_v = group_values(old), group_values(new)
    return [g for g in group_order(new) if old_v.get(g) == new_v[g]]


def split_groups(old: pd.DataFrame, new: pd.DataFrame) -> dict[str, list[str]]:
    """Old groups whose values now fall into more than one new group.

    Returns ``{old group: [new groups]}``; empty when ``new`` only renames or
    keeps the old groups.
    """
    lookup = new.set_index("pub_access")["group"]
    out = {}
    for g, values in group_values(old).items():
        targets = sorted({lookup[v] for v in values if v in lookup.index})
        if len(targets) > 1:
            out[g] = targets
    return out


def variant_min(times: pd.DataFrame, groups: list[str]) -> pd.Series:
    """Elementwise minimum walk time over ``groups`` (NaN where none is reachable).

    A group column holds minutes to the nearest parcel of that group, NaN when
    none is within the cutoff. A group with no column (no parcels) contributes
    nothing.
    """
    cols = [g for g in groups if g in times.columns]
    if not cols:
        return pd.Series(np.nan, index=times.index, dtype=float)
    arr = times[cols].to_numpy(dtype=float)
    with np.errstate(all="ignore"):
        out = np.fmin.reduce(arr, axis=1)
    return pd.Series(out, index=times.index, dtype=float)


def trip_time_bin(minutes: pd.Series, trip_times: list[int]) -> pd.Series:
    """Smallest threshold in ``trip_times`` at or above each time (NaN beyond)."""
    edges = sorted(trip_times)
    arr = minutes.to_numpy(dtype=float)
    idx = np.searchsorted(edges, arr, side="left")
    out = np.full(arr.shape, np.nan)
    ok = ~np.isnan(arr) & (idx < len(edges))
    out[ok] = np.asarray(edges, dtype=float)[idx[ok]]
    return pd.Series(out, index=minutes.index, dtype=float)


__all__ = [
    "NULL_TOKEN",
    "assign_groups",
    "build_group_definitions",
    "group_for",
    "group_order",
    "group_values",
    "normalize",
    "reusable_groups",
    "split_groups",
    "trip_time_bin",
    "variant_groups",
    "variant_min",
]
