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
    uv run python -I src/visualization/hex_figures.py figures     # results/v2/figures/

Small summaries (committed) go to ``results/S7/``: ``crosswalk.json``,
``hexes.json`` and ``gate.json``.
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
S7_DIR = REPO / "results" / "S7"
STATE_FIPS = "23"
RESOLUTIONS = (8, 9)

TRIP_TIMES = (5, 10, 15, 20, 30, 45, 60)
REPORT_MINUTES = (10, 60)
MAX_MINUTES = 60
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


def stage_crosswalk(_args: argparse.Namespace) -> None:
    from importlib.metadata import version

    from h3_utils.relationship import generate_h3_crosswalks

    out: dict = {
        "input": {"path": str(TIGER_BLOCKS.relative_to(REPO)), "sha256": sha256(TIGER_BLOCKS)},
        "h3_version": version("h3"),
        "resolutions": {},
    }
    for res in RESOLUTIONS:
        diag: dict[int, dict] = {}
        t0 = time.perf_counter()
        written = generate_h3_crosswalks(
            TIGER_BLOCKS, CROSSWALK_DIR, STATE_FIPS, resolutions=[res], diagnostics=diag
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
    write_json(out, S7_DIR / "crosswalk.json")


def stage_hexes(_args: argparse.Namespace) -> None:
    blocks = load_blocks()
    record = json.loads((RESULTS_V2 / "results.json").read_text())
    grid = pd.read_csv(RESULTS_V2 / "grid.csv")
    HEX_DIR.mkdir(parents=True, exist_ok=True)
    gate: dict = {
        "rule": "hex counts rebuild the block population 2x2 within 1 person per cell",
        "threshold_hex": HEX_THRESHOLD,
        "inputs": {
            "ejblocks": {"path": str(EJBLOCKS.relative_to(REPO)), "sha256": sha256(EJBLOCKS)},
            "results_v2": {
                "path": "results/v2/results.json",
                "sha256": sha256(RESULTS_V2 / "results.json"),
            },
        },
        "block_check": {},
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
                diff = float(np.abs(hx - ref).max())
                ok = diff <= 1.0
                repro[f"{lyr}/{t}min"] = {
                    "hex": hx.tolist(),
                    "reference": ref.tolist(),
                    "max_abs_diff": diff,
                    "pass": ok,
                }
                if lyr == HEADLINE_LAYER and not ok:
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
    write_json(summary, S7_DIR / "hexes.json")
    write_json(gate, S7_DIR / "gate.json")
    if not gate["passed"]:
        raise SystemExit("GATE FAILED: see results/S7/gate.json")
    logger.info("Gate passed")


# ------------------------------------------------------------------ figures

MAP_CRS = "EPSG:26919"
SEQ_CMAP = "Blues"  # one single-hue sequential ramp for every map
OUTLINE = "#c2410c"  # dark orange: separates from the blue ramp under CVD
LAND = "#e4e4e4"
RAMP_START = 0.15  # start the ramp at a light blue so 0% never reads as "no residents"
INK = "#222222"
MUTED = "#666666"
SERIES = {10: "#1f5fa8", 60: "#c2410c"}  # blue / orange, CVD-safe pair

# Approximate city boxes (lon/lat), each about 16 x 13 km.
INSETS = {
    "portland": ("Portland", (-70.36, 43.60, -70.17, 43.72)),
    "lewiston_auburn": ("Lewiston–Auburn", (-70.30, 44.04, -70.11, 44.15)),
    "bangor": ("Bangor", (-68.88, 44.75, -68.70, 44.86)),
}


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


def _note(fig, extra: str = "") -> None:
    fig.text(
        0.01,
        0.005,
        DATA_NOTE + (" " + extra if extra else ""),
        fontsize=6.5,
        color=MUTED,
        ha="left",
        va="bottom",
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
    paths = []
    for name, title, col, (vmin, vmax), label, fmt, flag, handles, extend in specs:
        fig, ax = plt.subplots(figsize=(7.2, 9.6))
        outline.plot(ax=ax, color=LAND, linewidth=0, rasterized=True)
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
        outline.boundary.plot(ax=ax, color="#9a9a9a", linewidth=0.3, rasterized=True)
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
        _colorbar(fig, ax, norm, label, fmt, extend)
        _legend(ax, handles)
        extra = ""
        if col == "walk_min_mean":
            extra = (
                f"{(hx.loc[hx.P1_001N > 0, 'no_access_60_share'] * hx.loc[hx.P1_001N > 0, 'P1_001N']).sum() / hx.P1_001N.sum():.1%} "
                "of residents have no conserved land within 60 min and are not averaged in."
            )
        _note(fig, extra)
        paths += _save(fig, name, svg=True)
    return paths


def city_insets(hexes9: gpd.GeoDataFrame, outline: gpd.GeoSeries) -> list[Path]:
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from matplotlib.ticker import PercentFormatter
    from shapely.geometry import box

    _style()
    paths = []
    for key, (label, bbox) in INSETS.items():
        frame = gpd.GeoSeries([box(*bbox)], crs="EPSG:4326").to_crs(MAP_CRS)
        hx = hexes9[hexes9.intersects(box(*bbox))].to_crs(MAP_CRS)
        fig, ax = plt.subplots(figsize=(7.2, 6.6))
        outline.clip(frame.total_bounds).plot(ax=ax, color=LAND, linewidth=0)
        _, norm = _choropleth(
            ax, hx, "access_10_share", 0, 1, outline_flag="disadvantaged_hex", linewidth_outline=1.0
        )
        xmin, ymin, xmax, ymax = frame.total_bounds
        ax.set_xlim(xmin, xmax)
        ax.set_ylim(ymin, ymax)
        _map_axes(ax)
        # 2 km scale bar
        x0, y0 = xmin + 0.04 * (xmax - xmin), ymin + 0.05 * (ymax - ymin)
        from matplotlib.patches import Rectangle

        ax.add_patch(
            Rectangle(
                (x0 - 300, y0 - 300),
                2600,
                0.07 * (ymax - ymin),
                facecolor="white",
                edgecolor="none",
                alpha=0.9,
                zorder=4,
            )
        )
        ax.plot([x0, x0 + 2000], [y0, y0], color=INK, lw=2, zorder=5)
        ax.text(
            x0 + 1000,
            y0 + 0.012 * (ymax - ymin),
            "2 km",
            ha="center",
            va="bottom",
            fontsize=8,
            zorder=5,
        )
        ax.set_title(
            f"{label}: residents within a 10-minute walk of conserved land", loc="left", pad=30
        )
        ax.text(
            0,
            1.0,
            "H3 resolution 9 (about 0.105 km² per hex). Orange outline: more than half of the\n"
            "hex's residents live in CEJST 2.0 disadvantaged tracts",
            transform=ax.transAxes,
            fontsize=8,
            color=MUTED,
            va="bottom",
        )
        _colorbar(fig, ax, norm, "Residents within 10 min", PercentFormatter(1.0, decimals=0))
        _legend(
            ax,
            [
                Patch(facecolor=LAND, edgecolor="none", label="No residents"),
                Line2D([], [], color=OUTLINE, lw=1.5, label="Disadvantaged hex"),
            ],
            framed=True,
        )
        _note(fig)
        paths += _save(fig, f"hex_res9_access10_{key}", svg=False)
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
    parser.add_argument("stage", choices=["crosswalk", "hexes", "figures"])
    args = parser.parse_args(argv)
    {"crosswalk": stage_crosswalk, "hexes": stage_hexes, "figures": stage_figures}[args.stage](args)


if __name__ == "__main__":
    main()
