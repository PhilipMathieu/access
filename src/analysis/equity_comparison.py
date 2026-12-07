"""Compare the equity layers: why CEJST 2.0, EJI and EJI SER disagree (refresh S7b).

The v2 grid gives very different 10-minute access gaps for the four equity
layers (RR 1.339 for CEJST 2.0 ``SN_C``, 0.998 for ``RPL_EJI > 0.6666``, 1.111
for ``RPL_EJI >= 0.75`` and 0.490 for ``RPL_SER > 0.6666``). This module
explains that from the pinned inputs:

* ``tables``: who each layer flags (every combination of the four block flags,
  with residents, under-18, density, access and the RR of each combination
  against residents flagged by no layer); the EJI module and domain ranks of
  the tracts each EJI rule flags; the tracts that move between ``RPL_EJI`` and
  ``RPL_SER``; the CEJST 2.0 burden categories behind ``SN_C`` in Maine; and
  access by density band. A reconciliation gate checks every total against
  ``results/v2/grid.csv``.
* ``figures``: tract maps, the module scatter, access and RR by combination,
  and access by density band.

Run isolated, one stage at a time::

    uv run python -I src/analysis/equity_comparison.py tables
    uv run python -I src/analysis/equity_comparison.py figures

Outputs go to ``results/v2/equity_comparison/``. Access is the v2 headline
(all conserved land, walk graph snapped to components of at least 100 nodes):
a block has access within ``t`` minutes when ``MIN_all_land_min100 <= t``; a
missing walk time means no conserved land within 60 minutes.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import sys
import zipfile
from collections.abc import Sequence
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from analysis.statistical import summarize_2x2  # noqa: E402

logger = logging.getLogger(__name__)

RUN_DATE = "2026-12-06"
EJBLOCKS = REPO / "data" / "ejblocks" / RUN_DATE / "ejblocks.parquet"
GRID = REPO / "results" / "v2" / "grid.csv"
OUT_DIR = REPO / "results" / "v2" / "equity_comparison"
FIG_DIR = OUT_DIR / "figures"
# Block -> CEJST 2010 tract assignment (47k rows): derived, kept out of git.
CACHE_DIR = REPO / "data" / "equity_comparison" / RUN_DATE
BLOCK_TRACTS = CACHE_DIR / "cejst_block_tracts.parquet"

TOTAL_POPULATION = 1_362_359
MINUTES = (10, 60)
WALK_COL = "MIN_all_land_min100"
ACRES_COL = "AC_10_all_land_min100"
VARIANT = "all_land"
GRAPH = "min100"

# Short flag name -> ejblocks column. Order fixes the combination labels.
FLAGS = {
    "CEJST2": "DISADV_CEJST2",
    "EJI": "DISADV_EJI",
    "SER": "DISADV_EJI_SER",
    "Q75": "DISADV_EJI_Q75",
}
FLAG_LABELS = {
    "CEJST2": "CEJST 2.0 SN_C",
    "EJI": "EJI RPL_EJI > 0.6666",
    "SER": "EJI RPL_SER > 0.6666",
    "Q75": "EJI RPL_EJI ≥ 0.75",
}
# Short flag name -> grid.csv layer key
GRID_LAYERS = {"CEJST2": "cejst2", "EJI": "eji2024", "SER": "eji2024_ser", "Q75": "eji2024_q75"}
NONE_LABEL = "none"

# Density bands on 2020-tract residents per land km² (ALAND20 summed over the
# tract's blocks). Lower edges, inclusive.
DENSITY_BANDS = (("rural", 0.0), ("town", 50.0), ("urban", 500.0))

EJI_CUT = 0.6666
Q75_CUT = 0.75
MODULE_COLS = ("RPL_SVM", "RPL_EBM", "RPL_HVM")
DOMAIN_COLS = (
    "RPL_SVM_DOM1",
    "RPL_SVM_DOM2",
    "RPL_SVM_DOM3",
    "RPL_SVM_DOM4",
    "RPL_EBM_DOM1",
    "RPL_EBM_DOM2",
    "RPL_EBM_DOM3",
    "RPL_EBM_DOM4",
    "RPL_EBM_DOM5",
)
HVM_FLAG_COLS = ("F_ASTHMA", "F_CANCER", "F_CHD", "F_MHLTH", "F_DIABETES")
# Short domain names from the EJI 2024 Technical Documentation's indicator list
# (pp. 40-41); the long descriptions come from the data dictionary at run time.
DOMAIN_SHORT = {
    "RPL_SVM": "Social Vulnerability Module",
    "RPL_EBM": "Environmental Burden Module",
    "RPL_HVM": "Health Vulnerability Module (flags x 0.2)",
    "RPL_SVM_DOM1": "SVM: racial/ethnic minority status",
    "RPL_SVM_DOM2": "SVM: socioeconomic status",
    "RPL_SVM_DOM3": "SVM: household characteristics",
    "RPL_SVM_DOM4": "SVM: housing type",
    "RPL_EBM_DOM1": "EBM: air pollution",
    "RPL_EBM_DOM2": "EBM: potentially hazardous and toxic sites",
    "RPL_EBM_DOM3": "EBM: built environment",
    "RPL_EBM_DOM4": "EBM: transportation infrastructure",
    "RPL_EBM_DOM5": "EBM: impaired surface water",
    "F_ASTHMA": "HVM flag: asthma",
    "F_CANCER": "HVM flag: cancer",
    "F_CHD": "HVM flag: coronary heart disease",
    "F_MHLTH": "HVM flag: poor mental health",
    "F_DIABETES": "HVM flag: diabetes",
}
# CEJST 2.0 category factors (codebook "threshold_category" and N_* fields).
CEJST_CATEGORIES = {
    "N_CLT": ("climate change", "N_CLT_EOMI"),
    "N_ENY": ("clean energy and energy efficiency", "N_ENY_EOMI"),
    "N_TRN": ("clean transit", "N_TRN_EOMI"),
    "N_HSG": ("affordable and sustainable housing", "N_HSG_EOMI"),
    "N_PLN": ("reduction and remediation of legacy pollution", "N_PLN_EOMI"),
    "N_WTR": ("critical clean water and waste infrastructure", "N_WTR_EOMI"),
    "N_HLTH": ("health burdens", "N_HLTH_90"),
    "N_WKFC": ("training and workforce development", "N_WKFC_91"),
}


# ------------------------------------------------------------------ helpers


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def combo_label(flags: dict[str, bool] | pd.Series, names: Sequence[str] = tuple(FLAGS)) -> str:
    """``"CEJST2 + EJI"`` style label of the flags that are set; ``"none"`` if none."""
    on = [n for n in names if bool(flags[n])]
    return " + ".join(on) if on else NONE_LABEL


def all_combinations(names: Sequence[str] = tuple(FLAGS)) -> pd.DataFrame:
    """Every combination of the flags (2**n rows) with its label and feasibility.

    ``Q75`` (``RPL_EJI >= 0.75``) implies ``EJI`` (``RPL_EJI > 0.6666``), so the
    combinations with ``Q75`` and without ``EJI`` are structurally empty.
    """
    rows = []
    for bits in product([False, True], repeat=len(names)):
        row = dict(zip(names, bits, strict=True))
        row["combination"] = combo_label(row, names)
        row["feasible"] = not ("Q75" in row and "EJI" in row and row["Q75"] and not row["EJI"])
        rows.append(row)
    return pd.DataFrame(rows)


def block_flags(ej: pd.DataFrame, flags: dict[str, str] = FLAGS) -> pd.DataFrame:
    """Boolean flag columns under their short names (missing -> False) and ``combination``."""
    out = pd.DataFrame({n: ej[c].fillna(False).astype(bool).to_numpy() for n, c in flags.items()})
    names = list(flags)
    labels = np.full(len(out), "", dtype=object)
    for n in names:
        on = out[n].to_numpy()
        labels = np.where(on, np.where(labels == "", n, labels + " + " + n), labels)
    out["combination"] = np.where(labels == "", NONE_LABEL, labels)
    out.index = ej.index
    return out


def weighted_median(values, weights) -> float:
    """Population-weighted median: the smallest value whose cumulative weight reaches half.

    ``NaN`` values with weight are treated as larger than any value (they are
    returned as ``inf`` when the median falls among them). Zero-weight rows are
    ignored; returns ``NaN`` when the total weight is 0.
    """
    v = np.asarray(values, dtype=float)
    w = np.asarray(weights, dtype=float)
    keep = w > 0
    v, w = v[keep], w[keep]
    if w.sum() == 0:
        return float("nan")
    v = np.where(np.isnan(v), np.inf, v)
    order = np.argsort(v, kind="mergesort")
    cum = np.cumsum(w[order])
    i = int(np.searchsorted(cum, 0.5 * cum[-1], side="left"))
    return float(v[order][i])


def density_band(density, bands=DENSITY_BANDS) -> np.ndarray:
    """Band label for each density (residents per land km²); NaN -> the lowest band."""
    d = np.nan_to_num(np.asarray(density, dtype=float), nan=0.0)
    labels = np.full(d.shape, bands[0][0], dtype=object)
    for name, lower in bands[1:]:
        labels = np.where(d >= lower, name, labels)
    return labels


def access_flags(walk: pd.Series, minutes: Sequence[int] = MINUTES) -> pd.DataFrame:
    """``access_{t}``: walk minutes ``<= t``. Missing (no land within 60 min) is no access."""
    w = walk.astype(float)
    return pd.DataFrame({f"access_{t}": (w <= t).fillna(False).to_numpy() for t in minutes})


def rr_vs_reference(ref_access: float, ref_total: float, grp_access: float, grp_total: float):
    """RR (95% CI) of a group against a reference, in the grid's direction.

    RR = share of the reference with access / share of the group with access, so
    RR > 1 means the group is less likely to have access (as in ``grid.csv``,
    with the reference in the "not disadvantaged" row).
    """
    counts = [
        [ref_access, ref_total - ref_access],
        [grp_access, grp_total - grp_access],
    ]
    s = summarize_2x2(counts)
    rr = s["risk_ratio"]
    return float(rr["estimate"]), float(rr["ci95"][0]), float(rr["ci95"][1])


def tract_density(blocks: pd.DataFrame, tract_col: str) -> pd.DataFrame:
    """Residents, land km² and density (residents per land km²) per tract."""
    g = blocks.groupby(tract_col).agg(residents=("P1_001N", "sum"), land_km2=("ALAND20", "sum"))
    g["land_km2"] = g["land_km2"] / 1e6
    with np.errstate(divide="ignore", invalid="ignore"):
        g["density"] = np.where(g["land_km2"] > 0, g["residents"] / g["land_km2"], np.nan)
    # Populated tracts with no land would be infinitely dense: put them in the top band.
    g.loc[(g["land_km2"] == 0) & (g["residents"] > 0), "density"] = np.inf
    g["band"] = density_band(g["density"])
    return g


def combination_table(
    blocks: pd.DataFrame,
    names: Sequence[str] = tuple(FLAGS),
    minutes: Sequence[int] = MINUTES,
) -> pd.DataFrame:
    """Population, density, access and RR (vs ``none``) for every flag combination.

    ``blocks`` needs the short flag columns, ``combination``, ``P1_001N``,
    ``POP_U18``, ``ALAND20``, ``access_{t}``, ``walk_min``, ``acres_10`` and
    ``band``. Structurally empty combinations are kept with zeros.
    """
    combos = all_combinations(names)
    rows = []
    ref = blocks[blocks["combination"] == NONE_LABEL]
    ref_pop = float(ref["P1_001N"].sum())
    ref_acc = {t: float((ref["P1_001N"] * ref[f"access_{t}"]).sum()) for t in minutes}
    total = float(blocks["P1_001N"].sum())
    for _, c in combos.iterrows():
        sub = blocks[blocks["combination"] == c["combination"]]
        pop = float(sub["P1_001N"].sum())
        land = float(sub["ALAND20"].sum()) / 1e6
        row = {n: int(c[n]) for n in names}
        row.update(
            combination=c["combination"],
            feasible=bool(c["feasible"]),
            blocks=int(len(sub)),
            residents=int(round(pop)),
            residents_share=pop / total if total else np.nan,
            under18=int(round(float(sub["POP_U18"].sum()))),
            land_km2=land,
            density_per_km2=pop / land if land > 0 else np.nan,
        )
        for band, _ in DENSITY_BANDS:
            bp = float(sub.loc[sub["band"] == band, "P1_001N"].sum())
            row[f"share_{band}"] = bp / pop if pop else np.nan
        for t in minutes:
            acc = float((sub["P1_001N"] * sub[f"access_{t}"]).sum())
            row[f"access_{t}"] = int(round(acc))
            row[f"share_access_{t}"] = acc / pop if pop else np.nan
            if pop > 0 and c["combination"] != NONE_LABEL and ref_pop > 0:
                est, lo, hi = rr_vs_reference(ref_acc[t], ref_pop, acc, pop)
            else:
                est = lo = hi = np.nan
            row[f"rr_{t}"], row[f"rr_{t}_lo"], row[f"rr_{t}_hi"] = est, lo, hi
        row["median_walk_min"] = weighted_median(sub["walk_min"], sub["P1_001N"])
        row["median_acres_10"] = weighted_median(sub["acres_10"], sub["P1_001N"])
        row["mean_acres_10"] = (
            float((sub["acres_10"] * sub["P1_001N"]).sum() / pop) if pop else np.nan
        )
        rows.append(row)
    return pd.DataFrame(rows)


def layer_2x2(blocks: pd.DataFrame, flag: str, t: int) -> dict:
    """Flagged / other totals and access counts for one layer at ``t`` minutes."""
    pop = blocks["P1_001N"].astype(float)
    on = blocks[flag].astype(bool)
    acc = blocks[f"access_{t}"].astype(bool)
    return {
        "disadv_total": float(pop[on].sum()),
        "disadv_access": float(pop[on & acc].sum()),
        "other_total": float(pop[~on].sum()),
        "other_access": float(pop[~on & acc].sum()),
    }


def reconcile(
    blocks: pd.DataFrame,
    overlap: pd.DataFrame,
    grid: pd.DataFrame,
    total: int = TOTAL_POPULATION,
    names: Sequence[str] = tuple(FLAGS),
    minutes: Sequence[int] = MINUTES,
    grid_layers: dict[str, str] = GRID_LAYERS,
) -> dict:
    """Check the combination table and the block flags against the grid.

    * the combinations' residents sum to ``total``;
    * for each layer, the residents of the combinations with that flag equal the
      grid's ``disadv_total``; and the block 2x2 (totals and access counts at
      each ``t``) equals the grid row (``all_land``, all residents, ``min100``);
    * structurally empty combinations have no residents.
    """
    checks: dict = {"total": {}, "layers": {}, "infeasible_empty": None}
    s = int(overlap["residents"].sum())
    checks["total"] = {"expected": total, "got": s, "pass": s == total}
    ok = checks["total"]["pass"]
    for n in names:
        from_combos = int(overlap.loc[overlap[n] == 1, "residents"].sum())
        layer: dict = {"from_combinations": from_combos, "minutes": {}}
        for t in minutes:
            row = grid[
                (grid["layer"] == grid_layers[n])
                & (grid["variant"] == VARIANT)
                & (grid["population"] == "all")
                & (grid["graph"] == GRAPH)
                & (grid["minutes"] == t)
            ]
            if len(row) != 1:
                raise ValueError(f"grid has {len(row)} rows for {n} at {t} min")
            row = row.iloc[0]
            got = layer_2x2(blocks, n, t)
            diffs = {k: float(got[k] - float(row[k])) for k in got}
            cell_ok = all(d == 0 for d in diffs.values())
            layer["minutes"][str(t)] = {"block": got, "diff_vs_grid": diffs, "pass": cell_ok}
            ok &= cell_ok
            if t == minutes[0]:
                layer["grid_disadv_total"] = int(row["disadv_total"])
        layer["pass_total"] = from_combos == layer["grid_disadv_total"]
        ok &= layer["pass_total"]
        checks["layers"][n] = layer
    empty = int(overlap.loc[~overlap["feasible"], "residents"].sum())
    checks["infeasible_empty"] = {"residents": empty, "pass": empty == 0}
    ok &= empty == 0
    checks["passed"] = bool(ok)
    return checks


# ------------------------------------------------------------------ tract tables


def read_eji_dictionary(zip_path: Path) -> dict[str, str]:
    """``2024 VARIABLE NAME -> 2024 VARIABLE DESCRIPTION`` from the EJI data dictionary (latin-1)."""
    with zipfile.ZipFile(zip_path) as zf:
        text = zf.read("EJI_DATADICTIONARY_2024.csv").decode("latin-1")
    rows = list(csv.reader(io.StringIO(text)))
    head = next(i for i, r in enumerate(rows) if r and r[0].strip() == "2024 VARIABLE NAME")
    out = {}
    for r in rows[head + 1 :]:
        if len(r) >= 3 and r[0].strip():
            out[r[0].strip()] = " ".join(r[2].split())
    return out


def eji_tract_table(eji: pd.DataFrame, blocks: pd.DataFrame) -> pd.DataFrame:
    """One row per EJI 2020 tract: ranks (``-999`` -> NaN), flags, residents, density, CEJST share.

    Residents are 2020 P.L. block counts summed by ``GEOID20[:11]``, so weights
    match the block tables. ``cejst2_share`` is the share of the tract's residents
    in CEJST 2.0 flagged blocks (CEJST is on 2010 tracts).
    """
    keep = [
        "GEOID",
        "E_TOTPOP",
        "SPL_EJI",
        "RPL_EJI",
        "SPL_SER",
        "RPL_SER",
        *MODULE_COLS,
        *DOMAIN_COLS,
        *HVM_FLAG_COLS,
        "F_HVM",
    ]
    t = eji[keep].copy()
    num = [c for c in keep if c != "GEOID"]
    t[num] = t[num].astype(float).where(t[num] != -999)
    t["EJI"] = t["RPL_EJI"] > EJI_CUT
    t["SER"] = t["RPL_SER"] > EJI_CUT
    t["Q75"] = t["RPL_EJI"] >= Q75_CUT
    t["eji_class"] = np.select(
        [t.EJI & t.SER, t.EJI & ~t.SER, ~t.EJI & t.SER],
        ["EJI + SER", "EJI only", "SER only"],
        "neither",
    )
    b = blocks.assign(_tr=blocks["GEOID20"].str.slice(0, 11))
    dens = tract_density(b, "_tr")
    cej = b.groupby("_tr").apply(
        lambda g: (
            (g["P1_001N"] * g["CEJST2"]).sum() / g["P1_001N"].sum() if g["P1_001N"].sum() else 0.0
        ),
        include_groups=False,
    )
    t = t.merge(dens, left_on="GEOID", right_index=True, how="left")
    t["cejst2_share"] = t["GEOID"].map(cej)
    t["residents"] = t["residents"].fillna(0)
    return t


def sum_thresholds(t: pd.DataFrame) -> dict:
    """Where the national cut-offs fall in summed-rank units, bracketed by Maine tracts.

    ``RPL_EJI`` is the national percentile rank of ``SPL_EJI = RPL_SVM + RPL_EBM +
    RPL_HVM`` and ``RPL_SER`` that of ``SPL_SER = RPL_SVM + RPL_EBM`` (data
    dictionary). For each rule the cut-off on the sum lies between the largest
    sum of an unflagged Maine tract and the smallest sum of a flagged one.
    """
    out = {}
    for name, rank, spl, cut, ge in (
        ("EJI", "RPL_EJI", "SPL_EJI", EJI_CUT, False),
        ("Q75", "RPL_EJI", "SPL_EJI", Q75_CUT, True),
        ("SER", "RPL_SER", "SPL_SER", EJI_CUT, False),
    ):
        d = t[[rank, spl]].dropna()
        on = d[rank] >= cut if ge else d[rank] > cut
        lo, hi = float(d.loc[~on, spl].max()), float(d.loc[on, spl].min())
        out[name] = {
            "rank": rank,
            "sum": spl,
            "cut": f"{'>=' if ge else '>'} {cut}",
            "max_sum_unflagged": lo,
            "min_sum_flagged": hi,
            "monotone": lo < hi,
            "midpoint": (lo + hi) / 2,
        }
    d = t[["SPL_EJI", "SPL_SER", *MODULE_COLS]].dropna()
    out["sum_identity_max_abs_error"] = {
        "SPL_EJI - (SVM+EBM+HVM)": float(
            (d["SPL_EJI"] - d["RPL_SVM"] - d["RPL_EBM"] - d["RPL_HVM"]).abs().max()
        ),
        "SPL_SER - (SVM+EBM)": float((d["SPL_SER"] - d["RPL_SVM"] - d["RPL_EBM"]).abs().max()),
    }
    return out


DRIVER_GROUPS = {
    "EJI flagged": lambda t: t.EJI,
    "EJI not flagged": lambda t: ~t.EJI,
    "SER flagged": lambda t: t.SER,
    "SER not flagged": lambda t: ~t.SER,
    "Q75 flagged": lambda t: t.Q75,
    "Q75 not flagged": lambda t: ~t.Q75,
    "EJI only (not SER)": lambda t: t.EJI & ~t.SER,
    "SER only (not EJI)": lambda t: t.SER & ~t.EJI,
    "EJI and SER": lambda t: t.EJI & t.SER,
    "no EJI rule": lambda t: ~t.EJI & ~t.SER & ~t.Q75,
}


def drivers_table(t: pd.DataFrame, labels: dict[str, str] | None = None) -> pd.DataFrame:
    """Population-weighted medians of module and domain ranks (and HVM flag shares) by group.

    Tracts with no residents or missing ranks carry no weight. HVM flags are
    0/1, so their statistic is the population-weighted mean (share of residents
    in flagged tracts).
    """
    labels = labels or {}
    rows = []
    for group, sel in DRIVER_GROUPS.items():
        g = t[sel(t).fillna(False).astype(bool)]
        for var in (*MODULE_COLS, *DOMAIN_COLS, *HVM_FLAG_COLS, "density"):
            v = g[var].astype(float)
            w = g["residents"].astype(float).where(v.notna() | (var == "density"), 0.0)
            if var in HVM_FLAG_COLS:
                stat = "pw_mean"
                value = float((v.fillna(0) * w).sum() / w.sum()) if w.sum() else np.nan
            else:
                stat = "pw_median"
                value = weighted_median(v if var != "density" else v.fillna(np.inf), w)
            module = "density" if var == "density" else var.split("_")[1][:3]
            rows.append(
                {
                    "group": group,
                    "n_tracts": int(len(g)),
                    "residents": int(g["residents"].sum()),
                    "variable": var,
                    "module": module,
                    "short_label": DOMAIN_SHORT.get(var, "residents per land km² (tract)"),
                    "dictionary_description": labels.get(var, ""),
                    "stat": stat,
                    "value": value,
                }
            )
    return pd.DataFrame(rows)


def switch_reason(r: pd.Series, thr: dict) -> str:
    """Plain reading of why a tract is flagged by one EJI rule and not the other."""
    ser_sum = r["RPL_SVM"] + r["RPL_EBM"]
    ser_cut = thr["SER"]["midpoint"]
    eji_cut = thr["EJI"]["midpoint"]
    if r["EJI"] and not r["SER"]:
        return (
            f"SVM+EBM = {ser_sum:.2f} is below the SER cut (~{ser_cut:.2f}); "
            f"HVM {r['RPL_HVM']:.1f} lifts SVM+EBM+HVM to {ser_sum + r['RPL_HVM']:.2f}, "
            f"above the EJI cut (~{eji_cut:.2f})"
        )
    if r["SER"] and not r["EJI"]:
        return (
            f"SVM+EBM = {ser_sum:.2f} clears the SER cut (~{ser_cut:.2f}), with EBM "
            f"{r['RPL_EBM']:.2f}; HVM {r['RPL_HVM']:.1f} leaves SVM+EBM+HVM at "
            f"{ser_sum + r['RPL_HVM']:.2f}, below the EJI cut (~{eji_cut:.2f})"
        )
    return ""


def switchers_table(t: pd.DataFrame, thr: dict) -> pd.DataFrame:
    s = t[(t.EJI != t.SER)].copy()
    s["direction"] = np.where(s.EJI, "EJI only (not SER)", "SER only (not EJI)")
    s["SVM_plus_EBM"] = s["RPL_SVM"] + s["RPL_EBM"]
    s["reason"] = s.apply(lambda r: switch_reason(r, thr), axis=1)
    cols = [
        "GEOID",
        "direction",
        "residents",
        "density",
        "band",
        "cejst2_share",
        "RPL_EJI",
        "RPL_SER",
        "RPL_SVM",
        "RPL_EBM",
        "RPL_HVM",
        "SVM_plus_EBM",
        "SPL_EJI",
        "SPL_SER",
        *DOMAIN_COLS,
        "Q75",
        "reason",
    ]
    return s[cols].sort_values(["direction", "residents"], ascending=[True, False])


def cejst_block_tracts(cejst: pd.DataFrame, relationships: pd.DataFrame) -> pd.DataFrame:
    """2010 tract each 2020 block takes under the v2 largest-overlap rule.

    Reuses :func:`merging.analysis.cejst_to_blocks` (the code that built
    ``DISADV_CEJST2``) by passing the tract's row number in the ``TC`` slot, so
    the assignment and its tie-breaks are exactly the pipeline's.
    """
    from merging.analysis import cejst_to_blocks

    c = cejst[["GEOID10", "SN_C"]].copy().reset_index(drop=True)
    c["TC"] = np.arange(len(c), dtype=float)
    c["CC"] = 0.0
    out = cejst_to_blocks(c, relationships, flag="SN_C", assignment="largest_overlap")
    idx = out["TC"].astype("Int64")
    geoid10 = pd.Series(c["GEOID10"].to_numpy()[idx.fillna(0).astype(int)], index=out.index)
    geoid10[idx.isna()] = pd.NA
    return pd.DataFrame({"GEOID10": geoid10, "SN_C_block": out["DISADV"]})


def cejst_category_table(cejst: pd.DataFrame, tract_pop: pd.Series) -> pd.DataFrame:
    """How Maine's ``SN_C`` tracts qualify: categories, burden-only exceedances and other routes.

    ``N_*`` is the category factor (a burden at or above the 90th percentile *and*
    the category's socioeconomic criterion); the ``*_EOMI`` / ``_90`` / ``_91``
    fields are "at least one threshold exceeded" for the burden alone (codebook).
    Residents are 2020 P.L. counts of the blocks assigned to each 2010 tract.
    """
    c = cejst.copy()
    c["residents"] = c["GEOID10"].map(tract_pop).fillna(0)
    c["SN_C"] = c["SN_C"].astype(int) == 1
    factors = list(CEJST_CATEGORIES)
    anyf = c[factors].astype(int).sum(axis=1) > 0
    rows = []
    for k, (name, burden) in CEJST_CATEGORIES.items():
        f = c[k].astype(int) == 1
        b = c[burden].astype(int) == 1
        only = f & (c[factors].astype(int).sum(axis=1) == 1)
        rows.append(
            {
                "route": "category",
                "field": k,
                "category": name,
                "tracts_category_met": int(f.sum()),
                "residents_category_met": int(c.loc[f, "residents"].sum()),
                "tracts_only_this_category": int(only.sum()),
                "burden_field": burden,
                "tracts_burden_threshold_met": int(b.sum()),
                "tracts_burden_met_but_not_category": int((b & ~f).sum()),
            }
        )
    other = [
        (
            "at least one category",
            anyf,
        ),
        ("SN_C without any category", c.SN_C & ~anyf),
        (
            "  of which surrounded by disadvantaged tracts (ADJ_ET)",
            c.SN_C & ~anyf & (c.ADJ_ET.astype(int) == 1),
        ),
        (
            "  of which grandfathered from v1.0 (SN_GRAND)",
            c.SN_C & ~anyf & (c.SN_GRAND.astype(int) == 1),
        ),
        ("tribal overlap (SN_T = 1)", c.SN_T.astype(str).isin(["1", "1.0", "True"])),
        ("SN_C total", c.SN_C),
        ("low income (FPL200S = 1)", c.FPL200S.astype(int) == 1),
    ]
    for name, sel in other:
        rows.append(
            {
                "route": "route",
                "field": "",
                "category": name,
                "tracts_category_met": int(sel.sum()),
                "residents_category_met": int(c.loc[sel, "residents"].sum()),
            }
        )
    return pd.DataFrame(rows)


def place_table(blocks: pd.DataFrame, names: Sequence[str] = tuple(FLAGS)) -> pd.DataFrame:
    """Access by density band, flagged vs not, per layer (plus all bands)."""
    rows = []
    for n in names:
        for band in [*(b for b, _ in DENSITY_BANDS), "all"]:
            sub_b = blocks if band == "all" else blocks[blocks["band"] == band]
            for flagged in (True, False):
                sub = sub_b[sub_b[n] == flagged]
                pop = float(sub["P1_001N"].sum())
                row = {
                    "layer": n,
                    "band": band,
                    "flagged": flagged,
                    "residents": int(round(pop)),
                    "band_share_of_layer_group": np.nan,
                }
                grp_total = float(blocks.loc[blocks[n] == flagged, "P1_001N"].sum())
                row["band_share_of_layer_group"] = pop / grp_total if grp_total else np.nan
                for t in MINUTES:
                    acc = float((sub["P1_001N"] * sub[f"access_{t}"]).sum())
                    row[f"share_access_{t}"] = acc / pop if pop else np.nan
                row["median_walk_min"] = weighted_median(sub["walk_min"], sub["P1_001N"])
                row["median_acres_10"] = weighted_median(sub["acres_10"], sub["P1_001N"])
                row["mean_acres_10"] = (
                    float((sub["acres_10"] * sub["P1_001N"]).sum() / pop) if pop else np.nan
                )
                rows.append(row)
    return pd.DataFrame(rows)


def band_standardized(place: pd.DataFrame, minutes: Sequence[int] = MINUTES) -> pd.DataFrame:
    """Crude vs density-band-standardized access shares and RR per layer.

    The standardized flagged share re-weights the flagged residents' within-band
    shares to the band mix of the residents the layer does not flag (direct
    standardization): what the flagged share would be if flagged residents lived
    in the same mix of rural, town and urban tracts as everyone else. Undefined
    (NaN) when the flagged group has no residents in a band the others occupy.
    """
    bands = [b for b, _ in DENSITY_BANDS]
    rows = []
    for layer in place["layer"].unique():
        p = place[place["layer"] == layer]
        on = p[p["flagged"]].set_index("band")
        off = p[~p["flagged"]].set_index("band")
        mix_off = off.loc[bands, "residents"] / off.loc[bands, "residents"].sum()
        row = {"layer": layer}
        for b in bands:
            row[f"flagged_share_in_{b}"] = on.loc[b, "residents"] / on.loc[bands, "residents"].sum()
            row[f"other_share_in_{b}"] = mix_off[b]
        for t in minutes:
            col = f"share_access_{t}"
            crude_on, crude_off = on.loc["all", col], off.loc["all", col]
            within = on.loc[bands, col]
            std_on = float((within * mix_off).sum()) if within.notna().all() else np.nan
            row.update(
                {
                    f"flagged_crude_{t}": crude_on,
                    f"other_{t}": crude_off,
                    f"rr_crude_{t}": crude_off / crude_on if crude_on else np.nan,
                    f"flagged_standardized_{t}": std_on,
                    f"rr_standardized_{t}": crude_off / std_on if std_on else np.nan,
                }
            )
        rows.append(row)
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ block-level density (S7d)

# Population-weighted quantiles of block density used for the block-level
# standardization (decision 13): quintiles and deciles, as a sensitivity pair.
DENSITY_QUANTILES = (5, 10)
BLOCK_DENSITY_BASIS = "ALAND20"


def block_density(pop, aland_m2) -> np.ndarray:
    """Block residents per land km² (``ALAND20``, Census land area).

    * Populated blocks with no land (``ALAND20 == 0``) are infinitely dense:
      ``inf``, so they fall in the densest bin (as tracts do in
      :func:`tract_density`).
    * Blocks with no residents get NaN: they carry no weight and get no bin.
    """
    p = np.asarray(pop, dtype=float)
    a = np.asarray(aland_m2, dtype=float) / 1e6
    with np.errstate(divide="ignore", invalid="ignore"):
        d = np.where(a > 0, p / a, np.inf)
    return np.where(p > 0, d, np.nan)


def weighted_quantile_bins(density, weights, q: int) -> tuple[np.ndarray, np.ndarray]:
    """Population-weighted quantile bins of ``density``, computed over all residents.

    Cut ``k`` (``k = 1 .. q-1``) is the density of the block at which the
    cumulative resident share, in increasing density, first reaches ``k / q``.
    A block's bin is ``1 + the number of cuts strictly below its density``, so a
    block that straddles a cut stays whole in the lower bin and tied densities
    share a bin. Blocks with NaN density or no weight get bin 0 (none).

    Returns:
        ``(bins, cuts)``: an int array (0 or 1..q) and the ``q - 1`` cuts.
    """
    d = np.asarray(density, dtype=float)
    w = np.asarray(weights, dtype=float)
    ok = ~np.isnan(d) & (w > 0)
    if not ok.any():
        raise ValueError("no weighted blocks to bin")
    order = np.argsort(d[ok], kind="stable")
    ds, cum = d[ok][order], np.cumsum(w[ok][order])
    targets = np.arange(1, q) / q * cum[-1]
    cuts = ds[np.minimum(np.searchsorted(cum, targets, side="left"), len(ds) - 1)]
    bins = np.zeros(d.shape, dtype=int)
    bins[ok] = 1 + np.searchsorted(cuts, d[ok], side="left")
    return bins, cuts


def density_standardized(
    blocks: pd.DataFrame,
    q: int,
    names: Sequence[str] = tuple(FLAGS),
    minutes: Sequence[int] = MINUTES,
    density_col: str = "block_density",
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Crude vs block-density-standardized access shares and RR per layer.

    Each block's density (``density_col``) is binned into ``q`` population-
    weighted quantiles over all residents (:func:`weighted_quantile_bins`). For
    each layer, the flagged residents' within-bin access shares are re-weighted
    to the bin mix of the residents the layer does not flag (direct
    standardization, as :func:`band_standardized` does with tract bands). The
    standardized share is NaN when the flagged group has no residents in a bin
    the others occupy.

    Returns:
        ``(summary, bins)``: one summary row per layer, and a long table per
        bin, layer and flagged group (residents, mix and access shares).
    """
    bins, cuts = weighted_quantile_bins(blocks[density_col], blocks["P1_001N"], q)
    b = blocks.assign(_bin=bins)
    b = b[b["_bin"] > 0]
    lo = np.concatenate([[b[density_col].min()], cuts])
    edges = b.groupby("_bin")[density_col].agg(["min", "max"])
    summary, detail = [], []
    for n in names:
        on_mask = b[n].astype(bool)
        groups = {}
        for flagged, sub in ((True, b[on_mask]), (False, b[~on_mask])):
            g = pd.DataFrame(index=pd.RangeIndex(1, q + 1, name="bin"))
            g["blocks"] = sub.groupby("_bin").size()
            g["residents"] = sub.groupby("_bin")["P1_001N"].sum()
            for t in minutes:
                g[f"access_{t}"] = (sub["P1_001N"] * sub[f"access_{t}"]).groupby(sub["_bin"]).sum()
            g = g.fillna(0)
            groups[flagged] = g
            tot = float(g["residents"].sum())
            for k, r in g.iterrows():
                row = {
                    "quantiles": q,
                    "bin": int(k),
                    "density_cut_below": float(lo[k - 1]) if k > 1 else np.nan,
                    "density_min": float(edges["min"].get(k, np.nan)),
                    "density_max": float(edges["max"].get(k, np.nan)),
                    "layer": n,
                    "flagged": flagged,
                    "blocks": int(r["blocks"]),
                    "residents": int(round(r["residents"])),
                    "share_of_group": r["residents"] / tot if tot else np.nan,
                }
                for t in minutes:
                    row[f"share_access_{t}"] = (
                        r[f"access_{t}"] / r["residents"] if r["residents"] else np.nan
                    )
                detail.append(row)
        on, off = groups[True], groups[False]
        mix_off = off["residents"] / off["residents"].sum()
        need = mix_off > 0
        row = {
            "layer": n,
            "quantiles": q,
            "density_basis": BLOCK_DENSITY_BASIS,
            "flagged_residents": int(round(on["residents"].sum())),
            "other_residents": int(round(off["residents"].sum())),
            "min_flagged_bin_residents": int(round(on.loc[need, "residents"].min())),
            "flagged_bins_empty": int(((on["residents"] == 0) & need).sum()),
        }
        for t in minutes:
            crude_on = on[f"access_{t}"].sum() / on["residents"].sum()
            crude_off = off[f"access_{t}"].sum() / off["residents"].sum()
            with np.errstate(divide="ignore", invalid="ignore"):
                within = on[f"access_{t}"] / on["residents"]
            std_on = (
                float((within[need] * mix_off[need]).sum())
                if within[need].notna().all()
                else np.nan
            )
            row.update(
                {
                    f"flagged_crude_{t}": float(crude_on),
                    f"other_{t}": float(crude_off),
                    f"rr_crude_{t}": float(crude_off / crude_on) if crude_on else np.nan,
                    f"flagged_standardized_{t}": std_on,
                    f"rr_block_standardized_{t}": crude_off / std_on if std_on else np.nan,
                }
            )
        summary.append(row)
    return pd.DataFrame(summary), pd.DataFrame(detail)


def block_density_tables(
    blocks: pd.DataFrame,
    tract_band: pd.DataFrame,
    quantiles: Sequence[int] = DENSITY_QUANTILES,
    minutes: Sequence[int] = MINUTES,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Block-density standardization for each ``q``, next to the tract-band RR.

    ``tract_band`` is :func:`band_standardized`'s output; its
    ``rr_standardized_{t}`` is carried over as ``rr_tract_band_{t}``.
    """
    sums, dets = [], []
    for q in quantiles:
        s, d = density_standardized(blocks, q, minutes=minutes)
        sums.append(s)
        dets.append(d)
    summary = pd.concat(sums, ignore_index=True)
    tb = tract_band.set_index("layer")
    for t in minutes:
        summary[f"rr_tract_band_{t}"] = summary["layer"].map(tb[f"rr_standardized_{t}"])
    cols = ["layer", "quantiles", "density_basis", "flagged_residents", "other_residents"]
    for t in minutes:
        cols += [
            f"flagged_crude_{t}",
            f"other_{t}",
            f"rr_crude_{t}",
            f"rr_tract_band_{t}",
            f"flagged_standardized_{t}",
            f"rr_block_standardized_{t}",
        ]
    cols += ["min_flagged_bin_residents", "flagged_bins_empty"]
    return summary[cols], pd.concat(dets, ignore_index=True)


def reconcile_block_density(
    blocks: pd.DataFrame,
    bins: pd.DataFrame,
    grid: pd.DataFrame,
    total: int = TOTAL_POPULATION,
    names: Sequence[str] = tuple(FLAGS),
    minutes: Sequence[int] = MINUTES,
) -> dict:
    """The block-density bins must hold every resident, and each layer's grid 2x2."""
    out: dict = {"quantiles": {}}
    ok = True
    pop = blocks["P1_001N"].astype(float)
    out["blocks_no_residents"] = int((pop == 0).sum())
    zero_land = (pop > 0) & (blocks["ALAND20"].astype(float) == 0)
    out["populated_blocks_no_land"] = {
        "blocks": int(zero_land.sum()),
        "residents": int(pop[zero_land].sum()),
        "rule": "density = inf: in the densest bin",
    }
    for q, d in bins.groupby("quantiles"):
        qd: dict = {"layers": {}}
        for n in names:
            dl = d[d["layer"] == n]
            res = int(dl["residents"].sum())
            on = dl[dl["flagged"]]
            row = grid[
                (grid["layer"] == GRID_LAYERS[n])
                & (grid["variant"] == VARIANT)
                & (grid["population"] == "all")
                & (grid["graph"] == GRAPH)
                & (grid["minutes"] == minutes[0])
            ].iloc[0]
            lay = {
                "residents": res,
                "flagged": int(on["residents"].sum()),
                "grid_disadv_total": int(row["disadv_total"]),
            }
            lay["pass"] = res == total and lay["flagged"] == lay["grid_disadv_total"]
            ok &= lay["pass"]
            qd["layers"][n] = lay
        out["quantiles"][str(q)] = qd
    out["passed"] = bool(ok)
    return out


# ------------------------------------------------------------------ stage: tables


def load_blocks() -> pd.DataFrame:
    cols = [
        "GEOID20",
        "ALAND20",
        "P1_001N",
        "POP_U18",
        WALK_COL,
        ACRES_COL,
        *FLAGS.values(),
    ]
    ej = pd.read_parquet(EJBLOCKS, columns=cols)
    b = pd.concat(
        [
            ej[["GEOID20", "ALAND20", "P1_001N", "POP_U18"]].reset_index(drop=True),
            block_flags(ej).reset_index(drop=True),
            access_flags(ej[WALK_COL]).reset_index(drop=True),
        ],
        axis=1,
    )
    b["GEOID20"] = b["GEOID20"].astype(str)
    b["walk_min"] = ej[WALK_COL].astype(float).to_numpy()
    b["acres_10"] = ej[ACRES_COL].astype(float).fillna(0).to_numpy()
    b["_tr"] = b["GEOID20"].str.slice(0, 11)
    dens = tract_density(b, "_tr")
    b["tract_density"] = b["_tr"].map(dens["density"])
    b["band"] = b["_tr"].map(dens["band"])
    b["block_density"] = block_density(b["P1_001N"], b["ALAND20"])
    return b.drop(columns="_tr")


def load_sources():
    from config.inputs import RELATIONSHIP_INPUT, equity_path, input_path
    from merging.analysis import RELATIONSHIP_CONVERTERS, read_equity_tracts

    eji_zip = equity_path("eji2024")
    cejst_zip = equity_path("cejst2")
    rel = input_path(RELATIONSHIP_INPUT)
    eji = read_equity_tracts("eji2024", eji_zip)
    cejst = read_equity_tracts("cejst2", cejst_zip)
    relationships = pd.read_csv(str(rel), delimiter="|", converters=RELATIONSHIP_CONVERTERS)
    labels = read_eji_dictionary(eji_zip)
    inputs = {
        "ejblocks": {"path": str(EJBLOCKS.relative_to(REPO)), "sha256": sha256(EJBLOCKS)},
        "grid": {"path": str(GRID.relative_to(REPO)), "sha256": sha256(GRID)},
        "eji2024_maine_csv": {"path": str(eji_zip.relative_to(REPO)), "sha256": sha256(eji_zip)},
        "cejst2_usa": {"path": str(cejst_zip.relative_to(REPO)), "sha256": sha256(cejst_zip)},
        "block_relationship_2010_2020": {"path": str(rel.relative_to(REPO)), "sha256": sha256(rel)},
    }
    return eji, cejst, relationships, labels, inputs


def write_csv(df: pd.DataFrame, name: str) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / name
    df.to_csv(path, index=False, float_format="%.6g", lineterminator="\n")
    logger.info(f"Wrote {path.relative_to(REPO)}")
    return path


def write_json(obj: dict, name: str) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / name
    path.write_text(json.dumps(obj, indent=2, default=float) + "\n")
    logger.info(f"Wrote {path.relative_to(REPO)}")
    return path


def stage_tables(_args: argparse.Namespace) -> None:
    blocks = load_blocks()
    grid = pd.read_csv(GRID)
    eji, cejst, relationships, labels, inputs = load_sources()

    # 1. Who is flagged: every combination, reconciled against the grid.
    overlap = combination_table(blocks)
    gate = {"inputs": inputs, "reconciliation": reconcile(blocks, overlap, grid)}

    # CEJST block -> 2010 tract assignment must rebuild DISADV_CEJST2 exactly.
    assign = cejst_block_tracts(cejst, relationships)
    bt = blocks[["GEOID20", "P1_001N", "CEJST2"]].merge(
        assign, left_on="GEOID20", right_index=True, how="left"
    )
    mism = int((bt["SN_C_block"].fillna(False).astype(bool) != bt["CEJST2"]).sum())
    gate["cejst_assignment"] = {
        "blocks": int(len(bt)),
        "blocks_without_tract": int(bt["GEOID10"].isna().sum()),
        "blocks_disagreeing_with_DISADV_CEJST2": mism,
        "pass": mism == 0,
    }
    gate["passed"] = bool(gate["reconciliation"]["passed"] and mism == 0)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    bt[["GEOID20", "GEOID10"]].to_parquet(BLOCK_TRACTS, index=False)
    write_json(gate, "gate.json")
    if not gate["passed"]:
        raise SystemExit("GATE FAILED: see results/v2/equity_comparison/gate.json")
    write_csv(overlap, "overlap.csv")

    # 2. EJI drivers at the 2020-tract level.
    t = eji_tract_table(eji, blocks)
    thr = sum_thresholds(t)
    write_json(thr, "eji_sum_thresholds.json")
    write_csv(drivers_table(t, labels), "drivers.csv")
    write_csv(switchers_table(t, thr), "switchers.csv")
    tract_cols = [
        "GEOID",
        "residents",
        "land_km2",
        "density",
        "band",
        "cejst2_share",
        "EJI",
        "SER",
        "Q75",
        "eji_class",
        "RPL_EJI",
        "RPL_SER",
        "SPL_EJI",
        "SPL_SER",
        *MODULE_COLS,
        *DOMAIN_COLS,
        "F_HVM",
        *HVM_FLAG_COLS,
    ]
    write_csv(t[tract_cols], "eji_tracts.csv")

    # 3. CEJST 2.0 categories behind SN_C (2010 tracts, residents by block assignment).
    tract_pop = bt.groupby("GEOID10")["P1_001N"].sum()
    write_csv(cejst_category_table(cejst, tract_pop), "cejst_categories.csv")
    cej_tracts = cejst.assign(residents=cejst["GEOID10"].map(tract_pop).fillna(0))
    # density of each 2010 tract in 2020 terms (blocks assigned to it)
    bt2 = bt.merge(blocks[["GEOID20", "ALAND20"]], on="GEOID20")
    dens10 = tract_density(bt2, "GEOID10")
    cej_tracts = cej_tracts.merge(
        dens10[["land_km2", "density", "band"]], left_on="GEOID10", right_index=True, how="left"
    )
    write_csv(
        cej_tracts[
            [
                "GEOID10",
                "residents",
                "land_km2",
                "density",
                "band",
                "SN_C",
                "SN_GRAND",
                "ADJ_ET",
                "FPL200S",
                "P200_I_PFS",
                "TC",
                "CC",
                *CEJST_CATEGORIES,
            ]
        ],
        "cejst2_tracts.csv",
    )

    # 4. Place: access by density band.
    place = place_table(blocks)
    write_csv(place, "place.csv")
    tract_band = band_standardized(place)
    write_csv(tract_band, "band_standardized.csv")

    # 5. Block-level density (S7d, decision 13): quintiles and deciles of block density.
    block_std, block_bins = block_density_tables(blocks, tract_band)
    block_gate = reconcile_block_density(blocks, block_bins, grid)
    write_json(
        {"inputs": inputs, "reconciliation": block_gate},
        "block_density_gate.json",
    )
    if not block_gate["passed"]:
        raise SystemExit("GATE FAILED: see results/v2/equity_comparison/block_density_gate.json")
    write_csv(block_std, "band_standardized_block.csv")
    write_csv(block_bins, "block_density_bins.csv")
    band_tracts = t.groupby("band").agg(tracts=("GEOID", "size"), residents=("residents", "sum"))
    write_json(
        {
            "bands": dict(DENSITY_BANDS),
            "unit": "2020 tract residents per land km² (P1_001N and ALAND20 summed over its blocks)",
            "eji_tracts_by_band": band_tracts.reset_index().to_dict(orient="records"),
        },
        "density_bands.json",
    )
    logger.info("Tables done; gate passed")


# ------------------------------------------------------------------ figures

COMBO_COLORS = {  # Okabe-Ito, colour-blind safe
    "neither": "#BBBBBB",
    "EJI only": "#E69F00",
    "SER only": "#0072B2",
    "EJI + SER": "#009E73",
}
FLAG_FILL = "#c2410c"  # the dark orange S7 uses for disadvantaged hexes
NOT_FILL = "#e4e4e4"
DATA_NOTE = (
    "Data: 2020 Census P.L. 94-171 blocks (TIGER 2020); CEJST 2.0 (2010 tracts, Zenodo); "
    "CDC/ATSDR EJI 2024 (2020 tracts); Maine Conserved Lands, layer edited 2026-12-04; "
    "OSM walk network (Geofabrik) 2026-12-05; walk speed 4.5 km/h. Access: all conserved land, "
    "v2 headline graph."
)


def _save(fig, name: str, svg: bool = True) -> list[Path]:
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


def _note(fig, text: str = DATA_NOTE, y: float = 0.005) -> None:
    from visualization.hex_figures import MUTED

    fig.text(0.01, y, text, fontsize=6.5, color=MUTED, ha="left", va="bottom", wrap=True)


def tract_polygons():
    """Land-only tract polygons in the map CRS: EJI 2020 tracts and CEJST 2010 tracts (by block assignment).

    Since S7c the shapes are dissolved from the land-clipped blocks
    (``data/blocks/tl_2020_23_tabblock20_land.parquet``, TIGER AREAWATER removed;
    built by ``hex_figures.py crosswalk``). Blocks with no land are left out.
    """
    import geopandas as gpd

    from visualization.hex_figures import MAP_CRS, land_blocks_file

    land = gpd.read_parquet(land_blocks_file(), columns=["GEOID20", "land_status", "geometry"])
    land = land[land["land_status"] != "fallback"].to_crs(MAP_CRS)
    land["GEOID20"] = land["GEOID20"].astype(str)
    ej = pd.read_parquet(EJBLOCKS, columns=["GEOID20", *FLAGS.values()])
    ej["GEOID20"] = ej["GEOID20"].astype(str)
    g = land.drop(columns="land_status").merge(ej, on="GEOID20", how="left")
    g["tract20"] = g["GEOID20"].str.slice(0, 11)
    gx = pd.read_parquet(BLOCK_TRACTS)
    g = g.merge(gx, on="GEOID20", how="left")
    fl = {n: g[c].fillna(False).astype(bool) for n, c in FLAGS.items()}
    g = g.assign(**fl)
    t20 = g[["tract20", "EJI", "SER", "Q75", "geometry"]].dissolve(by="tract20", aggfunc="max")
    t10 = g[["GEOID10", "CEJST2", "geometry"]].dissolve(by="GEOID10", aggfunc="max")
    return t20, t10


MAP_INSETS = ("portland", "lewiston_auburn")
MAP_INSET_ASPECT = 1.4  # width / height of one inset panel
MAP_INSET_LABELS: dict[str, list[str]] = {}  # towns labelled per inset (filled by fig_maps)


def fig_maps(
    t20, t10, overlap: pd.DataFrame, tract_counts: dict[str, tuple[int, int]]
) -> list[Path]:
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch, Rectangle

    from visualization import reference_layers as ref
    from visualization.hex_figures import (
        INSETS,
        MUTED,
        NO_LAND_NOTE,
        REFERENCE_LAYERS,
        STATE_SEA_NOTE,
        _style,
        inset_frame,
        label_inset_towns,
    )

    _style()
    panels = [("CEJST2", t10), ("EJI", t20), ("Q75", t20), ("SER", t20)]
    insets = [(k, INSETS[k][0]) for k in MAP_INSETS]
    fig = plt.figure(figsize=(12.5, 10.6))
    gs = fig.add_gridspec(
        3, 4, height_ratios=[2.0, 1, 1], hspace=0.06, wspace=0.04, top=0.9, bottom=0.07
    )
    frames = {k: inset_frame(k, aspect=MAP_INSET_ASPECT) for k, _ in insets}
    state_layers = {n: ref.load_layer(n, "state") for n in REFERENCE_LAYERS}
    ref_handles: list = []
    for j, (flag, tr) in enumerate(panels):
        on = tr[tr[flag]]
        off = tr[~tr[flag]]
        n_res = int(overlap.loc[overlap[flag] == 1, "residents"].sum())
        for i in range(3):
            ax = fig.add_subplot(gs[i, j])
            off.plot(ax=ax, color=NOT_FILL, edgecolor="white", linewidth=0.15 if i == 0 else 0.5)
            on.plot(ax=ax, color=FLAG_FILL, edgecolor="white", linewidth=0.15 if i == 0 else 0.5)
            ax.set_axis_off()
            ax.set_aspect("equal")
            # Rasterize tracts, water and town lines in the SVG (vector tracts from
            # land-clipped blocks made it about 450 MB); frames and text stay vector.
            ax.set_rasterization_zorder(5)
            if i == 0:
                # Statewide panels are small: water only; town lines would hide the tracts.
                ref.draw_reference_layers(ax, ["water"], scale="state", loaded=state_layers)
                k_on, k_all = tract_counts[flag]
                ax.set_title(
                    f"{FLAG_LABELS[flag]}\n{k_on} of {k_all} tracts\n{n_res:,} residents",
                    loc="left",
                    fontsize=9,
                )
                for k, _ in insets:
                    x0, y0, x1, y1 = frames[k]
                    ax.add_patch(
                        Rectangle(
                            (x0, y0), x1 - x0, y1 - y0, fill=False, ec="#222222", lw=0.6, zorder=6
                        )
                    )
            else:
                k, label = insets[i - 1]
                x0, y0, x1, y1 = frames[k]
                ref_handles = ref.draw_reference_layers(
                    ax, REFERENCE_LAYERS, scale="inset", bounds=frames[k]
                )
                ax.set_xlim(x0, x1)
                ax.set_ylim(y0, y1)
                if j == 0:
                    MAP_INSET_LABELS[k] = label_inset_towns(ax, k, frames[k], sizes=(6.5, 5.5))
                    logger.info(
                        f"maps_flags_by_layer {k}: labelled {', '.join(MAP_INSET_LABELS[k])}"
                    )
                ax.add_patch(
                    Rectangle((x0, y0), x1 - x0, y1 - y0, fill=False, ec=MUTED, lw=0.6, zorder=6)
                )
                if j == 0:
                    ax.text(
                        -0.02,
                        0.5,
                        label,
                        transform=ax.transAxes,
                        rotation=90,
                        ha="right",
                        va="center",
                        fontsize=9,
                        fontweight="bold",
                    )
    fig.legend(
        handles=[
            Patch(facecolor=FLAG_FILL, label="Flagged tract"),
            Patch(facecolor=NOT_FILL, label="Not flagged"),
            *ref_handles,
        ],
        loc="upper right",
        frameon=False,
        ncol=4,
        fontsize=8.5,
    )
    fig.suptitle(
        "Which tracts each equity layer flags", x=0.01, ha="left", fontweight="bold", y=0.995
    )
    sizes = " and ".join(
        f"{label} (about {(frames[k][2] - frames[k][0]) / 1000:.0f} × "
        f"{(frames[k][3] - frames[k][1]) / 1000:.0f} km)"
        for k, label in insets
    )
    fig.text(
        0.01,
        0.97,
        "CEJST 2.0 uses 2010 tracts (drawn as the 2020 blocks each takes by largest land overlap); "
        "EJI uses 2020 tracts. Tracts drawn on land only (blocks clipped to TIGER 2020 area water).\n"
        f"Insets: {sizes}, framed on the towns from TIGER 2020 county subdivisions plus 1 km; "
        "the first column labels them.",
        fontsize=8,
        color=MUTED,
        va="top",
    )
    _note(
        fig,
        DATA_NOTE
        + " Towns and water: TIGER/Line 2020 county subdivisions and area water. "
        + STATE_SEA_NOTE.replace("Statewide maps", "State panels")
        + " "
        + NO_LAND_NOTE,
        y=0.04,
    )
    return _save(fig, "maps_flags_by_layer")


def fig_scatter(t: pd.DataFrame, thr: dict) -> list[Path]:
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    from visualization.hex_figures import INK, _style

    _style()
    d = t[t["residents"] > 0].dropna(subset=["RPL_SVM", "RPL_EBM", "RPL_HVM"]).copy()
    size = 6 + 120 * d["residents"] / d["residents"].max()
    rng = np.random.default_rng(7)
    jitter = rng.uniform(-0.035, 0.035, len(d))
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(12.4, 6.0))
    order = ["neither", "EJI only", "EJI + SER", "SER only"]
    for cls in order:
        m = d["eji_class"] == cls
        for cej, marker in ((False, "o"), (True, "s")):
            mm = m & ((d["cejst2_share"] > 0.5) == cej)
            if not mm.any():
                continue
            kw = {
                "s": size[mm],
                "c": COMBO_COLORS[cls],
                "marker": marker,
                "alpha": 0.85,
                "edgecolors": np.where(d.loc[mm, "Q75"], INK, "white"),
                "linewidths": np.where(d.loc[mm, "Q75"], 1.1, 0.4),
                "zorder": 3 if cls != "neither" else 2,
            }
            a1.scatter(d.loc[mm, "RPL_SVM"], d.loc[mm, "RPL_EBM"], **kw)
            a2.scatter(
                d.loc[mm, "RPL_SVM"] + d.loc[mm, "RPL_EBM"],
                d.loc[mm, "RPL_HVM"] + jitter[mm.to_numpy()],
                **kw,
            )
    ser_cut = thr["SER"]["midpoint"]
    eji_cut = thr["EJI"]["midpoint"]
    # Panel 1: SER cut as the line SVM + EBM = cut
    xs = np.linspace(0, 1, 50)
    a1.plot(xs, ser_cut - xs, color=COMBO_COLORS["SER only"], lw=1.2, ls="--")
    a1.text(
        0.25,
        0.985,
        f"SVM + EBM = {ser_cut:.2f}\n(national SER cut)",
        color=COMBO_COLORS["SER only"],
        fontsize=7.5,
        ha="right",
        va="top",
    )
    a1.set_xlim(0, 1)
    a1.set_ylim(0, 1)
    a1.set_xlabel("RPL_SVM: social vulnerability (national percentile)")
    a1.set_ylabel("RPL_EBM: environmental burden (national percentile)")
    a1.set_title("Social vulnerability vs environmental burden", loc="left")
    # Panel 2: SVM+EBM vs HVM with the two cuts
    a2.axvline(ser_cut, color=COMBO_COLORS["SER only"], lw=1.2, ls="--")
    a2.text(
        ser_cut + 0.02,
        1.07,
        f"SER cut ≈ {ser_cut:.2f}",
        color=COMBO_COLORS["SER only"],
        fontsize=7.5,
        va="center",
    )
    xs = np.linspace(0, 2, 50)
    a2.plot(xs, eji_cut - xs, color=COMBO_COLORS["EJI only"], lw=1.2, ls="--")
    a2.text(
        1.62,
        0.06,
        f"SVM + EBM + HVM\n= {eji_cut:.2f}\n(national EJI cut)",
        color="#9a6700",
        fontsize=7.5,
        ha="left",
        va="bottom",
    )
    a2.set_xlim(0, 1.9)
    a2.set_ylim(-0.08, 1.12)
    a2.set_yticks([0, 0.2, 0.4, 0.6, 0.8, 1.0])
    a2.set_yticklabels(["0", "0.2\n(1 flag)", "0.4", "0.6\n(3 flags)", "0.8", "1.0\n(5 flags)"])
    a2.set_xlabel("RPL_SVM + RPL_EBM (= SPL_SER, what RPL_SER ranks)")
    a2.set_ylabel("RPL_HVM: health flags × 0.2 (jittered)")
    a2.set_title("Adding health: SPL_EJI = SVM + EBM + HVM", loc="left")
    for ax in (a1, a2):
        ax.grid(color="#eeeeee", lw=0.6)
        ax.set_axisbelow(True)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
    n = d["eji_class"].value_counts()
    handles = [
        Line2D(
            [],
            [],
            marker="o",
            ls="",
            color=COMBO_COLORS[c],
            ms=7,
            label=f"{c} ({n.get(c, 0)} tracts)",
        )
        for c in order
    ] + [
        Line2D(
            [],
            [],
            marker="o",
            ls="",
            mfc="white",
            mec=INK,
            mew=1.1,
            ms=7,
            label="RPL_EJI ≥ 0.75 (black edge)",
        ),
        Line2D(
            [],
            [],
            marker="s",
            ls="",
            mfc="#888888",
            mec="white",
            ms=7,
            label="> 50% of residents CEJST 2.0 flagged",
        ),
    ]
    fig.legend(
        handles=handles,
        loc="lower center",
        ncol=3,
        frameon=False,
        fontsize=8,
        bbox_to_anchor=(0.5, 0.035),
    )
    fig.suptitle(
        "EJI 2024 modules for Maine's 2020 tracts (point size = residents)",
        x=0.01,
        ha="left",
        fontweight="bold",
    )
    fig.tight_layout(rect=(0, 0.14, 1, 0.97))
    _note(
        fig,
        "Cuts on the summed ranks are bracketed by Maine tracts (eji_sum_thresholds.json): "
        f"EJI {thr['EJI']['max_sum_unflagged']:.3f}–{thr['EJI']['min_sum_flagged']:.3f}, "
        f"SER {thr['SER']['max_sum_unflagged']:.3f}–{thr['SER']['min_sum_flagged']:.3f}; lines at midpoints. "
        "Source: EJI 2024 Maine CSV; residents from 2020 P.L. blocks.",
        y=0.0,
    )
    return _save(fig, "scatter_eji_modules")


def fig_access_by_combination(overlap: pd.DataFrame, min_residents: int = 1000) -> list[Path]:
    import matplotlib.pyplot as plt

    from visualization.hex_figures import SERIES, _rr_panel, _style

    _style()
    d = overlap[overlap["residents"] > 0].sort_values("residents", ascending=False)
    d = d[(d["residents"] >= min_residents) | (d["combination"] == NONE_LABEL)]
    none = d[d["combination"] == NONE_LABEL].iloc[0]
    d = pd.concat([d[d["combination"] == NONE_LABEL], d[d["combination"] != NONE_LABEL]])
    labels = [f"{c}  ({r:,})" for c, r in zip(d["combination"], d["residents"], strict=True)]
    labels[0] = f"none: no layer flags  ({int(none['residents']):,})"
    fig, (a1, a2) = plt.subplots(
        1,
        2,
        figsize=(11.8, 0.42 * len(d) + 1.9),
        sharey=True,
        gridspec_kw={"width_ratios": [1, 1.1]},
    )
    y = np.arange(len(d))[::-1]
    off = {10: 0.17, 60: -0.17}
    for t in MINUTES:
        a1.plot(
            d[f"share_access_{t}"],
            y + off[t],
            "o",
            color=SERIES[t],
            ms=6,
            mec="white",
            label=f"{t} min",
            zorder=3,
        )
        a1.axvline(none[f"share_access_{t}"], color=SERIES[t], lw=0.8, ls=":", zorder=1)
    a1.set_yticks(y)
    a1.set_yticklabels(labels)
    a1.get_yticklabels()[0].set_fontweight("bold")
    a1.set_xlim(0, 1)
    a1.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
    a1.set_xlabel(
        "Residents with conserved land within the walk time\n(dotted: no-layer reference)"
    )
    a1.set_title("Access by flag combination", loc="left")
    a1.grid(axis="x", color="#e5e5e5", lw=0.6)
    for s in ("top", "right", "left"):
        a1.spines[s].set_visible(False)
    a1.tick_params(axis="y", length=0)
    h, lab = a1.get_legend_handles_labels()
    fig.legend(
        h,
        lab,
        loc="upper right",
        ncol=2,
        frameon=False,
        title="Walk time",
        fontsize=8,
        title_fontsize=8,
    )
    rows = []
    for _, r in d.iterrows():
        if r["combination"] == NONE_LABEL:
            rows.append(dict.fromkeys(MINUTES, (np.nan, np.nan, np.nan)))
        else:
            rows.append({t: (r[f"rr_{t}"], r[f"rr_{t}_lo"], r[f"rr_{t}_hi"]) for t in MINUTES})
    _rr_panel(a2, labels, rows, "Risk ratio vs residents no layer flags")
    a2.set_xscale("log")
    ticks = [0.25, 0.5, 1, 2, 4, 8, 16]
    a2.set_xticks(ticks)
    a2.set_xticklabels([f"{v:g}" for v in ticks])
    a2.minorticks_off()
    a2.set_xlabel(
        "RR (95% CI), log scale: share of no-layer residents with access ÷ share of the\n"
        "combination's residents. RR > 1: the combination is less likely to have access"
    )
    a2.tick_params(axis="y", labelleft=False)
    fig.suptitle("Who is flagged, and their access", x=0.01, ha="left", fontweight="bold")
    fig.tight_layout(rect=(0, 0.05, 1, 0.97))
    _note(
        fig,
        f"Combinations with fewer than {min_residents:,} residents are omitted from the chart (see overlap.csv). "
        "EJI = RPL_EJI > 0.6666; Q75 = RPL_EJI ≥ 0.75 (a subset of EJI); SER = RPL_SER > 0.6666; "
        "CEJST2 = CEJST 2.0 SN_C. " + DATA_NOTE,
    )
    return _save(fig, "access_rr_by_combination")


def fig_density_bands(place: pd.DataFrame) -> list[Path]:
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    from visualization.hex_figures import INK, MUTED, _style

    _style()
    bands = [b for b, _ in DENSITY_BANDS]
    edges = [lo for _, lo in DENSITY_BANDS]
    band_labels = [
        f"rural\n< {edges[1]:.0f}/km²",
        f"town\n{edges[1]:.0f}–{edges[2]:.0f}",
        f"urban\n≥ {edges[2]:.0f}",
    ]
    fig, axes = plt.subplots(2, 4, figsize=(12.4, 6.6), sharey="row")
    x = np.arange(len(bands))
    w = 0.38
    for j, flag in enumerate(FLAGS):
        for i, t in enumerate(MINUTES):
            ax = axes[i, j]
            for k, (flagged, color) in enumerate(((True, FLAG_FILL), (False, "#9a9a9a"))):
                sub = place[(place.layer == flag) & (place.flagged == flagged)].set_index("band")
                vals = [sub.loc[b, f"share_access_{t}"] for b in bands]
                pops = [sub.loc[b, "residents"] for b in bands]
                xx = x + (k - 0.5) * w
                ax.bar(xx, np.nan_to_num(vals), width=w * 0.95, color=color)
                for xi, v, p in zip(xx, vals, pops, strict=True):
                    if p > 0:
                        ax.text(
                            xi,
                            (v or 0) + 0.015,
                            f"{v:.0%}",
                            ha="center",
                            va="bottom",
                            fontsize=6.8,
                            color=INK,
                        )
                    if i == 1:
                        ax.text(
                            xi,
                            -0.07,
                            f"{p / 1000:.0f}k",
                            ha="center",
                            va="top",
                            fontsize=6.3,
                            color=MUTED,
                            rotation=0,
                        )
                all_ = sub.loc["all", f"share_access_{t}"]
                ax.axhline(all_, color=color, lw=0.9, ls=":")
            ax.set_xticks(x)
            ax.set_xticklabels(band_labels if i == 1 else [""] * 3, fontsize=7.5)
            if i == 1:
                ax.tick_params(axis="x", pad=14)
            ax.set_ylim(0, 1.08)
            ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
            for s in ("top", "right"):
                ax.spines[s].set_visible(False)
            if i == 0:
                ax.set_title(FLAG_LABELS[flag], loc="left", fontsize=9.5)
            if j == 0:
                ax.set_ylabel(f"Residents within {t} min")
    fig.legend(
        handles=[
            Patch(facecolor=FLAG_FILL, label="Flagged by the layer"),
            Patch(facecolor="#9a9a9a", label="Not flagged"),
        ],
        loc="upper right",
        ncol=2,
        frameon=False,
        fontsize=8.5,
    )
    fig.suptitle("Access by density band, flagged vs not", x=0.01, ha="left", fontweight="bold")
    fig.tight_layout(rect=(0, 0.05, 1, 0.96))
    _note(
        fig,
        "Bands: 2020 tract residents per land km² (ALAND20). Dotted lines: all bands combined. "
        "Small grey numbers: residents per bar. " + DATA_NOTE,
    )
    return _save(fig, "access_by_density_band")


def stage_figures(_args: argparse.Namespace) -> None:
    overlap = pd.read_csv(OUT_DIR / "overlap.csv")
    t = pd.read_csv(OUT_DIR / "eji_tracts.csv", dtype={"GEOID": str})
    thr = json.loads((OUT_DIR / "eji_sum_thresholds.json").read_text())
    place = pd.read_csv(OUT_DIR / "place.csv")
    fig_scatter(t, thr)
    fig_access_by_combination(overlap)
    fig_density_bands(place)
    c10 = pd.read_csv(OUT_DIR / "cejst2_tracts.csv", dtype={"GEOID10": str})
    counts = {"CEJST2": (int((c10["SN_C"] == 1).sum()), len(c10))}
    for n in ("EJI", "Q75", "SER"):
        counts[n] = (int(t[n].sum()), len(t))
    t20, t10 = tract_polygons()
    fig_maps(t20, t10, overlap, counts)


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("stage", choices=["tables", "figures"])
    args = parser.parse_args(argv)
    {"tables": stage_tables, "figures": stage_figures}[args.stage](args)


if __name__ == "__main__":
    main()
