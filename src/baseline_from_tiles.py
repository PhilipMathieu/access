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
      ``merging.analysis.process_cejst_data``. The defaults (``--flag TC
      --assignment ceil_weighted``) are the v1 method and reproduce
      ``results/v1-tiles/results.json``; ``--flag SN_C`` and
      ``--assignment largest_overlap`` give the v1.1 method variants (S2).

    Access within *t* minutes follows notebook 4: ``AC_s > 0`` for any
    ``s <= t`` (``analysis.statistical.create_boolean_columns``). The 2x2
    statistics come from ``analysis.statistical`` and the record is written by
    ``analysis.results``.

Usage (inputs are downloads, so run isolated)::

    uv run python -I src/baseline_from_tiles.py v1
    uv run python -I src/baseline_from_tiles.py tiles \\
        --tiger data/raw/tiger2020/<date>/tl_2020_23_tabblock20.zip
    uv run python -I src/baseline_from_tiles.py tiles --tiger <zip> \\
        --flag SN_C --assignment largest_overlap --version v1.1-tiles \\
        --block-changes results/v1.1-tiles/block_changes.csv
"""

from __future__ import annotations

import argparse
import gzip
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from analysis.results import build_record, input_record, write_record
from analysis.statistical import access_2x2_results, summarize_2x2

REPO = Path(__file__).resolve().parent.parent
TRIP_TIMES = [5, 10, 15, 20, 30, 45, 60]
REPORT_TIMES = [10, 60]
NOTEBOOK = "notebooks/4 statistical_analysis.ipynb"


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
    write_record(record, out)
    print(f"wrote {out}", file=sys.stderr)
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


FLAG_TEXT = {"TC": "TC > 0", "SN_C": "SN_C == 1"}
ASSIGNMENT_TEXT = {
    "ceil_weighted": "area-weighted mean rounded up with ceil",
    "largest_overlap": "2010 tract with the largest AREALAND_INT overlap; ties to "
    "AREALAND_INT + AREAWATER_INT, then to the flagged tract",
}
DEFAULT_DESCRIPTION = (
    "Old method on the webmap tiles (walk times rebuilt Nov 2025). Documents what the live "
    "webmap shows; equity side matches v1 exactly, access side does not."
)


def method_args(flag: str, assignment: str) -> str:
    """CLI suffix naming a non-default method (empty for the v1 defaults)."""
    parts = []
    if flag != "TC":
        parts.append(f"--flag {flag}")
    if assignment != "ceil_weighted":
        parts.append(f"--assignment {assignment}")
    return "".join(" " + p for p in parts)


def build_tiles(args: argparse.Namespace) -> dict:
    import geopandas as gpd

    from analysis.statistical import create_boolean_columns
    from merging.analysis import DISADVANTAGED_COL, process_cejst_data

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

    cejst_block = process_cejst_data(
        cejst, rel, flag=args.flag, assignment=args.assignment
    ).reset_index()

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
    df[DISADVANTAGED_COL] = df[DISADVANTAGED_COL].astype("boolean").fillna(False).astype(bool)
    df = create_boolean_columns(df, ac_cols, cumulative=True, disadvantage_col=DISADVANTAGED_COL)

    results = access_2x2_results(df, DISADVANTAGED_COL, REPORT_TIMES)

    if args.block_changes:
        write_block_changes(df, cejst, rel, Path(args.block_changes))

    cli = "src/baseline_from_tiles.py tiles" + method_args(args.flag, args.assignment)
    record = build_record(
        version=args.version,
        description=args.description or DEFAULT_DESCRIPTION,
        rerunnable=True,
        source=cli,
        method={
            "equity_flag": f"CEJST 1.0, {FLAG_TEXT[args.flag]} via "
            "merging.analysis.process_cejst_data "
            f"({ASSIGNMENT_TEXT[args.assignment]})",
            "population": "TIGER/Line 2020 tl_2020_23_tabblock20 POP20",
            "access": "AC_s > 0 for any s <= t, AC_* from blocks.pmtiles "
            f"(zoom {args.zoom}, first feature per GEOID20)",
            "trip_times": TRIP_TIMES,
        },
        n_blocks=len(blocks),
        inputs={
            "blocks_pmtiles": input_record(pmtiles),
            "tiger_tabblock20": input_record(
                tiger,
                url="https://www2.census.gov/geo/tiger/TIGER2020/TABBLOCK20/"
                "tl_2020_23_tabblock20.zip",
            ),
            "cejst_1_0": input_record(cejst),
            "relationship_2010_2020": input_record(rel),
        },
        checks=checks,
        results=results,
        generator=cli,
    )
    out = Path(args.out) if args.out else REPO / "results" / args.version / "results.json"
    write_record(record, out)
    print(f"wrote {out}", file=sys.stderr)
    return record


def write_block_changes(df: pd.DataFrame, cejst: Path, rel: Path, out: Path) -> None:
    """Write blocks whose flag differs from the v1 method (TC > 0, ceil_weighted)."""
    from merging.analysis import DISADVANTAGED_COL, process_cejst_data

    old = process_cejst_data(cejst, rel)[DISADVANTAGED_COL].rename("DISADV_OLD")
    ch = df[["GEOID20", "P1_001N", DISADVANTAGED_COL]].rename(
        columns={DISADVANTAGED_COL: "DISADV_NEW"}
    )
    ch = ch.merge(old, left_on="GEOID20", right_index=True, how="left")
    ch = ch.loc[ch.DISADV_OLD != ch.DISADV_NEW, ["GEOID20", "P1_001N", "DISADV_OLD", "DISADV_NEW"]]
    ch = ch.sort_values("GEOID20")
    out.parent.mkdir(parents=True, exist_ok=True)
    ch.to_csv(out, index=False)
    # Every row differs, so DISADV_OLD alone gives the direction.
    for was_disadv, label in [(True, "disadvantaged->not"), (False, "not->disadvantaged")]:
        sel = ch[ch.DISADV_OLD.astype(bool) == was_disadv]
        print(
            f"block changes {label}: {len(sel):,} blocks, {int(sel.P1_001N.sum()):,} residents",
            file=sys.stderr,
        )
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
    t.add_argument("--flag", choices=["TC", "SN_C"], default="TC")
    t.add_argument(
        "--assignment", choices=["ceil_weighted", "largest_overlap"], default="ceil_weighted"
    )
    t.add_argument("--version", default="v1-tiles", help="results/<version>/results.json")
    t.add_argument("--description", help="record description (default: the v1-tiles text)")
    t.add_argument(
        "--block-changes", help="write a CSV of blocks whose flag differs from the v1 method"
    )
    t.add_argument("--out", help="default: results/<version>/results.json")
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
