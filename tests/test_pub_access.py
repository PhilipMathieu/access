"""Tests for the PUB_ACCESS mapping loader and access-variant masks."""

import csv

import pandas as pd
import pytest

from merging.pub_access import (
    MAPPING_COLUMNS,
    MAPPING_PATH,
    NULL_TOKEN,
    UnmappedValueError,
    access_class,
    load_pub_access_mapping,
    tabulate,
    variant_mask,
)

ROWS = [
    ("Allowed", "allowed", 1, 1, 1, 0),
    ("No public access", "none", 1, 0, 0, 0),
    ("Restricted - land owner permission required ", "restricted", 1, 1, 0, 1),
    ("Contact landowner for additional information", "unknown", 1, 1, 0, 0),
    (NULL_TOKEN, "unknown", 1, 1, 0, 0),
    (" ", "unknown", 1, 1, 0, 0),
]


def write_mapping(path, rows=ROWS):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, quoting=csv.QUOTE_NONNUMERIC)
        w.writerow(MAPPING_COLUMNS)
        for value, cls, a, e, o, amb in rows:
            w.writerow([value, 1, 1.5, cls, a, e, o, amb, ""])
    return path


@pytest.fixture
def mapping(tmp_path):
    return load_pub_access_mapping(write_mapping(tmp_path / "m.csv"))


def test_loader_keeps_exact_strings(mapping):
    # trailing and lone spaces survive; NULL token is a value, not NaN
    assert "Restricted - land owner permission required " in mapping.index
    assert " " in mapping.index
    assert NULL_TOKEN in mapping.index
    assert mapping["excl_no_access"].dtype == bool


def test_variant_masks(mapping):
    values = pd.Series(
        ["Allowed", "No public access", None, " ", "Restricted - land owner permission required "],
        index=[10, 11, 12, 13, 14],
    )
    assert variant_mask(values, mapping, "all_land").tolist() == [True] * 5
    assert variant_mask(values, mapping, "excl_no_access").tolist() == [
        True,
        False,
        True,
        True,
        True,
    ]
    assert variant_mask(values, mapping, "allowed_only").tolist() == [
        True,
        False,
        False,
        False,
        False,
    ]
    assert list(variant_mask(values, mapping, "all_land").index) == [10, 11, 12, 13, 14]
    assert access_class(values, mapping).tolist() == [
        "allowed",
        "none",
        "unknown",
        "unknown",
        "restricted",
    ]


def test_unmapped_value_raises(mapping):
    with pytest.raises(UnmappedValueError, match="No Public Access"):
        variant_mask(pd.Series(["No Public Access"]), mapping, "excl_no_access")
    with pytest.raises(UnmappedValueError):
        # case and trailing space matter
        access_class(pd.Series(["allowed"]), mapping)
    with pytest.raises(ValueError, match="variant"):
        variant_mask(pd.Series(["Allowed"]), mapping, "public")


@pytest.mark.parametrize(
    "bad,match",
    [
        ([("Allowed", "allowed", 1, 1, 1, 0), ("Allowed", "allowed", 1, 1, 1, 0)], "duplicate"),
        ([("Allowed", "public", 1, 1, 1, 0)], "access_class"),
        ([("Allowed", "allowed", 0, 1, 1, 0)], "all_land"),
        ([("Allowed", "allowed", 1, 0, 1, 0)], "allowed_only rows"),
        ([("No public access", "none", 1, 1, 0, 0)], "excl_no_access"),
        ([("Contact", "unknown", 1, 1, 1, 0)], "allowed_only must be 1 exactly"),
        ([("Allowed", "allowed", 1, 1, 2, 0)], "0 or 1"),
    ],
)
def test_loader_validation(tmp_path, bad, match):
    with pytest.raises(ValueError, match=match):
        load_pub_access_mapping(write_mapping(tmp_path / "m.csv", bad))


def test_tabulate_counts_nulls():
    t = tabulate(pd.Series(["a", None, "a", None, None]), pd.Series([1.0, 2.0, 3.0, 4.0, 5.0]))
    assert t.set_index("pub_access")["records"].to_dict() == {NULL_TOKEN: 3, "a": 2}
    assert t.set_index("pub_access")["calc_acres"].to_dict() == {NULL_TOKEN: 11.0, "a": 4.0}


def test_committed_mapping_is_valid():
    m = load_pub_access_mapping(MAPPING_PATH)
    assert len(m) > 0
    assert m["records"].sum() > 0
    # every ambiguous mapping carries a note for review
    assert (m.loc[m["ambiguous"], "notes"].str.len() > 0).all()
