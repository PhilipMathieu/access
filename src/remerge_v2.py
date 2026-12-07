"""Refresh S5/S5b: build ``ejblocks`` and the v2a / v2 / v2-largest / v2-allcomp / grid results.

Run isolated (it reads downloaded data)::

    uv run python -I src/remerge_v2.py ejblocks   # data/ejblocks/2026-12-06/ejblocks.parquet
    uv run python -I src/remerge_v2.py results    # results/{v2,v2-allcomp}/, v2 grid
    uv run python -I src/remerge_v2.py islands    # results/S5/island_effect.json (S5)
    uv run python -I src/remerge_v2.py islands-min100  # results/S5b/islands_min100.json

``results`` recomputes v2a and v2-largest and checks that their results equal
the committed records, but does not rewrite them (S5b: they stay as S5 wrote
them).

Walk-time inputs (from ``walk_times.rebuild``):

* ``lcc``: S4's largest-component graph; S4's group columns, with S4's
  ``unknown`` group split into ``contact_landowner`` and the rest of
  ``unknown`` (``data/walk_times/2026-12-06-largest-split/``).
* ``allc``: every connected component kept (``--retain-all``;
  ``data/walk_times/2026-12-06-allcomponents/``).
* ``min100`` (S5b, the v2 headline): the all-components graph, with blocks
  and parcels snapped only to components of at least 100 nodes
  (``--min-component-nodes 100``; ``data/walk_times/2026-12-06-min100/``).

``ejblocks`` is built by :func:`merging.analysis.create_ejblocks` (TIGER 2020
geometry, the pinned PL pull, CEJST 1.0 ``TC > 0`` with ``ceil_weighted``,
the v1 method) plus :func:`merging.analysis.equity_to_blocks` for CEJST 2.0
(``SN_C``, ``largest_overlap``) and EJI 2024 (``RPL_EJI > 0.6666``; S5b adds
``RPL_SER > 0.6666`` and ``RPL_EJI >= 0.75``). The 2x2s
and MANOVAs go through :func:`analysis.results.ejblocks_record`.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from analysis.results import build_record, ejblocks_record, input_record, sha256, write_record
from config.defaults import DEFAULT_TRIP_TIMES
from config.inputs import (
    CENSUS_PL_INPUT,
    CONSERVED_LANDS_INPUT,
    EJI_HIGH_THRESHOLD,
    OSM_INPUT,
    PADUS_INPUT,
    RELATIONSHIP_INPUT,
    REPO,
    TIGER_BLOCKS_INPUT,
    equity_path,
    input_path,
)
from merging.analysis import DISADVANTAGED_COL, create_ejblocks, equity_to_blocks
from merging.pub_access import MAPPING_PATH, VARIANTS

logger = logging.getLogger("remerge_v2")

RUN_DATE = "2026-12-06"
EJ_DIR = REPO / "data" / "ejblocks" / RUN_DATE
EJBLOCKS = EJ_DIR / "ejblocks.parquet"
WORK = REPO / "data" / "work" / "s5"
S5 = REPO / "results" / "S5"
S5B = REPO / "results" / "S5b"
MIN_COMPONENT_NODES = 100
SOURCE = "src/remerge_v2.py"

GRAPHS = {
    "lcc": {
        "dir": REPO / "data" / "walk_times" / f"{RUN_DATE}-largest-split",
        "nodes": REPO / "data" / "walk_times" / RUN_DATE,
        "graph": REPO / "data" / "graphs" / RUN_DATE / "maine_walk.graphml",
        "label": "largest connected component (S4 graph, as v1)",
    },
    "allc": {
        "dir": REPO / "data" / "walk_times" / f"{RUN_DATE}-allcomponents",
        "nodes": REPO / "data" / "walk_times" / f"{RUN_DATE}-allcomponents",
        "graph": REPO / "data" / "graphs" / f"{RUN_DATE}-allcomponents" / "maine_walk.graphml",
        "label": "every connected component (islands kept)",
    },
    "min100": {
        "dir": REPO / "data" / "walk_times" / f"{RUN_DATE}-min{MIN_COMPONENT_NODES}",
        "nodes": REPO / "data" / "walk_times" / f"{RUN_DATE}-min{MIN_COMPONENT_NODES}",
        "graph": REPO / "data" / "graphs" / f"{RUN_DATE}-allcomponents" / "maine_walk.graphml",
        "label": f"every connected component; blocks and parcels snapped only to components "
        f"of at least {MIN_COMPONENT_NODES} nodes (islands kept, fragments ignored)",
    },
}

# Refresh S7f (decision 16): park sensitivity runs. Same graph and snapped
# blocks/parcels as min100; extra destinations (PAD-US 4.1 Fee Pub_Access = OA,
# then OSM parks) join the ``allowed`` access group. Built by
# ``analysis.park_sensitivity``; not part of ``ejblocks`` (joined in memory).
PARK_DESTINATIONS = REPO / "data" / "park_sources" / "s7f" / "destinations.parquet"
OSM_PARKS_EXTRACT = REPO / "data" / "park_sources" / "maine-261205_parks.osm.pbf"
PARK_GRAPHS = {
    "min100_padus": {
        "dir": REPO / "data" / "walk_times" / f"{RUN_DATE}-padus",
        "nodes": GRAPHS["min100"]["nodes"],
        "graph": GRAPHS["min100"]["graph"],
        "version": "v2-padus",
        "inputs": {"padus41_maine_fee": PADUS_INPUT, "park_destinations": PARK_DESTINATIONS},
        "label": GRAPHS["min100"]["label"]
        + "; destinations: conserved lands + PAD-US 4.1 Fee (Pub_Access = OA) as 'allowed'",
    },
    "min100_padus_osm": {
        "dir": REPO / "data" / "walk_times" / f"{RUN_DATE}-padus-osm",
        "nodes": GRAPHS["min100"]["nodes"],
        "graph": GRAPHS["min100"]["graph"],
        "version": "v2-padus-osm",
        "inputs": {
            "padus41_maine_fee": PADUS_INPUT,
            "osm_parks_extract": OSM_PARKS_EXTRACT,
            "park_destinations": PARK_DESTINATIONS,
        },
        "label": GRAPHS["min100"]["label"]
        + "; destinations: conserved lands + PAD-US 4.1 Fee (Pub_Access = OA) + OSM parks "
        "(leisure=park/recreation_ground/common/dog_park, not access=private/no) as 'allowed'",
    },
}
PARK_ACCESS = (
    "AC_s > 0 for any s <= t; AC_t = acres of destinations (variant) whose snapped node is "
    "within t minutes at 4.5 km/h. Destinations: conserved parcels (CALC_AC) plus added park "
    "polygons, which belong to every access variant and are weighted by their area outside "
    "conserved lands and earlier-added polygons, so no acre is counted twice"
)


def graph_entry(graph: str) -> dict:
    """``GRAPHS`` or ``PARK_GRAPHS`` entry."""
    return GRAPHS[graph] if graph in GRAPHS else PARK_GRAPHS[graph]


# Equity layers in ejblocks: key -> (source, flag, assignment, column suffix)
LAYERS = {
    "cejst1": ("cejst1", "TC", "ceil_weighted", "CEJST1"),
    "cejst2": ("cejst2", "SN_C", "largest_overlap", "CEJST2"),
    "eji2024": ("eji2024", "RPL_EJI", "nested", "EJI"),
    "eji2024_ser": ("eji2024", "RPL_SER", "nested", "EJI_SER"),
    "eji2024_q75": ("eji2024", "RPL_EJI", "nested", "EJI_Q75"),
}
# (threshold, comparison) for the EJI percentile-rank layers (decisions 10 and 11)
EJI_RULES = {
    "eji2024": (EJI_HIGH_THRESHOLD, ">"),
    "eji2024_ser": (EJI_HIGH_THRESHOLD, ">"),
    "eji2024_q75": (0.75, ">="),
}
LAYER_LABEL = {
    "cejst1": "CEJST 1.0, TC > 0, ceil_weighted",
    "cejst2": "CEJST 2.0, SN_C = 1, largest_overlap",
    **{
        k: f"CDC EJI 2024, {LAYERS[k][1]} {c} {t}, nested on GEOID20[:11]"
        for k, (t, c) in EJI_RULES.items()
    },
}
GRID_LAYERS = ("cejst2", "eji2024", "eji2024_ser", "eji2024_q75")
HEADLINE_GRAPH = "min100"
POPULATIONS = {"all": "P1_001N", "under18": "POP_U18"}
POP_TOTALS = {"all": 1_362_359, "under18": 252_274}
REPORT_MINUTES = (10, 60)


def disadv_col(layer: str) -> str:
    return f"{DISADVANTAGED_COL}_{LAYERS[layer][3]}"


def ac_col(t: int, variant: str, graph: str) -> str:
    return f"AC_{t}_{variant}_{graph}"


def min_col(variant: str, graph: str) -> str:
    return f"MIN_{variant}_{graph}"


# ------------------------------------------------------------------ ejblocks


def walk_columns(graph: str) -> pd.DataFrame:
    """Per-block walk minutes and reachable acres for one graph, keyed by GEOID20."""
    g = graph_entry(graph)
    times = pd.read_parquet(g["dir"] / "block_walk_times.parquet")
    acres = pd.read_parquet(g["dir"] / "block_acres.parquet")
    nodes = pd.read_parquet(g["nodes"] / "block_nodes.parquet")
    if not (times.GEOID20.equals(acres.GEOID20) and times.GEOID20.equals(nodes.GEOID20)):
        raise SystemExit(f"{graph}: walk times, acres and block nodes are not aligned")
    out = pd.DataFrame({"GEOID20": times.GEOID20})
    out[f"SNAP_M_{graph}"] = nodes["snap_m"].to_numpy()
    if "component" in nodes.columns:
        out[f"COMP_{graph}"] = nodes["component"].to_numpy()
    for v in VARIANTS:
        out[min_col(v, graph)] = times[v].to_numpy()
        for t in DEFAULT_TRIP_TIMES:
            out[ac_col(t, v, graph)] = acres[f"AC_{t}_{v}"].to_numpy()
    return out


def stage_ejblocks(_args: argparse.Namespace) -> None:
    tiger = input_path(TIGER_BLOCKS_INPUT)
    rel = input_path(RELATIONSHIP_INPUT)
    census = input_path(CENSUS_PL_INPUT)
    blocks = gpd.read_file(
        f"zip://{tiger}", columns=["GEOID20", "ALAND20", "AWATER20", "POP20"]
    ).rename(columns={"POP20": "POP20_TIGER"})
    walk = {g: walk_columns(g) for g in GRAPHS}
    # Acres (0 when nothing is reachable) and snap/component columns go through
    # create_ejblocks' dissolve(sum); minutes, which are NaN beyond 60 minutes,
    # are joined afterwards so the sum cannot turn NaN into 0.
    staged = blocks.copy()
    minutes = pd.DataFrame({"GEOID20": blocks.GEOID20})
    for g, w in walk.items():
        mcols = [min_col(v, g) for v in VARIANTS]
        staged = staged.merge(w.drop(columns=mcols), on="GEOID20", how="left", validate="1:1")
        minutes = minutes.merge(w[["GEOID20", *mcols]], on="GEOID20", validate="1:1")
    WORK.mkdir(parents=True, exist_ok=True)
    staged_path = WORK / "blocks_walk.parquet"
    staged.to_parquet(staged_path)

    src, flag, assignment, suffix = LAYERS["cejst1"]
    ej = create_ejblocks(
        blocks_path=staged_path,
        cejst_path=equity_path(src),
        relationship_file_path=rel,
        output_path=None,
        state_fips="23",
        flag=flag,
        assignment=assignment,
        equity_source=src,
        census_path=census,
    )
    ej = ej.rename(
        columns={
            "TC": f"TC_{suffix}",
            "CC": f"CC_{suffix}",
            DISADVANTAGED_COL: disadv_col("cejst1"),
        }
    )
    for layer in [k for k in LAYERS if k != "cejst1"]:
        src, flag, assignment, suffix = LAYERS[layer]
        threshold, comparison = EJI_RULES.get(layer, (EJI_HIGH_THRESHOLD, ">"))
        eb = equity_to_blocks(
            src,
            equity_path(src),
            block_geoids=ej.index,
            relationship_file_path=rel,
            flag=flag,
            assignment="largest_overlap" if assignment == "nested" else assignment,
            state_fips="23",
            threshold=threshold,
            comparison=comparison,
        )
        eb = eb.rename(
            columns={c: f"{c}_{suffix}" for c in eb.columns if c in ("TC", "CC")}
            | {DISADVANTAGED_COL: disadv_col(layer)}
        )
        # the EJI layers share their rank columns (RPL_EJI, RPL_SER): keep one copy
        eb = eb.drop(columns=[c for c in eb.columns if c in ej.columns])
        ej = ej.join(eb, how="left", validate="1:1")
    ej = ej.join(minutes.set_index("GEOID20"), how="left", validate="1:1")
    ej = ej.reset_index()
    for layer in LAYERS:
        c = disadv_col(layer)
        if ej[c].isna().any():
            raise SystemExit(f"{c} has {int(ej[c].isna().sum())} missing blocks")
        ej[c] = ej[c].astype(bool)
    first = ["GEOID20", "ALAND20", "AWATER20", "P1_001N", "P3_001N", "POP_U18"]
    ej = ej[first + [c for c in ej.columns if c not in first and c != "geometry"] + ["geometry"]]
    EJ_DIR.mkdir(parents=True, exist_ok=True)
    ej.to_parquet(EJBLOCKS, index=False)
    checks = {
        "blocks": int(len(ej)),
        "unique_geoid20": bool(ej.GEOID20.is_unique),
        "P1_001N_total": int(ej.P1_001N.sum()),
        "POP_U18_total": int(ej.POP_U18.sum()),
        "P1_001N_equals_TIGER_POP20": bool((ej.P1_001N == ej.POP20_TIGER).all()),
        "crs": ej.crs.to_string(),
        "columns": list(ej.columns),
        "disadvantaged": {
            layer: {
                "blocks": int(ej[disadv_col(layer)].sum()),
                "P1_001N": int(ej.loc[ej[disadv_col(layer)], "P1_001N"].sum()),
                "POP_U18": int(ej.loc[ej[disadv_col(layer)], "POP_U18"].sum()),
            }
            for layer in LAYERS
        },
        "tracts_flagged": tract_counts(),
        "path": str(EJBLOCKS.relative_to(REPO)),
        "sha256": sha256(EJBLOCKS),
        "bytes": EJBLOCKS.stat().st_size,
    }
    S5B.mkdir(parents=True, exist_ok=True)
    (S5B / "ejblocks.json").write_text(json.dumps(checks, indent=2) + "\n")
    print(json.dumps({k: v for k, v in checks.items() if k != "columns"}, indent=2))


def tract_counts() -> dict:
    """Tracts in Maine and tracts flagged, per equity layer (source tract vintage)."""
    from merging.analysis import read_equity_tracts, tract_disadvantaged

    out = {}
    for layer, (src, flag, _, _) in LAYERS.items():
        tracts = read_equity_tracts(src, equity_path(src), "23")
        threshold, comparison = EJI_RULES.get(layer, (EJI_HIGH_THRESHOLD, ">"))
        flagged = tract_disadvantaged(tracts, flag, threshold, comparison)
        out[layer] = {
            "label": LAYER_LABEL[layer],
            "tracts": int(len(tracts)),
            "flagged": int(flagged.sum()),
            "no_data": int((tracts[flag] == -999).sum()) if flag in tracts else None,
        }
    return out


# ------------------------------------------------------------------ results


def load_ejblocks() -> pd.DataFrame:
    return pd.DataFrame(gpd.read_parquet(EJBLOCKS).drop(columns="geometry"))


def view(ej: pd.DataFrame, layer: str, variant: str, graph: str) -> pd.DataFrame:
    """The columns ejblocks_record expects: AC_<t>, DISADV, P1_001N, POP_U18."""
    df = ej[["GEOID20", "P1_001N", "POP_U18"]].copy()
    df[DISADVANTAGED_COL] = ej[disadv_col(layer)].to_numpy()
    for t in DEFAULT_TRIP_TIMES:
        df[f"AC_{t}"] = ej[ac_col(t, variant, graph)].to_numpy()
    return df


def attach_walk(ej: pd.DataFrame, graph: str) -> pd.DataFrame:
    """``ej`` with one more graph's ``MIN_*``/``AC_*`` columns, joined on GEOID20."""
    w = walk_columns(graph)
    keep = ["GEOID20", *[c for c in w.columns if c.endswith(f"_{graph}") and c not in ej]]
    out = ej.merge(w[keep], on="GEOID20", how="left", validate="1:1")
    if len(out) != len(ej) or not out.GEOID20.equals(ej.GEOID20):
        raise SystemExit(f"{graph}: walk columns do not align with ejblocks")
    return out


def common_inputs(layer: str, graph: str) -> dict:
    g = graph_entry(graph)
    src = LAYERS[layer][0]
    inputs = {
        "equity": input_record(equity_path(src).relative_to(REPO)),
        "census_pl2020": input_record(input_path(CENSUS_PL_INPUT).relative_to(REPO)),
        "tiger_tabblock20": input_record(input_path(TIGER_BLOCKS_INPUT).relative_to(REPO)),
        "conserved_lands": input_record(input_path(CONSERVED_LANDS_INPUT).relative_to(REPO)),
        "osm": input_record(input_path(OSM_INPUT).relative_to(REPO)),
        "pub_access_mapping": input_record(MAPPING_PATH.relative_to(REPO)),
        "walk_times": input_record((g["dir"] / "block_walk_times.parquet").relative_to(REPO)),
        "block_acres": input_record((g["dir"] / "block_acres.parquet").relative_to(REPO)),
        "ejblocks": input_record(EJBLOCKS.relative_to(REPO)),
    }
    for key, path in g.get("inputs", {}).items():
        # a str is a manifest entry name (pinned input), a Path a derived file
        p = input_path(path) if isinstance(path, str) else Path(path)
        inputs[key] = input_record(p.relative_to(REPO))
    if LAYERS[layer][2] != "nested":
        inputs["relationship_2010_2020"] = input_record(
            input_path(RELATIONSHIP_INPUT).relative_to(REPO)
        )
    return inputs


def method(layer: str, variant: str, graph: str, population: str) -> dict:
    src, flag, assignment, _ = LAYERS[layer]
    return {
        "equity_flag": LAYER_LABEL[layer],
        "equity_source": src,
        "flag": flag,
        "assignment": assignment,
        "access_variant": variant,
        "graph": f"{graph}: {graph_entry(graph)['label']}",
        "population": f"2020 P.L. 94-171 {POPULATIONS[population]}"
        + (" (P1_001N - P3_001N, under 18)" if population == "under18" else ""),
        "access": PARK_ACCESS
        if graph in PARK_GRAPHS
        else "AC_s > 0 for any s <= t; AC_t = acres of conserved parcels (variant) "
        "whose snapped node is within t minutes at 4.5 km/h",
        "manova": "AC_5 + ... + AC_60 (acres) ~ DISADV (0/1), block-level, unweighted",
        "trip_times": DEFAULT_TRIP_TIMES,
    }


def record_for(
    ej: pd.DataFrame,
    version: str,
    description: str,
    layer: str,
    variant: str,
    graph: str,
    population: str = "all",
    manova: bool = True,
) -> dict:
    rec = ejblocks_record(
        view(ej, layer, variant, graph),
        version,
        description=description,
        method=method(layer, variant, graph, population),
        inputs=common_inputs(layer, graph),
        trip_times=DEFAULT_TRIP_TIMES,
        report_minutes=REPORT_MINUTES,
        population_col=POPULATIONS[population],
        source=f"{SOURCE} results",
        manova=manova,
    )
    total = rec["checks"]["population_total"]
    if total != POP_TOTALS[population]:
        raise SystemExit(f"{version}: population {total} != {POP_TOTALS[population]}")
    for k, r in rec["results"].items():
        if r["counts"]["total"] != POP_TOTALS[population]:
            raise SystemExit(f"{version} {k}: 2x2 total {r['counts']['total']}")
    return rec


def flat_rows(cell: dict) -> list[dict]:
    rows = []
    for k, r in cell["results"].items():
        c = r["counts"]
        rows.append(
            {
                "layer": cell["layer"],
                "variant": cell["variant"],
                "population": cell["population"],
                "graph": cell["graph"],
                "minutes": int(k.removesuffix("min")),
                "disadv_total": c["disadvantaged"]["total"],
                "disadv_access": c["disadvantaged"]["access"],
                "other_total": c["not_disadvantaged"]["total"],
                "other_access": c["not_disadvantaged"]["access"],
                "population_total": c["total"],
                "share_disadv": r["share_with_access"]["disadvantaged"],
                "share_other": r["share_with_access"]["not_disadvantaged"],
                "rr": r["risk_ratio"]["estimate"],
                "rr_lo": r["risk_ratio"]["ci95"][0],
                "rr_hi": r["risk_ratio"]["ci95"][1],
                "or": r["odds_ratio"]["estimate"],
                "or_lo": r["odds_ratio"]["ci95"][0],
                "or_hi": r["odds_ratio"]["ci95"][1],
                "chi2": r["chi2"]["statistic"],
                "chi2_p": r["chi2"]["pvalue"],
                "manova_wilks": (cell.get("manova") or {})
                .get("tests", {})
                .get("Wilks' lambda", {})
                .get("value"),
                "manova_F": (cell.get("manova") or {})
                .get("tests", {})
                .get("Wilks' lambda", {})
                .get("F"),
                "manova_p": (cell.get("manova") or {})
                .get("tests", {})
                .get("Wilks' lambda", {})
                .get("pvalue"),
            }
        )
    return rows


V2_DESCRIPTION = (
    "New data, new method (headline, S5b): CEJST 2.0 SN_C = 1 with largest_overlap, all "
    "conserved land, walk graph with every connected component, blocks and parcels "
    f"snapped only to components of at least {MIN_COMPONENT_NODES} nodes (decision 11), "
    "total population."
)
V2_GRID_DESCRIPTION = (
    "v2 result grid: {CEJST 2.0; EJI 2024 RPL_EJI > 0.6666; EJI 2024 RPL_SER > 0.6666; "
    "EJI 2024 RPL_EJI >= 0.75} x {all_land, excl_no_access, allowed_only} x "
    "{all residents, under 18}, 2x2 at 10 and 60 minutes, MANOVA for all residents "
    "(secondary). Walk graph with every connected component; blocks and parcels snapped "
    f"only to components of at least {MIN_COMPONENT_NODES} nodes."
)


def headline_record(
    ej: pd.DataFrame,
    graph: str = HEADLINE_GRAPH,
    version: str = "v2",
    description: str = V2_DESCRIPTION,
) -> dict:
    """The headline record (CEJST 2.0, all_land, all residents) on one graph."""
    return record_for(ej, version, description, "cejst2", "all_land", graph)


def grid_cells(ej: pd.DataFrame, graph: str) -> list[dict]:
    """Every layer x variant x population cell of the result grid on one graph."""
    cells = []
    for layer in GRID_LAYERS:
        for variant in VARIANTS:
            for population in POPULATIONS:
                rec = record_for(
                    ej,
                    "v2-grid",
                    "",
                    layer,
                    variant,
                    graph,
                    population,
                    manova=population == "all",
                )
                cells.append(
                    {
                        "layer": layer,
                        "layer_label": LAYER_LABEL[layer],
                        "variant": variant,
                        "population": population,
                        "graph": graph,
                        "checks": rec["checks"],
                        "results": rec["results"],
                        "manova": rec.get("manova"),
                    }
                )
    n_cells = len(GRID_LAYERS) * len(VARIANTS) * len(POPULATIONS)
    n_2x2 = sum(len(c["results"]) for c in cells)
    if len(cells) != n_cells or n_2x2 != n_cells * len(REPORT_MINUTES):
        raise SystemExit(f"grid incomplete: {len(cells)} cells, {n_2x2} 2x2s")
    return cells


def grid_record(
    ej: pd.DataFrame, graph: str, version: str, description: str
) -> tuple[dict, list[dict]]:
    """The grid record (``grid.json``) and its flat rows (``grid.csv``) for one graph."""
    cells = grid_cells(ej, graph)
    n_2x2 = sum(len(c["results"]) for c in cells)
    grid = build_record(
        version,
        description,
        {
            "layers": {k: LAYER_LABEL[k] for k in GRID_LAYERS},
            "variants": list(VARIANTS),
            "populations": POPULATIONS,
            "graph": graph_entry(graph)["label"],
            "access": method("cejst2", "all_land", graph, "all")["access"],
            "manova": method("cejst2", "all_land", graph, "all")["manova"]
            + " (secondary result, decision 11)",
            "risk_ratio": "P(access | not disadvantaged) / P(access | disadvantaged)",
        },
        {"cells": cells},
        source=f"{SOURCE} results",
        inputs={
            **common_inputs("cejst2", graph),
            "equity_eji2024": input_record(equity_path("eji2024").relative_to(REPO)),
        },
        checks={"cells": len(cells), "two_by_twos": n_2x2, "population_totals": POP_TOTALS},
        n_blocks=int(len(ej)),
    )
    rows = [r for c in cells for r in flat_rows(c)]
    return grid, rows


def write_grid_csv(rows: list[dict], out) -> None:
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def write_grid(ej: pd.DataFrame, graph: str, version: str, description: str) -> list:
    """Write ``results/<version>/grid.json`` and ``grid.csv``; return their paths."""
    grid, rows = grid_record(ej, graph, version, description)
    out_dir = REPO / "results" / version
    paths = [write_record(grid, out_dir / "grid.json")]
    write_grid_csv(rows, out_dir / "grid.csv")
    return [*paths, out_dir / "grid.csv"]


def check_unchanged(rec: dict) -> dict:
    """Compare a recomputed record with the committed one (results and checks).

    Only ``inputs`` may differ (the rebuilt ejblocks has a new SHA-256); the
    committed file is not rewritten.
    """
    path = REPO / "results" / rec["version"] / "results.json"
    old = json.loads(path.read_text())
    same = {k: old.get(k) == rec.get(k) for k in ("results", "checks", "manova", "method")}
    if not all(same.values()):
        raise SystemExit(f"{rec['version']}: recomputed record differs from {path}: {same}")
    return {"path": str(path.relative_to(REPO)), "sha256": sha256(path), "equal": same}


def stage_results(_args: argparse.Namespace) -> None:
    ej = load_ejblocks()
    written = []
    unchanged = {
        "v2a": check_unchanged(
            record_for(
                ej,
                "v2a",
                "New data (2026 refresh), old method: CEJST 1.0 TC > 0 with ceil_weighted, all "
                "conserved land, S4's largest-component walk graph, total population. Isolates "
                "the data effect against v1/v1-tiles.",
                "cejst1",
                "all_land",
                "lcc",
            )
        ),
        "v2-largest": check_unchanged(
            record_for(
                ej,
                "v2-largest",
                "The v2 headline on S4's largest-component walk graph (as v2a), so that "
                "v2-largest -> v2 isolates the island decision.",
                "cejst2",
                "all_land",
                "lcc",
            )
        ),
    }
    v2 = headline_record(ej)
    written.append(write_record(v2))
    v2c = record_for(
        ej,
        "v2-allcomp",
        "S5's v2 headline, kept as a recorded alternative (decision 11): CEJST 2.0 SN_C = 1 "
        "with largest_overlap, all conserved land, walk graph with every connected component "
        "and blocks and parcels snapped to the nearest node of any component, total population.",
        "cejst2",
        "all_land",
        "allc",
    )
    written.append(write_record(v2c))

    written += write_grid(ej, HEADLINE_GRAPH, "v2", V2_GRID_DESCRIPTION)
    S5B.mkdir(parents=True, exist_ok=True)
    (S5B / "unchanged_records.json").write_text(json.dumps(unchanged, indent=2) + "\n")
    for p in written:
        print(p.relative_to(REPO), sha256(p))
    print(json.dumps(unchanged, indent=2))


# ------------------------------------------------------------------ islands


def stage_islands(_args: argparse.Namespace) -> None:
    """How keeping every component changes snapping and reachability."""
    ej = load_ejblocks()
    snap = {
        g: json.loads((p / "snap.json").read_text())
        for g, p in {"lcc": REPO / "results" / "S4", "allc": S5 / "allcomponents"}.items()
    }
    pop = ej.P1_001N.to_numpy()
    u18 = ej.POP_U18.to_numpy()
    out: dict = {
        "snap": {
            g: {
                "graph_nodes": s["graph_nodes"],
                "blocks_over_500m": s["blocks"]["snap_m"]["n_over_500m"],
                "population_over_500m": s["blocks"]["population_snapped_over_500m"],
                "blocks_over_1000m": s["blocks"]["snap_m"]["n_over_1000m"],
                "population_over_1000m": s["blocks"]["population_snapped_over_1000m"],
                "block_snap_median_m": s["blocks"]["snap_m"]["median_m"],
                "block_snap_p99_m": s["blocks"]["snap_m"]["p99_m"],
                "parcels_over_500m": s["parcels"]["snap_m"]["n_over_500m"],
                "blocks_off_largest_component": s["blocks"].get("blocks_off_largest_component", 0),
                "population_off_largest_component": s["blocks"].get(
                    "population_off_largest_component", 0
                ),
                "parcels_off_largest_component": s["parcels"].get(
                    "parcels_off_largest_component", 0
                ),
            }
            for g, s in snap.items()
        },
        "reachability": {},
    }
    for v in VARIANTS:
        for m in REPORT_MINUTES:
            a = ej[min_col(v, "lcc")].to_numpy(dtype=float) <= m
            b = ej[min_col(v, "allc")].to_numpy(dtype=float) <= m
            gain, loss = ~a & b, a & ~b
            out["reachability"][f"{v}_{m}min"] = {
                "blocks_gain": int(gain.sum()),
                "blocks_lose": int(loss.sum()),
                "pop_gain": int(pop[gain].sum()),
                "pop_lose": int(pop[loss].sum()),
                "u18_gain": int(u18[gain].sum()),
                "u18_lose": int(u18[loss].sum()),
                "pop_share_lcc": float(pop[a].sum() / pop.sum()),
                "pop_share_allc": float(pop[b].sum() / pop.sum()),
            }
    # blocks on components other than the largest, and those with no parcel there
    # (node tables are in TIGER order, ejblocks in GEOID20 order: align by GEOID20)
    nodes = (
        pd.read_parquet(GRAPHS["allc"]["nodes"] / "block_nodes.parquet")
        .set_index("GEOID20")
        .loc[ej.GEOID20]
        .reset_index()
    )
    parcels = pd.read_parquet(GRAPHS["allc"]["nodes"] / "parcel_nodes.parquet")
    comps_with_parcels = set(parcels["component"].dropna().astype(int))
    off = (nodes["component"] != 0).to_numpy()
    no_parcel = (~nodes["component"].isin(comps_with_parcels)).to_numpy()
    reach60 = ej[min_col("all_land", "allc")].notna().to_numpy()
    out["components"] = {
        "blocks_off_largest": int(off.sum()),
        "pop_off_largest": int(pop[off].sum()),
        "u18_off_largest": int(u18[off].sum()),
        "blocks_off_largest_component_has_parcel": int((off & ~no_parcel).sum()),
        "pop_off_largest_component_has_parcel": int(pop[off & ~no_parcel].sum()),
        "blocks_on_component_without_parcel": int(no_parcel.sum()),
        "pop_on_component_without_parcel": int(pop[no_parcel].sum()),
        "blocks_unreachable_60min_allc": int((~reach60).sum()),
        "pop_unreachable_60min_allc": int(pop[~reach60].sum()),
        "check_no_parcel_component_is_nan": bool((~reach60[no_parcel]).all()),
    }
    for m in REPORT_MINUTES:
        a = ej[min_col("all_land", "lcc")].to_numpy(dtype=float) <= m
        b = ej[min_col("all_land", "allc")].to_numpy(dtype=float) <= m
        lose, gain = a & ~b, ~a & b
        out[f"all_land_{m}min_by_block_component"] = {
            "lose_blocks_on_largest": int((lose & ~off).sum()),
            "lose_pop_on_largest": int(pop[lose & ~off].sum()),
            "lose_blocks_off_largest": int((lose & off).sum()),
            "lose_pop_off_largest": int(pop[lose & off].sum()),
            "gain_blocks_off_largest": int((gain & off).sum()),
            "gain_pop_off_largest": int(pop[gain & off].sum()),
            "gain_blocks_on_largest": int((gain & ~off).sum()),
            "gain_pop_on_largest": int(pop[gain & ~off].sum()),
        }
    # component size of each off-largest block: real islands vs small fragments
    g = json.loads((S5 / "allcomponents" / "graph.json").read_text())
    sizes = component_sizes()
    csize = nodes["component"].map(sizes).to_numpy()
    buckets = {"2": (2, 2), "3-10": (3, 10), "11-99": (11, 99), "100+": (100, np.inf)}
    out["off_largest_by_component_size"] = {
        k: {
            "components_with_blocks": int(
                nodes.loc[off & (csize >= lo) & (csize <= hi), "component"].nunique()
            ),
            "blocks": int((off & (csize >= lo) & (csize <= hi)).sum()),
            "pop": int(pop[off & (csize >= lo) & (csize <= hi)].sum()),
            "pop_reach_60min_lcc": int(
                pop[
                    off
                    & (csize >= lo)
                    & (csize <= hi)
                    & ej[min_col("all_land", "lcc")].notna().to_numpy()
                ].sum()
            ),
            "pop_reach_60min_allc": int(pop[off & (csize >= lo) & (csize <= hi) & reach60].sum()),
        }
        for k, (lo, hi) in buckets.items()
    }
    out["graph_components"] = g["components"]
    out["decomposition_all_land"] = snap_decomposition(ej)
    out["diagnostic_min_component_size"] = min_component_diagnostic(ej)
    (S5 / "island_effect.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))


def stage_islands_min100(_args: argparse.Namespace) -> None:
    """Island statistics under the S5b rule (snap only to components >= 100 nodes).

    "True-island" blocks are those snapped to a component other than the
    largest; under this rule every such component has at least 100 nodes.
    Compared with the largest-component (lcc) and every-component (allc) runs.
    """
    ej = load_ejblocks()
    pop = ej.P1_001N.to_numpy()
    u18 = ej.POP_U18.to_numpy()
    total = pop.sum()
    nodes = (
        pd.read_parquet(GRAPHS["min100"]["nodes"] / "block_nodes.parquet")
        .set_index("GEOID20")
        .loc[ej.GEOID20]
        .reset_index()
    )
    parcels = pd.read_parquet(GRAPHS["min100"]["nodes"] / "parcel_nodes.parquet")
    snap = json.loads((S5B / f"min{MIN_COMPONENT_NODES}" / "snap.json").read_text())
    island = (nodes["component"] != 0).to_numpy()
    comps_with_parcels = set(parcels["component"].dropna().astype(int))
    no_parcel = (~nodes["component"].isin(comps_with_parcels)).to_numpy()

    def access(mask: np.ndarray, graph: str, variant: str = "all_land") -> dict:
        t = ej[min_col(variant, graph)].to_numpy(dtype=float)
        return {
            f"{m}min": {
                "pop": int(pop[mask & (t <= m)].sum()),
                "share": float(pop[mask & (t <= m)].sum() / pop[mask].sum())
                if pop[mask].sum()
                else None,
            }
            for m in REPORT_MINUTES
        }

    snap_m = {g: ej[f"SNAP_M_{g}"].to_numpy(dtype=float) for g in GRAPHS}
    by_comp = (
        pd.DataFrame(
            {
                "component": nodes["component"],
                "component_nodes": nodes["component_nodes"],
                "blocks": 1,
                "pop": pop,
                "u18": u18,
            }
        )[island]
        .groupby(["component", "component_nodes"], as_index=False)
        .sum()
        .sort_values("pop", ascending=False)
    )
    p_island = parcels[parcels["component"].notna() & (parcels["component"] != 0)]
    out = {
        "rule": f"blocks and parcels snap only to weakly connected components of the "
        f"all-components graph with at least {MIN_COMPONENT_NODES} nodes",
        "graph_components": snap["graph_components"],
        "snap_target_components": snap["snap_target_components"],
        "snap_target_nodes": snap["snap_target_nodes"],
        "graph_nodes": snap["graph_nodes"],
        "true_island": {
            "components_with_blocks": int(nodes.loc[island, "component"].nunique()),
            "blocks": int(island.sum()),
            "pop": int(pop[island].sum()),
            "u18": int(u18[island].sum()),
            "parcels": int(len(p_island)),
            "parcel_acres": float(p_island["CALC_AC"].sum()),
            "components_with_parcels": int(p_island["component"].nunique()),
            "blocks_on_component_without_parcel": int((island & no_parcel).sum()),
            "pop_on_component_without_parcel": int(pop[island & no_parcel].sum()),
            "access_all_land": {g: access(island, g) for g in GRAPHS},
            "by_component": by_comp.astype(int).to_dict("records"),
        },
        "mainland_access_all_land": {g: access(~island, g) for g in GRAPHS},
        "all_access_all_land": {g: access(np.ones_like(island), g) for g in GRAPHS},
        "snap": {
            g: {
                "blocks_over_500m": int((snap_m[g] > 500).sum()),
                "pop_over_500m": int(pop[snap_m[g] > 500].sum()),
                "blocks_over_1000m": int((snap_m[g] > 1000).sum()),
                "pop_over_1000m": int(pop[snap_m[g] > 1000].sum()),
                "median_m": float(np.median(snap_m[g])),
                "p99_m": float(np.quantile(snap_m[g], 0.99)),
            }
            for g in GRAPHS
        },
        "blocks_unreachable_60min": {
            g: {
                "blocks": int(ej[min_col("all_land", g)].isna().sum()),
                "pop": int(pop[ej[min_col("all_land", g)].isna().to_numpy()].sum()),
            }
            for g in GRAPHS
        },
        "pop_total": int(total),
    }
    S5B.mkdir(parents=True, exist_ok=True)
    (S5B / "islands_min100.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k != "true_island"}, indent=2))
    print(
        json.dumps({k: v for k, v in out["true_island"].items() if k != "by_component"}, indent=2)
    )


def component_sizes() -> pd.Series:
    """Nodes per component of the all-components graph (component numbers as in snap)."""
    import networkx as nx
    import osmnx as ox

    G = ox.load_graphml(GRAPHS["allc"]["graph"])
    comps = sorted(nx.weakly_connected_components(G), key=len, reverse=True)
    return pd.Series([len(c) for c in comps])


def snap_decomposition(ej: pd.DataFrame) -> dict:
    """all_land shares on the all-components graph with blocks and parcels snapped
    either to that graph (allc) or to the largest component (lcc, S4's nodes).

    The largest component of the all-components graph is S4's graph node for
    node, so S4's snapped nodes are valid on it. Separates the effect of
    blocks moving onto other components from that of parcels doing so.
    """
    import osmnx as ox

    from config.defaults import DEFAULT_TRAVEL_SPEED
    from walk_times.multisource import ReverseTimeGraph

    G = ox.load_graphml(GRAPHS["allc"]["graph"])
    rg = ReverseTimeGraph(G, DEFAULT_TRAVEL_SPEED)
    del G
    order = ej.GEOID20
    blocks = {
        g: pd.read_parquet(GRAPHS[g]["nodes"] / "block_nodes.parquet")
        .set_index("GEOID20")
        .loc[order, "block_node"]
        .to_numpy(dtype=np.int64)
        for g in GRAPHS
    }
    lands = {
        g: pd.read_parquet(GRAPHS[g]["nodes"] / "parcel_nodes.parquet")["land_node"]
        .dropna()
        .astype("int64")
        for g in GRAPHS
    }
    pop = ej.P1_001N.to_numpy(dtype=float)
    out = {}
    for bg in GRAPHS:
        for pg in GRAPHS:
            node_min = rg.nearest_source_minutes(lands[pg], 60.0)
            t = node_min[pd.Series(blocks[bg]).map(rg.index).to_numpy()]
            out[f"blocks_{bg}_parcels_{pg}"] = {
                f"pop_share_{m}min": float(pop[t <= m].sum() / pop.sum()) for m in REPORT_MINUTES
            }
    return out


def min_component_diagnostic(ej: pd.DataFrame, thresholds: tuple[int, ...] = (11, 100)) -> dict:
    """Diagnostic only (not a results record): the v2 headline 2x2 if blocks and
    parcels snapped only to components with at least ``n`` nodes.

    Routing is on the all-components graph, all_land, CEJST 2.0 SN_C, total
    population, with S4's block points and parcel centroids.
    """
    import osmnx as ox

    from analysis.statistical import population_2x2, summarize_2x2
    from config.defaults import DEFAULT_TRAVEL_SPEED
    from walk_times.multisource import ReverseTimeGraph
    from walk_times.snapping import SNAP_CRS, block_points, snap_to_nodes

    G = ox.load_graphml(GRAPHS["allc"]["graph"])
    rg = ReverseTimeGraph(G, DEFAULT_TRAVEL_SPEED)
    nodes = ox.graph_to_gdfs(G, edges=False)[["geometry"]].to_crs(SNAP_CRS)
    del G
    # component sizes from the graph itself (only sizes and "largest" are used,
    # so tie order between equal-sized components does not matter)
    import rustworkx as rx

    wcc = sorted(rx.weakly_connected_components(rg.graph), key=len, reverse=True)
    node_comp = np.empty(len(rg.node_ids), dtype=np.int64)
    for i, c in enumerate(wcc):
        node_comp[list(c)] = i
    node_size = np.array([len(c) for c in wcc])[node_comp]
    tiger = input_path(TIGER_BLOCKS_INPUT)
    blocks = gpd.read_file(f"zip://{tiger}", columns=["GEOID20"]).to_crs(SNAP_CRS)
    bpts, _ = block_points(blocks.geometry)
    parcels = gpd.read_parquet(input_path(CONSERVED_LANDS_INPUT)).to_crs(SNAP_CRS)
    parcels = parcels[parcels.geometry.notna() & ~parcels.geometry.is_empty]
    ppts = parcels.geometry.centroid
    order = pd.Index(blocks.GEOID20).get_indexer(ej.GEOID20)
    out = {}
    for n in thresholds:
        keep_ids = rg.node_ids[node_size >= n]
        sub = nodes.loc[nodes.index.isin(keep_ids)]
        bn = snap_to_nodes(bpts, sub)
        pn = snap_to_nodes(ppts, sub)
        t = rg.nearest_source_minutes(pn["node"].astype("int64"), 60.0)
        tb = t[bn["node"].map(rg.index).to_numpy()][order]
        df = pd.DataFrame(
            {"P1_001N": ej.P1_001N.to_numpy(), "DISADV": ej[disadv_col("cejst2")].to_numpy()}
        )
        res = {}
        for m in REPORT_MINUTES:
            df["acc"] = tb <= m
            r = summarize_2x2(population_2x2(df, "DISADV", "acc"))
            res[f"{m}min"] = {
                "share_disadv": r["share_with_access"]["disadvantaged"],
                "share_other": r["share_with_access"]["not_disadvantaged"],
                "rr": r["risk_ratio"]["estimate"],
                "rr_ci95": r["risk_ratio"]["ci95"],
                "pop_share_access": float(df.loc[df.acc, "P1_001N"].sum() / df.P1_001N.sum()),
            }
        out[f"components_ge_{n}_nodes"] = {
            "components_kept": int((pd.Series([len(c) for c in wcc]) >= n).sum()),
            "blocks_off_largest": int((node_comp[bn["node"].map(rg.index).to_numpy()] != 0).sum()),
            "headline_2x2": res,
        }
    return out


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="stage", required=True)
    sub.add_parser("ejblocks").set_defaults(func=stage_ejblocks)
    sub.add_parser("results").set_defaults(func=stage_results)
    sub.add_parser("islands").set_defaults(func=stage_islands)
    sub.add_parser("islands-min100").set_defaults(func=stage_islands_min100)
    args = parser.parse_args(argv)
    S5.mkdir(parents=True, exist_ok=True)
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
