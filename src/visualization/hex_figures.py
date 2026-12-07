"""H3 hex tables, the hex 2x2 check and the v2 hex figures (refresh S7).

Blocks stay the unit for walk times and for the headline ratio; hexes are for
the map and the regional figures (scope of work, "H3 for visuals"). Every
resident keeps their own block's access and equity flag, so the hex counts
rebuild the block 2x2 exactly. A hex is called disadvantaged when more than
half of its residents live in disadvantaged tracts (decision 7); the 2x2 by
that hex flag is a descriptive sensitivity table, not the headline.

Run isolated, one stage at a time::

    uv run python -I src/visualization/hex_figures.py crosswalk   # TIGER blocks -> data/blocks/
    uv run python -I src/visualization/hex_figures.py hexes       # data/hexes/<date>/ + gate
    uv run python -I src/visualization/hex_figures.py compare     # before/after land clipping
    uv run python -I src/visualization/hex_figures.py figures     # results/v2/figures/

Since S7c the crosswalk spreads residents over each block's land part only
(TIGER AREAWATER removed, ``h3_utils.land``). Small summaries (committed) go
to ``results/S7c/``: ``crosswalk.json``, ``hexes.json`` and ``gate.json``
(S7's originals stay in ``results/S7/``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from analysis.statistical import summarize_2x2  # noqa: E402
from h3_utils.rollup import rollup  # noqa: E402

logger = logging.getLogger(__name__)

RUN_DATE = "2026-12-06"
TIGER_BLOCKS = REPO / "data" / "raw" / "tiger2020" / RUN_DATE / "tl_2020_23_tabblock20.zip"
EJBLOCKS = REPO / "data" / "ejblocks" / RUN_DATE / "ejblocks.parquet"
CROSSWALK_DIR = REPO / "data" / "blocks"
HEX_DIR = REPO / "data" / "hexes" / RUN_DATE
RESULTS_V2 = REPO / "results" / "v2"
FIG_DIR = RESULTS_V2 / "figures"
SUMMARY_DIR = REPO / "results" / "S7c"  # S7 wrote results/S7/; S7c re-ran on land-clipped blocks
STATE_FIPS = "23"
RESOLUTIONS = (8, 9)

TRIP_TIMES = (5, 10, 15, 20, 30, 45, 60)
REPORT_MINUTES = (10, 60)
MAX_MINUTES = 60
EXPECTED_RESIDENTS = 1_362_359  # 2020 Census, Maine
HEX_THRESHOLD = 0.5  # decision 7: disadvantaged when > 50% of residents are

HEADLINE_VARIANT = "all_land"
HEADLINE_GRAPH = "min100"
HEADLINE_LAYER = "cejst2"
# layer key -> ejblocks flag column. The headline layer's columns carry no suffix.
LAYERS = {
    "cejst2": "DISADV_CEJST2",
    "eji": "DISADV_EJI",
    "eji_ser": "DISADV_EJI_SER",
    "eji_q75": "DISADV_EJI_Q75",
}
LAYER_LABELS = {
    "cejst2": "CEJST 2.0 (SN_C)",
    "eji": "EJI 2024 RPL_EJI > 0.6666",
    "eji_ser": "EJI 2024 RPL_SER > 0.6666",
    "eji_q75": "EJI 2024 RPL_EJI ≥ 0.75",
}
GRID_LAYER_KEYS = {
    "cejst2": "cejst2",
    "eji2024": "eji",
    "eji2024_ser": "eji_ser",
    "eji2024_q75": "eji_q75",
}

DATA_NOTE = (
    "Data: 2020 Census P.L. 94-171 blocks (TIGER 2020); Maine Conserved Lands, "
    "layer edited 2026-12-04; OSM walk network (Geofabrik) 2026-12-05; "
    "CEJST 2.0; walk speed 4.5 km/h. Headline v2: all conserved land."
)
TOWN_WATER_NOTE = (
    "Towns and water: TIGER/Line 2020 county subdivisions and area water. Residents are "
    "spread over each block's land only."
)
# Statewide maps leave the sea (TIGER MTFCC H2051/H2053) out, so the coast is the edge.
STATE_SEA_NOTE = "Statewide maps: the sea is not drawn; lakes and rivers are."
# Refresh S7d, decision 14: the land-clipping fallback blocks (results/S7c/REPORT.md).
NO_LAND_NOTE = (
    "7 populated census blocks (24 residents) have no land area; they are counted but "
    "hidden under water."
)


# ------------------------------------------------------------------ tables


def min_col(variant: str = HEADLINE_VARIANT, graph: str = HEADLINE_GRAPH) -> str:
    return f"MIN_{variant}_{graph}"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def layer_suffix(layer: str) -> str:
    return "" if layer == HEADLINE_LAYER else f"_{layer}"


def prepare_blocks(
    ej: pd.DataFrame,
    walk_col: str | None = None,
    trip_times: Sequence[int] = TRIP_TIMES,
    layers: dict[str, str] | None = None,
) -> pd.DataFrame:
    """Block columns the hex builder needs.

    ``access_{t}`` is 1 when the block's minimum walk time to conserved land
    is ``<= t`` minutes. A missing walk time means no parcel within
    ``MAX_MINUTES`` and counts as no access at every ``t`` (never as 0 minutes).
    Each layer's flag becomes ``disadv_{layer}`` (0/1, missing -> 0).
    """
    walk_col = walk_col or min_col()
    layers = LAYERS if layers is None else layers
    walk = ej[walk_col].astype(float)
    if (walk > MAX_MINUTES).any():
        raise ValueError(f"{walk_col} has values above {MAX_MINUTES} minutes")
    out = pd.DataFrame(
        {
            "GEOID20": ej["GEOID20"].astype(str).to_numpy(),
            "P1_001N": ej["P1_001N"].astype(float).to_numpy(),
            "walk_min": walk.to_numpy(),
        }
    )
    if "P3_001N" in ej.columns:
        out["P3_001N"] = ej["P3_001N"].astype(float).to_numpy()
    for t in trip_times:
        out[f"access_{t}"] = (walk <= t).fillna(False).astype(np.int8).to_numpy()
    for key, col in layers.items():
        out[f"disadv_{key}"] = ej[col].fillna(False).astype(np.int8).to_numpy()
    return out


def build_hex_table(
    blocks: pd.DataFrame,
    crosswalk: pd.DataFrame,
    res: int,
    trip_times: Sequence[int] = TRIP_TIMES,
    layers: Sequence[str] = tuple(LAYERS),
    headline: str = HEADLINE_LAYER,
    report_minutes: Sequence[int] = REPORT_MINUTES,
    threshold: float = HEX_THRESHOLD,
) -> gpd.GeoDataFrame:
    """Roll ``prepare_blocks`` output up to H3 cells at ``res``.

    Columns (all counts are residents, split by ``pop_fraction``):

    * ``P1_001N``, ``POP_U18``
    * ``access_{t}_pop`` / ``access_{t}_share`` for each trip time, and
      ``access_{t}_pop_disadv`` (residents with access in headline-disadvantaged
      tracts), which rebuild the headline 2x2
    * ``disadvantaged_pop``, ``disadvantaged_share`` and ``disadvantaged_hex``
      (share > ``threshold``) for the headline layer
    * for each other layer ``L``: ``disadvantaged_pop_L``, ``disadvantaged_share_L``,
      ``disadvantaged_hex_L`` and ``access_{t}_pop_disadv_L`` at ``report_minutes``
    * ``walk_min_mean``: population-weighted mean minimum walk minutes over the
      residents who reach conserved land within 60 minutes; NaN when none do
    * ``no_access_60_share``: share of residents with no conserved land within
      60 minutes (the residents ``walk_min_mean`` leaves out)

    Hexes with no residents have NaN shares and means and are never flagged.
    """
    blk = blocks.copy()
    extra = [lyr for lyr in layers if lyr != headline]
    count_cols = []
    for lyr in extra:
        flag = blk[f"disadv_{lyr}"].astype(float)
        blk[f"disadvantaged_pop_{lyr}"] = blk["P1_001N"] * flag
        count_cols.append(f"disadvantaged_pop_{lyr}")
        for t in report_minutes:
            blk[f"access_{t}_pop_disadv_{lyr}"] = blk["P1_001N"] * blk[f"access_{t}"] * flag
            count_cols.append(f"access_{t}_pop_disadv_{lyr}")

    hexes = rollup(
        blk,
        crosswalk,
        res,
        pop_col="P1_001N",
        adult_col="P3_001N" if "P3_001N" in blk.columns else None,
        count_cols=count_cols,
        flag_cols=[f"access_{t}" for t in trip_times],
        mean_cols=["walk_min"],
        disadvantaged_col=f"disadv_{headline}",
    )
    pop = hexes["P1_001N"]
    populated = pop > 0
    hexes["disadvantaged_hex"] = (hexes["disadvantaged_share"] > threshold) & populated
    for lyr in extra:
        share = (hexes[f"disadvantaged_pop_{lyr}"] / pop).where(populated)
        hexes[f"disadvantaged_share_{lyr}"] = share
        hexes[f"disadvantaged_hex_{lyr}"] = (share > threshold) & populated
    hexes = hexes.rename(columns={"walk_min": "walk_min_mean"})
    last = max(trip_times)
    if last != MAX_MINUTES:
        raise ValueError(f"trip_times must end at {MAX_MINUTES}")
    hexes["no_access_60_share"] = (1.0 - hexes[f"access_{last}_share"]).where(populated)
    hexes = hexes.reset_index()
    order = ["h3id", "res", "P1_001N", "POP_U18"]
    for t in trip_times:
        order += [f"access_{t}_pop", f"access_{t}_share", f"access_{t}_pop_disadv"]
    order += ["disadvantaged_pop", "disadvantaged_share", "disadvantaged_hex"]
    order += ["walk_min_mean", "no_access_60_share"]
    for lyr in extra:
        order += [
            f"disadvantaged_pop_{lyr}",
            f"disadvantaged_share_{lyr}",
            f"disadvantaged_hex_{lyr}",
            *(f"access_{t}_pop_disadv_{lyr}" for t in report_minutes),
        ]
    order = [c for c in order if c in hexes.columns]
    rest = [c for c in hexes.columns if c not in order and c != "geometry"]
    return hexes[[*order, *rest, "geometry"]]


def block_2x2(blocks: pd.DataFrame, t: int, layer: str = HEADLINE_LAYER) -> np.ndarray:
    """Population 2x2 from blocks. Rows [not disadv, disadv]; cols [access, no access]."""
    pop = blocks["P1_001N"].astype(float)
    acc = blocks[f"access_{t}"].astype(bool)
    dis = blocks[f"disadv_{layer}"].astype(bool)
    return np.array(
        [
            [pop[~dis & acc].sum(), pop[~dis & ~acc].sum()],
            [pop[dis & acc].sum(), pop[dis & ~acc].sum()],
        ]
    )


def hex_2x2(hexes: pd.DataFrame, t: int, layer: str = HEADLINE_LAYER) -> np.ndarray:
    """Rebuild the residents' 2x2 from hex counts (should equal ``block_2x2``)."""
    sfx = layer_suffix(layer)
    total = hexes["P1_001N"].sum()
    acc = hexes[f"access_{t}_pop"].sum()
    dis = hexes[f"disadvantaged_pop{sfx}"].sum()
    dis_acc = hexes[f"access_{t}_pop_disadv{sfx}"].sum()
    return np.array(
        [
            [acc - dis_acc, (total - dis) - (acc - dis_acc)],
            [dis_acc, dis - dis_acc],
        ]
    )


def hex_classified_2x2(hexes: pd.DataFrame, t: int, layer: str = HEADLINE_LAYER) -> np.ndarray:
    """2x2 with every resident of a hex given the hex's >50% flag.

    Residents keep their own block's access; only the equity flag moves to the
    hex. A modifiable-areal-unit sensitivity table, not a reproduction.
    """
    sfx = layer_suffix(layer)
    flagged = hexes[f"disadvantaged_hex{sfx}"].astype(bool)
    pop = hexes["P1_001N"]
    acc = hexes[f"access_{t}_pop"]
    return np.array(
        [
            [acc[~flagged].sum(), (pop - acc)[~flagged].sum()],
            [acc[flagged].sum(), (pop - acc)[flagged].sum()],
        ]
    )


def counts_from_record(result: dict) -> np.ndarray:
    c = result["counts"]
    return np.array(
        [
            [c["not_disadvantaged"]["access"], c["not_disadvantaged"]["no_access"]],
            [c["disadvantaged"]["access"], c["disadvantaged"]["no_access"]],
        ],
        dtype=float,
    )


# ------------------------------------------------------------------ stages


def load_blocks() -> pd.DataFrame:
    cols = ["GEOID20", "P1_001N", "P3_001N", min_col(), *LAYERS.values()]
    ej = pd.read_parquet(EJBLOCKS, columns=cols)
    return prepare_blocks(ej)


def crosswalk_file(res: int) -> Path:
    return CROSSWALK_DIR / f"tl_2020_{STATE_FIPS}_tabblock20_h3_{res}.parquet"


def hex_file(res: int) -> Path:
    return HEX_DIR / f"hexes_res{res}.parquet"


def write_json(obj: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, default=float) + "\n")
    logger.info(f"Wrote {path.relative_to(REPO)}")


def land_blocks_file() -> Path:
    return CROSSWALK_DIR / f"tl_2020_{STATE_FIPS}_tabblock20_land.parquet"


def build_land_blocks() -> tuple[Path, dict]:
    """Clip TIGER blocks to land (AREAWATER removed) and cache them as GeoParquet.

    Written to ``data/blocks/tl_2020_23_tabblock20_land.parquet`` in EPSG:26919
    with ``GEOID20``, ``ALAND20``, ``POP20`` and ``land_status``. Returns the
    path and the clipping diagnostics.
    """
    from config.inputs import AREAWATER_INPUTS, input_path
    from h3_utils.land import clip_to_land, read_area_water

    water = read_area_water([input_path(n) for n in AREAWATER_INPUTS])
    blocks = gpd.read_file(TIGER_BLOCKS, columns=["GEOID20", "ALAND20", "POP20"])
    land = clip_to_land(blocks, water, pop_col="POP20")
    diag = dict(land.attrs)
    path = land_blocks_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    land.attrs = {}
    land.to_parquet(path, index=False)
    return path, diag


def stage_crosswalk(_args: argparse.Namespace) -> None:
    from importlib.metadata import version

    from config.inputs import AREAWATER_INPUTS, input_path
    from h3_utils.relationship import generate_h3_crosswalks

    t0 = time.perf_counter()
    land_path, clip = build_land_blocks()
    clip["runtime_s"] = round(time.perf_counter() - t0, 1)
    out: dict = {
        "input": {"path": str(TIGER_BLOCKS.relative_to(REPO)), "sha256": sha256(TIGER_BLOCKS)},
        "water": {
            n: {"path": str(input_path(n).relative_to(REPO)), "sha256": sha256(input_path(n))}
            for n in AREAWATER_INPUTS
        },
        "land_blocks": {"path": str(land_path.relative_to(REPO)), "sha256": sha256(land_path)},
        "land_clip": clip,
        "h3_version": version("h3"),
        "resolutions": {},
    }
    for res in RESOLUTIONS:
        diag: dict = {}
        t0 = time.perf_counter()
        written = generate_h3_crosswalks(
            land_path, CROSSWALK_DIR, STATE_FIPS, resolutions=[res], diagnostics=diag
        )
        elapsed = time.perf_counter() - t0
        path = written[res]
        xw = pd.read_parquet(path)
        sums = xw.groupby("GEOID20")["pop_fraction"].sum()
        out["resolutions"][str(res)] = {
            "path": str(path.relative_to(REPO)),
            "sha256": sha256(path),
            "runtime_s": round(elapsed, 1),
            **diag[res],
            "max_abs_sum_error_after_normalizing": float(np.abs(sums - 1).max()),
        }
    write_json(out, SUMMARY_DIR / "crosswalk.json")


def stage_hexes(_args: argparse.Namespace) -> None:
    blocks = load_blocks()
    record = json.loads((RESULTS_V2 / "results.json").read_text())
    grid = pd.read_csv(RESULTS_V2 / "grid.csv")
    HEX_DIR.mkdir(parents=True, exist_ok=True)
    gate: dict = {
        "rule": "hex counts, rounded to whole residents, rebuild the block population 2x2 "
        "exactly (difference 0) for every layer at 10 and 60 min; residents sum to "
        f"{EXPECTED_RESIDENTS:,}",
        "threshold_hex": HEX_THRESHOLD,
        "inputs": {
            "ejblocks": {"path": str(EJBLOCKS.relative_to(REPO)), "sha256": sha256(EJBLOCKS)},
            "results_v2": {
                "path": "results/v2/results.json",
                "sha256": sha256(RESULTS_V2 / "results.json"),
            },
        },
        "block_check": {},
        "residents": {"blocks": float(blocks["P1_001N"].sum())},
        "reproduction": {},
        "hex_classified": {},
        "passed": True,
    }
    # The block 2x2 from MIN <= t must equal the recorded one (access definition check).
    for t in REPORT_MINUTES:
        b = block_2x2(blocks, t)
        rec = counts_from_record(record["results"][f"{t}min"])
        gate["block_check"][f"{t}min"] = float(np.abs(b - rec).max())
        if np.abs(b - rec).max() != 0:
            gate["passed"] = False
    if round(gate["residents"]["blocks"]) != EXPECTED_RESIDENTS:
        gate["passed"] = False
    summary: dict = {"hex_files": {}}
    for res in RESOLUTIONS:
        xw = pd.read_parquet(crosswalk_file(res))
        hexes = build_hex_table(blocks, xw, res)
        path = hex_file(res)
        hexes.to_parquet(path, index=False)
        summary["hex_files"][str(res)] = {
            "path": str(path.relative_to(REPO)),
            "sha256": sha256(path),
            "cells": len(hexes),
            "cells_with_residents": int((hexes["P1_001N"] > 0).sum()),
            "residents": float(hexes["P1_001N"].sum()),
            "disadvantaged_hexes": {
                lyr: int(hexes[f"disadvantaged_hex{layer_suffix(lyr)}"].sum()) for lyr in LAYERS
            },
            "columns": [c for c in hexes.columns if c != "geometry"],
        }
        residents = float(hexes["P1_001N"].sum())
        gate["residents"][str(res)] = residents
        if round(residents) != EXPECTED_RESIDENTS:
            gate["passed"] = False
        repro: dict = {}
        classified: dict = {}
        for lyr in LAYERS:
            for t in REPORT_MINUTES:
                hx = hex_2x2(hexes, t, lyr)
                if lyr == HEADLINE_LAYER:
                    ref = counts_from_record(record["results"][f"{t}min"])
                else:
                    gkey = {v: k for k, v in GRID_LAYER_KEYS.items()}[lyr]
                    row = grid[
                        (grid.layer == gkey)
                        & (grid.variant == HEADLINE_VARIANT)
                        & (grid.population == "all")
                        & (grid.minutes == t)
                    ].iloc[0]
                    ref = np.array(
                        [
                            [row.other_access, row.other_total - row.other_access],
                            [row.disadv_access, row.disadv_total - row.disadv_access],
                        ],
                        dtype=float,
                    )
                raw_diff = float(np.abs(hx - ref).max())
                diff = float(np.abs(np.rint(hx) - ref).max())
                ok = diff == 0
                repro[f"{lyr}/{t}min"] = {
                    "hex": np.rint(hx).tolist(),
                    "reference": ref.tolist(),
                    "max_abs_diff": diff,
                    "max_abs_diff_unrounded": raw_diff,
                    "pass": ok,
                }
                if not ok:
                    gate["passed"] = False
                hc = np.rint(hex_classified_2x2(hexes, t, lyr))
                s = summarize_2x2(hc)
                classified[f"{lyr}/{t}min"] = {
                    "counts": s["counts"],
                    "share_with_access": s["share_with_access"],
                    "risk_ratio": s["risk_ratio"],
                    "block_rr": float(summarize_2x2(ref)["risk_ratio"]["estimate"]),
                }
        gate["reproduction"][str(res)] = repro
        gate["hex_classified"][str(res)] = classified
    write_json(summary, SUMMARY_DIR / "hexes.json")
    write_json(gate, SUMMARY_DIR / "gate.json")
    if not gate["passed"]:
        raise SystemExit("GATE FAILED: see results/S7c/gate.json")
    logger.info("Gate passed")


def compare_hex_tables(
    before: pd.DataFrame, after: pd.DataFrame, water_share: pd.Series | None = None
) -> dict:
    """Populated-hex counts before and after land clipping.

    ``water_share`` (indexed by h3id) is the share of each hex's area that is
    water; hexes that lose all residents are split by whether most of the hex
    is water.
    """
    b = before.set_index("h3id")["P1_001N"]
    a = after.set_index("h3id")["P1_001N"].reindex(b.index.union(after["h3id"]), fill_value=0.0)
    b = b.reindex(a.index, fill_value=0.0)
    was, now = b > 0, a > 0
    gone = was & ~now
    out = {
        "populated_before": int(was.sum()),
        "populated_after": int(now.sum()),
        "populated_hexes_removed": int(gone.sum()),
        "populated_hexes_added": int((now & ~was).sum()),
        "residents_moved": float((b - a).clip(lower=0).sum()),
        "residents_in_removed_hexes_before": float(b[gone].sum()),
    }
    if water_share is not None:
        ws = water_share.reindex(a.index[gone])
        out["removed_mostly_water"] = int((ws > 0.5).sum())
        out["removed_median_water_share"] = float(ws.median()) if len(ws) else None
    return out


def hex_water_share(h3ids: Sequence[str], water: gpd.GeoSeries) -> pd.Series:
    """Share of each hex's area covered by water polygons (EPSG:26919 areas)."""
    import shapely

    from h3_utils.relationship import hex_polygons

    hexes = hex_polygons(h3ids, crs=MAP_CRS)
    geoms = hexes.to_numpy()
    wg = shapely.make_valid(water.to_crs(MAP_CRS).to_numpy())
    h_idx, w_idx = shapely.STRtree(wg).query(geoms, predicate="intersects")
    inter = shapely.area(shapely.intersection(geoms[h_idx], wg[w_idx]))
    covered = pd.Series(inter).groupby(h_idx).sum().reindex(range(len(geoms)), fill_value=0.0)
    return pd.Series(
        (covered.to_numpy() / shapely.area(geoms)).clip(0, 1), index=hexes.index, name="water_share"
    )


def stage_compare(_args: argparse.Namespace) -> None:
    """Before/after land clipping: populated hexes and the hex-classified RR."""
    from config.inputs import AREAWATER_INPUTS, input_path
    from h3_utils.land import read_area_water

    before_dir = HEX_DIR / "s7_unclipped"
    water = read_area_water([input_path(n) for n in AREAWATER_INPUTS])
    s7_gate = json.loads((REPO / "results" / "S7" / "gate.json").read_text())
    s7c_gate = json.loads((SUMMARY_DIR / "gate.json").read_text())
    out: dict = {"before": "S7 (blocks include water)", "after": "S7c (blocks clipped to land)"}
    for res in RESOLUTIONS:
        before = pd.read_parquet(
            before_dir / f"hexes_res{res}.parquet", columns=["h3id", "P1_001N"]
        )
        after = pd.read_parquet(hex_file(res), columns=["h3id", "P1_001N"])
        gone = set(before.loc[before.P1_001N > 0, "h3id"]) - set(
            after.loc[after.P1_001N > 0, "h3id"]
        )
        ws = hex_water_share(sorted(gone), water)
        rec = compare_hex_tables(before, after, ws)
        rec["hex_classified_rr"] = {
            key: {
                "before": s7_gate["hex_classified"][str(res)][key]["risk_ratio"]["estimate"],
                "after": s7c_gate["hex_classified"][str(res)][key]["risk_ratio"]["estimate"],
                "block": s7c_gate["hex_classified"][str(res)][key]["block_rr"],
            }
            for key in s7c_gate["hex_classified"][str(res)]
        }
        out[str(res)] = rec
    write_json(out, SUMMARY_DIR / "before_after.json")


# ------------------------------------------------------------------ figures

MAP_CRS = "EPSG:26919"
SEQ_CMAP = "Blues"  # one single-hue sequential ramp for every map
OUTLINE = "#c2410c"  # dark orange: separates from the blue ramp under CVD
LAND = "#e4e4e4"
RAMP_START = 0.15  # start the ramp at a light blue so 0% never reads as "no residents"
INK = "#222222"
MUTED = "#666666"
SERIES = {10: "#1f5fa8", 60: "#c2410c"}  # blue / orange, CVD-safe pair

# City insets framed on TIGER 2020 county subdivisions (refresh S7c): the frame is the
# land of the named towns plus INSET_BUFFER_M, widened to the axes' aspect ratio.
# key -> (title, towns that set the frame, other towns labelled in priority order).
# The frame towns are labelled first and larger; the others are labelled where they
# fit (refresh S7d: inside the frame, no overlapping labels; see label_towns).
# Peaks and Cushing islands are part of Portland, not county subdivisions, so they
# have no TIGER 2020 name in the pinned inputs and are not labelled.
INSETS = {
    "portland": (
        "Portland",
        ("Portland", "South Portland", "Westbrook"),
        (
            "Falmouth",
            "Cape Elizabeth",
            "Scarborough",
            "Gorham",
            "Cumberland",
            "Yarmouth",
            "Long Island",
            "Chebeague Island",
        ),
    ),
    "lewiston_auburn": (
        "Lewiston–Auburn",
        ("Lewiston", "Auburn"),
        ("Poland", "Minot", "Turner", "Greene", "Sabattus", "Lisbon", "Mechanic Falls"),
    ),
    "bangor": (
        "Bangor",
        ("Bangor", "Brewer"),
        ("Hampden", "Hermon", "Veazie", "Orono", "Old Town", "Glenburn", "Holden", "Orrington"),
    ),
}
INSET_BUFFER_M = 1000.0
REFERENCE_LAYERS = ("towns", "water")  # add "roads" here once that layer exists
# Statewide: the water layer has no sea there, and the sea mask hides the seaward
# edges of coastal hexes (in the background colour), so the coast is the map edge.
STATE_REFERENCE_LAYERS = (*REFERENCE_LAYERS, "sea_mask")


def label_inset_towns(ax, key: str, bounds, sizes=(8.0, 7.0), avoid=()) -> list[str]:
    """Label an inset's frame towns, then its other towns, skipping collisions.

    ``avoid``: artists (legend, scale bar) that labels must not overlap.
    """
    from visualization.reference_layers import label_towns

    renderer = ax.figure.canvas.get_renderer()
    taken: list = [a.get_window_extent(renderer) for a in avoid if a is not None]
    done = label_towns(ax, INSETS[key][1], fontsize=sizes[0], bounds=bounds, taken=taken)
    done += label_towns(
        ax,
        INSETS[key][2],
        fontsize=sizes[1],
        bounds=bounds,
        taken=taken,
        margin=0.03,
        min_visible_frac=0.002,
    )
    return done


def inset_frame(key: str, aspect: float | None = None) -> tuple[float, float, float, float]:
    """Inset bounds in MAP_CRS from the inset's frame towns."""
    from visualization.reference_layers import town_frame

    return town_frame(INSETS[key][1], buffer_m=INSET_BUFFER_M, aspect=aspect)


def _style():
    import matplotlib.pyplot as plt

    plt.rcParams.update(
        {
            "font.size": 9,
            "axes.titlesize": 11,
            "axes.titleweight": "bold",
            "axes.labelcolor": INK,
            "text.color": INK,
            "xtick.color": MUTED,
            "ytick.color": MUTED,
            "axes.edgecolor": MUTED,
            "svg.fonttype": "none",
        }
    )


COAST_OPENING_M = 40.0  # sliver removal for the statewide coast outline (metres)


def state_coast_outline(outline: gpd.GeoSeries | None = None) -> gpd.GeoSeries:
    """Maine land outline with the sea (see reference_layers.is_sea) removed: the coast is its edge.

    ``state_outline`` unions blocks with land, and coastal blocks run out over
    the sea; subtracting the ``sea_mask`` layer leaves the coastline (cached).
    The two are simplified differently, so the difference leaves thin slivers
    along the sea's outer edge; a morphological opening of ``COAST_OPENING_M``
    (far below one pixel, about 200 m, on the statewide maps) removes them.
    """
    import shapely

    from visualization import reference_layers as ref

    sea_path = ref.cache_path("sea_mask", "state")
    key = sea_path.stem.rsplit("_", 1)[-1]
    cache = HEX_DIR / f"maine_coast_outline_open{COAST_OPENING_M:g}_{key}.parquet"
    if cache.exists():
        return gpd.read_parquet(cache).geometry
    outline = state_outline() if outline is None else outline
    sea = ref.load_layer("sea_mask", "state")
    geom = shapely.difference(
        shapely.make_valid(outline.union_all()), shapely.union_all(sea.geometry.to_numpy())
    )
    geom = shapely.buffer(shapely.buffer(geom, -COAST_OPENING_M), COAST_OPENING_M)
    out = gpd.GeoSeries([geom], crs=MAP_CRS)
    gpd.GeoDataFrame(geometry=out).to_parquet(cache)
    return out


def state_outline() -> gpd.GeoSeries:
    """Maine land outline: the union of TIGER 2020 blocks with land area (cached)."""
    import shapely

    cache = HEX_DIR / "maine_land_outline.parquet"
    if cache.exists():
        return gpd.read_parquet(cache).geometry
    blocks = gpd.read_file(TIGER_BLOCKS, columns=["GEOID20", "ALAND20"])
    land = blocks.loc[blocks["ALAND20"] > 0].to_crs(MAP_CRS)
    geom = shapely.coverage_union_all(shapely.make_valid(land.geometry.to_numpy()))
    geom = shapely.simplify(geom, 50)
    out = gpd.GeoSeries([geom], crs=MAP_CRS)
    gpd.GeoDataFrame(geometry=out).to_parquet(cache)
    return out


def _note(fig, extra: str = "", y: float = 0.0) -> None:
    # Hang the note below the figure (va="top"); bbox_inches="tight" keeps it, and it
    # can no longer run into the colour bar however many lines it wraps to.
    fig.text(
        0.01,
        y,
        DATA_NOTE + (" " + extra if extra else ""),
        fontsize=6.5,
        color=MUTED,
        ha="left",
        va="top",
        wrap=True,
    )


def _save(fig, name: str, svg: bool) -> list[Path]:
    import matplotlib.pyplot as plt

    FIG_DIR.mkdir(parents=True, exist_ok=True)
    paths = [FIG_DIR / f"{name}.png"]
    fig.savefig(paths[0], dpi=200, bbox_inches="tight", metadata={"Software": None})
    if svg:
        paths.append(FIG_DIR / f"{name}.svg")
        fig.savefig(paths[1], dpi=200, bbox_inches="tight", metadata={"Date": None})
    plt.close(fig)
    for p in paths:
        logger.info(f"Wrote {p.relative_to(REPO)}")
    return paths


def _map_axes(ax) -> None:
    ax.set_axis_off()
    ax.set_aspect("equal")


def _cmap():
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    base = plt.get_cmap(SEQ_CMAP)
    return ListedColormap(base(np.linspace(RAMP_START, 1.0, 256)), name=f"{SEQ_CMAP}_trunc")


def _choropleth(
    ax,
    hexes: gpd.GeoDataFrame,
    col: str,
    vmin: float,
    vmax: float,
    outline_flag: str | None = None,
    linewidth_outline: float = 0.6,
):
    from matplotlib.colors import Normalize

    norm = Normalize(vmin=vmin, vmax=vmax)
    pop = hexes[hexes["P1_001N"] > 0]
    vals = pop[pop[col].notna()]
    coll = vals.plot(
        ax=ax,
        column=col,
        cmap=_cmap(),
        norm=norm,
        edgecolor="face",
        linewidth=0.15,
        rasterized=True,
    )
    if outline_flag is not None:
        flagged = pop[pop[outline_flag]]
        if len(flagged):
            outline = flagged.dissolve().boundary
            outline.plot(ax=ax, color=OUTLINE, linewidth=linewidth_outline, rasterized=True)
    return coll, norm


def _colorbar(fig, ax, norm, label: str, fmt=None, extend: str = "neither"):
    from matplotlib.cm import ScalarMappable

    sm = ScalarMappable(norm=norm, cmap=_cmap())
    cb = fig.colorbar(
        sm, ax=ax, orientation="horizontal", fraction=0.035, pad=0.01, shrink=0.7, extend=extend
    )
    cb.set_label(label, color=INK)
    cb.outline.set_visible(False)
    if fmt is not None:
        cb.ax.xaxis.set_major_formatter(fmt)
    return cb


def _below(cb, gap_in: float = 0.62) -> float:
    """Figure y about ``gap_in`` inches under a horizontal colour bar (clears its label)."""
    return max(cb.ax.get_position().y0 - gap_in / cb.ax.figure.get_figheight(), 0.0)


def _legend(ax, handles, framed: bool = False) -> None:
    leg = ax.legend(handles=handles, loc="lower right", frameon=framed, fontsize=8)
    if framed:
        leg.get_frame().set_facecolor("white")
        leg.get_frame().set_edgecolor("none")
        leg.get_frame().set_alpha(0.9)


def statewide_maps(hexes: gpd.GeoDataFrame, outline: gpd.GeoSeries) -> list[Path]:
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from matplotlib.ticker import PercentFormatter

    from visualization import reference_layers as ref

    _style()
    hx = hexes.to_crs(MAP_CRS)
    no_res = Patch(facecolor=LAND, edgecolor="none", label="No residents")
    outlined = Line2D([], [], color=OUTLINE, lw=1.2, label="Disadvantaged hex (> 50% of residents)")
    specs = [
        (
            "hex_res8_access10",
            "Share of residents within a 10-minute walk of conserved land",
            "access_10_share",
            (0, 1),
            "Residents within 10 min",
            PercentFormatter(1.0, decimals=0),
            None,
            [no_res],
            "neither",
        ),
        (
            "hex_res8_disadvantaged_cejst2",
            "Share of residents in CEJST 2.0 disadvantaged tracts",
            "disadvantaged_share",
            (0, 1),
            "Residents in disadvantaged tracts (CEJST 2.0)",
            PercentFormatter(1.0, decimals=0),
            "disadvantaged_hex",
            [no_res, outlined],
            "neither",
        ),
        (
            "hex_res8_walk_minutes",
            "Mean walk to the nearest conserved land",
            "walk_min_mean",
            (0, 60),
            "Mean walk minutes (residents who reach conserved land within 60 min)",
            None,
            None,
            [
                no_res,
                Patch(
                    facecolor="#b0b0b0",
                    hatch="////",
                    edgecolor="#808080",
                    label="No resident within 60 min",
                ),
            ],
            "neither",
        ),
    ]
    coast = state_coast_outline(outline)
    paths = []
    for name, title, col, (vmin, vmax), label, fmt, flag, handles, extend in specs:
        fig, ax = plt.subplots(figsize=(7.2, 9.6))
        coast.plot(ax=ax, color=LAND, linewidth=0, rasterized=True)
        if col == "walk_min_mean":
            none = hx[(hx["P1_001N"] > 0) & hx[col].isna()]
            none.plot(
                ax=ax,
                facecolor="#b0b0b0",
                edgecolor="#808080",
                hatch="////",
                linewidth=0,
                rasterized=True,
            )
        _, norm = _choropleth(ax, hx, col, vmin, vmax, outline_flag=flag, linewidth_outline=0.5)
        ref_handles = ref.draw_reference_layers(ax, STATE_REFERENCE_LAYERS, scale="state")
        coast.boundary.plot(ax=ax, color="#9a9a9a", linewidth=0.3, rasterized=True, zorder=5)
        _map_axes(ax)
        ax.set_title(title, loc="left")
        ax.text(
            0,
            1.0,
            "H3 resolution 8 (about 0.74 km² per hex); residents keep their own block's values",
            transform=ax.transAxes,
            fontsize=8,
            color=MUTED,
            va="bottom",
        )
        cb = _colorbar(fig, ax, norm, label, fmt, extend)
        _legend(ax, [*handles, *ref_handles])
        extra = ""
        if col == "walk_min_mean":
            extra = (
                f"{(hx.loc[hx.P1_001N > 0, 'no_access_60_share'] * hx.loc[hx.P1_001N > 0, 'P1_001N']).sum() / hx.P1_001N.sum():.1%} "
                "of residents have no conserved land within 60 min and are not averaged in."
            )
        _note(
            fig, f"{TOWN_WATER_NOTE} {STATE_SEA_NOTE} {NO_LAND_NOTE} {extra}".strip(), y=_below(cb)
        )
        paths += _save(fig, name, svg=True)
    return paths


INSET_ASPECT = 1.2  # width / height of the inset map frame
INSET_LABELS: dict[str, list[str]] = {}  # towns labelled on each inset (filled by city_insets)


def _scale_bar(ax, bounds: Sequence[float]):
    """A 1, 2 or 5 km bar (about a sixth of the frame width), bottom left on a white box."""
    from matplotlib.patches import Rectangle

    xmin, ymin, xmax, ymax = bounds
    km = max(k for k in (1, 2, 5, 10) if k * 1000 <= (xmax - xmin) / 5 or k == 1)
    length = km * 1000
    pad = 0.02 * (xmax - xmin)
    x0, y0 = xmin + 0.04 * (xmax - xmin), ymin + 0.05 * (ymax - ymin)
    box = ax.add_patch(
        Rectangle(
            (x0 - pad, y0 - pad),
            length + 2 * pad,
            0.07 * (ymax - ymin),
            facecolor="white",
            edgecolor="none",
            alpha=0.9,
            zorder=7,
        )
    )
    ax.plot([x0, x0 + length], [y0, y0], color=INK, lw=2, zorder=8)
    ax.text(
        x0 + length / 2,
        y0 + 0.012 * (ymax - ymin),
        f"{km} km",
        ha="center",
        va="bottom",
        fontsize=8,
        zorder=8,
    )
    return box


def city_insets(hexes9: gpd.GeoDataFrame, outline: gpd.GeoSeries) -> list[Path]:
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from matplotlib.ticker import PercentFormatter

    from visualization import reference_layers as ref

    _style()
    hx_all = hexes9.to_crs(MAP_CRS)
    paths = []
    for key, (label, frame_towns, _others) in INSETS.items():
        bounds = inset_frame(key, aspect=INSET_ASPECT)
        xmin, ymin, xmax, ymax = bounds
        hx = hx_all.cx[xmin:xmax, ymin:ymax]
        fig, ax = plt.subplots(figsize=(7.2, 6.6))
        outline.clip(bounds).plot(ax=ax, color=LAND, linewidth=0)
        _, norm = _choropleth(
            ax, hx, "access_10_share", 0, 1, outline_flag="disadvantaged_hex", linewidth_outline=1.0
        )
        ref_handles = ref.draw_reference_layers(ax, REFERENCE_LAYERS, scale="inset", bounds=bounds)
        ax.set_xlim(xmin, xmax)
        ax.set_ylim(ymin, ymax)
        _map_axes(ax)
        bar = _scale_bar(ax, bounds)
        w_km, h_km = (xmax - xmin) / 1000, (ymax - ymin) / 1000
        ax.set_title(
            f"{label}: residents within a 10-minute walk of conserved land", loc="left", pad=30
        )
        ax.text(
            0,
            1.0,
            f"H3 resolution 9 (about 0.105 km² per hex); frame: {', '.join(frame_towns)} "
            f"+ {INSET_BUFFER_M / 1000:g} km\n(about {w_km:.0f} × {h_km:.0f} km). Orange outline: "
            "more than half of the hex's residents live in CEJST 2.0 disadvantaged tracts",
            transform=ax.transAxes,
            fontsize=8,
            color=MUTED,
            va="bottom",
        )
        cb = _colorbar(fig, ax, norm, "Residents within 10 min", PercentFormatter(1.0, decimals=0))
        _legend(
            ax,
            [
                Patch(facecolor=LAND, edgecolor="none", label="No residents"),
                Line2D([], [], color=OUTLINE, lw=1.5, label="Disadvantaged hex"),
                *ref_handles,
            ],
            framed=True,
        )
        _note(fig, f"{TOWN_WATER_NOTE} {NO_LAND_NOTE}", y=_below(cb))
        # Label last: the collision check needs the final layout (colour bar, title).
        labelled = label_inset_towns(ax, key, bounds, avoid=(ax.get_legend(), bar))
        logger.info(f"{key}: labelled {', '.join(labelled)}")
        INSET_LABELS[key] = labelled
        paths += _save(fig, f"hex_res9_access10_{key}", svg=True)
    return paths


VERSION_ORDER = [
    ("v1", "v1 published (2023)"),
    ("v1-tiles", "v1-tiles (Nov 2025 tiles)"),
    ("v1.1-tiles", "v1.1-tiles (new flag, tiles)"),
    ("v2a", "v2a (2026 data, old method)"),
    ("v2-largest", "v2-largest (largest component)"),
    ("v2-allcomp", "v2-allcomp (any component)"),
    ("v2", "v2 headline (components ≥ 100 nodes)"),
]
VARIANT_LABELS = {
    "all_land": "all land",
    "excl_no_access": "excl. no access",
    "allowed_only": "allowed only",
}


def _rr_panel(ax, labels, rows, title, highlight=None):
    """Dot + 95% CI per row; rows = list of {minutes: (est, lo, hi)}."""
    n = len(labels)
    y = np.arange(n)[::-1]
    offsets = {10: 0.17, 60: -0.17}
    for t in REPORT_MINUTES:
        est = np.array([r[t][0] for r in rows])
        lo = np.array([r[t][1] for r in rows])
        hi = np.array([r[t][2] for r in rows])
        yy = y + offsets[t]
        ax.errorbar(
            est,
            yy,
            xerr=[est - lo, hi - est],
            fmt="none",
            ecolor=SERIES[t],
            elinewidth=2,
            capsize=0,
        )
        ax.plot(
            est, yy, "o", ms=6, color=SERIES[t], mec="white", mew=1.0, label=f"{t} min", zorder=3
        )
    ax.axvline(1.0, color=MUTED, lw=1, ls="--", zorder=0)
    ax.set_yticks(y)
    ax.set_yticklabels(labels)
    if highlight is not None:
        # set_yticklabels keeps label order: label i belongs to row i.
        ax.get_yticklabels()[highlight].set_fontweight("bold")
        ax.get_yticklabels()[highlight].set_color(INK)
        for t in REPORT_MINUTES:
            est = rows[highlight][t][0]
            ax.annotate(
                f"{est:.3f}",
                (est, y[highlight] + offsets[t]),
                xytext=(7, 0),
                textcoords="offset points",
                va="center",
                fontsize=7.5,
                color=INK,
            )
    ax.set_title(title, loc="left")
    ax.grid(axis="x", color="#e5e5e5", lw=0.6)
    ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.tick_params(axis="y", length=0)


def rr_figure() -> list[Path]:
    import matplotlib.pyplot as plt

    _style()
    rows, labels = [], []
    for v, lab in VERSION_ORDER:
        r = json.loads((REPO / "results" / v / "results.json").read_text())["results"]
        rows.append(
            {
                t: (r[f"{t}min"]["risk_ratio"]["estimate"], *r[f"{t}min"]["risk_ratio"]["ci95"])
                for t in REPORT_MINUTES
            }
        )
        labels.append(lab)
    grid = pd.read_csv(RESULTS_V2 / "grid.csv")
    grid = grid[grid.population == "all"]
    glabels, grows = [], []
    for gkey, lyr in GRID_LAYER_KEYS.items():
        for var in VARIANT_LABELS:
            sub = grid[(grid.layer == gkey) & (grid.variant == var)].set_index("minutes")
            grows.append({t: (sub.rr[t], sub.rr_lo[t], sub.rr_hi[t]) for t in REPORT_MINUTES})
            glabels.append(f"{LAYER_LABELS[lyr]} · {VARIANT_LABELS[var]}")

    fig, (a1, a2) = plt.subplots(
        2,
        1,
        figsize=(7.6, 9.4),
        gridspec_kw={"height_ratios": [len(rows), len(grows)]},
        sharex=True,
    )
    _rr_panel(
        a1, labels, rows, "Across versions (CEJST, all conserved land)", highlight=len(rows) - 1
    )
    _rr_panel(
        a2, glabels, grows, "v2 grid: 4 equity layers × 3 public-access variants", highlight=0
    )
    for k in range(1, 4):  # separators between layers
        a2.axhline(len(grows) - 3 * k - 0.5, color="#d0d0d0", lw=0.6)
    a2.set_xlabel(
        "Risk ratio: share of other residents with access ÷ share of disadvantaged residents "
        "(95% CI)\nRR > 1: disadvantaged residents are less likely to have access"
    )
    a1.legend(loc="upper left", frameon=False, title="Walk time", fontsize=8, title_fontsize=8)

    fig.suptitle(
        "Access gap (risk ratio) at 10 and 60 minutes", x=0.01, ha="left", fontweight="bold"
    )
    fig.tight_layout(rect=(0, 0.03, 1, 0.98))
    fig.text(
        0.01,
        0.005,
        "Sources: results/<version>/results.json and results/v2/grid.csv (all residents). "
        "Block-level population-weighted 2x2; 95% CIs (statsmodels Table2x2) are mostly narrower "
        "than the dots.",
        fontsize=6.5,
        color=MUTED,
    )
    return _save(fig, "rr_versions_and_grid", svg=True)


def stage_figures(_args: argparse.Namespace) -> None:
    outline = state_outline()
    hex8 = gpd.read_parquet(hex_file(8))
    hex9 = gpd.read_parquet(hex_file(9))
    statewide_maps(hex8, outline)
    city_insets(hex9, outline)
    rr_figure()


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    stages = {
        "crosswalk": stage_crosswalk,
        "hexes": stage_hexes,
        "compare": stage_compare,
        "figures": stage_figures,
    }
    parser.add_argument("stage", choices=list(stages))
    args = parser.parse_args(argv)
    stages[args.stage](args)


if __name__ == "__main__":
    main()
