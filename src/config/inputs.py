"""Where the pipeline's pinned inputs live: one path per input, from the manifest.

``data/manifest.toml`` (written by ``src/fetch_inputs.py``) is the single
record of each input's path and checksum. The pipeline looks inputs up here by
manifest name, so the downloader and the pipeline cannot disagree about where
a file is.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
MANIFEST_PATH = REPO / "data" / "manifest.toml"

RELATIONSHIP_INPUT = "block_relationship_2010_2020"
CENSUS_PL_INPUT = "census_pl2020_blocks"
CONSERVED_LANDS_INPUT = "conserved_lands"
TIGER_BLOCKS_INPUT = "tiger2020_blocks"
OSM_INPUT = "osm_geofabrik_maine"

# Map reference layers and land clipping (refresh S7c), TIGER/Line 2020 like the blocks.
COUSUB_INPUT = "tiger2020_cousub"
MAINE_COUNTY_FIPS = tuple(f"{c:03d}" for c in range(1, 32, 2))  # 23001..23031, 16 counties
AREAWATER_INPUTS = tuple(f"tiger2020_areawater_23{c}" for c in MAINE_COUNTY_FIPS)
# Not fetched: AREAWATER already covers the ocean inside the state's blocks
# (its water area matches the blocks' AWATER20 to within 0.02%).
COASTLINE_INPUT = "tiger2020_coastline"

# Park-source candidates (refresh S7e, decision 15). Compared head to head in
# src/analysis/park_sources.py only; not wired into the walk-time pipeline.
NEPOS_INPUT = "nepos_v1_2_gdb"  # New England Protected Open Space v1.2 (Harvard Forest)
NEPOS_MEMBER = "POS.gdb"  # geodatabase folder inside the zip
NEPOS_LAYER = "POSv1_2_March2022"
NEPOS_METADATA_INPUT = "nepos_v1_2_metadata"
PADUS_INPUT = "padus41_maine_fee"  # PAD-US 4.1 Fee, Maine rows, from the USGS MapServer
PADUS_METADATA_INPUT = "padus41_metadata_fgdc"
# TPL ParkServe (May 2026 national shapefiles), downloaded by hand: tpl.org refuses
# automated clients. Its Terms of Use (May 2023) allow personal, non-commercial use
# only and forbid public display or redistribution without TPL's written consent.
PARKSERVE_INPUT = "parkserve_2026_05"
PARKSERVE_MEMBER = "Shapefiles/Parks.shp"  # park polygons (Parks_Statistics adds walk stats)
PARKSERVE_STATE = "Maine"  # Park_State holds full state names
PARKSERVE_TERMS_INPUT = "parkserve_terms_2023"

# EJI 2024 "high" cumulative burden: top tertile of the national percentile
# rank. The EJI 2024 Technical Documentation defines tertiles as the
# low/medium/high split (glossary, p. 6) and flags "high" as a percentile rank
# > 0.6666 (Health Vulnerability Module flags, pp. 26-27 and 37). It publishes
# no separate cut-off for RPL_EJI itself, so the same top-tertile rule is used.
EJI_HIGH_THRESHOLD = 0.6666


@dataclass(frozen=True)
class EquitySource:
    """One tract-level equity layer.

    Attributes:
        key: CLI name (``--equity-source``).
        manifest_name: Manifest entry holding the file.
        tract_vintage: 2010 (joined through the 2010->2020 block relationship
            file) or 2020 (joined on ``GEOID20[:11]``).
        default_flag: Flag used when none is given.
        flags: Allowed flags for this source.
        tract_col: Tract GEOID column in the source table.
        member: Path inside the archive, if the file is a zip.
        columns: Source-specific columns carried to blocks (2020 sources).
        label: Human-readable name for results records.
    """

    key: str
    manifest_name: str
    tract_vintage: int
    default_flag: str
    flags: tuple[str, ...]
    tract_col: str
    member: str | None
    columns: tuple[str, ...]
    label: str


EQUITY_SOURCES: dict[str, EquitySource] = {
    "cejst1": EquitySource(
        key="cejst1",
        manifest_name="cejst1_maine",
        tract_vintage=2010,
        default_flag="TC",
        flags=("TC", "SN_C"),
        tract_col="GEOID10",
        member=None,
        columns=("TC", "CC"),
        label="CEJST 1.0",
    ),
    "cejst2": EquitySource(
        key="cejst2",
        manifest_name="cejst2_usa",
        tract_vintage=2010,
        default_flag="SN_C",
        flags=("TC", "SN_C"),
        tract_col="GEOID10",
        member="usa.zip/usa.shp",
        columns=("TC", "CC"),
        label="CEJST 2.0",
    ),
    "eji2024": EquitySource(
        key="eji2024",
        manifest_name="eji2024_maine_csv",
        tract_vintage=2020,
        default_flag="RPL_EJI",
        flags=("RPL_EJI", "RPL_SER"),
        tract_col="GEOID",
        member="EJI_2024_Maine.csv",
        columns=("RPL_EJI",),
        label="CDC EJI 2024",
    ),
}


def load_manifest(path: Path = MANIFEST_PATH) -> dict[str, dict]:
    """Return manifest entries keyed by name."""
    with open(path, "rb") as fh:
        return {e["name"]: e for e in tomllib.load(fh).get("input", [])}


def input_path(name: str, manifest: Path = MANIFEST_PATH) -> Path:
    """Absolute path of the manifest entry ``name``."""
    entries = load_manifest(manifest)
    if name not in entries:
        raise KeyError(f"no manifest entry {name!r} in {manifest}")
    return REPO / str(entries[name]["path"])


def equity_source(key: str) -> EquitySource:
    if key not in EQUITY_SOURCES:
        raise ValueError(f"equity source must be one of {tuple(EQUITY_SOURCES)}, got {key!r}")
    return EQUITY_SOURCES[key]


def equity_path(key: str, manifest: Path = MANIFEST_PATH) -> Path:
    """Path of the equity source's file (the archive, not the member)."""
    return input_path(equity_source(key).manifest_name, manifest)
