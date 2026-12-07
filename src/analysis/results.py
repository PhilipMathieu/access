"""Versioned results records: ``results/<version>/results.json``.

All records share the layout first written for ``v1-tiles``::

    version, description, rerunnable, source, method, n_blocks, inputs,
    checks, results, generated, generator

``results`` maps ``"<t>min"`` to :func:`analysis.statistical.summarize_2x2`
output. Optional extra top-level keys (e.g. ``manova``) go after ``results``.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date
from pathlib import Path

logger = logging.getLogger(__name__)

RESULTS_ROOT = Path(__file__).resolve().parent.parent.parent / "results"


def sha256(path: str | Path) -> str:
    """SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def input_record(path: str | Path, **extra) -> dict:
    """``{"path": ..., [extra...,] "sha256": ...}`` for one input file."""
    return {"path": str(path), **extra, "sha256": sha256(path)}


def build_record(
    version: str,
    description: str,
    method: dict,
    results: dict,
    *,
    source: str,
    inputs: dict | None,
    checks: dict | None = None,
    n_blocks: int | None = None,
    rerunnable: bool = True,
    generator: str | None = None,
    generated: str | None = None,
    extra: dict | None = None,
) -> dict:
    """Assemble a results record with the stable key order."""
    record = {
        "version": version,
        "description": description,
        "rerunnable": rerunnable,
        "source": source,
        "method": method,
        "n_blocks": n_blocks,
        "inputs": inputs,
        "checks": checks,
        "results": results,
    }
    if extra:
        record.update(extra)
    record["generated"] = generated or date.today().isoformat()
    record["generator"] = generator or source
    return record


def write_record(record: dict, out: str | Path | None = None) -> Path:
    """Write ``record`` as indented JSON to ``out`` (default
    ``results/<version>/results.json``)."""
    out = Path(out) if out else RESULTS_ROOT / record["version"] / "results.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, indent=2) + "\n")
    logger.info(f"wrote {out}")
    return out


def ejblocks_record(
    ejblocks,
    version: str,
    *,
    description: str,
    method: dict,
    inputs: dict,
    trip_times: list[int],
    report_minutes: tuple[int, ...] = (10, 60),
    disadvantage_col: str = "DISADV",
    population_col: str = "P1_001N",
    source: str = "src/run_pipeline.py",
    manova: bool = True,
) -> dict:
    """Build a results record from an ``ejblocks`` table.

    Computes the population-weighted 2x2 at each of ``report_minutes`` and,
    optionally, the block-level MANOVA ``AC_* ~ disadvantaged`` with
    :mod:`analysis.statistical`.
    """
    import pandas as pd

    from analysis.statistical import access_2x2_results, create_boolean_columns, summarize_manova

    ac_cols = [f"AC_{t}" for t in trip_times]
    df = pd.DataFrame(ejblocks.drop(columns="geometry", errors="ignore")).copy()
    if "GEOID20" not in df.columns:
        df = df.reset_index()
    for c in ac_cols:
        df[c] = pd.to_numeric(df[c]).fillna(0)
    df[population_col] = pd.to_numeric(df[population_col])
    checks = {
        "blocks": int(len(df)),
        "population_total": int(df[population_col].sum()),
        "blocks_missing_population": int(df[population_col].isna().sum()),
        f"blocks_missing_{disadvantage_col}": int(df[disadvantage_col].isna().sum()),
    }
    df[disadvantage_col] = df[disadvantage_col].astype("boolean").fillna(False).astype(bool)
    df = create_boolean_columns(df, ac_cols, cumulative=True, disadvantage_col=disadvantage_col)
    results = access_2x2_results(df, disadvantage_col, report_minutes, population_col)
    extra = {"manova": summarize_manova(df, ac_cols, disadvantage_col)} if manova else None
    return build_record(
        version=version,
        description=description,
        method=method,
        results=results,
        source=source,
        inputs=inputs,
        checks=checks,
        n_blocks=int(len(df)),
        extra=extra,
    )
