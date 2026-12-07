#!/usr/bin/env python3
"""Web-map tilesets for ``docs/`` (refresh S8).

Builds the four PMTiles the map in ``docs/`` reads, from the current v2 data:

* ``hexes.pmtiles``: layers ``hex8`` (zooms 5-10) and ``hex9`` (zooms 11-12,
  overzoomed beyond). The S7c land-clipped hex tables
  (``data/hexes/2026-12-06/hexes_res{8,9}.parquet``), with empty hexes dropped,
  plus 10- and 60-minute access with public parks (v2-padus-osm, S7f) rolled
  up with the same crosswalks.
* ``blocks.pmtiles``: layer ``blocks``. Populated 2020 blocks, clipped to land
  (``data/blocks/tl_2020_23_tabblock20_land.parquet``), with the ``DISADV_*``
  flags and ``MIN_*_min100`` walk minutes from ejblocks.
* ``tracts.pmtiles``: layers ``cejst2_tracts`` (2010 tracts, CEJST 2.0) and
  ``eji_tracts`` (2020 tracts, EJI 2024), dissolved from the land-clipped
  blocks as in the S7b maps (:func:`analysis.equity_comparison.tract_polygons`).
* ``conserved_lands.pmtiles``: layer ``conserved_lands``. The pinned Maine
  Conserved Lands snapshot with a few attributes and its v2 access class.

The columns are listed in ``DATA_DICTIONARY.md``. ParkServe is never read.
OSM park polygons are not put in any tileset (only access shares derived from
them), so the tiles carry no OSM geometry beyond what the walk times used.

Run isolated::

    uv run python -I src/visualization/web_tiles.py layers   # GeoJSON sequences
    uv run python -I src/visualization/web_tiles.py tiles    # tippecanoe -> docs/data
    uv run python -I src/visualization/web_tiles.py all

``layers`` writes ``data/tiles/2026-12-06/*.geojsonl`` (gitignored) at fixed
paths, so the tippecanoe options recorded in each tileset are the same on every
run. ``tiles`` writes ``docs/data/*.pmtiles`` and ``results/S8/tiles.json``
(sizes, feature counts, SHA-256 of every input, layer file and tileset).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import shutil
import subprocess  # nosec B404
import sys
import time
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

logger = logging.getLogger("web_tiles")

RUN_DATE = "2026-12-06"
LAYER_DIR = REPO / "data" / "tiles" / RUN_DATE
DOCS_DATA = REPO / "docs" / "data"
SUMMARY = REPO / "results" / "S8" / "tiles.json"
MAX_BYTES = 50 * 1024 * 1024  # stop before committing anything larger
HEX_DIR = REPO / "data" / "hexes" / RUN_DATE
EJBLOCKS = REPO / "data" / "ejblocks" / RUN_DATE / "ejblocks.parquet"
PARKS_GRAPH = "min100_padus_osm"
HEADLINE_GRAPH = "min100"
VARIANTS = ("all_land", "excl_no_access", "allowed_only")
DISADV_COLS = ("DISADV_CEJST2", "DISADV_EJI", "DISADV_EJI_SER", "DISADV_EJI_Q75")
EXPECTED_RESIDENTS = 1_362_359

ATTRIBUTION = (
    "US Census Bureau TIGER/Line 2020 and P.L. 94-171; Maine Conserved Lands "
    "(Maine GeoLibrary); CEJST 2.0; CDC/ATSDR EJI 2024; PAD-US 4.1 (USGS, public "
    "domain); walk network and parks (c) OpenStreetMap contributors, ODbL"
)

# hex table column -> (tile column, decimals). Shares are 0-1.
HEX_COLUMNS = {
    "h3id": ("h3id", None),
    "P1_001N": ("pop", 1),
    "POP_U18": ("pop_u18", 1),
    "access_10_share": ("acc10", 3),
    "access_60_share": ("acc60", 3),
    "access_10_share_parks": ("acc10_parks", 3),
    "access_60_share_parks": ("acc60_parks", 3),
    "walk_min_mean": ("walk_min_mean", 1),
    "disadvantaged_share": ("dis_cejst2", 3),
    "disadvantaged_share_eji": ("dis_eji", 3),
    "disadvantaged_share_eji_ser": ("dis_eji_ser", 3),
    "disadvantaged_share_eji_q75": ("dis_eji_q75", 3),
}
HEX_ZOOMS = {8: (5, 10), 9: (11, 12)}

TILESETS = {
    "hexes": ["hex8", "hex9"],
    "blocks": ["blocks"],
    "tracts": ["cejst2_tracts", "eji_tracts"],
    "conserved_lands": ["conserved_lands"],
}
# layer -> tippecanoe zoom and polygon options (the pre-S8 process:
# -zg / shared borders / buffer 10, made explicit so every run is the same)
LAYER_OPTIONS = {
    "hex8": ["-Z5", "-z10", "--detect-shared-borders", "--buffer=10"],
    "hex9": ["-Z11", "-z12", "--detect-shared-borders", "--buffer=10"],
    "blocks": ["-Z9", "-z13", "--detect-shared-borders", "--buffer=10"],
    "cejst2_tracts": ["-Z4", "-z12", "--detect-shared-borders", "--buffer=10"],
    "eji_tracts": ["-Z4", "-z12", "--detect-shared-borders", "--buffer=10"],
    "conserved_lands": ["-Z4", "-z13", "--buffer=10"],
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def rel(path: Path) -> str:
    return str(Path(path).resolve().relative_to(REPO))


def layer_file(name: str) -> Path:
    return LAYER_DIR / f"{name}.geojsonl"


def _round(df: pd.DataFrame, decimals: dict[str, int | None]) -> pd.DataFrame:
    for col, d in decimals.items():
        if d is not None and col in df.columns:
            df[col] = df[col].astype(float).round(d)
    return df


def write_layer(gdf: gpd.GeoDataFrame, name: str) -> Path:
    """Write one layer as a GeoJSON sequence in EPSG:4326 at a fixed path."""
    path = layer_file(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    gdf = gdf.to_crs("EPSG:4326")
    if path.exists():
        path.unlink()
    gdf.to_file(
        path, driver="GeoJSONSeq", engine="pyogrio", layer_options={"COORDINATE_PRECISION": 6}
    )
    logger.info("wrote %s (%d features)", rel(path), len(gdf))
    return path


# ------------------------------------------------------------------ hexes


def parks_access(ej: pd.DataFrame, res: int) -> pd.DataFrame:
    """10/60-min access shares with public parks (v2-padus-osm) per hex at ``res``."""
    from visualization import hex_figures as hf

    blocks = hf.prepare_blocks(
        ej, walk_col=f"MIN_all_land_{PARKS_GRAPH}", trip_times=(10, 60), layers={}
    )
    xw = pd.read_parquet(hf.crosswalk_file(res))
    hx = hf.rollup(
        blocks, xw, res, pop_col="P1_001N", adult_col=None, flag_cols=["access_10", "access_60"]
    )
    return pd.DataFrame(
        {
            "h3id": hx.index,
            "access_10_share_parks": hx["access_10_share"].to_numpy(),
            "access_60_share_parks": hx["access_60_share"].to_numpy(),
            "_pop_check": hx["P1_001N"].to_numpy(),
        }
    )


def hex_layer(res: int, ej: pd.DataFrame) -> tuple[gpd.GeoDataFrame, dict]:
    """Populated hexes at ``res`` with the tile columns; checks against the hex table."""
    path = HEX_DIR / f"hexes_res{res}.parquet"
    hexes = gpd.read_parquet(path)
    parks = parks_access(ej, res)
    h = hexes.merge(parks, on="h3id", how="left", validate="1:1")
    if not np.allclose(h["_pop_check"], h["P1_001N"]):
        raise SystemExit(f"res {res}: parks rollup residents differ from the hex table")
    shorter = (h["access_10_share_parks"] + 1e-9 < h["access_10_share"]) | (
        h["access_60_share_parks"] + 1e-9 < h["access_60_share"]
    )
    if shorter.any():
        raise SystemExit(f"res {res}: {int(shorter.sum())} hexes lose access with parks")
    populated = h["P1_001N"] > 0
    out = h.loc[populated, [*HEX_COLUMNS, "geometry"]].rename(
        columns={k: v[0] for k, v in HEX_COLUMNS.items()}
    )
    out = _round(out, {v[0]: v[1] for v in HEX_COLUMNS.values()})
    out = gpd.GeoDataFrame(out.sort_values("h3id").reset_index(drop=True), geometry="geometry")
    stats = {
        "source": {"path": rel(path), "sha256": sha256(path)},
        "cells": len(h),
        "cells_dropped_empty": int((~populated).sum()),
        "features": len(out),
        "residents": float(h.loc[populated, "P1_001N"].sum()),
    }
    if round(stats["residents"]) != EXPECTED_RESIDENTS:
        raise SystemExit(f"res {res}: residents {stats['residents']} != {EXPECTED_RESIDENTS}")
    return out, stats


# ------------------------------------------------------------------ blocks


def block_layer(ej: pd.DataFrame) -> tuple[gpd.GeoDataFrame, dict]:
    from visualization.hex_figures import land_blocks_file

    land_path = land_blocks_file()
    land = gpd.read_parquet(land_path, columns=["GEOID20", "land_status", "geometry"])
    cols = [
        "GEOID20",
        "P1_001N",
        "POP_U18",
        *DISADV_COLS,
        "RPL_EJI",
        "RPL_SER",
        *(f"MIN_{v}_{HEADLINE_GRAPH}" for v in VARIANTS),
        f"AC_10_all_land_{HEADLINE_GRAPH}",
        f"AC_60_all_land_{HEADLINE_GRAPH}",
        f"MIN_all_land_{PARKS_GRAPH}",
    ]
    b = land.merge(ej[cols], on="GEOID20", how="inner", validate="1:1")
    if len(b) != len(ej):
        raise SystemExit("land blocks and ejblocks differ")
    populated = b["P1_001N"] > 0
    b = b[populated].copy()
    for c in DISADV_COLS:
        b[c] = b[c].fillna(False).astype(np.int8)
    b["P1_001N"] = b["P1_001N"].astype(int)
    b["POP_U18"] = b["POP_U18"].astype(int)
    b = _round(
        b,
        {"RPL_EJI": 4, "RPL_SER": 4} | {c: 1 for c in cols if c.startswith(("MIN_", "AC_"))},
    )
    b = b.drop(columns="land_status").sort_values("GEOID20").reset_index(drop=True)
    stats = {
        "source": {"path": rel(land_path), "sha256": sha256(land_path)},
        "blocks": int(len(land)),
        "blocks_dropped_unpopulated": int((~populated).sum()),
        "features": int(len(b)),
        "residents": int(b["P1_001N"].sum()),
        "populated_blocks_without_land": int(
            (land.set_index("GEOID20").loc[b["GEOID20"], "land_status"] == "fallback").sum()
        ),
    }
    return gpd.GeoDataFrame(b, geometry="geometry"), stats


# ------------------------------------------------------------------ tracts


def tract_layers() -> tuple[dict[str, gpd.GeoDataFrame], dict]:
    from analysis import equity_comparison as ec

    t20, t10 = ec.tract_polygons()
    c10 = pd.read_csv(ec.OUT_DIR / "cejst2_tracts.csv", dtype={"GEOID10": str})
    e20 = pd.read_csv(ec.OUT_DIR / "eji_tracts.csv", dtype={"GEOID": str})
    cej = t10.reset_index()[["GEOID10", "geometry"]].merge(
        c10[["GEOID10", "residents", "SN_C", "SN_GRAND", "ADJ_ET", "TC", "CC"]],
        on="GEOID10",
        how="left",
    )
    cej["SN_C"] = cej["SN_C"].fillna(0).astype(np.int8)
    eji = (
        t20.reset_index()
        .rename(columns={"tract20": "GEOID"})[["GEOID", "geometry"]]
        .merge(
            e20[["GEOID", "residents", "RPL_EJI", "RPL_SER", "EJI", "SER", "Q75"]],
            on="GEOID",
            how="left",
        )
        .rename(columns={"EJI": "DISADV_EJI", "SER": "DISADV_EJI_SER", "Q75": "DISADV_EJI_Q75"})
    )
    for c in ("DISADV_EJI", "DISADV_EJI_SER", "DISADV_EJI_Q75"):
        eji[c] = eji[c].fillna(False).astype(bool).astype(np.int8)
    layers = {
        "cejst2_tracts": gpd.GeoDataFrame(
            cej.sort_values("GEOID10"), geometry="geometry", crs=t10.crs
        ),
        "eji_tracts": gpd.GeoDataFrame(eji.sort_values("GEOID"), geometry="geometry", crs=t20.crs),
    }
    stats = {
        "cejst2_tracts": {"features": len(cej), "flagged": int(cej["SN_C"].sum())},
        "eji_tracts": {
            "features": len(eji),
            "flagged": {
                c: int(eji[c].sum()) for c in ("DISADV_EJI", "DISADV_EJI_SER", "DISADV_EJI_Q75")
            },
        },
        "sources": {
            rel(ec.OUT_DIR / n): sha256(ec.OUT_DIR / n)
            for n in ("cejst2_tracts.csv", "eji_tracts.csv")
        },
    }
    return layers, stats


# ------------------------------------------------------------------ conserved lands


def conserved_layer() -> tuple[gpd.GeoDataFrame, dict]:
    from config.inputs import CONSERVED_LANDS_INPUT, input_path
    from merging.pub_access import access_class, load_pub_access_mapping

    path = input_path(CONSERVED_LANDS_INPUT)
    keep = ["CL_UNIQUEID", "PARCEL_NAME", "HOLD1_NAME", "HOLD1_TYPE", "PUB_ACCESS", "CALC_AC"]
    cl = gpd.read_parquet(path, columns=[*keep, "geometry"])
    cl["ACCESS_CLASS"] = access_class(cl["PUB_ACCESS"], load_pub_access_mapping()).to_numpy()
    cl = cl[~cl.geometry.is_empty & cl.geometry.notna()]
    cl = _round(cl, {"CALC_AC": 1}).sort_values("CL_UNIQUEID").reset_index(drop=True)
    stats = {
        "source": {"path": rel(path), "sha256": sha256(path)},
        "features": len(cl),
        "access_class": cl["ACCESS_CLASS"].value_counts().sort_index().to_dict(),
    }
    return cl, stats


# ------------------------------------------------------------------ stages


def load_ej() -> pd.DataFrame:
    import remerge_v2 as rm

    ej = rm.load_ejblocks()
    ej = rm.attach_walk(ej, PARKS_GRAPH)
    return pd.DataFrame(ej.drop(columns="geometry", errors="ignore"))


def stage_layers(_args: argparse.Namespace) -> dict:
    t0 = time.perf_counter()
    ej = load_ej()
    stats: dict = {"ejblocks": {"path": rel(EJBLOCKS), "sha256": sha256(EJBLOCKS)}}
    for res in HEX_ZOOMS:
        g, s = hex_layer(res, ej)
        write_layer(g, f"hex{res}")
        stats[f"hex{res}"] = s
    g, s = block_layer(ej)
    write_layer(g, "blocks")
    stats["blocks"] = s
    tl, s = tract_layers()
    for name, g in tl.items():
        write_layer(g, name)
    stats["tracts"] = s
    g, s = conserved_layer()
    write_layer(g, "conserved_lands")
    stats["conserved_lands"] = s
    stats["layer_files"] = {
        n: {"path": rel(layer_file(n)), "sha256": sha256(layer_file(n))}
        for names in TILESETS.values()
        for n in names
    }
    stats["wall_s"] = round(time.perf_counter() - t0, 1)
    SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    (SUMMARY.parent / "tile_layers.json").write_text(
        json.dumps(stats, indent=2, default=float) + "\n"
    )
    return stats


def tippecanoe(layer: str, out: Path) -> list[str]:
    cmd = [
        "tippecanoe",
        "--force",
        "--quiet",
        "--projection=EPSG:4326",
        *LAYER_OPTIONS[layer],
        "-l",
        layer,
        "-n",
        layer,
        f"--attribution={ATTRIBUTION}",
        "-o",
        str(out),
        str(layer_file(layer)),
    ]
    subprocess.run(cmd, check=True, cwd=REPO)  # nosec B603
    return cmd


def stage_tiles(_args: argparse.Namespace) -> dict:
    for tool in ("tippecanoe", "tile-join"):
        if not shutil.which(tool):
            raise SystemExit(f"{tool} not found (brew install tippecanoe)")
    version = subprocess.run(  # nosec B603, B607
        ["tippecanoe", "--version"], capture_output=True, text=True, check=True
    )
    tmp = LAYER_DIR / "pmtiles"
    tmp.mkdir(parents=True, exist_ok=True)
    summary: dict = {
        "tippecanoe": (version.stdout or version.stderr).strip(),
        "attribution": ATTRIBUTION,
        "tilesets": {},
    }
    too_big = []
    for tileset, layers in TILESETS.items():
        parts = []
        cmds = []
        for layer in layers:
            p = tmp / f"layer_{layer}.pmtiles"
            cmds.append(
                " ".join(tippecanoe(layer, p)[:-3] + ["-o", rel(p), rel(layer_file(layer))])
            )
            parts.append(p)
        out = tmp / f"{tileset}.pmtiles"
        if len(parts) == 1:
            shutil.copyfile(parts[0], out)
        else:
            cmd = [
                "tile-join",
                "--force",
                "--quiet",
                "--no-tile-size-limit",
                "-n",
                tileset,
                f"--attribution={ATTRIBUTION}",
                "-o",
                str(out),
                *map(str, parts),
            ]
            subprocess.run(cmd, check=True, cwd=REPO)  # nosec B603
            cmds.append(
                " ".join(
                    [
                        "tile-join",
                        "--force",
                        "--quiet",
                        "--no-tile-size-limit",
                        "-n",
                        tileset,
                        "--attribution=...",
                        "-o",
                        rel(out),
                        *map(rel, parts),
                    ]
                )
            )
        size = out.stat().st_size
        summary["tilesets"][tileset] = {
            "path": f"docs/data/{tileset}.pmtiles",
            "bytes": size,
            "mib": round(size / 2**20, 2),
            "sha256": sha256(out),
            "layers": {n: LAYER_OPTIONS[n] for n in layers},
            "commands": cmds,
        }
        if size > MAX_BYTES:
            too_big.append(tileset)
            continue
        shutil.copyfile(out, DOCS_DATA / f"{tileset}.pmtiles")
        logger.info("%s: %.2f MiB", tileset, size / 2**20)
    summary["over_50_mb"] = too_big
    SUMMARY.write_text(json.dumps(summary, indent=2) + "\n")
    if too_big:
        raise SystemExit(f"STOP: tilesets over 50 MB, not copied to docs/data: {too_big}")
    return summary


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="stage", required=True)
    sub.add_parser("layers").set_defaults(func=stage_layers)
    sub.add_parser("tiles").set_defaults(func=stage_tiles)
    sub.add_parser("all").set_defaults(func=lambda a: (stage_layers(a), stage_tiles(a)))
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
