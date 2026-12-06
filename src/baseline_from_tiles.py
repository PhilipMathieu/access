"""Baseline records for the access-analysis refresh (session S1).

Two subcommands:

``v1``
    Writes ``results/v1/results.json`` from the published outputs of
    ``notebooks/4 statistical_analysis.ipynb`` (2023 run). The block-level
    inputs behind those numbers are gone (they were pinned only by DVC), so
    this record is not rerunnable; the statistics are recomputed here from the
    published population counts as a consistency check.

``tiles``
    Rebuilds the population-weighted 2x2 from committed files only:

    * ``docs/data/blocks.pmtiles`` (webmap layer, rebuilt Nov 2025) for the
      per-block ``AC_*`` walk-time fields, decoded at one zoom level;
    * TIGER/Line 2020 ``tl_2020_23_tabblock20`` ``POP20`` for population;
    * CEJST 1.0 (``archived/cejst-me.zip``) mapped to 2020 blocks with the
      archived 2010->2020 relationship file via
      ``merging.analysis.process_cejst_data`` (``TC > 0``).

    Access within *t* minutes follows notebook 4: ``AC_s > 0`` for any
    ``s <= t`` (``analysis.statistical.create_boolean_columns``).

Usage (inputs are downloads, so run isolated)::

    uv run python -I src/baseline_from_tiles.py v1
    uv run python -I src/baseline_from_tiles.py tiles \\
        --tiger data/raw/tiger2020/<date>/tl_2020_23_tabblock20.zip
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm

REPO = Path(__file__).resolve().parent.parent
TRIP_TIMES = [5, 10, 15, 20, 30, 45, 60]
REPORT_TIMES = [10, 60]
NOTEBOOK = "notebooks/4 statistical_analysis.ipynb"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def summarize_2x2(counts: np.ndarray) -> dict:
    """Summarize a population-weighted 2x2.

    ``counts`` rows: [not disadvantaged, disadvantaged];
    columns: [access, no access]. Risk ratio and odds ratio are statsmodels
    ``Table2x2`` values, i.e. P(access | not disadvantaged) /
    P(access | disadvantaged), matching notebook 4.
    """
    counts = np.asarray(counts, dtype=float)
    t = sm.stats.Table2x2(counts)
    rr_lo, rr_hi = t.riskratio_confint()
    or_lo, or_hi = t.oddsratio_confint()
    chi = t.test_nominal_association()
    (a, b), (c, d) = counts
    return {
        "counts": {
            "not_disadvantaged": {"access": int(a), "no_access": int(b), "total": int(a + b)},
            "disadvantaged": {"access": int(c), "no_access": int(d), "total": int(c + d)},
            "total": int(counts.sum()),
        },
        "share_with_access": {
            "not_disadvantaged": a / (a + b),
            "disadvantaged": c / (c + d),
        },
        "risk_ratio": {"estimate": t.riskratio, "ci95": [rr_lo, rr_hi]},
        "odds_ratio": {"estimate": t.oddsratio, "ci95": [or_lo, or_hi]},
        "chi2": {"statistic": float(chi.statistic), "df": int(chi.df), "pvalue": float(chi.pvalue)},
    }


# ---------------------------------------------------------------- v1 record

V1_PUBLISHED = {
    # Notebook 4 cell 9 output (10-minute walk), counts are population.
    10: {
        "counts": [[257017, 733056], [77683, 294603]],
        "risk_ratio": {"estimate": 1.244, "ci95": [1.235, 1.253]},
        "odds_ratio": {"estimate": 1.330, "ci95": [1.318, 1.342]},
        "chi2": 3786.722929514167,
        "cell": 9,
    },
    # Notebook 4 cell 12 output (60-minute walk).
    60: {
        "counts": [[896336, 93737], [271449, 100837]],
        "risk_ratio": {"estimate": 1.242, "ci95": [1.239, 1.244]},
        "odds_ratio": {"estimate": 3.552, "ci95": [3.517, 3.587]},
        "chi2": 68597.98863767541,
        "cell": 12,
    },
}


def write_v1(out: Path) -> dict:
    results = {}
    for minutes, pub in V1_PUBLISHED.items():
        recomputed = summarize_2x2(np.array(pub["counts"]))
        results[f"{minutes}min"] = {
            **recomputed,
            "published": {
                "risk_ratio": pub["risk_ratio"],
                "odds_ratio": pub["odds_ratio"],
                "chi2": pub["chi2"],
                "source": f"{NOTEBOOK}, cell {pub['cell']} output",
            },
        }
    record = {
        "version": "v1",
        "description": "Published 2023 run (notebook 4 outputs). Statistics recomputed from the "
        "published counts; 'published' holds the values as printed in the notebook.",
        "rerunnable": False,
        "not_rerunnable_reason": "Block-level inputs (2023 walk times, conserved lands, OSM graph) "
        "were pinned only by DVC and are not recoverable.",
        "source": NOTEBOOK,
        "method": {
            "equity_flag": "CEJST 1.0, TC > 0 (2010 tracts mapped to 2020 blocks, area-weighted "
            "mean rounded up with ceil)",
            "population": "2020 P.L. 94-171 P1_001N",
            "access": "AC_s > 0 for any s <= t (cumulative over trip-time bins)",
            "trip_times": TRIP_TIMES,
        },
        "n_blocks": None,
        "inputs": None,
        "results": results,
        "generated": date.today().isoformat(),
        "generator": "src/baseline_from_tiles.py v1",
    }
    write_json(out, record)
    return record


# ---------------------------------------------------------- v1-tiles rebuild


def decode_blocks_pmtiles(path: Path, zoom: int) -> pd.DataFrame:
    """Return one row of tile properties per GEOID20 from a PMTiles archive."""
    import mapbox_vector_tile as mvt
    from pmtiles.reader import MmapSource, Reader, all_tiles

    rows: dict[str, dict] = {}
    with open(path, "rb") as fh:
        reader = Reader(MmapSource(fh))
        for (z, _x, _y), data in all_tiles(reader.get_bytes):
            if z != zoom:
                continue
            if data[:2] == b"\x1f\x8b":  # gzip magic
                data = gzip.decompress(data)
            for layer in mvt.decode(data).values():
                for feat in layer["features"]:
                    props = feat["properties"]
                    rows.setdefault(props["GEOID20"], props)
    return pd.DataFrame(list(rows.values()))


def build_tiles(args: argparse.Namespace) -> dict:
    import geopandas as gpd

    from analysis.statistical import create_boolean_columns
    from merging.analysis import process_cejst_data

    pmtiles = Path(args.pmtiles)
    tiger = Path(args.tiger)
    cejst = Path(args.cejst)
    rel = Path(args.relationship)

    blocks = decode_blocks_pmtiles(pmtiles, args.zoom)
    # Tile POP20 is replaced by TIGER POP20 so population comes from a pinned source.
    blocks = blocks.drop(columns=[c for c in ["POP20", "P1_001N"] if c in blocks.columns])
    print(f"blocks decoded at z{args.zoom}: {len(blocks):,}", file=sys.stderr)

    pop = gpd.read_file(f"zip://{tiger}", ignore_geometry=True, columns=["GEOID20", "POP20"])
    pop = pd.DataFrame(pop).rename(columns={"POP20": "P1_001N"})
    print(f"TIGER blocks: {len(pop):,}, population {pop.P1_001N.sum():,}", file=sys.stderr)

    cejst_block = process_cejst_data(cejst, rel).reset_index()

    df = blocks.merge(pop, on="GEOID20", how="left").merge(cejst_block, on="GEOID20", how="left")
    checks = {
        "blocks_in_tiles": len(blocks),
        "blocks_in_tiger": len(pop),
        "population_tiger_total": int(pop.P1_001N.sum()),
        "population_in_tile_blocks": int(df.P1_001N.sum()),
        "tile_blocks_missing_population": int(df.P1_001N.isna().sum()),
        "tile_blocks_missing_TC": int(df.TC.isna().sum()),
        "tile_ac_fields": sorted(c for c in blocks.columns if c.startswith("AC_")),
    }
    ac_cols = [f"AC_{t}" for t in TRIP_TIMES]
    missing = [c for c in ac_cols if c not in df.columns]
    if missing:
        raise SystemExit(f"tiles lack expected fields: {missing}")
    for c in ac_cols:
        df[c] = pd.to_numeric(df[c]).fillna(0)
    df = create_boolean_columns(df, ac_cols, cumulative=True, disadvantage_col="TC")

    results = {}
    for minutes in REPORT_TIMES:
        tab = pd.crosstab(
            df["TC_bool"], ~df[f"AC_{minutes}_bool"], df["P1_001N"], aggfunc="sum"
        ).reindex(index=[False, True], columns=[False, True])
        results[f"{minutes}min"] = summarize_2x2(tab.to_numpy())

    record = {
        "version": "v1-tiles",
        "description": "Old method on the webmap tiles (walk times rebuilt Nov 2025). Documents "
        "what the live webmap shows; equity side matches v1 exactly, access side does not.",
        "rerunnable": True,
        "source": "src/baseline_from_tiles.py tiles",
        "method": {
            "equity_flag": "CEJST 1.0, TC > 0 via merging.analysis.process_cejst_data "
            "(area-weighted mean rounded up with ceil)",
            "population": "TIGER/Line 2020 tl_2020_23_tabblock20 POP20",
            "access": "AC_s > 0 for any s <= t, AC_* from blocks.pmtiles "
            f"(zoom {args.zoom}, first feature per GEOID20)",
            "trip_times": TRIP_TIMES,
        },
        "n_blocks": len(blocks),
        "inputs": {
            "blocks_pmtiles": {"path": str(pmtiles), "sha256": sha256(pmtiles)},
            "tiger_tabblock20": {
                "path": str(tiger),
                "url": "https://www2.census.gov/geo/tiger/TIGER2020/TABBLOCK20/"
                "tl_2020_23_tabblock20.zip",
                "sha256": sha256(tiger),
            },
            "cejst_1_0": {"path": str(cejst), "sha256": sha256(cejst)},
            "relationship_2010_2020": {"path": str(rel), "sha256": sha256(rel)},
        },
        "checks": checks,
        "results": results,
        "generated": date.today().isoformat(),
        "generator": "src/baseline_from_tiles.py tiles",
    }
    write_json(Path(args.out), record)
    return record


def write_json(out: Path, record: dict) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, indent=2) + "\n")
    print(f"wrote {out}", file=sys.stderr)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    v1 = sub.add_parser("v1", help="write results/v1/results.json from notebook 4 outputs")
    v1.add_argument("--out", default=str(REPO / "results/v1/results.json"))
    t = sub.add_parser("tiles", help="rebuild the 2x2 from blocks.pmtiles")
    t.add_argument("--tiger", required=True, help="tl_2020_23_tabblock20.zip")
    t.add_argument("--pmtiles", default="docs/data/blocks.pmtiles")
    t.add_argument("--cejst", default="archived/cejst-me.zip")
    t.add_argument("--relationship", default="archived/tab2010_tab2020_st23_me.txt")
    t.add_argument("--zoom", type=int, default=11)
    t.add_argument("--out", default=str(REPO / "results/v1-tiles/results.json"))
    args = p.parse_args(argv)

    rec = write_v1(Path(args.out)) if args.cmd == "v1" else build_tiles(args)
    for k, r in rec["results"].items():
        c = r["counts"]
        rr = r["risk_ratio"]
        print(
            f"{k}: disadvantaged {c['disadvantaged']['total']:,} other "
            f"{c['not_disadvantaged']['total']:,} | access "
            f"{r['share_with_access']['disadvantaged']:.3f} vs "
            f"{r['share_with_access']['not_disadvantaged']:.3f} | RR {rr['estimate']:.3f} "
            f"({rr['ci95'][0]:.3f}-{rr['ci95'][1]:.3f})"
        )


if __name__ == "__main__":
    main()
